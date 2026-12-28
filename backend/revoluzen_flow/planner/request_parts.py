"""Read the steps out of a typed request, in the order they were written.

Used when no AI model is set up, for a new pipeline (``rule_planner``) and for
a change to an open one (``edit_draft``). The rule here is not to guess: what
can't be turned into a working step comes back in ``unclear``, so the reply can
say so. Dropping it in silence gave people a draft that looked complete.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# How people really type it.
_TYPOS = {
    "pls": "please", "plz": "please", "pipline": "pipeline", "pipelin": "pipeline", "pipleine": "pipeline",
    "pipe line": "pipeline", "piepline": "pipeline", "creat": "create", "bulid": "build", "buid": "build",
    "fliter": "filter", "filtr": "filter", "fitler": "filter", "agregate": "aggregate", "aggregrate": "aggregate",
    "duplicats": "duplicates", "dublicates": "duplicates", "duplicate rows": "duplicates", "dupes": "duplicates",
    "parquett": "parquet", "parquest": "parquet", "exel": "excel", "excell": "excel",
}
# Never inside a file name or a path: dupes.csv is what the file is called.
_TYPO_RE = re.compile(
    r"(?<![\w./\\-])(" + "|".join(sorted(map(re.escape, _TYPOS), key=len, reverse=True)) + r")(?![\w/\\-]|\.\w)", re.IGNORECASE,
)

_POLITE_RE = re.compile(
    r"^(?:(?:hey|hi|hello|ok|okay|now|also|and|then|next|please|kindly)\b[\s,]*"
    r"|(?:can|could|would|will)\s+(?:you|we)\s+(?:please\s+)?"
    r"|i\s+(?:want|need|would\s+like)\s+(?:you\s+)?to\s+|let'?s\s+)+",
    re.IGNORECASE,
)

_QUOTED_RE = re.compile(r"'[^']*'|\"[^\"]*\"")

_VERB = (
    r"(?:keeps?|filters?|only|excludes?|removes?|drops?|deletes?|dedup\w*|sorts?|orders?\s+by|renames?|groups?|"
    r"aggregates?|summari[sz]es?|totals?|sums?|counts?|averages?|calculates?|computes?|adds?|inserts?|converts?|casts?|"
    r"takes?|limits?|writes?|saves?|outputs?|exports?|loads?|stores?|joins?|cleans?|trims?|validates?|changes?|sets?|updates?)"
    # A column can be called "total" or "count": `and total > 5` is a condition.
    r"\b(?!\s*(?:[<>=!]|is\b|are\b|between\b))"
)
_CLAUSE_RE = re.compile(
    r"\s*(?:,(?!\d)|;|\n|\.(?=\s|$))\s*(?:and\s+)?(?:then\s+)?"
    r"|\s+(?:and\s+then|then|after\s+that)\s+"
    rf"|\s+and\s+(?=(?:also\s+)?{_VERB})",
    re.IGNORECASE,
)

_COL = r"[A-Za-z_]\w*"
_COLS = rf"{_COL}(?:\s*(?:,|\band\b)\s*{_COL})*"


@dataclass
class Parts:
    """``ops`` in written order: ``{"type", "label", "params"}``."""

    ops: list[dict[str, Any]] = field(default_factory=list)
    unclear: list[str] = field(default_factory=list)
    # Clauses that are no row or column step: the source, the destination, chat.
    rest: list[str] = field(default_factory=list)


def tidy(text: str) -> str:
    """Common slips corrected, outside quotes."""
    out, last = [], 0
    for quoted in _QUOTED_RE.finditer(text):
        out.append(_TYPO_RE.sub(lambda m: _TYPOS[m.group(1).lower()], text[last:quoted.start()]))
        out.append(quoted.group(0))
        last = quoted.end()
    out.append(_TYPO_RE.sub(lambda m: _TYPOS[m.group(1).lower()], text[last:]))
    return "".join(out).strip()


def without_politeness(text: str) -> str:
    """"can you please add a filter?" → "add a filter"."""
    stripped = _POLITE_RE.sub("", text.strip())
    return stripped.rstrip("?! ").strip() if stripped != text.strip() else text.strip()


# "total by region, sort": a step of its own, not a second column.
_BARE_STEP_RE = re.compile(r"(?:and\s+)?(?:sorts?|filters?|dedup\w*|renames?|aggregates?)", re.IGNORECASE)


def clauses(text: str) -> list[str]:
    """The request cut into one instruction each."""
    held: list[str] = []

    def hold(m: re.Match[str]) -> str:
        held.append(m.group(0))
        return f"\x00{len(held) - 1}\x00"

    masked = _QUOTED_RE.sub(hold, text)
    found: list[str] = []
    for piece in _CLAUSE_RE.split(masked):
        piece = piece.strip()
        if not piece:
            continue
        # "dedupe by region, city": the second name belongs to the first part.
        if found and re.fullmatch(rf"(?:and\s+)?{_COL}(?:\s+(?:asc|desc|ascending|descending))?", piece, re.IGNORECASE) \
                and not _BARE_STEP_RE.fullmatch(piece) \
                and re.search(r"\b(?:by|on|using|per)\s+[\w\s,]+$", found[-1], re.IGNORECASE):
            found[-1] += ", " + re.sub(r"^and\s+", "", piece, flags=re.IGNORECASE)
            continue
        found.append(piece)
    return [re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], c) for c in found]


def _names(text: str) -> list[str]:
    return [n for n in re.split(r"\s*(?:,|\band\b)\s*", text.strip(), flags=re.IGNORECASE) if n]


# ── Conditions ────────────────────────────────────────────────────────────

_NUMBER = r"-?\d[\d,]*(?:\.\d+)?"
_COMPARE = [
    (r"(?:is\s+|are\s+)?(?:greater|more|higher|larger|bigger)\s+than\s+or\s+equal\s+to|(?:is\s+)?at\s+least|>=", ">="),
    (r"(?:is\s+|are\s+)?(?:less|lower|smaller|fewer)\s+than\s+or\s+equal\s+to|(?:is\s+)?at\s+most|<=", "<="),
    (r"(?:is\s+|are\s+)?(?:greater|more|higher|larger|bigger)\s+than|(?:is\s+)?(?:over|above|after)|>", ">"),
    (r"(?:is\s+|are\s+)?(?:less|lower|smaller|fewer)\s+than|(?:is\s+)?(?:under|below|before)|<(?!>)", "<"),
    (r"(?:is\s+|are\s+)?not\s+equal\s+to|is\s+not|are\s+not|isn'?t|!=|<>", "!="),
    (r"(?:is\s+|are\s+)?equals?(?:\s+to)?|==?|is|are", "="),
]


def _value(raw: str) -> str | None:
    raw = raw.strip()
    if re.fullmatch(_NUMBER, raw):
        return raw.replace(",", "")
    if len(raw) > 1 and raw[0] == raw[-1] and raw[0] in "'\"":
        return "'" + raw[1:-1].replace("'", "''") + "'"
    if raw.lower() in ("true", "false"):
        return raw.upper()
    if re.fullmatch(r"[\w\-/:.@]+", raw):
        return "'" + raw + "'"
    return None


def _one_condition(text: str) -> str | None:
    m = re.match(rf"(?P<col>{_COL}|\"[^\"]+\")\s*(?P<rest>.+)$", text.strip(), re.DOTALL)
    if not m:
        return None
    col, rest = m.group("col"), m.group("rest").strip()
    if re.fullmatch(r"(?:is|are)\s+(?:not\s+(?:empty|blank|null|missing)|present|filled)|(?:has|have)\s+a\s+value", rest, re.IGNORECASE):
        return f"{col} IS NOT NULL"
    if re.fullmatch(r"(?:is|are)\s+(?:empty|blank|null|missing)", rest, re.IGNORECASE):
        return f"{col} IS NULL"
    m = re.fullmatch(r"(?:is\s+)?between\s+(\S+)\s+and\s+(\S+)", rest, re.IGNORECASE)
    if m:
        low, high = _value(m.group(1)), _value(m.group(2))
        return f"{col} BETWEEN {low} AND {high}" if low and high else None
    for words, before, after in (("contains?", "%", "%"), (r"starts?\s+with", "", "%"), (r"ends?\s+with", "%", "")):
        m = re.fullmatch(rf"{words}\s+(.+)", rest, re.IGNORECASE)
        if m:
            value = _value(m.group(1))
            return f"{col} ILIKE '{before}{value.strip(chr(39))}{after}'" if value else None
    for words, op in _COMPARE:
        m = re.match(rf"(?:{words})(?=[\s'\"\d\-]|(?<=[<>=]))\s*(.+)$", rest, re.IGNORECASE | re.DOTALL)
        if m:
            value = _value(m.group(1))
            return f"{col} {op} {value}" if value else None
    return None


# Already SQL: keep what was typed.
_SQL_RE = re.compile(
    rf"(?:{_COL}|\))\s*(?:[<>=!]=?|<>)\s*\S|\b(?:like|ilike|in\s*\(|is\s+(?:not\s+)?null|between\s+\S+\s+and)\b",
    re.IGNORECASE,
)


def to_condition(text: str) -> str | None:
    """Plain words or SQL → a WHERE condition, or None when it isn't clear."""
    text = re.sub(r"\s+(?:to|into|as)\s+(?:an?\s+)?(?:parquet|csv|json|excel|\S+\.\w+)(?:\s+file)?$", "", text.strip(), flags=re.IGNORECASE)
    pieces = re.split(r"\s+(and|or)\s+", re.sub(
        r"(\bbetween\s+\S+)\s+and\s+", "\\1\x01", text, flags=re.IGNORECASE), flags=re.IGNORECASE)
    out: list[str] = []
    for i, piece in enumerate(pieces):
        if i % 2:
            out.append(piece.upper())
            continue
        one = _one_condition(piece.replace("\x01", " and "))
        if one is None:
            return text if _SQL_RE.search(text) and not re.search(r"\b(?:than|equals?)\b", text, re.IGNORECASE) else None
        out.append(one)
    return " ".join(out)


