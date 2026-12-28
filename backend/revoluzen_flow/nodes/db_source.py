"""
Database Source node — reads data from real databases via saved Connections.

Supports: PostgreSQL, MySQL, MSSQL, SQLite, or DuckDB in-memory SQL.
Uses saved Connections and Credentials from the connection store.
Falls back to DuckDB in-memory if no connection is specified.
"""

from __future__ import annotations

import logging
import math
import os
import sqlite3
import time
from datetime import date, datetime, time as time_of_day, timezone
from decimal import Decimal
from typing import Any, TYPE_CHECKING

# Stage 2.5b: duckdb only used for the execute() return-type annotation.
# The node runs queries against real DBs (psycopg2/pymysql/etc.) and
# only passes the result back through ctx.conn — no direct duckdb use.
if TYPE_CHECKING:
    import duckdb

from revoluzen_flow.common.duckdb_compat import fetch_one
from revoluzen_flow.ir.schema import StepType
from revoluzen_flow.nodes.base import BaseNode, ExecutionContext
from revoluzen_flow.nodes.registry import register

import re as _re

logger = logging.getLogger(__name__)

# SQL injection hardening. `schema` / `table` / `columns` / `watermark_column`
# are string-concatenated into SQL that runs against the real customer DB, and
# any of them can be expression-resolved from external-trigger `$vars` (the
# highest-priority var layer) before this node sees them. Identifiers cannot be
# parameterised, so whitelist them: a legitimate name matches a strict pattern,
# and anything carrying an injection payload (quotes, parens, spaces,
# semicolons, comment markers) is rejected up front. Quoting alone is NOT
# enough — an embedded double-quote escapes the quoted identifier.
_IDENT_RE = _re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


def _has_pytz() -> bool:
    """Whether DuckDB can hand a TIMESTAMPTZ to Python: it needs pytz for that."""
    try:
        import pytz  # noqa: F401
    except ImportError:
        return False
    return True


def _date_kind(v: Any) -> str | None:
    """The DuckDB type of a date or time value, or None for anything else.

    A time of day with an offset gives "TIMETZ", which is always kept as text:
    DuckDB's TIME drops the offset without a word.
    """
    if isinstance(v, datetime):  # before date, because a datetime is a date
        return "TIMESTAMPTZ" if v.tzinfo else "TIMESTAMP"
    if isinstance(v, date):
        return "DATE"
    if isinstance(v, time_of_day):
        return "TIMETZ" if v.tzinfo else "TIME"
    return None


def _date_text(v: Any) -> str:
    """A date or time as text, with its offset if it has one.

    A datetime with an offset is given in UTC. It is the same moment, and with
    one offset for the whole column the text sorts in time order, which the
    saved cursor of an incremental read depends on.
    """
    if isinstance(v, datetime):
        if v.tzinfo:
            try:
                v = v.astimezone(timezone.utc)
            except OverflowError:  # the first or last day Python can hold
                pass
        return v.isoformat(" ")
    return v.isoformat()


def _validate_identifier(name: str, *, kind: str = "identifier",
                         prefix: str = "DB Source") -> str:
    """Validate a SQL identifier (schema/table/column/watermark column).

    Accepts only ``^[A-Za-z_][A-Za-z0-9_.]*$`` and returns the validated name
    so call sites can inline it; rejects everything else with a user-safe error
    rather than letting an injected value reach the database.
    """
    s = (name or "").strip()
    if not s:
        raise ValueError(f"{prefix}: empty {kind} not allowed")
    if not _IDENT_RE.match(s):
        raise ValueError(
            f"{prefix}: invalid {kind} {name!r} — only letters, digits, "
            f"underscore and dot are allowed (got a value that could be a "
            f"SQL-injection payload). If this name is legitimate, alias it in "
            f"a query-mode SQL statement instead of table mode."
        )
    return s


def _name_quoter(conn_type: str, config: dict):
    """The function that quotes a name for this connection's database."""
    from revoluzen_flow.nodes.activities import _quote_ident
    if conn_type != "odbc":
        return lambda name: _quote_ident(name, conn_type)
    # Any database can be behind ODBC, so its driver says which quote it reads.
    from revoluzen_flow.connections import odbc
    mark = odbc.quote_mark(config)
    return lambda name: mark + (name.replace(mark, mark * 2) if mark else name) + mark


_MSSQL_TIME = _re.compile(r"(\d{4})-(\d\d)-(\d\d)(?:([ T]\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?([+-]\d\d:\d\d)?)?")


