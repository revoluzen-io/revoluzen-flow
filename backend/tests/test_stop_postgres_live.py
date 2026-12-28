"""Stop and the time limit end a read that a real PostgreSQL is working on.

Skipped unless REVOLUZEN_FLOW_PG_DSN is set, e.g.
    host=127.0.0.1 port=5432 user=postgres password=... dbname=postgres
"""
from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import pytest

DSN = os.environ.get("REVOLUZEN_FLOW_PG_DSN", "").strip()
psycopg2 = pytest.importorskip("psycopg2") if DSN else None
pytestmark = pytest.mark.skipif(not DSN, reason="REVOLUZEN_FLOW_PG_DSN not set")

from revoluzen_flow.engine.cancellation import cancel_run  # noqa: E402
from revoluzen_flow.engine.executor import WorkflowExecutor  # noqa: E402
from revoluzen_flow.ir.schema import Workflow  # noqa: E402


@pytest.fixture
def server():
    conn = psycopg2.connect(DSN)
    conn.autocommit = True
    yield conn
    conn.close()


def _sleeping(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_stat_activity WHERE state = 'active' AND wait_event = 'PgSleep'")
        return cur.fetchone()[0]


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run a pipeline whose one step keeps the server busy for 40 seconds."""
    from revoluzen_flow.main import app_state
    kv = dict(part.split("=", 1) for part in DSN.split())
    saved = SimpleNamespace(
        type="postgresql", credential_id=None, workspace_id="default", id="c1", name="pg",
        config={"host": kv["host"], "port": int(kv["port"]), "database": kv["dbname"],
                "user": kv["user"], "password": kv["password"]})
    monkeypatch.setitem(app_state, "connection_store", SimpleNamespace(get=lambda cid, workspace_id=None: saved))
    monkeypatch.setitem(app_state, "credential_store", None)
    wf = Workflow.model_validate({"id": "pg-slow", "name": "Slow read", "steps": [
        {"id": "read", "type": "db_source", "label": "Read", "params": {
            "connection_id": "c1", "source_mode": "query",
            "query": "SELECT 1 AS id FROM (SELECT pg_sleep(40)) z"}}]})

    def go(run_id, **kw):
        started = time.time()
        result = WorkflowExecutor(data_dir=str(tmp_path), app_state=app_state).execute_workflow(
            wf, full_run=True, run_id=run_id, **kw)
        return result, time.time() - started

    return go


def test_stop_ends_the_query_on_the_server(run, server):
    asleep = []

    def stop():
        deadline = time.time() + 20
        while time.time() < deadline and not _sleeping(server):
            time.sleep(0.1)
        asleep.append(_sleeping(server))
        cancel_run("pg-stop", "Stopped by Test User")

    threading.Thread(target=stop, daemon=True).start()
    result, took = run("pg-stop")
    assert asleep == [1], result.step_results
    assert result.status == "cancelled" and took < 25
    assert result.stop_message == "Stopped by Test User while “Read” was running."
    time.sleep(0.5)
    assert _sleeping(server) == 0


def test_the_time_limit_ends_the_query_on_the_server(run, server):
    result, took = run("pg-limit", time_limit_seconds=2)
    assert (result.status, result.stopped_by_time_limit) == ("error", True), result.step_results
    assert took < 25
    time.sleep(0.5)
    assert _sleeping(server) == 0
