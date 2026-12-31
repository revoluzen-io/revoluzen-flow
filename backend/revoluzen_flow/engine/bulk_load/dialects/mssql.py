"""MS SQL Server bulk-load via BULK INSERT (CSV) or pyodbc fast_executemany.

Why MSSQL on the Gate 2 roadmap:
  * Common enterprise target (banking, insurance, retail back-office).
  * Native bulk path is `BULK INSERT FROM 'path' WITH (FORMAT='CSV', ...)`
    — but it requires the SQL Server process to read the file off
    its own filesystem, which doesn't work for remote installs.
  * Practical OSS path: `pyodbc` with `fast_executemany=True` — that
    batches per-row INSERTs into a single round-trip with TDS bulk
    semantics. 5-50× faster than naïve INSERT loops for typical row
    sizes; not as fast as native BULK INSERT but doesn't need
    server-side file access.

Pipeline (fast_executemany):
  1. Pull rows out of the DuckDB relation in batches of ~10k.
  2. `INSERT INTO target (col1, col2, ...) VALUES (?, ?, ...)` via
     `cursor.executemany(rows)`.
  3. Mode='merge' issues a temp table + MERGE statement keyed on
     `primary_key`.

Optional dependency: `pyodbc` + a Microsoft ODBC driver
(`ODBC Driver 18 for SQL Server` recommended). Listed under
`[project.optional-dependencies] mssql = [...]`.

Connection config keys (from Revoluzen Flow `connections` store):
  host, port (default 1433), database, user, password,
  driver (default 'ODBC Driver 18 for SQL Server'),
  encrypt (default 'yes'), trust_server_certificate (default 'no').
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import date, datetime, time as dtime
from typing import Any, Iterable

from ..registry import register
from ..types import (
    BulkLoaderNotAvailable,
    BulkLoadRequest,
    BulkLoadResult,
)

logger = logging.getLogger(__name__)

_BATCH_SIZE_DEFAULT = 10_000


def _try_import_driver():
    try:
        import pyodbc  # type: ignore[import-not-found]
        return pyodbc
    except ImportError:
        return None


def _quote_ident(name: str) -> str:
    """MSSQL identifier: bracket-quoted; brackets escaped by doubling."""
    safe = str(name).replace("]", "]]")
    return f"[{safe}]"


def _qualified_table(schema_name: str, table: str) -> str:
    parts = table.split(".")
    if len(parts) == 1:
        return f"{_quote_ident(schema_name)}.{_quote_ident(parts[0])}"
    return ".".join(_quote_ident(p) for p in parts)


def _make_if_missing(conn, target: str, cols: list[str], types: list) -> None:
    """Make the target table if it does not exist, as a write without staging
    does (2026-12-23). The target can also be a view, so any object counts."""
    from revoluzen_flow.nodes.activities import DbSinkNode

    col_defs = ", ".join(f"{_quote_ident(c)} {DbSinkNode._map_type(str(t), 'mssql')}" for c, t in zip(cols, types))
    cur = conn.cursor()
    try:
        cur.execute("IF OBJECT_ID(N'{}') IS NULL CREATE TABLE {} ({})".format(target.replace("'", "''"), target, col_defs))
    finally:
        cur.close()


def _is_truthy(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _build_connection_string(config: dict[str, Any]) -> str:
    """Build the ODBC connection string from Revoluzen Flow credential config.

    Supports both auth modes:
      * SQL login   — UID/PWD from config['user'] / config['password'].
      * Windows / Active Directory integrated auth — Trusted_Connection.
        This is the default auth for most on-prem SQL Server installs,
        so it's selected automatically when no SQL login is provided
        (or explicitly via config['trusted_connection'] = true).
    """
    driver = config.get("driver", "ODBC Driver 18 for SQL Server")
    parts = [
        f"DRIVER={{{driver}}}",
        f"SERVER={config['host']},{int(config.get('port', 1433))}",
        f"DATABASE={config['database']}",
    ]
    # Decide auth: explicit trusted_connection flag wins; otherwise fall
    # back to Windows Auth when no SQL user was supplied.
    if "trusted_connection" in config:
        trusted = _is_truthy(config.get("trusted_connection"))
    else:
        trusted = not (config.get("user") or "").strip()
    if trusted:
        parts.append("Trusted_Connection=yes")
    else:
        parts.append(f"UID={config['user']}")
        parts.append(f"PWD={config['password']}")
    # The connection form saves true and false, which the driver does not know.
    from revoluzen_flow.connections.mssql_odbc import encryption_clause
    parts.append(encryption_clause({"encrypt": "yes", **config}, driver).rstrip(";"))
    return ";".join(parts)


def _iter_batches(rows: Iterable[tuple], batch_size: int) -> Iterable[list[tuple]]:
    """Yield batches of rows. Pure-Python — DuckDB's fetchall() returns a
    list, so we slice rather than re-iterate the cursor."""
    if isinstance(rows, list):
        for i in range(0, len(rows), batch_size):
            yield rows[i: i + batch_size]
        return
    batch: list[tuple] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


class MSSQLBulkLoader:
    """MSSQL fast_executemany bulk loader.

    Trades native BULK INSERT speed for remote-friendly transport. The
    `request.batch_size` knob controls the executemany chunk size; default
    10k rows fits comfortably in a single TDS message for typical row widths.
    """

    dialect = "mssql"
    method = "fast_executemany INSERT"

    def is_available(self) -> bool:
        return _try_import_driver() is not None

    def _connect(self, config: dict[str, Any]):
        driver = _try_import_driver()
        if driver is None:
            raise BulkLoaderNotAvailable(
                "mssql dialect requires pyodbc + an ODBC driver "
                "('ODBC Driver 18 for SQL Server' recommended)"
            )
        conn = driver.connect(_build_connection_string(config))
        # The whole point of this dialect — without this, executemany is
        # effectively a Python-side loop.
        try:
            conn.cursor().fast_executemany = True
        except AttributeError:
            # Older pyodbc — set on each cursor we open instead.
            pass
        return conn

    def _columns_and_rows(self, request: BulkLoadRequest) -> tuple[list[str], list[tuple]]:
        rel = request.relation
        if rel is None:
            raise ValueError("mssql: BulkLoadRequest.relation is required")
        cols = list(request.columns) if request.columns else list(rel.columns)
        from revoluzen_flow.nodes._zoned_times import fetch_rows
        return cols, fetch_rows(rel, request.duckdb_conn)

    def _do_executemany(self, conn, target: str, cols: list[str], rows: list[tuple], batch_size: int,
                        like: str | None = None) -> int:
        """Run executemany INSERT in batches. Returns rows_loaded.
        ``like``: the table ``target`` is an empty copy of, if it is one."""
        if not rows:
            return 0
        cur = conn.cursor()
        try:
            try:
                cur.fast_executemany = True
            except AttributeError:
                pass
            placeholders = ", ".join(["?"] * len(cols))
            col_list = ", ".join(_quote_ident(c) for c in cols)
            sql = f"INSERT INTO {target} ({col_list}) VALUES ({placeholders})"
            # Dates with a time zone are given in UTC (nodes/_zoned_times.py). With
            # fast_executemany the ODBC driver takes a date without an offset, meant
            # for a DATETIMEOFFSET column, to be in the operating system's time zone.
            # Declared as a plain timestamp, SQL Server itself gives it +00:00.
            from revoluzen_flow.nodes._zoned_times import has_zone, time_rows, utc_rows
            rows = time_rows(cur, "mssql", like or target, cols, rows, fast=True)
            zoned = [any(has_zone(row[i]) for row in rows) for i in range(len(cols))]
            sizes: list[tuple | None] = [None] * len(cols)
            timestamp = (_try_import_driver().SQL_TYPE_TIMESTAMP, 26, 6)
            if any(zoned):
                sizes = [timestamp if z else None for z in zoned]
                rows = utc_rows(rows, self.dialect)
            # The driver makes room for as many characters as such a column shows,
            # and a date that comes as text can be longer. Declared as text, SQL
            # Server itself reads it (2026-12-23).
            longest = {i: max((len(row[i]) for row in rows if isinstance(row[i], str)), default=0)
                       for i in range(len(cols)) if not zoned[i]}
            # A date without a time zone gets the operating system's offset from
            # the driver in a DATETIMEOFFSET column, see above.
            plain = {i for i in longest if any(isinstance(row[i], date) for row in rows)}
            if plain or any(longest.values()):
                cur.execute("SELECT name, system_type_name FROM sys.dm_exec_describe_first_result_set(?, NULL, 0)",
                            (f"SELECT * FROM {like or target}",))
                kinds = {str(name).lower(): str(kind).lower().split("(")[0] for name, kind in cur.fetchall()}
                for i, length in longest.items():
                    kind = kinds.get(str(cols[i]).lower())
                    if length and kind in ("date", "time", "datetime2", "datetimeoffset"):
                        sizes[i] = (_try_import_driver().SQL_WVARCHAR, length, 0)
                    elif i in plain and kind == "datetimeoffset":
                        sizes[i] = timestamp
                    else:
                        plain.discard(i)
                rows = [tuple(datetime.combine(v, dtime()) if i in plain and type(v) is date else v
                              for i, v in enumerate(row)) for row in rows] if plain else rows
            if any(sizes):
                cur.setinputsizes(sizes)
            total = 0
            for batch in _iter_batches(rows, batch_size):
                cur.executemany(sql, batch)
                total += len(batch)
            return total
        finally:
            cur.close()

    # ── Public load() ───────────────────────────────────────────────

    def load(self, request: BulkLoadRequest) -> BulkLoadResult:
        target = _qualified_table(request.schema_name or "dbo", request.table)
        batch_size = request.batch_size or _BATCH_SIZE_DEFAULT
        start = time.monotonic()

        cols, rows = self._columns_and_rows(request)
        conn = self._connect(request.config)
        try:
            if request.mode == "truncate":
                cur = conn.cursor()
                try:
                    cur.execute(f"TRUNCATE TABLE {target}")
                finally:
                    cur.close()

            if request.mode == "create":
                # Nothing was dropped before 2026-12-23, so the new rows were added
                # to the old ones. A load that fails rolls this back.
                cur = conn.cursor()
                try:
                    cur.execute(f"DROP TABLE IF EXISTS {target}")
                finally:
                    cur.close()

            if request.mode in ("create", "append", "merge"):
                _make_if_missing(conn, target, cols, request.relation.types)

            if request.mode == "merge":
                if not request.primary_key:
                    raise ValueError("mssql: mode='merge' requires primary_key")
                # Stage to a temp table, then MERGE.
                stage_table = f"##revoluzen_flow_stage_{uuid.uuid4().hex[:8]}"  # global temp
                stage_q = stage_table  # global temps are referenced unqualified
                cur = conn.cursor()
                try:
                    # CREATE TABLE ... AS SELECT isn't supported in MSSQL; SELECT INTO is the equivalent.
                    # Only the input's columns: a copied NOT NULL column that is not in the
                    # input refused every row (2026-12-25).
                    insert_cols = ", ".join(_quote_ident(c) for c in cols)
                    cur.execute(f"SELECT TOP 0 {insert_cols} INTO {stage_q} FROM {target}")
                    rows_loaded = self._do_executemany(conn, stage_q, cols, rows, batch_size, like=target)
                    on_clause = " AND ".join(
                        f"T.{_quote_ident(k)} = S.{_quote_ident(k)}" for k in request.primary_key
                    )
                    set_clause = ", ".join(
                        f"T.{_quote_ident(c)} = S.{_quote_ident(c)}"
                        for c in cols if c not in request.primary_key
                    )
                    # With only the keys in the input there is nothing to update.
                    update = f"WHEN MATCHED THEN UPDATE SET {set_clause}\n" if set_clause else ""
                    insert_vals = ", ".join(f"S.{_quote_ident(c)}" for c in cols)
                    merge_sql = (
                        f"MERGE INTO {target} AS T USING {stage_q} AS S ON {on_clause}\n"
                        f"{update}"
                        f"WHEN NOT MATCHED THEN INSERT ({insert_cols}) VALUES ({insert_vals});"
                    )
                    cur.execute(merge_sql)
                finally:
                    try:
                        cur.execute(f"DROP TABLE IF EXISTS {stage_q}")
                    except Exception as exc:
                        logger.warning("mssql: failed to drop staging table: %s", exc)
                    cur.close()
            else:
                rows_loaded = self._do_executemany(conn, target, cols, rows, batch_size)

            conn.commit()
        finally:
            conn.close()

        elapsed = int((time.monotonic() - start) * 1000)
        return BulkLoadResult(
            rows_loaded=rows_loaded,
            duration_ms=elapsed,
            dialect=self.dialect,
            method=self.method,
            bytes_written=None,  # pyodbc executemany doesn't surface byte counts
        )


register(MSSQLBulkLoader())