# ── One clause → one step ─────────────────────────────────────────────────

_ROWS = r"(?:(?:the|all|any|those)\s+)?(?:\w+\s+)?(?:rows?|records?|lines?|orders?|entries|ones|items|data)"
_FILTER_RE = re.compile(
    rf"^(?P<verb>filters?|keeps?|only|excludes?|removes?|drops?|deletes?|where|with\s+only|having)\s+"
    rf"(?:(?:only|just|keep|out|to|by|on|for|a|step)\s+)*(?:{_ROWS}\s+)?(?:(?:where|whose|that\s+have|which\s+have|with|having|if|when)\s+)?(?:the\s+)?(?P<rest>.+)$",
    re.IGNORECASE,
)
_DEDUP_RE = re.compile(
    rf"^(?:dedup\w*|(?:removes?|drops?|deletes?)\s+(?:the\s+|all\s+|any\s+)?duplicates?|(?:keeps?\s+)?(?:only\s+)?(?:distinct|unique)(?:\s+rows)?)\b"
    rf"(?:\s+(?:rows|records|step))?(?:\s+(?:by|on|using|based\s+on|for)\s+(?:the\s+)?(?P<cols>{_COLS}))?", re.IGNORECASE)
_SORT_RE = re.compile(
    r"^(?:sorts?|sorted|orders?|ordered)\b(?:\s+(?:it|them|step|(?:the\s+)?(?:rows|results?|data)))?\s+(?:by|on)\s+(?:the\s+)?(?P<rest>.+)$", re.IGNORECASE)
