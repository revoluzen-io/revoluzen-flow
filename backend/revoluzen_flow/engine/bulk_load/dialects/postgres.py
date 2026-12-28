"""Postgres bulk-load via `COPY FROM STDIN`.

Why Postgres first:
  * `COPY FROM STDIN` is the fastest path Postgres exposes (10-100×
    faster than INSERT loops at >1k rows). Native binary protocol; no
    cloud staging required.
  * No per-row round-trip; the driver streams a single PG message
    containing all rows.
  * Idempotent re-run via temp table + INSERT … ON CONFLICT DO UPDATE
    when `primary_key` is declared.

Driver: `psycopg2-binary` (preferred) OR `psycopg` v3. Both expose
`copy_expert` / `copy()` with similar semantics. We try psycopg2 first
because it's the more widely-deployed of the two on Linux/Windows.

Optional dependency — listed in pyproject.toml `[project.optional-dependencies] postgres = ["psycopg2-binary"]` (see `pyproject.toml`). Without it,
`is_available()` returns False and the runner raises `BulkLoaderNotAvailable`.
The basic INSERT path still works in that case.
"""

from __future__ import annotations

import csv
import io
import logging
from typing import Any

from ..registry import register
from ..types import BulkLoadRequest, BulkLoadResult, BulkLoaderProtocol

logger = logging.getLogger(__name__)


def _try_import_driver():
    """Attempt to import psycopg2 first, then psycopg v3. Returns the
    module or None. Cached at module scope after first call to avoid
    repeated import attempts on hosts without the driver."""
    try:
        import psycopg2  # type: ignore[import-not-found]
        return psycopg2
    except ImportError:
        pass
    try:
        import psycopg  # type: ignore[import-not-found]
        return psycopg
    except ImportError:
        pass
    return None


def _quote_ident(name: str) -> str:
    """Postgres-safe identifier quoter. Doubles embedded double-quotes."""
    return '"' + str(name).replace('"', '""') + '"'


def _qualified_table(schema_name: str, table: str) -> str:
    """If `table` already contains a schema (`schema.table`), use it
    verbatim (with quoting). Otherwise prepend `schema_name`. Quotes
    every identifier component to defeat injection / reserved-word edge
    cases."""
    if "." in table:
        parts = table.split(".", 1)
        return f"{_quote_ident(parts[0])}.{_quote_ident(parts[1])}"
    return f"{_quote_ident(schema_name)}.{_quote_ident(table)}"


#: How NULL is written in the CSV sent to COPY.
_NULL = "__revoluzen_flow_null__"


def _col_defs(columns: list[str], types: list[str]) -> str:
    """Column definitions of the table that 'create' makes, with the types of
    the step's input. All of them were text before 2026-12-23."""
    from revoluzen_flow.nodes.activities import DbSinkNode

    return ", ".join(f"{_quote_ident(c)} {DbSinkNode._map_type(t, 'postgresql')}" for c, t in zip(columns, types))


def _make_if_missing(cur, target_qual: str, columns: list[str], types: list[str], key: list[str]) -> None:
    """Make the target table if it does not exist, as a write without staging
    does (2026-12-23). A merge needs a unique index on its key, so there the key
    becomes the primary key. An existing table is only looked up: PostgreSQL
    refuses even CREATE TABLE IF NOT EXISTS to a user who may only write to it."""
    from revoluzen_flow.nodes.activities import _make_missing_postgresql_table

    primary = f", PRIMARY KEY ({', '.join(_quote_ident(k) for k in key)})" if key else ""
    _make_missing_postgresql_table(cur, target_qual, _col_defs(columns, types) + primary)


def _stage_col_defs(cur, target_qual: str, columns: list[str], types: list[str]) -> str:
    """Column definitions of a merge's staging table.

    Every column was text before 2026-12-23, and PostgreSQL does not move text
    on into a number or date column, so such a merge always failed. A column
    now has the type of the step's input. One that comes as text gets the type
    it has in the target, so that COPY reads the text just as it does when it
    loads the target itself.
    """
    from revoluzen_flow.nodes.activities import DbSinkNode

    mapped = [DbSinkNode._map_type(t, "postgresql") for t in types]
    if "TEXT" in mapped:
        cur.execute("SELECT attname, format_type(atttypid, atttypmod) FROM pg_attribute "
                    "WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped", (target_qual,))
        held = dict(cur.fetchall())
        mapped = [held.get(c, m) if m == "TEXT" else m for c, m in zip(columns, mapped)]
    return ", ".join(f"{_quote_ident(c)} {m}" for c, m in zip(columns, mapped))