_ZONED_TEXT = _re.compile(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(\.\d{1,6})?[+-]\d\d:\d\d")


def _mssql_cursor(text: str, is_time: bool) -> str:
    """The saved place in a form every SQL Server date type reads.

    2026-12-26: a DATETIME column takes at most three decimals, so the six
    Python writes stopped the second incremental run. ``is_time``: the column
    holds a date or time, not text. Then the date goes without dashes, because
    a login whose language puts the day first reads 2026-12-05 as 12 May.
    """
    found = _MSSQL_TIME.fullmatch(text)
    if not found:
        return text
    year, month, day, clock, part, zone = found.groups()
    part = (part or "").ljust(6, "0") if part else ""
    if zone:  # a DATETIMEOFFSET column, which is handed on as text
        part = part.ljust(6, "0") + "9"
    elif part.endswith("000"):
        part = part[:3]
    elif part and is_time:
        part += "9"  # DATETIME2 keeps a seventh decimal that is not read here
    date = f"{year}{month}{day}" if is_time else f"{year}-{month}-{day}"
    clock = (clock or "").replace("T", " ") if is_time else clock or ""
    return date + clock + (f".{part}" if part else "") + (zone or "")


def _cursor_value(value: Any, conn_type: str, is_time: bool = False) -> tuple[str, tuple]:
    """The incremental filter's value as SQL text, and its bound parameters.

    MySQL reads a backslash as an escape, so doubling the quotes is not
    enough: a value holding \\' could end the text and add SQL of its own.
    Such a value goes to MySQL as hex, which has nothing to escape in any SQL
    mode. An ODBC database can be MySQL too, so there it is a parameter.
    """
    text = str(value)
    if conn_type in ("mssql", "sqlserver", "synapse"):
        text = _mssql_cursor(text, is_time)
    if "\\" in text:
        if conn_type in ("mysql", "mariadb"):
            return "_utf8mb4 0x" + text.encode("utf-8").hex(), ()
        if conn_type == "odbc":
            return "?", (text,)
    return "'" + text.replace("'", "''") + "'", ()


def _reject_stacked_statements(clause: str, *, kind: str,
                               prefix: str = "DB Source") -> str:
    """Backstop for free-form clauses (``where`` / ``order_by``). These are
    intentionally operator-written SQL fragments, so they are not parsed — but
    they must never carry a stacked statement: a trailing ``;`` turns the
    clause into a second, attacker-chosen statement. External `$vars` must not
    be templated into these (operator-trusted only); rejecting ``;`` is the
    defence-in-depth backstop."""
    s = (clause or "").strip()
    if ";" in s:
        raise ValueError(
            f"{prefix}: {kind} clause must not contain ';' (stacked "
            f"statements are blocked). Put a single statement/expression here."
        )
    return s


def _get_connection_config(
    connection_id: str,
    app_state: dict | None = None,
    workspace_id: str | None = None,
) -> tuple[dict, str] | None:
    """Fetch connection config + type, with its linked credential merged.

    ``app_state`` defaults to the running app's; a node that holds its own
    (``ctx.app_state``) passes it so it reads the same stores it was given.
    With ``workspace_id``, a connection from another workspace is not found.
    """
    try:
        if app_state is None:
            from revoluzen_flow.main import app_state as _running_state
            app_state = _running_state
        conn_store = app_state.get("connection_store")
        cred_store = app_state.get("credential_store")
        if not conn_store:
            return None

        connection = conn_store.get(connection_id, workspace_id=workspace_id)
        if not connection:
            return None

        config = dict(connection.config or {})

        # Merge credential secrets
        if connection.credential_id and cred_store:
            cred = cred_store.get_raw(connection.credential_id)
            if cred and cred.config:
                from revoluzen_flow.connections.credentials import apply_linked_credential
                apply_linked_credential(config, cred.config)

        # MariaDB is read and written the way MySQL is. Steps knew only "mysql",
        # so a connection saved as MariaDB was refused (2026-12-25).
        return config, "mysql" if connection.type == "mariadb" else connection.type
    except Exception:
        return None


# ── Per-table column introspection ──
#
# Used by the Mapping tab's "Import destination schema" button.
# Returns each column's name + DB type + nullability for a given
# (connection, schema, table) so the UI can render a dropdown of
# real destination columns with their data types.

def describe_table_columns(
    conn_type: str,
    config: dict,
    schema: str,
    table: str,
) -> list[dict]:
    """Introspect a table's columns. Returns list of
    ``{name: str, type: str, nullable: bool}``.

    Raises ValueError if the connection type isn't supported by this
    helper or if the underlying driver fails (caller surfaces the
    error to the UI as a toast).
    """
    if not table:
        raise ValueError("Table name is required")

    ct = (conn_type or "").lower().strip()

    if ct == "postgresql":
        import psycopg2  # type: ignore
        conn = psycopg2.connect(
            host=config.get("host"), port=config.get("port") or 5432,
            dbname=config.get("database"),
            user=config.get("user") or config.get("username"),
            password=config.get("password"),
            connect_timeout=10,
        )
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT column_name, data_type, is_nullable "
                "FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s "
                "ORDER BY ordinal_position",
                (schema or "public", table),
            )
            return [
                {"name": r[0], "type": r[1], "nullable": (r[2] == "YES")}
                for r in cur.fetchall()
            ]
        finally:
            conn.close()

    if ct == "mysql":
        import pymysql  # type: ignore
        conn = pymysql.connect(
            host=config.get("host"), port=int(config.get("port") or 3306),
            database=config.get("database"),
            user=config.get("user") or config.get("username"),
            password=config.get("password"),
            connect_timeout=10,
        )
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
                "ORDER BY ORDINAL_POSITION",
                (schema or config.get("database"), table),
            )
            return [
                {"name": r[0], "type": r[1], "nullable": (r[2] == "YES")}
                for r in cur.fetchall()
            ]
        finally:
            conn.close()

    if ct == "mssql":
        import pyodbc  # type: ignore
        host = config.get("host")
        port = config.get("port") or 1433
        database = config.get("database")
        user = config.get("user") or config.get("username")
        password = config.get("password")
        conn_str = (
            f"DRIVER={{ODBC Driver 17 for SQL Server}};"
            f"SERVER={host},{port};DATABASE={database};"
            f"UID={user};PWD={password};Connection Timeout=10;"
        )
        conn = pyodbc.connect(conn_str)
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? "
                "ORDER BY ORDINAL_POSITION",
                (schema or "dbo", table),
            )
            return [
                {"name": r[0], "type": r[1], "nullable": (r[2] == "YES")}
                for r in cur.fetchall()
            ]
        finally:
            conn.close()

    if ct == "sqlite":
        from revoluzen_flow.connections.sqlite_path import sqlite_db_path
        db_path = sqlite_db_path(config)
        if not db_path:
            raise ValueError("SQLite connection has no database path")
        conn = sqlite3.connect(db_path)
        try:
            cur = conn.cursor()
            # PRAGMA returns: cid, name, type, notnull, dflt_value, pk
            cur.execute(f'PRAGMA table_info("{table}")')
            rows = cur.fetchall()
            return [
                {"name": r[1], "type": r[2] or "TEXT", "nullable": not bool(r[3])}
                for r in rows
            ]
        finally:
            conn.close()

    raise ValueError(
        f"Column introspection not supported for connection type '{conn_type}'. "
        f"Supported: postgresql, mysql, mssql, sqlite."
    )


# ── Canonical schema introspection (richer than describe_table_columns) ──
#
# Reads the same Postgres ``information_schema.columns`` view but pulls
# every parameter the canonical type system cares about (precision,
# scale, length, datetime precision, udt_name, ordinal_position) and
# returns a ``CanonicalSchema`` instead of a flat list of dicts.
#
# Wired into the runtime so DbSource emits both a DuckDB relation AND a
# CanonicalSchema sidecar that drives drift detection, the Mapping tab
# cast-safety glyph, and the sink-side ``to_postgres`` writer.

