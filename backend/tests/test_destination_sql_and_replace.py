"""Database destinations: Pre/Post-Write SQL, and write modes on a warehouse.

Until 2026-12-23 the form offered Pre-SQL and Post-SQL but no run used them, so
a DELETE meant to clear the rows about to be written again left them there
twice. A Snowflake, BigQuery, Redshift, Databricks, ClickHouse or Oracle
connection ignored the write mode, the Schema and the Column Mapping, and always
added its rows. A database step saved with `write_mode` and `table_name`, the names
the assistant used, dropped and recreated a table called output_table.

The warehouses are stand-ins. The SQL ones run on SQLite, so the tests see the
rows that a run leaves behind.
"""

from __future__ import annotations

import json
import sqlite3
import types

import duckdb
import pytest

from revoluzen_flow.connections import warehouse_clients as wc
from revoluzen_flow.connectors import jdbc
from revoluzen_flow.nodes import db_source
from revoluzen_flow.nodes.activities import DbSinkNode
from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.nodes.generic import GenericDestinationNode

OLD = [(1, "old"), (2, "keep")]


def _run(node, sql, **params):
    ctx = ExecutionContext(conn=duckdb.connect(), full_run=True)
    ctx.set_result("a", ctx.conn.sql(sql))
    node({"_input_step_ids": ["a"], "connection_id": "c", "table": "t", **params}).execute(ctx)
    return ctx


def _rows(path, table="t"):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT id, v FROM {table} ORDER BY id, v").fetchall()
    finally:
        conn.close()


