"""
Generic JDBC source/sink — one node, 8 warehouses.

Resolves dialect at execute() time and delegates to the dialect adapter.
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any, TYPE_CHECKING

# Stage 2.5b: duckdb only used for type annotations on helper + execute()
# signatures. Runtime data flow goes through ctx.conn.
if TYPE_CHECKING:
    import duckdb

from revoluzen_flow.ir.schema import StepType
from revoluzen_flow.nodes.base import BaseNode, ExecutionContext
from revoluzen_flow.nodes.registry import register
from revoluzen_flow.connectors.jdbc_dialects import _import_or_raise, get_dialect, list_dialects


def _get_connection_config(connection_id: str) -> tuple[dict, str] | None:
    try:
        from revoluzen_flow.main import app_state
        conn_store = app_state.get("connection_store")
        cred_store = app_state.get("credential_store")
        if not conn_store:
            return None
        connection = conn_store.get(connection_id)
        if not connection:
            return None
        config = dict(connection.config or {})
        if connection.credential_id and cred_store:
            cred = cred_store.get_raw(connection.credential_id)
            if cred and cred.config:
                from revoluzen_flow.connections.credentials import apply_linked_credential
                apply_linked_credential(config, cred.config)
        # The connection form saves `username` and `token`; the dialects read
        # `user` and `access_token`.
        if config.get("username") and not config.get("user"):
            config["user"] = config["username"]
        if config.get("token") and not config.get("access_token"):
            config["access_token"] = config["token"]
        return config, connection.type
    except Exception:
        return None


def _rows_to_relation(conn: duckdb.DuckDBPyConnection, columns: list[str], rows: list[tuple]) -> duckdb.DuckDBPyRelation:
    if not columns:
        return conn.sql("SELECT NULL AS empty WHERE false")
    if not rows:
        col_sql = ", ".join(f"NULL AS \"{c}\"" for c in columns)
        return conn.sql(f"SELECT {col_sql} WHERE false")
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for r in rows:
                obj = {c: (str(v) if hasattr(v, "isoformat") else v) for c, v in zip(columns, r)}
                f.write(json.dumps(obj, default=str) + "\n")
        return conn.sql(f"SELECT * FROM read_json_auto('{path}', format='newline_delimited')")
    except Exception:
        # Fallback to in-memory VALUES
        def fmt(v):
            if v is None:
                return "NULL"
            if isinstance(v, (int, float)):
                return str(v)
            return "'" + str(v).replace("'", "''") + "'"
        values_sql = ", ".join(
            "(" + ", ".join(fmt(v) for v in r) + ")" for r in rows
        )
        _qcols = ", ".join(f'"{c}"' for c in columns)
        conn.execute(f"CREATE OR REPLACE TEMP TABLE __jdbc_tmp AS SELECT * FROM (VALUES {values_sql}) AS __vals ({_qcols})")
        return conn.sql("SELECT * FROM __jdbc_tmp")


@register(StepType.JDBC_SOURCE)
class JdbcSourceNode(BaseNode):
    """Generic warehouse source — pick a dialect, run a query or read a table."""

    display_name = "Warehouse Source (JDBC)"
    category = "source"
    description = "Read from Snowflake, BigQuery, Redshift, Databricks, MSSQL, Oracle, MongoDB, ClickHouse"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        dialect_name = self.params.get("dialect")
        connection_id = self.params.get("connection_id")
        cfg: dict[str, Any] = {}

        if connection_id:
            resolved = _get_connection_config(connection_id)
            if resolved:
                cfg, conn_type = resolved
                if not dialect_name:
                    dialect_name = conn_type

        # Inline overrides
        for k in ("host", "port", "user", "password", "database", "schema", "warehouse",
                  "account", "role", "project", "dataset", "http_path", "access_token",
                  "service_name", "uri", "collection", "driver"):
            if self.params.get(k) not in (None, ""):
                cfg[k] = self.params[k]

        if not dialect_name:
            raise ValueError("JDBC Source: dialect is required (or pick a connection)")

        dialect = get_dialect(dialect_name)
        query = self.params.get("query") or ""
        table = self.params.get("table") or ""
        limit = self.params.get("limit")
        if not query and not table:
            raise ValueError("JDBC Source: provide either a SQL query or a table name")
        if limit in (None, "") and not getattr(ctx, "full_run", True):
            # A preview reads a sample, as the Database Source does.
            from revoluzen_flow.nodes.db_source import DEV_SAMPLE_ROWS
            limit = getattr(ctx, "sample_row_limit", None) or DEV_SAMPLE_ROWS

        cols, rows = dialect.reader(cfg, query or None, table or None, int(limit) if limit else None)
        return _rows_to_relation(ctx.conn, cols, rows)

    @staticmethod
    def default_params() -> dict[str, Any]:
        # No default limit: a new step used to keep only 1,000 rows, full runs included.
        return {"dialect": "", "query": "", "table": "", "limit": None}

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "dialect", "type": "string", "label": "Warehouse", "required": True,
             "options": [{"value": d["name"], "label": d["label"]} for d in list_dialects()]},
            {"name": "connection_id", "type": "string", "label": "Connection"},
            {"name": "query", "type": "string", "label": "SQL Query"},
            {"name": "table", "type": "string", "label": "Table (if no query)"},
            {"name": "limit", "type": "number", "label": "Row limit",
             "description": "Empty = every row. With a number, every run reads at most that many rows."},
        ]


# Warehouses where the old rows can be deleted and the new ones added in one
# transaction, so a failed write leaves the table as it was.
REPLACE_DIALECTS = frozenset({"snowflake", "redshift", "mssql", "oracle"})


@register(StepType.JDBC_SINK)
class JdbcSinkNode(BaseNode):
    """Generic warehouse sink — writes upstream rows via INSERT statements."""

    display_name = "Warehouse Sink (JDBC)"
    category = "output"
    description = "Write rows to Snowflake/BigQuery/Redshift/Databricks/MSSQL/Oracle/ClickHouse"

    def execute(self, ctx: ExecutionContext) -> duckdb.DuckDBPyRelation:
        upstream_ids = self.params.get("_input_step_ids", [])
        if not upstream_ids:
            raise ValueError("JDBC Sink: requires an upstream node")
        rel = ctx.get_input(upstream_ids[0])
        if rel is None:
            raise ValueError("JDBC Sink: upstream produced no relation")

        dialect_name = self.params.get("dialect")
        target_table = self.params.get("table") or self.params.get("table_name")
        if not dialect_name or not target_table:
            raise ValueError("JDBC Sink: dialect and table are required")

        # Until 2026-12-23 the write mode was ignored: the rows were added to the
        # ones already there, so Create or Truncate repeated them in every run.
        from revoluzen_flow.nodes._column_mapping import apply_column_mapping
        from revoluzen_flow.nodes.activities import db_write_mode, one_statement
        mode = db_write_mode(self.params, "append")
        can_replace = dialect_name in REPLACE_DIALECTS
        if mode != "append" and not (mode == "truncate" and can_replace):
            raise ValueError(
                f"Destination: write mode '{mode}' is not available for {dialect_name} connections, so nothing was "
                f"written. Earlier versions added the rows instead. Choose Append to keep doing that"
                + (", or 'Empty the table, then insert' to replace the rows." if can_replace else "."))
        extra: dict[str, Any] = {
            "replace": mode == "truncate",
            "pre_sql": one_statement(self.params.get("pre_sql"), "Pre-Write SQL"),
            "post_sql": one_statement(self.params.get("post_sql"), "Post-Write SQL"),
        }

        # The Mapping tab was ignored too: columns kept their names, and skipped
        # ones were written.
        source = apply_column_mapping(rel, self.params)
        cols = source.columns
        from revoluzen_flow.nodes._zoned_times import fetch_rows, utc_rows
        rows = utc_rows(fetch_rows(source, ctx.conn), dialect_name)

        cfg: dict[str, Any] = {}
        connection_id = self.params.get("connection_id")
        if connection_id:
            resolved = _get_connection_config(connection_id)
            if resolved:
                cfg, conn_type = resolved
        for k in ("host", "port", "user", "password", "database", "schema", "warehouse",
                  "account", "role", "project", "dataset", "http_path", "access_token",
                  "service_name", "uri", "driver"):
            if self.params.get(k) not in (None, ""):
                cfg[k] = self.params[k]

        # The Schema setting was ignored too, so the rows went to the table of that
        # name in the connection's default schema.
        schema = str(self.params.get("schema") or "").strip()
        if schema and dialect_name == "bigquery":
            cfg["dataset"] = schema
        elif schema and dialect_name != "mongodb" and "." not in str(target_table):
            target_table = _safe_table(f"{schema}.{target_table}")

        # Default writer: per-dialect basic INSERT (kept simple — production users
        # should swap in COPY or bulk-load paths via dialect.writer hooks).
        _basic_insert(dialect_name, cfg, target_table, cols, rows, **{k: v for k, v in extra.items() if v})

        # Pass through for downstream observability
        return rel

    @staticmethod
    def default_params() -> dict[str, Any]:
        return {"dialect": "", "table": "", "mode": "append"}

    @staticmethod
    def param_schema() -> list[dict]:
        return [
            {"name": "dialect", "type": "string", "label": "Warehouse", "required": True,
             "options": [{"value": d["name"], "label": d["label"]} for d in list_dialects()]},
            {"name": "connection_id", "type": "string", "label": "Connection"},
            {"name": "table", "type": "string", "label": "Target table", "required": True},
            {"name": "schema", "type": "string", "label": "Schema",
             "description": "The dataset, on BigQuery. Empty = the connection's own."},
            {"name": "mode", "type": "select", "label": "Write Mode", "options": ["append", "truncate"],
             "default": "append",
             "description": "truncate deletes the rows already there and adds the new ones in one transaction "
                            "(Snowflake, Redshift, SQL Server, Oracle)."},
            {"name": "pre_sql", "type": "sql", "label": "Pre-Write SQL",
             "description": "One SQL statement, run before the write."},
            {"name": "post_sql", "type": "sql", "label": "Post-Write SQL",
             "description": "One SQL statement, run after the write. If it fails, the run fails."},
        ]


def _safe_table(name: str) -> str:
    """Defence-in-depth identifier guard for the naive-insert path.

    The table name comes from connection config (operator-controlled), but
    we still reject anything that isn't a plain, optionally schema-qualified
    SQL identifier so a crafted name can't break out of the INSERT or trip a
    reserved-word edge. Validation-only (no quoting) so each dialect's
    existing case-folding behaviour is preserved.
    """
    import re as _re
    if not _re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*)*", str(name or "")):
        raise ValueError(f"Refusing unsafe / invalid table identifier: {name!r}")
    return name


def _json_value(value: Any) -> Any:
    """A value as BigQuery's JSON inserts take it: they have no dates, exact
    decimals or bytes, so one such column stopped the write."""
    import base64
    import datetime
    import uuid
    from decimal import Decimal

    if isinstance(value, dict):
        return {k: _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    if isinstance(value, (datetime.date, datetime.time)):  # a datetime is a date
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    return str(value) if isinstance(value, (Decimal, uuid.UUID)) else value


def _basic_insert(dialect_name: str, cfg: dict, table: str, cols: list[str], rows: list[tuple], *,
                  replace: bool = False, pre_sql: str = "", post_sql: str = "") -> int:
    """Naive parameterized INSERT path. Each dialect's native bulk-load is preferred for big writes.

    ``replace`` deletes the rows already there first, in the same transaction
    (only for ``REPLACE_DIALECTS``). ``pre_sql`` and ``post_sql`` run around the
    write, in that transaction where the warehouse has one."""
    if not (rows or replace or pre_sql or post_sql):
        return 0
    if replace and dialect_name not in REPLACE_DIALECTS:
        raise ValueError(f"replacing rows is not available for {dialect_name}")
    placeholders = ", ".join(["?"] * len(cols))
    col_list = ", ".join(f'"{c}"' for c in cols)
    sql = f'INSERT INTO {_safe_table(table)} ({col_list}) VALUES ({placeholders})'

    def write(cur, insert_sql: str) -> None:
        if pre_sql:
            cur.execute(pre_sql)
        if replace:
            cur.execute(f"DELETE FROM {_safe_table(table)}")
        if rows:
            from revoluzen_flow.nodes._zoned_times import time_rows
            cur.executemany(insert_sql, time_rows(cur, dialect_name, _safe_table(table), cols, rows))
        if post_sql:
            cur.execute(post_sql)

    # 2026-11-11: connections open through connections/warehouse_clients.py,
    # as reads, Test connection and browsing do (see jdbc_dialects.py).
    from revoluzen_flow.connections import warehouse_clients as wc

    if dialect_name == "snowflake":
        conn = wc.snowflake_connect(cfg)
        try:
            # Otherwise Snowflake commits every statement by itself.
            conn.autocommit(False)
            write(conn.cursor(), sql.replace("?", "%s"))
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    if dialect_name == "redshift":
        conn = wc.redshift_connect(cfg)
        try:
            write(conn.cursor(), sql.replace("?", "%s"))
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    if dialect_name == "mssql":
        import pyodbc
        driver = cfg.get("driver", "ODBC Driver 18 for SQL Server")
        conn_str = (
            f"DRIVER={{{driver}}};SERVER={cfg['host']},{cfg.get('port', 1433)};"
            f"DATABASE={cfg['database']};UID={cfg['user']};PWD={cfg['password']};"
            f"TrustServerCertificate=yes;"
        )
        conn = pyodbc.connect(conn_str)
        try:
            write(conn.cursor(), sql)
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    if dialect_name == "clickhouse":
        client = wc.clickhouse_client(cfg)
        try:
            if pre_sql:
                client.command(pre_sql)
            if rows:
                client.insert(_safe_table(table), rows, column_names=cols)
            if post_sql:
                client.command(post_sql)
        finally:
            client.close()
        return len(rows)

    if dialect_name == "bigquery":
        client = wc.bigquery_client(cfg)
        project = cfg.get("project") or cfg.get("project_id") or client.project
        table_ref = f"{project}.{cfg.get('dataset')}.{_safe_table(table)}"
        json_rows = [dict(zip(cols, map(_json_value, r))) for r in rows]
        if pre_sql:
            client.query(pre_sql).result()
        errors = client.insert_rows_json(table_ref, json_rows) if json_rows else None
        if errors:
            raise RuntimeError(f"BigQuery insert errors: {errors}")
        if post_sql:
            client.query(post_sql).result()
        return len(rows)

    if dialect_name == "databricks":
        conn = wc.databricks_connect(cfg)
        try:
            write(conn.cursor(), sql)
            return len(rows)
        finally:
            conn.close()

    if dialect_name == "oracle":
        conn = wc.oracle_connect(cfg)
        try:
            placeholders = ", ".join(f":{i+1}" for i in range(len(cols)))
            ora_sql = f'INSERT INTO {_safe_table(table)} ({col_list}) VALUES ({placeholders})'
            write(conn.cursor(), ora_sql)
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    if dialect_name == "mongodb":
        if pre_sql or post_sql:
            raise ValueError("Destination: MongoDB does not run SQL. Clear Pre-SQL and Post-SQL. Nothing was written.")
        import pymongo
        client = pymongo.MongoClient(cfg["uri"])
        try:
            db = client[cfg["database"]]
            coll = db[table]
            docs = [dict(zip(cols, r)) for r in rows]
            coll.insert_many(docs)
            return len(docs)
        finally:
            client.close()

    raise RuntimeError(f"No writer implemented for dialect '{dialect_name}'")
