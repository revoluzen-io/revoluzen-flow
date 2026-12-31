"""The parameters of a connection's report, as values the database driver sends.

A report's query names its parameters as ``{{name}}``. Until 2026-12-30 the
value was pasted into the query text, so a quote in it could end the string and
the rest ran as SQL. Now each ``{{name}}`` becomes a driver placeholder and the
value travels beside the query. ``'{{name}}'`` and ``'%{{name}}%'`` keep
working: the whole quoted text becomes one value.

A parameter stands for a value only, never for the name of a table or column.
"""

from __future__ import annotations

import math
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote


class ReportError(Exception):
    """A report that cannot run. The message is for the user and holds no secret."""


_NUMBERS = {"number", "integer", "int", "float", "decimal"}
_BOOLEANS = {"boolean", "bool"}
_DATES = {"date", "datetime", "timestamp"}
_TYPED = _NUMBERS | _BOOLEANS | _DATES

_LINE_COMMENT = r"--[^\n]*"
_BLOCK_COMMENT = r"/\*.*?\*/"
_PLAIN_STRING = r"'(?:[^']|'')*'"

# What each database reads as a comment, a string and a quoted name.
_COMMENTS = {
    "mysql": rf"\#[^\n]*|--(?=\s|\Z)[^\n]*|{_BLOCK_COMMENT}",
}
_STRINGS = {
    "postgresql": rf"(?<!\w)[eE]'(?:[^'\\]|\\.|'')*'|{_PLAIN_STRING}",
    "mysql": r"""'(?:[^'\\]|\\.|'')*'|"(?:[^"\\]|\\.|"")*\"""",
    "mssql": rf"(?<!\w)[nN]{_PLAIN_STRING}|{_PLAIN_STRING}",
    "sqlite": _PLAIN_STRING,
}
_NAMES = {
    "postgresql": r'"(?:[^"]|"")*"|\$(?P<tag>(?:[A-Za-z_]\w*)?)\$.*?\$(?P=tag)\$',
    "mysql": r"`(?:[^`]|``)*`",
    "mssql": r'"(?:[^"]|"")*"|\[(?:[^\]]|\]\])*\]',
    "sqlite": r'"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]',
}
_MARKS = {"postgresql": "%s", "mysql": "%s", "mssql": "?", "sqlite": "?"}


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _typed(name: str, kind: str, value: Any) -> Any:
    """The value in the parameter's own type; a ReportError if it is not one."""
    if kind not in _TYPED:
        return value if value is None else str(value)
    if _is_blank(value):
        return None
    text = str(value).strip()
    if kind in _NUMBERS:
        try:
            number = Decimal(text)
        except InvalidOperation:
            number = Decimal("NaN")
        if not math.isfinite(number):
            raise ReportError(f"Parameter '{name}' must be a number.")
        return int(text) if re.fullmatch(r"[+-]?\d+", text) else number
    if kind in _BOOLEANS:
        if text.lower() in ("true", "1", "yes"):
            return True
        if text.lower() in ("false", "0", "no"):
            return False
        raise ReportError(f"Parameter '{name}' must be true or false.")
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ReportError(f"Parameter '{name}' must be a date, for example 2026-01-31.") from None
    return text


def parameter_values(parameters: list, given: dict[str, Any]) -> dict[str, Any]:
    """The value of every parameter of the report, checked against its type."""
    values: dict[str, Any] = {}
    for p in parameters:
        kind = str(p.type or "string").lower()
        value = given.get(p.name)
        if value is None or (kind in _TYPED and _is_blank(value)):
            value = p.default
        if p.required and (value is None or (kind in _TYPED and _is_blank(value))):
            raise ReportError(f"Missing required parameter: {p.name}")
        values[p.name] = _typed(p.name, kind, value)
    return values


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _placeholder(values: dict[str, Any]) -> str:
    return r"\{\{(?:" + "|".join(re.escape(name) for name in sorted(values, key=len, reverse=True)) + r")\}\}"


def bind_sql(database: str, template: str, values: dict[str, Any]) -> tuple[str, list[Any]]:
    """The query with a driver placeholder for each parameter, and the values in
    that order. No parameter in the query: the text comes back unchanged and the
    list is empty, and the driver must then get no values at all."""
    values = {name: value for name, value in values.items() if name}
    if not values:
        return template, []
    placeholder = _placeholder(values)
    if not re.search(placeholder, template):
        return template, []

    mark = _MARKS[database]
    comments = _COMMENTS.get(database, f"{_LINE_COMMENT}|{_BLOCK_COMMENT}")
    tokens = re.compile(
        rf"(?P<comment>{comments})|(?P<string>{_STRINGS[database]})|(?P<name>{_NAMES[database]})"
        rf"|(?P<value>{placeholder})|(?P<open>['\"`]|/\*)",
        re.S,
    )
    bound: list[Any] = []
    out: list[str] = []

    def plain(text: str) -> None:
        # psycopg2 and pymysql read a % in the query as a placeholder of their own.
        out.append(text.replace("%", "%%") if mark == "%s" else text)

    end = 0
    for token in tokens.finditer(template):
        plain(template[end:token.start()])
        end = token.end()
        text = token.group()
        if token.group("open"):
            raise ReportError("The report's query has a quote or a comment that is not closed.")
        if token.group("value"):
            out.append(mark)
            bound.append(values[text[2:-2]])
        elif token.group("comment") or not re.search(placeholder, text):
            plain(text)
        elif token.group("name"):
            raise ReportError(
                "A report parameter stands for a value. It cannot be used in the name of a table or column.")
        else:
            out.append(mark)
            bound.append(_quoted_value(database, text, placeholder, values))
    plain(template[end:])
    return "".join(out), bound


def _quoted_value(database: str, text: str, placeholder: str, values: dict[str, Any]) -> str:
    """The value of a quoted text with parameters in it, such as '%{{name}}%'."""
    prefixed = text[0] not in "'\""
    body = text[2:-1] if prefixed else text[1:-1]
    mark = text[-1]
    if "\\" in body and (database == "mysql" or (database == "postgresql" and prefixed)):
        raise ReportError("A quoted text with a report parameter in it cannot also have a backslash.")
    parts = re.split(f"({placeholder})", body)
    return "".join(
        _as_text(values[part[2:-2]]) if index % 2 else part.replace(mark * 2, mark)
        for index, part in enumerate(parts)
    )


def fill_address(template: str, values: dict[str, Any]) -> str:
    """A ``GET /path?x={{name}}`` template with its values, encoded so that a
    value cannot add a path, a setting or a second address."""
    values = {name: value for name, value in values.items() if name}
    if not values:
        return template

    def fill(match: re.Match) -> str:
        name = match.group()[2:-2]
        text = _as_text(values[name])
        if text in (".", ".."):
            raise ReportError(f"Parameter '{name}' cannot be '{text}'.")
        return quote(text, safe="")

    return re.sub(_placeholder(values), fill, template)