def _database(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER, v TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", OLD)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = _database(tmp_path / "t.db")
    monkeypatch.setattr(db_source, "_get_connection_config", lambda *a, **k: ({"database": str(path)}, "sqlite"))
    return path


# ── Pre-Write and Post-Write SQL ────────────────────────────────────────────
def test_pre_and_post_sql_run_around_the_write(db):
    _run(DbSinkNode, "SELECT 1 AS id, 'new' AS v", mode="append",
         pre_sql="DELETE FROM t WHERE id = 1;", post_sql="UPDATE t SET v = v || '!' WHERE id = 1")
    assert _rows(db) == [(1, "new!"), (2, "keep")]


def test_running_twice_leaves_the_same_rows(db):
    for _ in range(2):
        _run(DbSinkNode, "SELECT 1 AS id, 'new' AS v", mode="append", pre_sql="DELETE FROM t WHERE id = 1")
    assert _rows(db) == [(1, "new"), (2, "keep")]


@pytest.mark.parametrize("params", [
    {"post_sql": "DELETE FROM no_such_table"},
    {"pre_sql": "DELETE FROM t", "sql": "SELECT 1 AS id, 'x' AS no_such_column"},
])
def test_a_failure_puts_back_what_pre_sql_deleted(db, params):
    params = {"pre_sql": "DELETE FROM t", "sql": "SELECT 9 AS id, 'new' AS v", **params}
    with pytest.raises(sqlite3.OperationalError):
        _run(DbSinkNode, params.pop("sql"), mode="append", **params)
    assert _rows(db) == OLD


@pytest.mark.parametrize("field", ["pre_sql", "post_sql"])
def test_two_statements_are_refused_before_anything_is_written(db, field):
    with pytest.raises(ValueError, match="one statement"):
        _run(DbSinkNode, "SELECT 9 AS id, 'new' AS v", mode="append", **{field: "DELETE FROM t; DROP TABLE t"})
    assert _rows(db) == OLD


def test_pre_and_post_sql_run_without_a_connection():
    ctx = _run(DbSinkNode, "SELECT 1 AS id", connection_id="", mode="append",
               pre_sql="CREATE TABLE seen (n INTEGER)", post_sql="INSERT INTO seen SELECT count(*) FROM t")
    assert ctx.conn.execute("SELECT n FROM seen").fetchall() == [(1,)]


def test_no_destination_step_runs_in_a_preview():
    """Pre-SQL is often a DELETE. The executor skips every step with this label."""
    from revoluzen_flow.ir.node_metadata import side_effect_class_for

    assert all(side_effect_class_for(kind) for kind in ("db_sink", "destination", "jdbc_sink"))


# ── Warehouses ──────────────────────────────────────────────────────────────
class _Warehouse:
    """A warehouse driver's connection, on SQLite."""

    def __init__(self, path, schemas, log):
        self.conn, self.log = sqlite3.connect(path), log
        for name, file in schemas.items():
            self.conn.execute(f"ATTACH '{file}' AS {name}")

    def cursor(self):
        cur = self.conn.cursor()

        def execute(sql):
            self.log.append(sql)
            cur.execute(sql)

        def executemany(sql, rows):
            self.log.append(sql)
            cur.executemany(sql.replace("%s", "?"), rows)

        return types.SimpleNamespace(execute=execute, executemany=executemany, rowcount=-1)

    def autocommit(self, on):
        self.log.append(f"autocommit {on}")

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    main, other = _database(tmp_path / "main.db"), _database(tmp_path / "other.db")
    log = []

    def use(kind, **config):
        monkeypatch.setattr(jdbc, "_get_connection_config", lambda cid: (config, kind))

    for name in ("snowflake_connect", "redshift_connect", "databricks_connect", "oracle_connect"):
        monkeypatch.setattr(wc, name, lambda cfg, **k: _Warehouse(main, {"sales": other}, log))
    return types.SimpleNamespace(use=use, main=main, other=other, log=log)


def _write(sql="SELECT 9 AS id, 'new' AS v", **params):
    return _run(GenericDestinationNode, sql, connector_type="database", **params)


REPLACES = ["snowflake", "redshift", "oracle"]


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
@pytest.mark.parametrize("kind", REPLACES)
def test_truncate_replaces_the_rows(warehouse, kind):
    warehouse.use(kind)
    for _ in range(2):
        _write(mode="truncate")
    assert _rows(warehouse.main) == [(9, "new")]


@pytest.mark.parametrize("kind", REPLACES)
def test_truncate_with_no_rows_empties_the_table(warehouse, kind):
    warehouse.use(kind)
    _write("SELECT 1 AS id, 'x' AS v WHERE false", mode="truncate")
    assert _rows(warehouse.main) == []


@pytest.mark.parametrize("kind", REPLACES)
def test_a_failed_truncate_keeps_the_old_rows(warehouse, kind):
    warehouse.use(kind)
    with pytest.raises(sqlite3.OperationalError):
        _write("SELECT 1 AS id, 'x' AS no_such_column", mode="truncate")
    assert _rows(warehouse.main) == OLD


def test_snowflake_does_not_commit_each_statement_alone(warehouse):
    warehouse.use("snowflake")
    _write(mode="truncate")
    assert warehouse.log[0] == "autocommit False"


@pytest.mark.parametrize("kind", ["snowflake", "bigquery", "redshift", "databricks", "clickhouse", "oracle"])
@pytest.mark.parametrize("mode", ["create", "merge", "apply_changes", "truncate"])
def test_a_mode_the_warehouse_does_not_have_is_refused(warehouse, kind, mode):
    if mode == "truncate" and kind in REPLACES:
        pytest.skip("available")
    warehouse.use(kind)
    with pytest.raises(ValueError, match="nothing was written"):
        _write(mode=mode, merge_on=["id"], pre_sql="DELETE FROM t")
    assert _rows(warehouse.main) == OLD and not warehouse.log


@pytest.mark.parametrize("params", [{}, {"mode": "append"}, {"write_mode": "append"}])
def test_append_and_a_step_without_a_mode_still_add_rows(warehouse, params):
    warehouse.use("snowflake")
    _write(**params)
    assert _rows(warehouse.main) == [*OLD, (9, "new")]


def test_the_schema_setting_picks_the_table(warehouse):
    """Ignored, Truncate would empty the table of that name in the default schema."""
    warehouse.use("snowflake")
    _write(mode="truncate", schema="sales")
    assert _rows(warehouse.main) == OLD
    assert _rows(warehouse.other) == [(9, "new")]


@pytest.mark.parametrize("params", [{"table": "t; DROP TABLE t"}, {"schema": "sales.t; --"}])
def test_an_unsafe_name_is_refused_before_the_delete(warehouse, params):
    warehouse.use("snowflake")
    with pytest.raises(ValueError, match="invalid table identifier"):
        _write(mode="truncate", **params)
    assert not warehouse.log


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
@pytest.mark.parametrize("kind", [*REPLACES, "databricks"])
def test_pre_and_post_sql_run_on_a_warehouse(warehouse, kind):
    warehouse.use(kind)
    _write(pre_sql="DELETE FROM t WHERE id = 1;", post_sql="UPDATE t SET v = 'done' WHERE id = 9")
    if kind == "databricks":  # every statement commits by itself there; SQLite's does not
        assert [s.split()[0] for s in warehouse.log] == ["DELETE", "INSERT", "UPDATE"]
    else:
        assert _rows(warehouse.main) == [(2, "keep"), (9, "done")]


def test_pre_and_post_sql_run_when_there_are_no_rows(warehouse):
    warehouse.use("snowflake")
    _write("SELECT 1 AS id, 'x' AS v WHERE false", pre_sql="DELETE FROM t WHERE id = 1")
    assert _rows(warehouse.main) == [(2, "keep")]


def test_a_failed_post_sql_undoes_the_write(warehouse):
    warehouse.use("redshift")
    with pytest.raises(sqlite3.OperationalError):
        _write(pre_sql="DELETE FROM t", post_sql="DELETE FROM no_such_table")
    assert _rows(warehouse.main) == OLD


def test_clickhouse_and_bigquery_run_the_sql_in_order(monkeypatch):
    log = []
    click = types.SimpleNamespace(
        command=log.append, close=lambda: None,
        insert=lambda table, rows, column_names: log.append(f"insert {table}"))
    big = types.SimpleNamespace(
        project="p", query=lambda sql: types.SimpleNamespace(result=lambda: log.append(sql)),
        insert_rows_json=lambda table, rows: log.append(f"insert {table}"))
    monkeypatch.setattr(wc, "clickhouse_client", lambda cfg: click)
    monkeypatch.setattr(wc, "bigquery_client", lambda cfg: big)
    for kind, target in (("clickhouse", "sales.t"), ("bigquery", "p.sales.t")):
        log.clear()
        monkeypatch.setattr(jdbc, "_get_connection_config", lambda cid, kind=kind: ({"dataset": "main"}, kind))
        _write(schema="sales", pre_sql="SELECT 1", post_sql="SELECT 2")
        assert log == ["SELECT 1", f"insert {target}", "SELECT 2"]


def test_a_warehouse_applies_the_column_mapping(warehouse):
    """Renamed and skipped columns were written as they came."""
    warehouse.use("snowflake")
    _write("SELECT 9 AS customer_id, 'new' AS v, 'secret' AS note", mode="truncate",
           column_mappings={"customer_id": "id"}, skipped_columns=["NOTE"])
    assert _rows(warehouse.main) == [(9, "new")]


def test_skipping_every_column_is_refused_before_the_delete(warehouse):
    warehouse.use("snowflake")
    with pytest.raises(ValueError, match="skipped every source column"):
        _write(mode="truncate", skipped_columns=["id", "v"])
    assert not warehouse.log


# ── The names that older and assistant-built steps are saved with ───────────
NEW = (9, "new")


@pytest.mark.parametrize("params, rows", [
    ({"write_mode": "append"}, [*OLD, NEW]),
    ({"write_mode": "Truncate_Load"}, [NEW]),
    ({"write_mode": "overwrite"}, [NEW]),
    ({"write_mode": "replace"}, [NEW]),
    ({"write_mode": "upsert", "merge_on": ["id"]}, [*OLD, NEW]),
    ({"write_mode": "overwrite", "mode": "append"}, [*OLD, NEW]),  # the form shows `mode` first
    ({}, [NEW]),
])
def test_a_step_runs_the_write_mode_its_form_shows(db, params, rows):
    _run(DbSinkNode, "SELECT 9 AS id, 'new' AS v", **params)
    assert _rows(db) == rows


@pytest.mark.parametrize("params, message", [
    ({"write_mode": "merge"}, "merge_on"),
    ({"write_mode": "no_such_mode"}, "unknown write mode"),
])
def test_an_older_mode_that_cannot_run_leaves_the_table_alone(db, params, message):
    with pytest.raises(ValueError, match=message):
        _run(DbSinkNode, "SELECT 9 AS id, 'new' AS v", **params)
    assert _rows(db) == OLD


def test_an_unknown_mode_is_refused_without_a_connection():
    with pytest.raises(ValueError, match="unknown write mode"):
        _run(DbSinkNode, "SELECT 1 AS id", connection_id="", mode="no_such_mode")


def test_table_name_is_the_table(db):
    _run(DbSinkNode, "SELECT 9 AS id, 'new' AS v", table="", table_name="t", write_mode="append")
    assert _rows(db) == [*OLD, NEW]
    with pytest.raises(ValueError, match="not a valid table name"):
        _run(DbSinkNode, "SELECT 9 AS id", table="")


@pytest.mark.parametrize("saved, rows", [("truncate_load", [NEW]), ("append", [*OLD, NEW])])
def test_older_mode_names_work_on_a_warehouse(warehouse, saved, rows):
    warehouse.use("snowflake")
    _write(write_mode=saved)
    assert _rows(warehouse.main) == rows


def test_the_preview_names_the_table_and_mode_the_run_uses():
    message = DbSinkNode.preview_message
    assert message({"table_name": "t", "write_mode": "truncate_load"}, 2) == "would write 2 rows to t (mode=truncate)"
    assert message({"table": "t"}, 1) == "would write 1 row to t (mode=create)"


def test_the_assistant_is_told_the_names_the_step_reads():
    from revoluzen_flow.ai.embedded import _fill_db_sink
    from revoluzen_flow.planner import ai_client

    known = set(DbSinkNode.default_params())
    assert set(_fill_db_sink([])["params"]) <= known
    prompt = open(ai_client.__file__, encoding="utf-8").read()
    line = next(row for row in prompt.splitlines() if row.startswith("- db_sink: "))
    assert set(json.loads(line.removeprefix("- db_sink: "))) <= known