def describe_table_canonical(
    conn_type: str,
    config: dict,
    schema: str,
    table: str,
):
    """Introspect a table → ``CanonicalSchema``.

    Wired dialects (2026-05-22): postgresql, mssql, mysql, oracle,
    sqlite. Each branch imports its driver lazily so test code that
    never touches a given dialect doesn't need that driver installed.
    Unsupported dialects raise ``NotImplementedError`` with the list of
    supported types in the message.
    """
    if not table:
        raise ValueError("Table name is required")
    ct = (conn_type or "").lower().strip()

    if ct == "postgresql":
        import psycopg2  # type: ignore
        from revoluzen_flow.types import (
            CANONICAL_COLUMN_QUERY,
            postgres_columns_to_canonical,
        )
        conn = psycopg2.connect(
            host=config.get("host"), port=config.get("port") or 5432,
            dbname=config.get("database"),
            user=config.get("user") or config.get("username"),
            password=config.get("password"),
            connect_timeout=10,
        )
        try:
            cur = conn.cursor()
            cur.execute(CANONICAL_COLUMN_QUERY, (schema or "public", table))
            col_names = [d[0] for d in cur.description]
            rows = [dict(zip(col_names, r)) for r in cur.fetchall()]
            return postgres_columns_to_canonical(rows)
        finally:
            conn.close()

    if ct in {"mssql", "sqlserver", "mssqlserver"}:
        import pyodbc  # type: ignore
        from revoluzen_flow.types.from_mssql import (
            CANONICAL_COLUMN_QUERY_MSSQL,
            mssql_columns_to_canonical,
        )
        # Driver string is operator-controllable; default to "ODBC Driver 18".
        driver = config.get("odbc_driver") or "ODBC Driver 18 for SQL Server"
        cs = (
            f"DRIVER={{{driver}}};"
            f"SERVER={config.get('host')},{config.get('port') or 1433};"
            f"DATABASE={config.get('database')};"
            f"UID={config.get('user') or config.get('username')};"
            f"PWD={config.get('password')};"
            f"TrustServerCertificate=yes;"
        )
        conn = pyodbc.connect(cs, timeout=10)
        try:
            cur = conn.cursor()
            cur.execute(CANONICAL_COLUMN_QUERY_MSSQL, (schema or "dbo", table))
            col_names = [d[0] for d in cur.description]
            rows = [dict(zip(col_names, r)) for r in cur.fetchall()]
            return mssql_columns_to_canonical(rows)
        finally:
            conn.close()

    if ct == "mysql":
        import pymysql  # type: ignore
        from revoluzen_flow.types.from_mysql import (
            CANONICAL_COLUMN_QUERY_MYSQL,
            mysql_columns_to_canonical,
        )
        conn = pymysql.connect(
            host=config.get("host"), port=int(config.get("port") or 3306),
            database=config.get("database"),
            user=config.get("user") or config.get("username"),
            password=config.get("password"),
            connect_timeout=10,
        )
        try:
            cur = conn.cursor()
            cur.execute(
                CANONICAL_COLUMN_QUERY_MYSQL,
                (schema or config.get("database"), table),
            )
            col_names = [d[0] for d in cur.description]
            rows = [dict(zip(col_names, r)) for r in cur.fetchall()]
            return mysql_columns_to_canonical(rows)
        finally:
            conn.close()

    if ct == "oracle":
        # cx_Oracle / oracledb either works; prefer python-oracledb (thin mode).
        try:
            import oracledb  # type: ignore
            connect_kwargs = dict(
                user=config.get("user") or config.get("username"),
                password=config.get("password"),
                dsn=config.get("dsn") or f"{config.get('host')}:{config.get('port') or 1521}/{config.get('service_name') or config.get('database')}",
            )
        except ImportError:
            import cx_Oracle as oracledb  # type: ignore
            connect_kwargs = dict(
                user=config.get("user") or config.get("username"),
                password=config.get("password"),
                dsn=oracledb.makedsn(
                    config.get("host"),
                    config.get("port") or 1521,
                    service_name=config.get("service_name") or config.get("database"),
                ),
            )
        from revoluzen_flow.types.from_oracle import (
            CANONICAL_COLUMN_QUERY_ORACLE,
            oracle_columns_to_canonical,
        )
        conn = oracledb.connect(**connect_kwargs)
        try:
            cur = conn.cursor()
            # Oracle stores unquoted identifiers in upper case; normalize.
            owner = (schema or config.get("user") or "").upper()
            cur.execute(
                CANONICAL_COLUMN_QUERY_ORACLE,
                owner=owner, table_name=table.upper(),
            )
            col_names = [d[0].lower() for d in cur.description]
            rows = [dict(zip(col_names, r)) for r in cur.fetchall()]
            return oracle_columns_to_canonical(rows)
        finally:
            conn.close()

    if ct == "sqlite":
        # SQLite has a different shape — PRAGMA table_info returns
        # (cid, name, type, notnull, dflt_value, pk). We adapt to the
        # canonical query shape inline rather than building a dedicated
        # from_sqlite mapper (SQLite's type system is too loose to merit
        # one — STORAGE is typeless; declared types are advisory).
        import sqlite3
        from revoluzen_flow.connections.sqlite_path import sqlite_db_path
        from revoluzen_flow.types.canonical import (
            CanonicalSchema, Evidence, FPField, FPType, Provenance,
        )
        db_path = sqlite_db_path(config) or ":memory:"
        conn = sqlite3.connect(db_path, timeout=10)
        try:
            cur = conn.cursor()
            # Use the parameterized identifier carefully; PRAGMA can't be
            # parameterized so we validate the identifier first.
            if not table.replace("_", "").isalnum():
                raise ValueError(f"Unsafe table identifier for SQLite PRAGMA: {table!r}")
            cur.execute(f'PRAGMA table_info("{table}")')
            fields = []
            for row in cur.fetchall():
                _cid, name, declared_type, notnull, _default, _pk = row
                fp_type, params, native = _sqlite_declared_to_fptype(
                    (declared_type or "").upper()
                )
                fields.append(FPField(
                    name=name,
                    type=fp_type,
                    nullable=(not bool(notnull)),
                    params=params,
                    evidence=Evidence.ADVERTISED,
                    confidence=0.9,  # SQLite types are advisory
                    provenance=[Provenance(
                        source=f"SQLite {native}",
                        confidence=0.9,
                        sample_size=0,
                    )],
                    native_raw=native,
                ))
            return CanonicalSchema(fields=fields)
        finally:
            conn.close()

    raise NotImplementedError(
        f"Canonical schema introspection not yet wired for '{conn_type}'. "
        f"Supported: postgresql, mssql, mysql, oracle, sqlite."
    )


def _sqlite_declared_to_fptype(declared: str):
    """Map a SQLite declared type to (FPType, params, native_raw).

    SQLite types are advisory — declared "VARCHAR(10)" can hold any
    string. We follow the same SQLite type-affinity rules the storage
    engine uses internally.
    """
    from revoluzen_flow.types.canonical import FPType
    import re as _re
    if not declared:
        return FPType.UNKNOWN, {}, ""
    upper = declared.upper().strip()
    # Numeric affinity for INT family.
    if "INT" in upper:
        return FPType.INTEGER, {"bits": 64}, declared
    if any(t in upper for t in ("CHAR", "CLOB", "TEXT")):
        # Pull length out of e.g. VARCHAR(255)
        m = _re.search(r"\((\d+)\)", upper)
        params = {"length": int(m.group(1))} if m else {}
        return FPType.STRING, params, declared
    if "BLOB" in upper or not upper:
        return FPType.BINARY, {}, declared
    if any(t in upper for t in ("REAL", "FLOA", "DOUB")):
        return FPType.FLOAT, {"bits": 64}, declared
    if "BOOL" in upper:
        return FPType.BOOLEAN, {}, declared
    if "DATE" in upper or "TIME" in upper:
        with_tz = "TZ" in upper or "TIME ZONE" in upper
        return FPType.TIMESTAMP, {"with_timezone": with_tz}, declared
    if "DECIMAL" in upper or "NUMERIC" in upper:
        m = _re.search(r"\((\d+),\s*(\d+)\)", upper)
        params = {"precision": int(m.group(1)), "scale": int(m.group(2))} if m else {}
        return FPType.DECIMAL, params, declared
    return FPType.UNKNOWN, {}, declared


DEV_SAMPLE_ROWS = 1000


# ── Stored procedures (2026-11-11) ─────────────────────────────────────────
# The Database Source and Copy Data forms offered a Stored Procedure mode the
# step never ran: the Database Source fell through to whatever was in its
# Query box, and Copy Data asked for a table. A procedure now runs on the
# databases that return its rows to a plain call; others say so.
PROCEDURE_CONNECTION_TYPES = ("mssql", "mysql", "postgresql")


_ARGS_HINT = 'the procedure arguments must be a JSON list, e.g. [42, "EU"], or names and values'
_PARAM_NAME = _re.compile(r"^@?[A-Za-z_][A-Za-z0-9_]*$")


def procedure_args(value: Any) -> list | dict:
    """Procedure arguments: a JSON list (in order) or object (by name), or its text."""
    if value in (None, "", [], {}):
        return []
    if isinstance(value, str):
        import json
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError(_ARGS_HINT) from None
    if not isinstance(value, (list, dict)):
        raise ValueError(_ARGS_HINT)
    return value


