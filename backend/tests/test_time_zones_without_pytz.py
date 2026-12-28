"""A database column with a time zone can be copied without pytz.

DuckDB hands a TIMESTAMP WITH TIME ZONE to Python only when pytz is installed.
Nothing declared pytz, so an install without the Snowflake driver, which brings
it, failed at the destination with "Required module 'pytz' failed to import".
Such a column now travels as text with its offset when pytz is missing.

Each test runs a real pipeline in its own process with pytz blocked: DuckDB
remembers an import, so blocking it here would prove nothing once another test
has fetched such a value. Flow looks for pytz itself, so the column travels as
text here with every DuckDB version, also those that no longer need pytz.

The PostgreSQL test needs a server and is skipped without one::

    REVOLUZEN_FLOW_TEST_PG=postgresql://postgres:flowtest@127.0.0.1:55432/flowtest
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
PG_URL = os.environ.get("REVOLUZEN_FLOW_TEST_PG", "")

START = r'''
import json, os, sys
sys.modules["pytz"] = None  # what an install without pytz looks like

import duckdb
try:
    duckdb.connect().sql("SELECT TIMESTAMPTZ '2026-01-01 00:00:00+00:00'").fetchall()
except duckdb.Error as exc:  # DuckDB 2.0.1 and later don't need pytz
    assert "pytz" in str(exc), exc

from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import Step, StepConnection, StepType, Workflow
from revoluzen_flow.nodes import db_source

assert not db_source._has_pytz(), "pytz is not blocked, so this run would prove nothing"

ROOT = sys.argv[1]


def copy(query, table):
    result = WorkflowExecutor(data_dir=ROOT, app_state={"data_dir": ROOT}).execute_workflow(Workflow(
        id="w", name="copy",
        steps=[
            Step(id="read", type=StepType.SOURCE,
                 params={"connector_type": "database", "connection_id": "src", "query": query}),
            Step(id="write", type=StepType.DESTINATION,
                 params={"connector_type": "database", "connection_id": "dst", "table": table, "mode": "create"}),
        ],
        connections=[StepConnection(from_step="read", to_step="write")],
    ), full_run=True)
    assert result.status == "success", {k: v.error for k, v in result.step_results.items()}
'''


def _run(script: str, root: Path, **env: str):
    done = subprocess.run(
        [sys.executable, "-c", START + script, str(root)], capture_output=True, text=True, timeout=120, cwd=root,
        env={**os.environ, "PYTHONPATH": str(BACKEND), "PYTHONIOENCODING": "utf-8",
             "REVOLUZEN_FLOW_DATA_DIR": str(root), **env},
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_column_with_a_time_zone_is_copied_without_pytz(tmp_path):
    """The rows psycopg2 returns for a timestamptz column, written to SQLite."""
    rows = _run(r'''
import sqlite3
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
db = os.path.join(ROOT, "out.db")
sqlite3.connect(db).close()
db_source._get_connection_config = lambda cid, *a, **k: ({}, "postgresql") if cid == "src" else ({"database": db}, "sqlite")
db_source.DbSourceNode._query_postgresql = lambda self, *a, **k: (
    [(1, datetime(2026, 11, 4, 6, 30, tzinfo=IST)), (2, None)], ["id", "seen"])
copy("SELECT id, seen FROM visits", "visits")
print(json.dumps(sqlite3.connect(db).execute("SELECT id, seen FROM visits ORDER BY id").fetchall()))
''', tmp_path)
    assert rows == [[1, "2026-11-04 01:00:00+00:00"], [2, None]]


@pytest.mark.external
@pytest.mark.skipif(not PG_URL, reason="set REVOLUZEN_FLOW_TEST_PG to a reachable PostgreSQL")
def test_a_postgresql_timestamptz_is_the_same_moment_after_a_copy_without_pytz(tmp_path):
    rows = _run(r'''
import uuid
from urllib.parse import unquote, urlparse
import psycopg2

url = urlparse(os.environ["REVOLUZEN_FLOW_TEST_PG"])
config = {"host": url.hostname, "port": url.port or 5432, "database": url.path.lstrip("/"),
          "user": unquote(url.username or ""), "password": unquote(url.password or "")}
db_source._get_connection_config = lambda *a, **k: (dict(config), "postgresql")
src, dst = (f"tz_{name}_{uuid.uuid4().hex[:8]}" for name in ("src", "dst"))
conn = psycopg2.connect(os.environ["REVOLUZEN_FLOW_TEST_PG"])
conn.autocommit = True
cur = conn.cursor()
try:
    cur.execute(f"CREATE TABLE {src} (id int, seen timestamptz, clock timetz)")
    cur.execute(f"INSERT INTO {src} VALUES (1, '2026-11-04 06:30+05:30', '06:30+05:30'), "
                f"(2, '2026-07-04 06:30:00.25-04', '23:00-04'), (3, NULL, NULL)")
    copy(f"SELECT * FROM {src}", dst)
    cur.execute(f"SELECT s.id, d.seen::timestamptz = s.seen, d.clock::timetz = s.clock "
                f"FROM {src} s JOIN {dst} d USING (id) ORDER BY 1")
    print(json.dumps(cur.fetchall()))
finally:
    cur.execute(f"DROP TABLE IF EXISTS {src}, {dst}")
    conn.close()
''', tmp_path)
    assert rows == [[1, True, True], [2, True, True], [3, None, None]]