_RENAME_RE = re.compile(
    rf"(?:column\s+)?(?P<old>{_COL}|\"[^\"]+\")\s+(?:to|as|->|→|into)\s+(?P<new>{_COL}|\"[^\"]+\")", re.IGNORECASE)
_LIMIT_RE = re.compile(r"^(?:takes?|keeps?|limits?|only)\s+(?:to\s+)?(?:the\s+)?(?:first\s+|top\s+)?(?P<n>\d+)(?:\s+(?:rows|records|lines))?$", re.IGNORECASE)
_ADD_COLUMN_RE = re.compile(
    rf"^(?:adds?|creates?|calculates?|computes?)\s+(?:an?\s+)?(?:new\s+)?(?:column\s+)?(?:called\s+|named\s+)?(?P<name>{_COL})\s*(?:=|\bas\b|\bequal\s+to\b)\s*(?P<expr>.+)$", re.IGNORECASE)
_CAST_RE = re.compile(rf"^(?:converts?|casts?|changes?)\s+(?:the\s+)?(?:column\s+)?(?P<col>{_COL})\s+(?:to|into|as)\s+(?:an?\s+)?(?P<type>\w+)$", re.IGNORECASE)
_TYPES = {
    "integer": "INTEGER", "int": "INTEGER", "number": "DOUBLE", "decimal": "DOUBLE", "double": "DOUBLE", "float": "DOUBLE",
    "text": "VARCHAR", "string": "VARCHAR", "varchar": "VARCHAR", "date": "DATE", "timestamp": "TIMESTAMP",
    "datetime": "TIMESTAMP", "boolean": "BOOLEAN", "bool": "BOOLEAN",
}
_AGG_START_RE = re.compile(
    r"^(?:groups?|aggregates?|summari[sz]es?|totals?|sums?|counts?|averages?|calculates?|computes?|shows?)\b", re.IGNORECASE)