def procedure_call(conn_type: str, schema: str, name: str, args: list | dict) -> tuple[str, tuple]:
    """The call that runs a stored procedure and returns its rows, and its parameters.

    SQL Server: `SET NOCOUNT ON; EXEC`, so row counts from inside the
    procedure do not come back ahead of its rows. MySQL: `CALL`. PostgreSQL:
    a function that returns a table, read with `SELECT * FROM`. Arguments
    are bound as parameters, never put into the text; by name on SQL Server
    (`@name = ?`) and PostgreSQL (`name => %s`). A dotted name with no
    schema is read as schema.procedure.
    """
    name = str(name or "").strip()
    schema = str(schema or "").strip()
    if not name:
        raise ValueError("choose the stored procedure to run")
    parts = ([schema] if schema else []) + ([name] if schema else [p.strip() for p in name.split(".")])
    if any(not p for p in parts):
        raise ValueError(f"'{name}' is not a valid procedure name")
    named = isinstance(args, dict)
    if named:
        bad = [k for k in args if not _PARAM_NAME.match(str(k))]
        if bad:
            raise ValueError(f"{bad[0]!r} is not a valid parameter name")
    values = tuple(args.values()) if named else tuple(args)

    if conn_type == "mssql":
        qualified = ".".join("[" + p.replace("]", "]]") + "]" for p in parts)
        if named:
            marks = ", ".join(f"@{str(k).lstrip('@')} = ?" for k in args)
        else:
            marks = ", ".join(["?"] * len(values))
        return f"SET NOCOUNT ON; EXEC {qualified}" + (f" {marks}" if marks else ""), values
    if conn_type == "mysql":
        if named:
            raise ValueError("MySQL takes procedure arguments in order: give them as a JSON list")
        qualified = ".".join("`" + p.replace("`", "``") + "`" for p in parts)
        return f"CALL {qualified}({', '.join(['%s'] * len(values))})", values
    if conn_type == "postgresql":
        qualified = ".".join('"' + p.replace('"', '""') + '"' for p in parts)
        if named:
            marks = ", ".join(f'"{str(k).lstrip("@")}" => %s' for k in args)
        else:
            marks = ", ".join(["%s"] * len(values))
        return f"SELECT * FROM {qualified}({marks})", values
    raise ValueError(
        "Stored Procedure mode works with SQL Server, MySQL and PostgreSQL "
        "connections. For this connection, call the procedure from a SQL query "
        "or an Execute SQL step."
    )


