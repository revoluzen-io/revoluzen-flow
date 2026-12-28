"""Writing to a PostgreSQL table with a user who may not create tables.

PostgreSQL checks the right to create before it looks whether the table is
there, so even CREATE TABLE IF NOT EXISTS fails for such a user.

Skipped unless REVOLUZEN_FLOW_PG_DSN is set (a superuser, PostgreSQL 15 or newer), e.g.
    host=127.0.0.1 port=5432 user=postgres password=... dbname=postgres
"""
from __future__ import annotations

import os
import secrets
from types import SimpleNamespace

import pytest

DSN = os.environ.get("REVOLUZEN_FLOW_PG_DSN", "").strip()
psycopg2 = pytest.importorskip("psycopg2") if DSN else None
pytestmark = pytest.mark.skipif(not DSN, reason="REVOLUZEN_FLOW_PG_DSN not set")

from revoluzen_flow.engine.executor import WorkflowExecutor  # noqa: E402
from revoluzen_flow.ir.schema import Workflow  # noqa: E402

# Names of its own, so two test runs can share a server.
RUN = secrets.token_hex(4)
WRITER, TABLE = f"rf_append_writer_{RUN}", f"rf_append_orders_{RUN}"
NEW = "SELECT 2 AS id, 'new' AS name UNION ALL SELECT 3, 'new'"


@pytest.fixture
def server():
    """A table with rows 1 and 2, and a user who may only read it and add to it."""
    conn = psycopg2.connect(DSN)
    conn.autocommit = True
    if conn.server_version < 150000:
        conn.close()
        pytest.skip("before PostgreSQL 15 everyone may create tables in public")
    password = secrets.token_hex(12)
    with conn.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {TABLE}")
        cur.execute(f"CREATE TABLE {TABLE} (id int PRIMARY KEY, name text)")
        cur.execute(f"INSERT INTO {TABLE} VALUES (1, 'old')")
        cur.execute(f"CREATE ROLE {WRITER} LOGIN PASSWORD '{password}'")
        cur.execute(f"GRANT SELECT, INSERT ON {TABLE} TO {WRITER}")
    yield SimpleNamespace(conn=conn, password=password)
    with conn.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {TABLE}")
        cur.execute(f"DROP ROLE {WRITER}")
    conn.close()


@pytest.fixture
def write(server, tmp_path, monkeypatch):
    """Run a pipeline that writes the rows of ``NEW`` through one step."""
    from revoluzen_flow.main import app_state

    monkeypatch.setenv("REVOLUZEN_FLOW_EXEC_PROVIDER", "off")
    kv = dict(part.split("=", 1) for part in DSN.split())

    def saved(user, password):
        return SimpleNamespace(
            type="postgresql", credential_id=None, workspace_id="default", id="c", name="pg",
            config={"host": kv["host"], "port": int(kv["port"]), "database": kv["dbname"],
                    "user": user, "password": password})

    known = {"writer": saved(WRITER, server.password), "owner": saved(kv["user"], kv.get("password", ""))}
    monkeypatch.setitem(app_state, "connection_store",
                        SimpleNamespace(get=lambda cid, workspace_id=None: known.get(cid)))
    monkeypatch.setitem(app_state, "credential_store", None)

    def go(step, mode="append", as_user="writer", rows=NEW, **more):
        if step == "db_sink":
            params = {"connection_id": as_user, "table": TABLE, "mode": mode, "merge_on": ["id"], **more}
        else:
            params = {"sink_connection_id": as_user, "sink_table": TABLE, "key_columns": ["id"],
                      "enable_staging": step == "copy_data_staged",
                      "write_behavior": "upsert" if mode == "merge" else "append",
                      "table_action": {"truncate": "truncate", "create": "recreate"}.get(mode, "none"), **more}
        wf = Workflow.model_validate({"id": "pg-append", "name": "Append", "steps": [
            {"id": "read", "type": "db_source", "label": "Read", "params": {
                "connection_id": as_user, "source_mode": "query", "query": rows}},
            {"id": "write", "type": "db_sink" if step == "db_sink" else "copy_data", "label": "Write",
             "params": params},
        ], "connections": [{"from_step": "read", "to_step": "write"}]})
        return WorkflowExecutor(data_dir=str(tmp_path), app_state=app_state).execute_workflow(wf, full_run=True)

    return go


def _run_sql(server, sql):
    with server.conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall() if cur.description else None


def _held(server):
    return _run_sql(server, f"SELECT id, name FROM {TABLE} ORDER BY id")


STEPS = ["db_sink", "copy_data", "copy_data_staged"]
AFTER_APPEND = [(1, "old"), (2, "new"), (3, "new")]


@pytest.mark.parametrize("step", STEPS)
def test_append_needs_only_select_and_insert(write, server, step):
    result = write(step)
    assert result.status == "success", result.step_results
    assert _held(server) == AFTER_APPEND


def test_append_with_the_schema_named(write, server):
    result = write("db_sink", schema="public")
    assert result.status == "success", result.step_results
    assert _held(server) == AFTER_APPEND


@pytest.mark.parametrize("step", STEPS)
def test_merge_needs_no_right_to_create(write, server, step):
    _run_sql(server, f"GRANT UPDATE, DELETE ON {TABLE} TO {WRITER}")
    result = write(step, "merge", rows="SELECT 1 AS id, 'new' AS name UNION ALL SELECT 2, 'new'")
    assert result.status == "success", result.step_results
    assert _held(server) == [(1, "new"), (2, "new")]


@pytest.mark.parametrize("step", STEPS)
def test_truncate_needs_no_right_to_create(write, server, step):
    _run_sql(server, f"GRANT DELETE, TRUNCATE ON {TABLE} TO {WRITER}")
    result = write(step, "truncate")
    assert result.status == "success", result.step_results
    assert _held(server) == [(2, "new"), (3, "new")]


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("mode", ["append", "merge", "create"])
def test_a_user_who_may_create_still_gets_a_missing_table(write, server, step, mode):
    _run_sql(server, f"DROP TABLE {TABLE}")
    result = write(step, mode, as_user="owner")
    assert result.status == "success", result.step_results
    assert _held(server) == [(2, "new"), (3, "new")]


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("mode", ["append", "merge"])
def test_a_missing_table_that_may_not_be_made_is_named(write, server, step, mode):
    _run_sql(server, f"DROP TABLE {TABLE}")
    result = write(step, mode)
    assert result.status == "error"
    said = str(result.step_results)
    assert TABLE in said and "does not exist, and this database user may not create it" in said, said
    assert "permission denied for schema public" in said