def _update_rows_that_are_there(cur, target_qual: str, columns: list[str], staging: str, key: list[str]) -> str:
    """For a merge whose input lacks some of the table's columns: update the
    rows that are there, and return the staging table with the rows to insert.

    INSERT ... ON CONFLICT checks NOT NULL on the row it would insert before it
    looks for the one that is there, so a required column that is not in the
    input refused every row (2026-12-25)."""
    fitted = f"{staging}_fitted"
    cols = ", ".join(_quote_ident(c) for c in columns)
    keys = ", ".join(_quote_ident(k) for k in key)
    # The keys are compared in the table's own types, changed as an INSERT
    # changes them: a number does not compare with text, and 1.499 is 1.50 in a
    # column with two decimals.
    cur.execute(f"CREATE TEMP TABLE {fitted} ON COMMIT DROP AS SELECT {cols} FROM {target_qual} WITH NO DATA")
    cur.execute(f"INSERT INTO {fitted} ({cols}) SELECT {cols} FROM {staging}")
    filled = " AND ".join(f"{_quote_ident(k)} IS NOT NULL" for k in key)
    cur.execute(f"SELECT 1 FROM {fitted} WHERE {filled} GROUP BY {keys} HAVING count(*) > 1 LIMIT 1")
    if cur.fetchone():
        # ON CONFLICT refuses this too. UPDATE would pick one of the rows.
        raise ValueError(f"PostgreSQL merge: the keys {key} are not unique in this input, compared as {target_qual} "
                         "holds them. Remove the duplicates before the write.")
    match = " AND ".join(f"t.{_quote_ident(k)} = s.{_quote_ident(k)}" for k in key)
    sets = ", ".join(f"{_quote_ident(c)} = s.{_quote_ident(c)}" for c in columns if c not in key)
    if sets:
        cur.execute(f"UPDATE {target_qual} AS t SET {sets} FROM {fitted} AS s WHERE {match}")
    cur.execute(f"DELETE FROM {fitted} AS s USING {target_qual} AS t WHERE {match}")
    return fitted