@register(StepType.DB_SOURCE)
class DbSourceNode(BaseNode):
    """Database Source — read from any database via saved connection.

    Enterprise features:
      - Table mode: pick schema + table (auto-generates SELECT *)
      - Query mode: write arbitrary SQL
      - Incremental load: WHERE watermark_column > last_value
      - Dev sample limit (overridden by full_run)
      - Query timeout (prevents runaway queries)
    """
    display_name = "Database Source"
    category = "source"
    description = "Read data from a database — pick a table or write your own SQL query"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        connection_id = self.params.get("connection_id", "")
        source_mode = self.params.get("source_mode", "query")

        if source_mode == "procedure":
            return self._execute_procedure(ctx, connection_id)

        # Resolve the connection first: its database decides how names are
        # quoted (MySQL uses backticks) and how a sample is capped (SQL
        # Server uses TOP, most others LIMIT).
        if connection_id:
            result = _get_connection_config(connection_id)
            if not result:
                raise ValueError(f"DB Source: connection '{connection_id}' not found")
            config, conn_type = result
        else:
            config, conn_type = {}, "duckdb"

        # Build the SQL query based on mode
        if source_mode == "table":
            query = self._build_table_query(_name_quoter(conn_type, config))
        else:
            query = self.params.get("query", "")

        if not query:
            raise ValueError("DB Source: no SQL query provided")

        # Incremental load — append watermark WHERE clause.
        #
        # 2026-05-30 (P2 incremental sync): when sync_mode == "incremental"
        # we auto-load `last_cursor` from the SyncStateStore if the
        # operator left `watermark_value` blank, and stamp the new cursor
        # at the end. The legacy manual-cursor path (operator typed a
        # value) still wins so backfills can override.
        sync_mode = (self.params.get("sync_mode") or "full_refresh").lower()
        watermark_col = self.params.get("watermark_column", "").strip()
        watermark_val = self.params.get("watermark_value", "").strip()

        cursor_is_time = False
        if sync_mode == "incremental" and watermark_col and not watermark_val:
            stored = self._load_sync_cursor(ctx, watermark_col)
            if stored is not None:
                # B1.1 (2026-06-08, docs/design/backfill-ux-1.2.md) -
                # apply the lookback window. Default 0 = strict cursor
                # (current behaviour preserved). Non-zero shifts the
                # cursor BACKWARD so the next incremental SELECT
                # re-covers the last N seconds, catching rows that
                # arrived at the source after our cursor moved past.
                # Dedupe-store handles the resulting overlap so
                # downstream sees each row once. See
                # backend/revoluzen_flow/engine/lookback.py for the math +
                # cursor-type handling.
                watermark_val = self._apply_cursor_lookback(stored)
                cursor_is_time = self._cursor_is_time(ctx, watermark_col)

        query_params: tuple = ()
        if watermark_col and watermark_val:
            # Wrap original query and add incremental filter.
            # watermark_col is concatenated as an identifier and is
            # expression-resolvable from external `$vars`, so validate it
            # against the strict identifier pattern (quoting alone is not
            # enough). _cursor_value makes watermark_val safe for the database.
            safe_col = _validate_identifier(watermark_col, kind="watermark column")
            value_sql, query_params = _cursor_value(watermark_val, conn_type, cursor_is_time)
            # Quoted the connection's own way: MySQL reads "col" as a text
            # value, so the filter was true for every row (2026-12-23).
            query = (
                f"SELECT * FROM ({query}) AS __incr "
                f"WHERE {_name_quoter(conn_type, config)(safe_col)} > {value_sql}"
            )

        if conn_type == "mongodb":
            rows, columns = self._execute_mongodb(config)
            return self._relation_from_rows(ctx, rows, columns)

        # Dev sample limit — dialect-aware.
        odbc_max_rows: int | None = None
        if not ctx.full_run:
            # A Sample run's explicit cap wins over this node's default,
            # so every source in the run reads the same number of rows.
            # The node's own `sample_rows` still wins over both — that one
            # the operator set deliberately.
            preview_cap = getattr(ctx, "sample_row_limit", None)
            limit = int(
                self.params.get("sample_rows")
                if self.params.get("sample_rows") is not None
                else (preview_cap if preview_cap else DEV_SAMPLE_ROWS)
            )
            up = query.upper()
            already_capped = "LIMIT" in up or " TOP " in up or " TOP(" in up or "FETCH FIRST" in up
            if limit > 0 and not already_capped:
                from revoluzen_flow.connections.vendor_db import VENDOR_DB_TYPES, sample_query
                if conn_type == "odbc":
                    # There is no one way to say LIMIT over ODBC, so a sample
                    # run reads the first rows and stops.
                    odbc_max_rows = limit
                elif conn_type in ("mssql", "sqlserver", "synapse"):
                    query = f"SELECT TOP {limit} * FROM ({query}) AS __sample"
                elif conn_type in VENDOR_DB_TYPES:
                    # Teradata has no LIMIT and Db2 says FETCH FIRST.
                    query = sample_query(conn_type, query, limit)
                else:
                    query = f"SELECT * FROM ({query}) AS __sample LIMIT {limit}"

        # If no connection specified, run against DuckDB in-memory.
        if not connection_id:
            return ctx.conn.sql(query)

        # Execute against real database and load into DuckDB. Pass ctx +
        # connection_id so the Postgres path can use the connection pool
        # (Critical #5 Phase 2). All other dialects still use the legacy
        # direct-connect path until later phases of the rollout.
        rows, columns = self._execute_real(
            conn_type, config, query,
            ctx=ctx, connection_id=connection_id, params=query_params, max_rows=odbc_max_rows,
        )

        relation = self._relation_from_rows(ctx, rows, columns)

        # 2026-05-30 (P2): persist the new watermark for incremental mode.
        # The next run reads it back at the top of execute() above.
        if sync_mode == "incremental" and watermark_col:
            self._save_sync_cursor(ctx, watermark_col, len(rows), relation)

        return relation

    def _execute_procedure(self, ctx: ExecutionContext, connection_id: str) -> duckdb.DuckDBPyRelation:
        """Stored Procedure mode: run the procedure and read the rows it returns.

        No incremental or sample wrapper goes around the call: `EXEC` and
        `CALL` cannot sit inside a SELECT. A sample run keeps its first rows
        instead.
        """
        if not connection_id:
            raise ValueError("DB Source: Stored Procedure mode needs a saved connection.")
        result = _get_connection_config(connection_id)
        if not result:
            raise ValueError(f"DB Source: connection '{connection_id}' not found")
        config, conn_type = result
        try:
            args = procedure_args(self.params.get("proc_args"))
            statement, values = procedure_call(
                conn_type, self.params.get("schema") or "", self.params.get("procedure") or "", args,
            )
        except ValueError as exc:
            raise ValueError(f"DB Source: {exc}") from None

        rows, columns = self._execute_real(
            conn_type, config, statement, ctx=ctx, connection_id=connection_id, params=values,
        )
        if not ctx.full_run:
            preview_cap = getattr(ctx, "sample_row_limit", None)
            limit = int(
                self.params.get("sample_rows")
                if self.params.get("sample_rows") is not None
                else (preview_cap if preview_cap else DEV_SAMPLE_ROWS)
            )
            if limit > 0:
                rows = rows[:limit]
        return self._relation_from_rows(ctx, rows, columns)

    def _execute_mongodb(self, config: dict) -> tuple[list[tuple], list[str]]:
        source_mode = self.params.get("source_mode", "query")
        if source_mode != "table":
            raise ValueError("MongoDB Source: use Table mode and choose a collection.")
        table = (self.params.get("table") or self.params.get("collection") or "").strip()
        if not table:
            raise ValueError("MongoDB Source: collection is required")
        database = (self.params.get("schema") or self.params.get("database") or config.get("database") or "").strip()
        cfg = dict(config)
        if database:
            cfg["database"] = database
        sample_rows = int(self.params.get("sample_rows", DEV_SAMPLE_ROWS) or 0)
        limit = sample_rows if sample_rows > 0 else None
        from revoluzen_flow.connectors.jdbc_dialects import get_dialect
        dialect = get_dialect("mongodb")
        columns, rows = dialect.reader(cfg, None, table, limit)
        return rows, columns

    def _relation_from_rows(self, ctx: ExecutionContext, rows: list[tuple], columns: list[str]) -> duckdb.DuckDBPyRelation:
        if not rows:
            col_defs = ", ".join(f"NULL AS \"{c}\"" for c in columns) if columns else "NULL AS empty"
            return ctx.conn.sql(f"SELECT {col_defs} WHERE false")

        # Load rows into DuckDB as a relation. We name the columns explicitly via
        # the `AS __vals (col_a, col_b, ...)` clause so we don't rely on
        # DuckDB's auto-naming, which has shifted between versions.
        quoted_cols = ", ".join(f'"{c}"' for c in columns)
        values_sql = self._rows_to_values(rows, columns)
        db_src = ctx.scoped_name("__db_source")
        ctx.conn.execute(
            f"CREATE OR REPLACE TEMP TABLE {db_src} AS "
            f"SELECT * FROM (VALUES {values_sql}) AS __vals ({quoted_cols})"
        )
        return ctx.conn.sql(f"SELECT * FROM {db_src}")

    def _apply_cursor_lookback(self, stored_cursor: str) -> str:
        """B1.1 (2026-06-08) - apply the configured lookback window to
        the persisted cursor before it's used in the WHERE clause.

        Returns the original cursor when no lookback is configured (the
        default). When lookback_seconds > 0, returns a cursor shifted
        back by that many seconds so the next incremental SELECT
        re-covers late-arriving data.

        Lookback only applies to numeric / time-based cursors. Opaque
        string cursors pass through unchanged (see lookback.py)."""
        lookback = int(self.params.get("lookback_seconds") or 0)
        if lookback <= 0:
            return stored_cursor
        from revoluzen_flow.engine.lookback import apply_lookback
        shifted = apply_lookback(stored_cursor, lookback_seconds=lookback)
        if shifted is None:
            return stored_cursor  # defensive: preserve current behaviour
        return str(shifted)

    def _load_sync_cursor(self, ctx: "ExecutionContext", cursor_col: str) -> str | None:
        """Return the persisted watermark for this (workflow, step) or
        None if no prior incremental run has completed."""
        try:
            from revoluzen_flow.engine.sync_state_store import sync_state_store
            workflow_id = getattr(ctx, "workflow_id", None) or ""
            step_id = self.params.get("_step_id", "") or ""
            if not (workflow_id and step_id):
                return None
            state = sync_state_store.get(workflow_id, step_id)
            if state and state.cursor_column == cursor_col and state.last_cursor:
                return state.last_cursor
        except Exception:  # noqa: BLE001 — read errors fall back to manual cursor
            pass
        return None

    def _cursor_is_time(self, ctx: "ExecutionContext", cursor_col: str) -> bool:
        """The last run read the cursor column as a date or time, not as text."""
        from revoluzen_flow.engine.sync_state_store import sync_state_store
        known = sync_state_store.get_columns(getattr(ctx, "workflow_id", None) or "",
                                             self.params.get("_step_id", "") or "") or []
        return any(c[0] == cursor_col and str(c[1]).upper().startswith(("DATE", "TIMESTAMP")) for c in known)

    def _save_sync_cursor(self, ctx: "ExecutionContext", cursor_col: str,
                          rows_loaded: int, relation=None) -> None:
        """After a successful incremental load, compute MAX(cursor_col)
        across what was just materialised and upsert into the state
        store. The fresh upper bound becomes the lower bound of the
        next run's WHERE clause.

        ``relation`` is the rows this run loaded. They used to be found by
        the staging table's bare name, ``__db_source``, but the table is
        named per step (``ctx.scoped_name``), so that lookup failed quietly,
        no cursor was ever saved and every run read every row. A caller with
        no relation gets the staging table by its per-step name."""
        try:
            from revoluzen_flow.engine.sync_state_store import sync_state_store, SyncState
            workflow_id = getattr(ctx, "workflow_id", None) or ""
            step_id = self.params.get("_step_id", "") or ""
            if not (workflow_id and step_id):
                return
            try:
                if relation is None:
                    relation = ctx.conn.sql(f"SELECT * FROM {ctx.scoped_name('__db_source')}")
                if cursor_col.lower() not in {str(c).lower() for c in relation.columns}:
                    logger.warning(
                        "DB Source %s: watermark column %r is not in the query result "
                        "(columns: %s), so no cursor was saved and the next run reads "
                        "everything again.",
                        step_id, cursor_col, ", ".join(str(c) for c in relation.columns),
                    )
                    return
                quoted = '"' + cursor_col.replace('"', '""') + '"'
                row = fetch_one(relation.aggregate(f"MAX({quoted}), typeof(MAX({quoted}))"))
                new_cursor = str(row[0]) if row and row[0] is not None else None
                if new_cursor is not None and str(row[1]) == "VARCHAR" and _ZONED_TEXT.fullmatch(new_cursor):
                    # Times with a zone can be text here, and 12:00+05:00 is
                    # earlier than 10:00+00:00: take the latest moment.
                    latest = fetch_one(relation.aggregate(f"max_by({quoted}, CAST({quoted} AS TIMESTAMPTZ))"))
                    new_cursor = str(latest[0])
                if new_cursor is not None:
                    sync_state_store.save_columns(workflow_id, step_id, [[cursor_col, str(row[1])]])
            except Exception:  # noqa: BLE001 — keep stale cursor on probe failure
                new_cursor = None
            if new_cursor is None:
                return
            state = SyncState(
                workflow_id=workflow_id,
                step_id=step_id,
                cursor_column=cursor_col,
                last_cursor=new_cursor,
                rows_last_run=int(rows_loaded or 0),
            )
            pending = getattr(ctx, "pending_sync_cursors", None)
            if pending is not None:
                # Deferred commit: buffer the new watermark; the executor
                # persists it at run-end ONLY if the whole run (incl. sinks)
                # succeeds. Advancing the cursor here — at source read-time —
                # would skip rows whose downstream sink then failed and never
                # actually landed (silent data loss). Empty for non-incremental.
                pending.append(state)
            else:
                # No run context to defer to (e.g. a direct unit test) —
                # persist immediately, preserving the historical behaviour.
                sync_state_store.upsert(state)
        except Exception:  # noqa: BLE001 — never break the run on a cursor save
            pass

    def _build_table_query(self, quote) -> str:
        """Build a SELECT query from table mode parameters; ``quote`` quotes a name."""
        table = self.params.get("table", "").strip()
        schema_name = self.params.get("schema", "").strip()
        columns = self.params.get("columns", "").strip()
        where = self.params.get("where", "").strip()
        order_by = self.params.get("order_by", "").strip()

        if not table:
            raise ValueError("DB Source (table mode): table name is required")

        # Validate every identifier that gets string-concatenated into the SQL;
        # a value carrying an injection payload is rejected before it runs.
        table = _validate_identifier(table, kind="table")
        if schema_name:
            schema_name = _validate_identifier(schema_name, kind="schema")
        if columns:
            col_names = [c.strip() for c in columns.split(",") if c.strip()]
            for c in col_names:
                _validate_identifier(c, kind="column")
            col_list = ", ".join(quote(c) for c in col_names)
        else:
            col_list = "*"

        full_table = ".".join(quote(p) for p in (schema_name, table) if p)
        sql = f"SELECT {col_list} FROM {full_table}"
        if where:
            # Operator-trusted free-form clause — reject stacked statements.
            sql += f" WHERE {_reject_stacked_statements(where, kind='WHERE')}"
        if order_by:
            sql += f" ORDER BY {_reject_stacked_statements(order_by, kind='ORDER BY')}"
        return sql

    def _execute_real(self, conn_type: str, config: dict, query: str,
                      ctx: 'ExecutionContext | None' = None,
                      connection_id: str | None = None,
                      params: tuple = (),
                      max_rows: int | None = None) -> tuple[list[tuple], list[str]]:
        """Execute query against a real database. Returns (rows, columns).

        ctx + connection_id enable connection pooling (Critical #5).
        Both are optional for backwards compat; legacy callers omit them
        and get the direct-connect path."""
        host = config.get("host")
        port = config.get("port")
        database = config.get("database")
        user = config.get("user") or config.get("username")
        password = config.get("password")
        schema = config.get("schema")

        if conn_type == "sqlite":
            return self._query_sqlite(config, query, ctx=ctx, connection_id=connection_id)
        elif conn_type == "postgresql":
            return self._query_postgresql(host, port, database, user, password, schema, query,
                                           ctx=ctx, connection_id=connection_id, params=params)
        elif conn_type == "mysql":
            return self._query_mysql(host, port, database, user, password, query,
                                     ctx=ctx, connection_id=connection_id, params=params)
        elif conn_type in ("mssql", "synapse"):
            # 2026-11-11: Azure Synapse SQL pools speak SQL Server's protocol.
            return self._query_mssql(config, host, port, database, user, password, query,
                                     ctx=ctx, connection_id=connection_id, params=params)
        elif conn_type in ("db2", "sap_hana", "teradata"):
            return self._query_vendor(conn_type, config, query, params=params)
        elif conn_type == "odbc":
            return self._query_odbc(config, query, params=params, max_rows=max_rows)
        else:
            raise ValueError(f"DB Source: unsupported connection type '{conn_type}'. "
                             f"Use postgresql, mysql, mssql, synapse, sqlite, db2, sap_hana, "
                             f"teradata or an ODBC database.")

    def _query_odbc(self, config: dict, query: str, params: tuple = (),
                    max_rows: int | None = None) -> tuple[list[tuple], list[str]]:
        """Any database with an ODBC driver (2026-11-11). See connections/odbc.py."""
        from revoluzen_flow.connections import odbc

        try:
            return odbc.read(config, query, params=params, max_rows=max_rows)
        except ValueError as exc:
            raise ValueError(f"DB Source: ODBC: {exc}") from None

    def _query_vendor(self, conn_type: str, config: dict, query: str,
                      params: tuple = ()) -> tuple[list[tuple], list[str]]:
        """Db2, SAP HANA and Teradata (2026-11-11), through the vendor's driver.

        These connections could be saved and browsed, but this step refused
        them. The driver is an add-on; a missing one says so plainly.
        """
        from revoluzen_flow.connections import vendor_db
        from revoluzen_flow.connections.addons import addon_message, addon_missing

        if addon_missing(conn_type):
            raise ValueError(f"DB Source: {addon_message(conn_type)}")
        try:
            conn = vendor_db.connect(conn_type, config)
        except ValueError as exc:
            raise ValueError(f"DB Source: {vendor_db.LABELS[conn_type]}: {exc}") from None
        try:
            cur = conn.cursor()
            cur.execute(query, params) if params else cur.execute(query)
            if not cur.description:
                return [], []
            columns = [desc[0] for desc in cur.description]
            rows = [tuple(vendor_db.plain_value(v) for v in row) for row in cur.fetchall()]
            return rows, columns
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 — closing must not hide the read's own error
                pass

    def _query_sqlite(self, config: dict, query: str, ctx=None, connection_id=None) -> tuple[list[tuple], list[str]]:
        """SQLite query path. Pool semantics: SQLite connections are NOT
        thread-safe by default, but our executor is single-threaded per
        run (DuckDB-driven), so pooling within a single run is safe and
        amortises the file-open cost across steps. The file-open cost
        is small but adds up for workflows with many steps reading the
        same .db file."""
        from revoluzen_flow.connections.sqlite_path import sqlite_db_path
        db_path = sqlite_db_path(config)
        if not db_path or not os.path.isfile(db_path):
            raise ValueError(f"SQLite: database file not found: {db_path}")

        def factory(_ct: str, _c: dict):
            return sqlite3.connect(db_path)

        pool = (ctx.app_state.get("connection_pool")
                if ctx is not None and getattr(ctx, "app_state", None) else None)
        run_id = getattr(ctx, "run_id", None) if ctx is not None else None

        if pool is not None and run_id and connection_id:
            conn = pool.acquire(
                connection_id=connection_id, run_id=run_id, conn_type="sqlite",
                config={}, factory=factory,
            )
            try:
                cursor = conn.execute(query)
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
                rows = cursor.fetchall()
                return rows, columns
            except Exception:
                try: pool.invalidate_connection(connection_id)
                except Exception: pass
                raise
        else:
            conn = sqlite3.connect(db_path)
            try:
                cursor = conn.execute(query)
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
                rows = cursor.fetchall()
                return rows, columns
            finally:
                conn.close()

    def _query_postgresql(self, host, port, database, user, password, schema, query,
                          ctx=None, connection_id=None, params: tuple = ()):
        """Postgres query path. Uses the connection pool when:
          - ctx and connection_id are provided
          - app_state has a 'connection_pool' entry (installed at startup)
          - ctx.run_id is set (always true under WorkflowExecutor)
        Otherwise falls back to a direct psycopg2.connect/close.

        The pool keeps the connection alive across steps in the same run,
        amortising the 50-150ms TCP+TLS+auth handshake. See
        DESIGN_CONNECTION_POOLING.md.
        """
        import psycopg2  # type: ignore
        opts = f"-c search_path={schema}" if schema else None

        def factory(_ct: str, _c: dict):
            return psycopg2.connect(
                host=host, port=port or 5432,
                dbname=database, user=user, password=password,
                connect_timeout=10,
                options=opts,
            )

        pool = (ctx.app_state.get("connection_pool")
                if ctx is not None and getattr(ctx, "app_state", None) else None)
        run_id = getattr(ctx, "run_id", None) if ctx is not None else None

        if pool is not None and run_id and connection_id:
            # Pool path — pool owns the lifetime; do NOT close.
            conn = pool.acquire(
                connection_id=connection_id, run_id=run_id, conn_type="postgresql",
                config={}, factory=factory,
            )
            try:
                cur = conn.cursor()
                # E3.1 (2026-06-08) — register psycopg2's thread-safe
                # conn.cancel() so cancel_run() interrupts this query
                # mid-flight. No-op when there's no run token. [LIVE-SMOKE]
                from revoluzen_flow.engine.cancellation import (
                    get_token, pass_stop_on, register_connection_cancel, unregister_connection_cancel,
                )
                _cancel_cb = register_connection_cancel(run_id, conn)
                try:
                    # Repeated, for a Stop that came before the query started.
                    with pass_stop_on(get_token(run_id) if _cancel_cb else None, _cancel_cb):
                        cur.execute(query, params) if params else cur.execute(query)
                        columns = [desc[0] for desc in cur.description] if cur.description else []
                        rows = cur.fetchall()
                        return rows, columns
                finally:
                    unregister_connection_cancel(run_id, _cancel_cb)
            except Exception:
                # If the cached connection died (network blip, server
                # restart), drop the entry so the next acquire gets a
                # fresh one. Then re-raise — caller decides retry.
                try:
                    pool.invalidate_connection(connection_id)
                except Exception:  # noqa: BLE001
                    pass
                raise
        else:
            # Legacy direct-connect path.
            conn = factory("postgresql", {})
            # E3.1 (2026-06-08) — register native cancel so a cancelled
            # run interrupts this query mid-flight. No-op without a run
            # token. [LIVE-SMOKE]
            from revoluzen_flow.engine.cancellation import (
                get_token, pass_stop_on, register_connection_cancel, unregister_connection_cancel,
            )
            _cancel_cb = register_connection_cancel(run_id, conn)
            try:
                with pass_stop_on(get_token(run_id) if _cancel_cb else None, _cancel_cb):
                    cur = conn.cursor()
                    cur.execute(query, params) if params else cur.execute(query)
                    columns = [desc[0] for desc in cur.description] if cur.description else []
                    rows = cur.fetchall()
                    return rows, columns
            finally:
                unregister_connection_cancel(run_id, _cancel_cb)
                conn.close()

    @staticmethod
    def _drain_results(cur) -> None:
        """Read past any further result sets a MySQL CALL leaves behind.

        A procedure call ends with a status result. Left unread on a pooled
        connection, it makes the next query on it fail out of sync.
        """
        try:
            while cur.nextset():
                pass
        except Exception:  # noqa: BLE001
            pass

    def _query_mysql(self, host, port, database, user, password, query,
                     ctx=None, connection_id=None, params: tuple = ()):
        """MySQL query path. Uses connection pool when available — same
        pattern as Postgres. See DESIGN_CONNECTION_POOLING.md."""
        import pymysql  # type: ignore

        def factory(_ct: str, _c: dict):
            return pymysql.connect(
                host=host, port=int(port or 3306),
                database=database, user=user, password=password,
                connect_timeout=10,
            )

        pool = (ctx.app_state.get("connection_pool")
                if ctx is not None and getattr(ctx, "app_state", None) else None)
        run_id = getattr(ctx, "run_id", None) if ctx is not None else None

        if pool is not None and run_id and connection_id:
            conn = pool.acquire(
                connection_id=connection_id, run_id=run_id, conn_type="mysql",
                config={}, factory=factory,
            )
            try:
                cur = conn.cursor()
                cur.execute(query, params) if params else cur.execute(query)
                columns = [desc[0] for desc in cur.description] if cur.description else []
                rows = cur.fetchall()
                self._drain_results(cur)
                return rows, columns
            except Exception:
                try: pool.invalidate_connection(connection_id)
                except Exception: pass
                raise
        else:
            conn = factory("mysql", {})
            try:
                cur = conn.cursor()
                cur.execute(query, params) if params else cur.execute(query)
                columns = [desc[0] for desc in cur.description] if cur.description else []
                rows = cur.fetchall()
                self._drain_results(cur)
                return rows, columns
            finally:
                conn.close()

    @staticmethod
    def _mssql_has_rows(cur, query: str) -> bool:
        """Move to the first result that has rows; False if a procedure returned none.

        Only a procedure call (built by `procedure_statement`) is moved on:
        it can return empty results ahead of its rows. A plain query is read
        as before.
        """
        if not query.startswith("SET NOCOUNT ON; EXEC "):
            return True
        while cur.description is None and cur.nextset():
            pass
        return cur.description is not None

    def _query_mssql(self, config, host, port, database, user, password, query,
                     ctx=None, connection_id=None, params: tuple = ()):
        """MSSQL query path. Uses connection pool when available — same
        pattern as Postgres / MySQL. ODBC connection setup is the most
        expensive of the four dialects (driver init + auth handshake),
        so the pool benefit is largest here for multi-step workflows."""
        import pyodbc  # type: ignore
        from revoluzen_flow.connections.mssql_odbc import build_mssql_odbc_conn_str

        conn_str = build_mssql_odbc_conn_str({
            "host": host,
            "port": port or 1433,
            "database": database,
            "user": user,
            "password": password,
            "windows_auth": config.get("windows_auth"),
            "encrypt": config.get("encrypt"),
            "trust_server_certificate": config.get("trust_server_certificate"),
            "driver": config.get("driver"),
        }, pyodbc, timeout=10)

        def factory(_ct: str, _c: dict):
            c = pyodbc.connect(conn_str)
            # Decode SQL Server extended types (DATETIMEOFFSET / TIME) that
            # pyodbc can't handle natively — else fetch aborts with "ODBC SQL
            # type -155 is not yet supported". Applied here so both the pooled
            # and direct-connect paths below inherit it.
            try:
                from revoluzen_flow.connectors.odbc_runtime import register_mssql_odbc_converters
                register_mssql_odbc_converters(c)
            except Exception:  # noqa: BLE001 — never let setup break a read
                pass
            return c

        pool = (ctx.app_state.get("connection_pool")
                if ctx is not None and getattr(ctx, "app_state", None) else None)
        run_id = getattr(ctx, "run_id", None) if ctx is not None else None

        from revoluzen_flow.connectors.odbc_runtime import humanize_odbc_read_error

        if pool is not None and run_id and connection_id:
            conn = pool.acquire(
                connection_id=connection_id, run_id=run_id, conn_type="mssql",
                config={}, factory=factory,
            )
            try:
                cur = conn.cursor()
                cur.execute(query, params) if params else cur.execute(query)
                if not self._mssql_has_rows(cur, query):
                    return [], []
                columns = [desc[0] for desc in cur.description] if cur.description else []
                rows = cur.fetchall()
                return rows, columns
            except Exception as exc:
                # An unsupported-column-type read is a data shape problem, not
                # a broken connection — re-raise it as actionable guidance and
                # don't invalidate the pooled connection.
                hint = humanize_odbc_read_error(exc)
                if hint:
                    raise ValueError(hint) from exc
                try: pool.invalidate_connection(connection_id)
                except Exception: pass
                raise
        else:
            conn = factory("mssql", {})
            try:
                cur = conn.cursor()
                cur.execute(query, params) if params else cur.execute(query)
                if not self._mssql_has_rows(cur, query):
                    return [], []
                columns = [desc[0] for desc in cur.description] if cur.description else []
                try:
                    rows = cur.fetchall()
                except Exception as exc:
                    hint = humanize_odbc_read_error(exc)
                    if hint:
                        raise ValueError(hint) from exc
                    raise
                return rows, columns
            finally:
                conn.close()

    def _rows_to_values(self, rows: list[tuple], columns: list[str]) -> str:
        """Convert rows to a DuckDB VALUES clause.

        A date or time keeps its type only when the whole column agrees on one.
        DuckDB refuses a column that mixes dates with other values, which SQLite
        for one can return, so all of such a column becomes text.

        A datetime with a time zone is a TIMESTAMPTZ. Without pytz the first
        step that fetches one would fail, so it becomes text with its offset;
        the offset is never dropped, or a destination could store another moment.
        """
        if not rows:
            return "(NULL)" + ", (NULL)" * (len(columns) - 1)

        typed: set[int] = set()    # columns whose dates and times keep their type
        as_text: set[int] = set()  # columns that mix dates with other values
        for i in range(len(columns)):
            kinds = {_date_kind(row[i]) for row in rows if row[i] is not None}
            if kinds <= {"DATE", "TIMESTAMP"} or kinds == {"TIME"}:
                typed.add(i)
            elif kinds == {"TIMESTAMPTZ"}:
                if _has_pytz():
                    typed.add(i)
            elif None in kinds and len(kinds) > 1:
                as_text.add(i)

        def format_val(v):
            if v is None:
                return "NULL"
            if isinstance(v, bool):  # before int, because bool is an int
                return "true" if v else "false"
            if isinstance(v, float) and not math.isfinite(v):
                return f"'{v}'::DOUBLE"
            if isinstance(v, (int, float)):
                return str(v)
            # Databases hand these back as their own types. Quoted as text they
            # arrive as VARCHAR, so SUM(amount) or a date comparison then fails.
            if isinstance(v, Decimal):
                return format(v, "f") if v.is_finite() else "NULL"
            # String — escape single quotes
            return "'" + str(v).replace("'", "''") + "'"

        def format_cell(i, v):
            kind = _date_kind(v)
            if kind and i in typed:
                return f"{kind} '{v.isoformat(' ') if isinstance(v, datetime) else v.isoformat()}'"
            if kind:
                return f"'{_date_text(v)}'"
            if i in as_text and v is not None and not isinstance(v, str):
                return "'" + str(v).replace("'", "''") + "'"
            return format_val(v)

        parts = []
        for row in rows:
            vals = ", ".join(format_cell(i, v) for i, v in enumerate(row))
            parts.append(f"({vals})")
        return ", ".join(parts)

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {
            "connection_id": "",
            "source_mode": "query",
            "query": "SELECT 1 AS id, 'hello' AS value",
            "table": "",
            "schema": "",
            "columns": "",
            "where": "",
            "order_by": "",
            # 2026-05-30 (P2): sync_mode is the first-class incremental
            # contract. "full_refresh" = re-read every row every run;
            # "incremental" = WHERE watermark_column > last_cursor and
            # auto-persist the new max via SyncStateStore. 2026-11-11: the
            # "cdc" option is gone. It never read change logs: a step saved
            # with it reads every row, the same as full_refresh, and still does.
            "sync_mode": "full_refresh",
            "watermark_column": "",
            "watermark_value": "",
            "sample_rows": DEV_SAMPLE_ROWS,
        }

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "connection_id", "type": "connection_picker", "label": "Connection",
             "tab": "Source",
             "description": "Select a saved connection. Leave empty for DuckDB in-memory."},
            {"name": "source_mode", "type": "select", "label": "Mode",
             "options": ["query", "table", "procedure"], "default": "query", "tab": "Source",
             "description": "query = write SQL, table = pick a table, "
                            "procedure = run a stored procedure (SQL Server, MySQL, PostgreSQL)."},
            # Query mode
            {"name": "query", "type": "sql", "label": "SQL Query", "tab": "Source",
             "show_when": {"source_mode": ["query"]},
             "description": "Full SQL query to execute."},
            # Procedure mode (2026-11-11)
            {"name": "procedure", "type": "text", "label": "Procedure", "tab": "Source",
             "placeholder": "GetOrders",
             "show_when": {"source_mode": ["procedure"]},
             "description": "The stored procedure to run; on PostgreSQL, a function that returns a table."},
            {"name": "proc_args", "type": "json", "label": "Arguments", "tab": "Source",
             "show_when": {"source_mode": ["procedure"]},
             "description": 'A JSON list in order, e.g. [42, "EU"], or by name, e.g. {"@StartDate": "2025-01-01"} '
                            "(SQL Server and PostgreSQL)."},
            # Table mode
            {"name": "schema", "type": "text", "label": "Schema", "tab": "Source",
             "placeholder": "public",
             "show_when": {"source_mode": ["table", "procedure"]}},
            {"name": "table", "type": "text", "label": "Table", "tab": "Source",
             "placeholder": "orders",
             "show_when": {"source_mode": ["table"]}},
            {"name": "columns", "type": "text", "label": "Columns", "tab": "Source",
             "placeholder": "* (all) or col1, col2, col3",
             "show_when": {"source_mode": ["table"]}},
            {"name": "where", "type": "text", "label": "WHERE Filter", "tab": "Source",
             "placeholder": "status = 'active' AND created_at > '2025-01-01'",
             "show_when": {"source_mode": ["table"]}},
            {"name": "order_by", "type": "text", "label": "ORDER BY", "tab": "Source",
             "placeholder": "created_at DESC",
             "show_when": {"source_mode": ["table"]}},
            # Incremental
            {"name": "sync_mode", "type": "select", "label": "Sync Mode",
             "tab": "Incremental",
             "options": ["full_refresh", "incremental"],
             "default": "full_refresh",
             "description": (
                 "full_refresh = re-read every row each run. "
                 "incremental = read only rows newer than the last cursor "
                 "(auto-tracked between runs in the sync_state table)."
             )},
            {"name": "watermark_column", "type": "text", "label": "Cursor Column",
             "tab": "Incremental",
             "placeholder": "updated_at",
             "show_when": {"sync_mode": ["incremental"]},
             "description": (
                 "Column to track for incremental loads. Must be monotonic "
                 "(timestamp or auto-increment id). Only rows where this "
                 "column > the stored cursor are loaded."
             )},
            {"name": "watermark_value", "type": "text", "label": "Manual Cursor Override (optional)",
             "tab": "Incremental",
             "placeholder": "2025-01-01T00:00:00",
             "show_when": {"sync_mode": ["incremental"]},
             "description": (
                 "Leave blank for normal incremental runs — the engine "
                 "auto-loads the last cursor from sync_state. Set a value "
                 "here only to override the auto-cursor (e.g. backfill "
                 "from a specific date, or recover after manual cleanup)."
             )},
            # Settings
            {"name": "sample_rows", "type": "number", "label": "Dev Sample Limit",
             "default": DEV_SAMPLE_ROWS, "tab": "Settings",
             "description": "Max rows in dev mode (0 = no limit). Ignored in Full Run."},
        ]