_AGG_FUNCS = {
    "sum": "SUM", "sums": "SUM", "total": "SUM", "totals": "SUM", "average": "AVG", "averages": "AVG", "avg": "AVG",
    "mean": "AVG", "count": "COUNT", "counts": "COUNT", "min": "MIN", "minimum": "MIN", "lowest": "MIN",
    "max": "MAX", "maximum": "MAX", "highest": "MAX",
}
_AGG_FUNC_RE = re.compile(
    rf"\b(?P<fn>{'|'.join(_AGG_FUNCS)})\b\s*\(?\s*(?:of\s+)?(?:the\s+)?(?P<col>{_COL}|\*)?", re.IGNORECASE)
_NOT_A_COLUMN = {"by", "per", "of", "the", "and", "for", "in", "with", "rows", "records", "each", "every", "number"}


def _op(kind: str, label: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"type": kind, "label": label, "params": params}


def _aggregate(clause: str) -> dict[str, Any] | None:
    if not _AGG_START_RE.match(clause):
        return None
    grouped = re.search(rf"\b(?:by|per|for\s+each)\s+(?:the\s+)?(?P<cols>{_COLS})", clause, re.IGNORECASE)
    if not grouped:
        return None
    cols = []
    for name in _names(grouped.group("cols")):
        if name.lower() in _AGG_FUNCS:
            break
        cols.append(name)
    rest = clause[:grouped.start()] + " ; " + clause[grouped.end():]
    functions = []
    for m in _AGG_FUNC_RE.finditer(rest):
        fn, col = _AGG_FUNCS[m.group("fn").lower()], m.group("col") or "*"
        if col.lower() in _NOT_A_COLUMN:
            col = "*"
        if col == "*" and fn != "COUNT":
            continue
        if fn == "COUNT":
            # "count orders by region" counts rows; nobody has an `orders` column.
            col = "*"
        functions.append({"column": col, "function": fn, "alias": "count" if col == "*" else f"{fn.lower()}_{col}"})
    if not cols or not functions:
        return None
    return _op("aggregate", f"Aggregate by {', '.join(cols)}", {"group_by": cols, "functions": functions})


def read_clause(clause: str) -> dict[str, Any] | str | None:
    """A step, or the text that needs asking about, or None for "not a step"."""
    m = _ADD_COLUMN_RE.match(clause)
    if m and not re.match(r"^(?:adds?)\s+(?:an?\s+)?(?:filter|sort|step)\b", clause, re.IGNORECASE):
        return _op("derived_column", f"Add {m.group('name')}",
                   {"columns": [{"name": m.group("name"), "expression": m.group("expr").strip()}]})
    clause = re.sub(r"^(?:adds?|inserts?|puts?|includes?)\s+(?:an?\s+|another\s+|the\s+)?(?:new\s+)?(?:step\s+(?:to|that)\s+)?",
                    "", clause, flags=re.IGNORECASE)
    m = _DEDUP_RE.match(clause)
    if m:
        cols = _names(m.group("cols") or "")
        if cols:
            return _op("deduplicate", f"Deduplicate by {', '.join(cols)}", {"key": cols, "strategy": "keep_first"})
        if clause[m.end():].strip():
            return clause
        # No column named: only rows that are the same in every column go.
        return _op("transform", "Remove identical rows", {"expression": "SELECT DISTINCT * FROM source_table"})
    m = _SORT_RE.match(clause)
    if m:
        rules = []
        whole_desc = re.search(r"\b(?:highest|largest|biggest|newest|latest|most\s+recent)\s+first\b", m.group("rest"), re.IGNORECASE)
        rest = re.sub(r"[\s(]*\b(?:highest|largest|biggest|newest|latest|most\s+recent|lowest|smallest|oldest)\s+first\b\)?", "", m.group("rest"), flags=re.IGNORECASE)
        for piece in _names(rest):
            one = re.fullmatch(rf"({_COL})(?:\s+(?:in\s+)?(asc|desc|ascending|descending)(?:\s+order)?)?", piece, re.IGNORECASE)
            if not one:
                return clause
            down = (one.group(2) or "").lower().startswith("desc") or bool(whole_desc)
            rules.append(one.group(1) + (" DESC" if down else ""))
        return _op("sort", f"Sort by {', '.join(rules)}", {"sort_by": rules}) if rules else clause
    if re.match(r"^renames?\b", clause, re.IGNORECASE):
        pairs = {a.group("old").strip('"'): a.group("new").strip('"')
                 for a in _RENAME_RE.finditer(re.sub(r"^renames?\s+(?:the\s+)?(?:columns?\s+)?", "", clause, flags=re.IGNORECASE))}
        return _op("rename", f"Rename {', '.join(pairs)}", {"mappings": pairs, "keep_unmapped": True}) if pairs else clause
    m = _LIMIT_RE.match(clause)
    if m:
        return _op("sample", f"First {m.group('n')} rows", {"method": "first", "count": int(m.group("n"))})
    m = _CAST_RE.match(clause)
    if m and m.group("type").lower() in _TYPES:
        kind = _TYPES[m.group("type").lower()]
        return _op("typecast", f"{m.group('col')} as {kind.lower()}", {"casts": {m.group("col"): kind}})
    agg = _aggregate(clause)
    if agg:
        return agg
    m = _FILTER_RE.match(clause)
    if m:
        condition = to_condition(m.group("rest"))
        if condition is None:
            return clause
        if re.match(r"exclude|remove|drop|delete", m.group("verb"), re.IGNORECASE) or re.match(r"filters?\s+out\b", clause, re.IGNORECASE):
            condition = f"NOT ({condition})"
        return _op("filter", f"Filter: {condition[:40]}", {"condition": condition})
    if re.fullmatch(r"(?:filters?|sorts?|renames?|aggregates?)(?:\s+(?:step|node|activity))?", clause, re.IGNORECASE):
        return clause
    return None