class PostgresBulkLoader:
    """psycopg2/psycopg COPY FROM STDIN bulk loader.

    Three-phase write for atomicity in 'merge' mode:
      1. Load all rows into a per-call temp table (`pg_temp.<staging>`)
         via COPY FROM STDIN.
      2. INSERT … SELECT … ON CONFLICT DO UPDATE from the temp table
         to the target. When the input lacks some of the table's columns,
         the rows that are there are updated first.
      3. (No DROP needed — pg_temp is auto-cleaned on session close.)

    For 'create' / 'append' / 'truncate' modes, the COPY targets the
    real table directly — no staging.
    """

    dialect = "postgresql"
    method = "COPY FROM STDIN"

    def is_available(self) -> bool:
        return _try_import_driver() is not None

    # ── Driver glue ──────────────────────────────────────────────────

    def _connect(self, config: dict[str, Any]):
        driver = _try_import_driver()
        if driver is None:
            from ..types import BulkLoaderNotAvailable
            raise BulkLoaderNotAvailable(
                "psycopg2-binary or psycopg is not installed. "
                "Install: pip install psycopg2-binary"
            )
        # Both psycopg2 and psycopg v3 share `connect(host=, port=, dbname=, user=, password=, sslmode=)`.
        return driver.connect(
            host=config.get("host", "localhost"),
            port=int(config.get("port", 5432)),
            dbname=config.get("database") or config.get("dbname") or "postgres",
            user=config.get("user") or config.get("username", "postgres"),
            password=config.get("password", ""),
            sslmode=config.get("sslmode", "prefer"),
            connect_timeout=int(config.get("connect_timeout", 10)),
        )

    @staticmethod
    def _target(conn, request: BulkLoadRequest) -> str:
        """The target table. A name without a schema belongs in the connection's
        own schema, where a write without staging puts it. Only a table that is
        in public and not there is used in public, as earlier versions did."""
        target = _qualified_table(request.schema_name or "public", request.table)
        own = str(request.config.get("schema") or "").split(",")[0].strip().strip('"')
        if request.schema_name or "." in request.table or not own:
            return target
        cur = conn.cursor()
        in_own = _qualified_table(own, request.table)
        cur.execute("SELECT to_regclass(%s) IS NULL AND to_regclass(%s) IS NOT NULL", (in_own, target))
        return target if cur.fetchone()[0] else in_own

    # ── Row materialisation ──────────────────────────────────────────

    def _materialize_rows(
        self, request: BulkLoadRequest,
    ) -> tuple[list[str], list[tuple]]:
        """Pull rows + columns out of the DuckDB relation.

        Returns (columns, rows). The caller must NOT trust `request.columns`
        as ordering of values — the order returned here is the canonical
        order used by both COPY and the resulting CSV.
        """
        rel = request.relation
        columns = list(request.columns) if request.columns else list(rel.columns)
        # DuckDBPyRelation supports `.fetchall()` to materialize rows. For very
        # large tables this is bounded by the pipeline's memory budget; the
        # planned chunked-staging path (for >1M rows) lives in a follow-up.
        from revoluzen_flow.nodes._zoned_times import fetch_rows
        return columns, fetch_rows(rel, request.duckdb_conn)

    # ── COPY helper ──────────────────────────────────────────────────

    def _copy_into(
        self,
        cur,
        target_qual: str,
        columns: list[str],
        rows: list[tuple],
    ) -> None:
        """Stream `rows` into `target_qual` via COPY FROM STDIN (CSV format)."""
        if not rows:
            return
        # Build CSV in memory. NULL has a marker of its own: written as an empty
        # field, it made every empty text NULL as well (2026-12-23). In a column
        # that holds no text, such as a number, empty text still becomes NULL.
        blank = {i for row in rows for i, v in enumerate(row) if v == ""}
        if blank:
            cur.execute("SELECT a.attname FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid "
                        "WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND t.typcategory = 'S'", (target_qual,))
            holds_text = {name for (name,) in cur.fetchall()}
            blank = {i for i in blank if columns[i] not in holds_text}
        buf = io.StringIO()
        writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        for row in rows:
            writer.writerow([_NULL if v is None or (i in blank and v == "") else "\\x" + bytes(v).hex()
                             if isinstance(v, (bytes, bytearray)) else v for i, v in enumerate(row)])
        buf.seek(0)
        col_list = ", ".join(_quote_ident(c) for c in columns)
        sql = f"COPY {target_qual} ({col_list}) FROM STDIN WITH (FORMAT CSV, NULL '{_NULL}')"

        # psycopg2: cur.copy_expert(sql, file). psycopg v3: cur.copy(sql) + write.
        if hasattr(cur, "copy_expert"):  # psycopg2
            cur.copy_expert(sql, buf)
        else:  # psycopg v3
            with cur.copy(sql) as cp:  # type: ignore[attr-defined]
                cp.write(buf.getvalue().encode("utf-8"))

    # ── Mode handlers ────────────────────────────────────────────────

    def _do_create(self, conn, target_qual: str, columns: list[str], rows: list[tuple], types: list[str]) -> int:
        cur = conn.cursor()
        try:
            cur.execute(f"DROP TABLE IF EXISTS {target_qual}")
            cur.execute(f"CREATE TABLE {target_qual} ({_col_defs(columns, types)})")
            self._copy_into(cur, target_qual, columns, rows)
            conn.commit()
            return len(rows)
        except Exception:
            conn.rollback()
            raise

    def _do_append(self, conn, target_qual: str, columns: list[str], rows: list[tuple], types: list[str]) -> int:
        cur = conn.cursor()
        try:
            _make_if_missing(cur, target_qual, columns, types, [])
            self._copy_into(cur, target_qual, columns, rows)
            conn.commit()
            return len(rows)
        except Exception:
            conn.rollback()
            raise

    def _do_truncate(self, conn, target_qual: str, columns: list[str], rows: list[tuple]) -> int:
        cur = conn.cursor()
        try:
            cur.execute(f"TRUNCATE TABLE {target_qual}")
            self._copy_into(cur, target_qual, columns, rows)
            conn.commit()
            return len(rows)
        except Exception:
            conn.rollback()
            raise

    def _do_merge(
        self, conn, target_qual: str, columns: list[str],
        rows: list[tuple], primary_key: list[str], types: list[str],
    ) -> int:
        """Idempotent upsert via temp staging + ON CONFLICT DO UPDATE.

        Postgres has supported ON CONFLICT … DO UPDATE since 9.5. We
        prefer it over MERGE (15+) for compatibility with older
        production installs.
        """
        cur = conn.cursor()
        try:
            _make_if_missing(cur, target_qual, columns, types, primary_key)
            staging = "_revoluzen_flow_bulk_stage"
            col_defs = _stage_col_defs(cur, target_qual, columns, types)
            cur.execute(f"CREATE TEMP TABLE {staging} ({col_defs}) ON COMMIT DROP")
            self._copy_into(cur, staging, columns, rows)
            cur.execute("SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0 "
                        "AND NOT attisdropped", (target_qual,))
            if len(cur.fetchall()) > len(columns):
                staging = _update_rows_that_are_there(cur, target_qual, columns, staging, primary_key)

            non_pk_cols = [c for c in columns if c not in primary_key]
            col_list = ", ".join(_quote_ident(c) for c in columns)
            pk_list = ", ".join(_quote_ident(c) for c in primary_key)
            if non_pk_cols:
                set_clause = ", ".join(
                    f"{_quote_ident(c)} = EXCLUDED.{_quote_ident(c)}"
                    for c in non_pk_cols
                )
                upsert_sql = (
                    f"INSERT INTO {target_qual} ({col_list}) "
                    f"SELECT {col_list} FROM {staging} "
                    f"ON CONFLICT ({pk_list}) DO UPDATE SET {set_clause}"
                )
            else:
                # Every column is part of the PK — there's nothing to update,
                # so DO NOTHING is the correct semantics for re-run idempotency.
                upsert_sql = (
                    f"INSERT INTO {target_qual} ({col_list}) "
                    f"SELECT {col_list} FROM {staging} "
                    f"ON CONFLICT ({pk_list}) DO NOTHING"
                )
            cur.execute(upsert_sql)
            conn.commit()
            return len(rows)
        except Exception:
            conn.rollback()
            raise

    # ── Entry point ──────────────────────────────────────────────────

    def load(self, request: BulkLoadRequest) -> BulkLoadResult:
        if not self.is_available():
            from ..types import BulkLoaderNotAvailable
            raise BulkLoaderNotAvailable(
                "PostgresBulkLoader.load: driver not installed"
            )

        columns, rows = self._materialize_rows(request)
        if not columns:
            raise ValueError(
                "PostgresBulkLoader.load: relation has no columns"
            )

        warnings: list[str] = []

        types = [str(t) for t in request.relation.types]

        conn = self._connect(request.config)
        try:
            target_qual = self._target(conn, request)
            if request.mode == "create":
                rows_loaded = self._do_create(conn, target_qual, columns, rows, types)
            elif request.mode == "append":
                rows_loaded = self._do_append(conn, target_qual, columns, rows, types)
            elif request.mode == "truncate":
                rows_loaded = self._do_truncate(conn, target_qual, columns, rows)
            elif request.mode == "merge":
                rows_loaded = self._do_merge(
                    conn, target_qual, columns, rows, request.primary_key, types,
                )
            else:
                raise ValueError(
                    f"PostgresBulkLoader: unsupported mode '{request.mode}'"
                )
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

        return BulkLoadResult(
            rows_loaded=rows_loaded,
            duration_ms=0,           # filled by runner
            dialect=self.dialect,
            method=self.method,
            warnings=warnings,
        )


# Register at import time. Safe even when the driver is missing —
# is_available() guards the actual driver import.
register(PostgresBulkLoader())
