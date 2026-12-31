"""The Tombstone Column of the Warehouse destination's merge.

The setting was offered but did nothing: a row flagged as deleted was written
like any other (fixed 2026-12-31). A small loader on DuckDB stands in for the
warehouse. PostgreSQL and SQL Server also run when REVOLUZEN_FLOW_TEST_DBS
holds their settings, as in test_merge_some_columns.py.
"""

import datetime
import json
import os
import uuid

import duckdb
import pytest

from revoluzen_flow.engine.bulk_load import registry
from revoluzen_flow.nodes import db_source
from revoluzen_flow.nodes.base import ExecutionContext
from revoluzen_flow.nodes.sinks import WarehouseSinkNode
from revoluzen_flow.sinks.tombstone import is_tombstoned, tombstone_condition

DBS = json.loads(os.environ.get("REVOLUZEN_FLOW_TEST_DBS") or "{}")


def _qualified_table(schema, table):  # what every loader module has
    return f'"{table}"'


class _Connection:
    """DuckDB, taking the %s of the database the test plays."""

    def __init__(self, conn):
        self.conn, self.statements = conn, []

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.statements.append(sql)
        self.conn.execute(sql.replace("%s", "?"), params)

    def commit(self): pass
    def close(self): pass


class _Loader:
    dialect, method = "snowflake", "test"

    def __init__(self):
        self.db = duckdb.connect()
        self.db.execute("CREATE TABLE orders (id INT PRIMARY KEY, name VARCHAR, is_deleted BOOLEAN)")
        self.db.execute("INSERT INTO orders VALUES (1, 'old', false), (2, 'old', false), (9, 'other', false)")
        self.request = None

    def is_available(self):
        return True

    def _connect(self, config):
        return _Connection(self.db)

    def load(self, request):
        self.request = request
        cols = ", ".join(f'"{c}"' for c in request.columns)
        self.db.executemany(f"INSERT OR REPLACE INTO orders ({cols}) VALUES ({', '.join('?' * len(request.columns))})",
                            request.relation.fetchall() or [[None] * 0]) if request.relation.fetchall() else None


@pytest.fixture
def loader(monkeypatch):
    fake = _Loader()
    monkeypatch.setattr(registry, "get", lambda dialect: fake)
    monkeypatch.setattr(db_source, "_get_connection_config", lambda *a, **k: ({}, fake.dialect))
    return fake


def merge(sql, **params):
    ctx = ExecutionContext(duckdb.connect())
    ctx.set_result("in", ctx.conn.sql(sql))
    return WarehouseSinkNode({"_input_step_ids": ["in"], "connection_id": "c", "table": "orders", "mode": "merge",
                              "primary_keys": ["id"], **params}).execute(ctx).fetchall()


INPUT = "SELECT * FROM (VALUES (1, 'new', false), (2, 'gone', true), (3, 'added', NULL)) t(id, name, is_deleted)"


def test_flagged_rows_are_deleted_and_the_others_merged(loader):
    merge(INPUT, tombstone_column="is_deleted")
    assert loader.db.sql("SELECT id, name FROM orders ORDER BY id").fetchall() == [
        (1, "new"), (3, "added"), (9, "other")]


def test_without_the_setting_nothing_is_deleted(loader):
    merge(INPUT)
    assert loader.db.sql("SELECT count(*) FROM orders").fetchall() == [(4,)]


def test_a_flag_skipped_on_the_mapping_tab_still_deletes_but_is_not_written(loader):
    merge(INPUT, tombstone_column="is_deleted", skipped_columns=["is_deleted"])
    assert loader.request.columns == ["id", "name"]
    assert [r[0] for r in loader.db.sql("SELECT id FROM orders ORDER BY id").fetchall()] == [1, 3, 9]


def test_a_renamed_flag_is_followed(loader):
    merge(INPUT.replace("is_deleted", "gone"), tombstone_column="gone", column_mappings={"gone": "is_deleted"})
    assert loader.request.columns == ["id", "name", "is_deleted"]
    assert [r[0] for r in loader.db.sql("SELECT id FROM orders ORDER BY id").fetchall()] == [1, 3, 9]


def test_a_column_that_is_not_there_stops_before_the_write(loader):
    with pytest.raises(ValueError, match="'deleted' is not in this step's input"):
        merge(INPUT, tombstone_column="deleted")
    assert loader.request is None


def test_bigquery_says_that_it_cannot(loader):
    loader.dialect = "bigquery"
    with pytest.raises(ValueError, match="not available for bigquery"):
        merge(INPUT, tombstone_column="is_deleted")
    assert loader.request is None


def test_more_keys_than_one_statement_takes(loader):
    loader.db.execute("INSERT INTO orders SELECT i, 'x', false FROM range(100, 2600) r(i)")
    merge("SELECT i::INT AS id, 'x' AS name, true AS is_deleted FROM range(100, 2600) r(i)", tombstone_column="is_deleted")
    assert loader.db.sql("SELECT count(*) FROM orders").fetchall() == [(3,)]


@pytest.mark.parametrize("kind, values", [
    ("BOOLEAN", [True, False, None]),
    ("INTEGER", [0, 1, 7, None]),
    ("DOUBLE", [0.0, 0.5, None]),
    ("VARCHAR", ["", " ", "false", "F", "No", "n", "0", "true", "1", "2026-12-01", None]),
    ("TIMESTAMP", [datetime.datetime(2026, 12, 1), None]),
])
def test_the_condition_says_what_is_tombstoned_says(kind, values):
    conn = duckdb.connect()
    conn.execute(f"CREATE TABLE t (n INT, d {kind})")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [[i, v] for i, v in enumerate(values)])
    said = [r[0] for r in conn.sql(f"SELECT {tombstone_condition('d', kind)} FROM t ORDER BY n").fetchall()]
    assert said == [is_tombstoned({"d": v}, "d") for v in values]


@pytest.mark.parametrize("engine", ["postgresql", "mssql"])
@pytest.mark.parametrize("key_type", ["INT", "VARCHAR(20)"])
def test_on_a_real_database(engine, key_type, monkeypatch):
    if engine not in DBS:
        pytest.skip(f"no {engine} server given")
    config, table = dict(DBS[engine]), f"tomb_{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(db_source, "_get_connection_config", lambda *a, **k: (dict(config), engine))

    def sql(text):
        conn = WarehouseSinkNode._connect(engine, config)
        try:
            cur = conn.cursor()
            cur.execute(text)
            rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
            conn.commit()
            return rows
        finally:
            conn.close()

    sql(f"CREATE TABLE {table} (id {key_type} NOT NULL PRIMARY KEY, name VARCHAR(20))")
    try:
        sql(f"INSERT INTO {table} VALUES ('1', 'old'), ('2', 'old'), ('9', 'other')")
        merge(INPUT, table=table, schema="dbo" if engine == "mssql" else "public",
              tombstone_column="is_deleted", skipped_columns=["is_deleted"])
        assert [(str(i), n) for i, n in sql(f"SELECT id, name FROM {table} ORDER BY id")] == [
            ("1", "new"), ("3", "added"), ("9", "other")]
    finally:
        sql(f"DROP TABLE {table}")