def open_step(clause: str) -> dict[str, Any]:
    """The step a clause means when it leaves out the details, with its inputs
    empty. The plan in the chat asks for them."""
    said = clause[:1].upper() + clause[1:60]
    if _DEDUP_RE.match(clause):
        return _op("deduplicate", "Remove duplicates", {"key": [], "strategy": "keep_first"})
    if re.match(r"^(?:sort|order)", clause, re.IGNORECASE):
        return _op("sort", "Sort", {"sort_by": []})
    if re.match(r"^rename", clause, re.IGNORECASE):
        return _op("rename", "Rename columns", {"mappings": {}, "keep_unmapped": True})
    if re.match(r"^aggregate", clause, re.IGNORECASE):
        return _op("aggregate", "Aggregate", {"group_by": [], "functions": []})
    return _op("filter", said, {"condition": ""})


def read_request(text: str, *, ask: bool = False) -> Parts:
    """Every row and column step a request asks for. With ``ask``, a step that
    lacks its details is kept with empty inputs, for a caller that asks for them."""
    parts = Parts()
    for clause in clauses(tidy(text)):
        clause = without_politeness(clause)
        got = read_clause(clause)
        if got is None:
            # "reads orders.csv where amount > 100", "... with only paid orders"
            tail = re.search(r"\b(?:where|with\s+only|only\s+(?:keep|the))\s+.+$", clause, re.IGNORECASE)
            got = read_clause(tail.group(0)) if tail else None
        if isinstance(got, dict):
            parts.ops.append(got)
        elif isinstance(got, str):
            if ask:
                parts.ops.append(open_step(got))
            else:
                parts.unclear.append(got)
        else:
            parts.rest.append(clause)
    return parts


# ── The file it writes ────────────────────────────────────────────────────

_EXTENSIONS = {"parquet": "parquet", "csv": "csv", "json": "json", "excel": "xlsx", "xlsx": "xlsx"}
_FILLER = r"(?:\s+(?:it|them|this|that|the|an?|results?|output|data|rows|everything|new|to|into|as|in|file|called|named))*"
_OUT_FILE_RE = re.compile(
    rf"\b(?:writes?|saves?|outputs?|exports?|stores?|to|into|as){_FILLER}\s+['\"]?(?P<path>[\w\-./\\]+\.(?:csv|json|parquet|xlsx))\b", re.IGNORECASE)
_OUT_FORMAT_RE = re.compile(
    rf"\b(?:writes?|saves?|outputs?|exports?|stores?|to|into|as){_FILLER}\s+(?P<fmt>parquet|csv|json|excel|xlsx)\b", re.IGNORECASE)


def read_output_file(text: str) -> str:
    """The path to write, or "" when the request names no file or format."""
    text = tidy(text)
    m = _OUT_FILE_RE.search(text)
    if m:
        path = m.group("path").replace("\\", "/")
        return path if "/" in path else f"output/{path}"
    m = _OUT_FORMAT_RE.search(text)
    return f"output/result.{_EXTENSIONS[m.group('fmt').lower()]}" if m else ""


def unclear_note(unclear: list[str]) -> str:
    """What to tell the person about the parts left out."""
    if not unclear:
        return ""
    quoted = ", ".join(f'"{u}"' for u in unclear)
    return (
        f"I did not add {quoted}, because it does not say which column to use. "
        "Say it with the column name, for example: keep rows where status = 'paid'.\n\n"
    )


__all__ = [
    "Parts", "clauses", "open_step", "read_clause", "read_output_file", "read_request", "tidy", "to_condition",
    "unclear_note", "without_politeness",
]
