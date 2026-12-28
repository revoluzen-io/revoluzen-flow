"""Incremental reads on real PostgreSQL, MySQL and SQL Server.

Set INCREMENTAL_PG, INCREMENTAL_MYSQL or INCREMENTAL_MSSQL to the connection
settings as JSON (host, port, database, user, password). The tables orders and
orders_copy of that database are dropped, so use an empty one.
"""
import json
import os

import pytest

from revoluzen_flow.connections.models import Connection
from revoluzen_flow.engine import sync_state_store as cursor_store
from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import Step, StepConnection, StepType, Workflow

_ENV = {"postgresql": "INCREMENTAL_PG", "mysql": "INCREMENTAL_MYSQL", "mssql": "INCREMENTAL_MSSQL"}
CASES = [("postgresql", "TIMESTAMP"), ("postgresql", "TIMESTAMPTZ"), ("mysql", "DATETIME"), ("mysql", "DATETIME(6)"),
         ("mysql", "TIMESTAMP(6)"), ("mssql", "DATETIME"), ("mssql", "DATETIME2"), ("mssql", "DATETIMEOFFSET")]


class _Db:
    def __init__(self, kind, column, config, root):
        self.kind, self.column, self.config, self.root = kind, column, config, root

    def connect(self):
        c = self.config
        if self.kind == "postgresql":
            import psycopg2
            return psycopg2.connect(host=c["host"], port=c["port"], dbname=c["database"], user=c["user"],
                                    password=c["password"])
        if self.kind == "mysql":
            import pymysql
            return pymysql.connect(host=c["host"], port=int(c["port"]), database=c["database"], user=c["user"],
                                   password=c["password"])
        import pyodbc

        from revoluzen_flow.connections.mssql_odbc import build_mssql_odbc_conn_str
        return pyodbc.connect(build_mssql_odbc_conn_str({**c, "trust_server_certificate": True}, pyodbc))

    def run(self, *statements):
        conn = self.connect()
        try:
            cur = conn.cursor()
            for s in statements:
                cur.execute(s)
            conn.commit()
        finally:
            conn.close()

    def rows(self, sql):
        conn = self.connect()
        try:
            cur = conn.cursor()
            cur.execute(sql)
            return [tuple(r) for r in cur.fetchall()]
        finally:
            conn.close()


@pytest.fixture(params=CASES, ids=lambda c: "-".join(c))
def shop(request, tmp_path, connection_store, _revoluzen_flow_test_db, monkeypatch):
    kind, column = request.param
    raw = os.environ.get(_ENV[kind])
    if not raw:
        pytest.skip(f"set {_ENV[kind]} to run on {kind}")
    from revoluzen_flow.main import app_state

    config = json.loads(raw)
    monkeypatch.setitem(app_state, "connection_store", connection_store)
    monkeypatch.setitem(app_state, "credential_store", None)
    monkeypatch.setattr(cursor_store.sync_state_store, "_db", _revoluzen_flow_test_db)
    connection_store.create(Connection(id="db", name="db", type=kind, workspace_id="default", config={
        **config, "username": config["user"], "ssl": "false", "trust_server_certificate": True}))
    db = _Db(kind, column, config, tmp_path)
    db.run("DROP TABLE IF EXISTS orders", "DROP TABLE IF EXISTS orders_copy",
           f"CREATE TABLE orders (id INT NOT NULL PRIMARY KEY, amount INT, updated_at {column})",
           f"CREATE TABLE orders_copy (id INT NOT NULL PRIMARY KEY, amount INT, updated_at {column})")
    return db


def run(db, **source):
    steps = [Step(id="src", type=StepType.DB_SOURCE, params={
                 "connection_id": "db", "source_mode": "table", "table": "orders",
                 "sync_mode": "incremental", "watermark_column": "updated_at", **source}),
             Step(id="out", type=StepType.DB_SINK, params={
                 "connection_id": "db", "table": "orders_copy", "mode": "append"})]
    wf = Workflow(id="wf-inc", name="Orders copy", steps=steps,
                  connections=[StepConnection(from_step="src", to_step="out")])
    out = WorkflowExecutor(data_dir=str(db.root), app_state={"data_dir": str(db.root)}).execute_workflow(
        wf, full_run=True)
    assert out.status == "success", " ".join(str(r.error) for r in out.step_results.values() if r.error)
    return out.step_results["src"].row_count


def copied(db):
    return [r[0] for r in db.rows("SELECT id FROM orders_copy ORDER BY id")]


def test_each_run_copies_only_the_new_rows(shop):
    """Append with a key: a row that is read twice stops the run."""
    shop.run("INSERT INTO orders VALUES (1, 10, '2026-12-26T09:58:00')",
             "INSERT INTO orders VALUES (2, 20, '2026-12-26T10:00:00.123')")
    assert run(shop) == 2
    assert run(shop) == 0, "the last row is not read again"
    shop.run("INSERT INTO orders VALUES (3, 30, '2026-12-26T10:05:00')")
    assert run(shop) == 1 and copied(shop) == [1, 2, 3]


def test_a_day_that_can_be_read_as_a_month_and_finer_decimals(shop):
    """5 December: a login whose language puts the day first reads 12 May."""
    fine = ".1234567" if shop.column in ("DATETIME2", "DATETIMEOFFSET") else ".123"
    shop.run(f"INSERT INTO orders VALUES (1, 1, '2026-12-05T10:00:00{fine}')",
             "INSERT INTO orders VALUES (2, 2, '2026-07-01T10:00:00')")
    assert run(shop) == 2 and run(shop) == 0
    shop.run("INSERT INTO orders VALUES (3, 3, '2026-12-05T10:00:01')")
    assert run(shop) == 1 and copied(shop) == [1, 2, 3]


def test_the_latest_moment_counts_and_not_the_latest_clock(shop):
    if shop.column != "DATETIMEOFFSET":
        pytest.skip("only this type keeps each row's own offset")
    shop.run("INSERT INTO orders VALUES (1, 1, '2026-12-05T10:00:00+00:00')",
             "INSERT INTO orders VALUES (2, 2, '2026-12-05T12:00:00+05:00')")  # 07:00 in UTC
    assert run(shop) == 2 and run(shop) == 0