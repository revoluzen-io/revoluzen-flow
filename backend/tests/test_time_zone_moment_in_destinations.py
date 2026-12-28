"""A copied `timestamptz` is the same moment, whatever time zone the Flow server is in.

DuckDB hands a TIMESTAMP WITH TIME ZONE to Python in the server's own time zone,
and PyMySQL and pyodbc then drop the offset. So MySQL and SQL Server were given
the server's local time: the same pipeline stored 06:30 in Kolkata and 20:00 the
day before in New York. The last day of year 9999, which many systems use for
"no end date", stopped the run on a server east of UTC.

Each pipeline runs in its own process with TZ set, once as a server in New York
and once as one in Kolkata.

The database tests need servers and are skipped without them::

    REVOLUZEN_FLOW_TEST_PG=postgresql://postgres:flowtest@127.0.0.1:55432/flowtest
    REVOLUZEN_FLOW_TEST_MYSQL=mysql://root:flowtest@127.0.0.1:53306/flowtest
    REVOLUZEN_FLOW_TEST_MSSQL=mssql://sa:FlowTest!2026x@127.0.0.1:51433/master
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
SERVERS = {
    "mysql": os.environ.get("REVOLUZEN_FLOW_TEST_MYSQL", ""),
    "mssql": os.environ.get("REVOLUZEN_FLOW_TEST_MSSQL", ""),
    "postgresql": os.environ.get("REVOLUZEN_FLOW_TEST_PG", ""),
}
ZONES = ("America/New_York", "Asia/Kolkata")

START = r'''
import json, os, sys, uuid
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse

import duckdb
zone = duckdb.connect().sql("SELECT current_setting('TimeZone')").fetchall()[0][0]
assert {"Asia/Calcutta": "Asia/Kolkata"}.get(zone, zone) == os.environ["TZ"], f"DuckDB is in {zone}"

from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import Step, StepConnection, StepType, Workflow
from revoluzen_flow.nodes import db_source

ROOT = sys.argv[1]


def config(url):
    u = urlparse(url)
    return {"host": u.hostname, "port": u.port, "database": u.path.lstrip("/"),
            "user": unquote(u.username or ""), "password": unquote(u.password or "")}


def run(steps):
    result = WorkflowExecutor(data_dir=ROOT, app_state={"data_dir": ROOT}).execute_workflow(Workflow(
        id="w", name="copy", steps=steps,
        connections=[StepConnection(from_step=a.id, to_step=b.id) for a, b in zip(steps, steps[1:])],
    ), full_run=True)
    assert result.status == "success", {k: v.error for k, v in result.step_results.items()}


def copy(query, table, mode, **params):
    run([Step(id="read", type=StepType.SOURCE,
              params={"connector_type": "database", "connection_id": "src", "query": query}),
         Step(id="write", type=StepType.DESTINATION,
              params={"connector_type": "database", "connection_id": "dst", "table": table, "mode": mode, **params})])
'''

DATABASES = START + r'''
import psycopg2

ENGINE, DST_URL, SESSION = sys.argv[2], sys.argv[3], sys.argv[4]
SRC, DST = config(os.environ["REVOLUZEN_FLOW_TEST_PG"]), config(DST_URL)
db_source._get_connection_config = lambda cid, *a, **k: (dict(SRC), "postgresql") if cid == "src" else (dict(DST), ENGINE)

if ENGINE == "mysql":
    import pymysql
    if "old" in SESSION:  # MySQL before 8.0.19 and MariaDB take no offset in a date
        from revoluzen_flow.nodes import _zoned_times
        _zoned_times._takes_offsets = lambda version: False
        SESSION = SESSION.split()[0]
    if SESSION:  # a MySQL server that is not in UTC
        connect = pymysql.connect
        pymysql.connect = lambda *a, **k: connect(*a, **{**k, "init_command": f"SET time_zone = '{SESSION}'"})
    open_dst = lambda: pymysql.connect(**{**DST, "port": int(DST["port"])})
elif ENGINE == "mssql":
    import pyodbc
    from revoluzen_flow.connections.mssql_odbc import build_mssql_odbc_conn_str
    open_dst = lambda: pyodbc.connect(build_mssql_odbc_conn_str(DST, pyodbc))
else:
    open_dst = lambda: psycopg2.connect(DST_URL)

src, dst = (f"tzm_{n}_{uuid.uuid4().hex[:8]}" for n in ("src", "dst"))
pg = psycopg2.connect(os.environ["REVOLUZEN_FLOW_TEST_PG"])
pg.autocommit = True
cur = pg.cursor()


def target(sql):
    conn = open_dst()
    try:
        c = conn.cursor()
        c.execute(sql)
        rows = [list(map(lambda v: v if v is None else str(v), r)) for r in c.fetchall()] if c.description else None
        conn.commit()
        return rows
    finally:
        conn.close()


def moments(column="seen"):
    """What the table holds, as the database itself reads it in UTC."""
    shown = {
        "mysql": f"DATE_FORMAT({column}, '%Y-%m-%d %H:%i:%s')",
        "mssql": f"CONVERT(varchar(19), CAST(SWITCHOFFSET(CAST({column} AS datetimeoffset), 0) AS datetime2), 120)",
        "postgresql": f"to_char({column} AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')",
    }[ENGINE]
    return [r[1:] for r in target(f"SELECT id, note, {shown} FROM {dst} ORDER BY id, note")]


out = {}
try:
    cur.execute(f"CREATE TABLE {src} (id int, seen timestamptz, note text)")
    cur.execute(f"""INSERT INTO {src} VALUES
        (1, '2026-11-04 06:30+05:30', 'a'), (2, '2026-07-04 06:30:00-04', 'a'), (3, NULL, 'a'),
        (4, '2026-11-01 05:30+00', 'a'), (5, '2026-11-01 06:30+00', 'a')""")
    exec(sys.argv[5])
finally:
    cur.execute(f"DROP TABLE IF EXISTS {src}")
    pg.close()
    target(f"DROP TABLE IF EXISTS {dst}")
print(json.dumps(out))
'''

# 05:30 and 06:30 UTC on 1 November 2026 are both 01:30 in New York, where the
# clocks go back, so local time cannot tell them apart.
FIRST = ["2026-11-04 01:00:00", "2026-07-04 10:30:00", None, "2026-11-01 05:30:00", "2026-11-01 06:30:00"]


def _run(script: str, root: Path, zone: str, *args: str):
    done = subprocess.run(
        [sys.executable, "-c", script, str(root), *args], capture_output=True, text=True, timeout=180, cwd=root,
        env={**os.environ, "TZ": zone, "PYTHONPATH": str(BACKEND), "PYTHONIOENCODING": "utf-8",
             "REVOLUZEN_FLOW_DATA_DIR": str(root)},
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _databases(engine: str, root: Path, zone: str, steps: str, session: str = ""):
    return _run(DATABASES, root, zone, engine, SERVERS[engine], session, steps)


def _engine(name: str):
    return pytest.param(name, marks=pytest.mark.skipif(
        not (SERVERS[name] and SERVERS["postgresql"]),
        reason=f"set REVOLUZEN_FLOW_TEST_PG and the URL of a {name} server"))


engines = pytest.mark.parametrize("engine", [_engine("mysql"), _engine("mssql"), _engine("postgresql")])
zones = pytest.mark.parametrize("zone", ZONES)


@pytest.mark.external
@zones
@engines
def test_append_stores_the_same_moment(tmp_path, engine, zone):
    out = _databases(engine, tmp_path, zone, r'''
copy(f"SELECT * FROM {src}", dst, "append")
cur.execute(f"UPDATE {src} SET note = 'b'")
copy(f"SELECT * FROM {src}", dst, "append")
out["rows"] = moments()
''')
    assert out["rows"] == [[note, seen] for seen in FIRST for note in ("a", "b")]


@pytest.mark.external
@zones
@engines
def test_merge_stores_the_same_moment_and_can_use_it_as_the_key(tmp_path, engine, zone):
    out = _databases(engine, tmp_path, zone, r'''
copy(f"SELECT * FROM {src}", dst, "merge", merge_on=["id"])
cur.execute(f"UPDATE {src} SET note = 'b'")
copy(f"SELECT * FROM {src} WHERE seen IS NOT NULL", dst, "merge", merge_on=["seen"])
out["by_seen"] = moments()
# The same rows from a server in another time zone find the rows already there.
import duckdb
real = duckdb.connect
duckdb.connect = lambda *a, **k: (lambda c: (c.execute("SET TimeZone = 'Europe/London'"), c)[1])(real(*a, **k))
cur.execute(f"UPDATE {src} SET note = 'c'")
copy(f"SELECT * FROM {src} WHERE seen IS NOT NULL", dst, "merge", merge_on=["seen"])
out["elsewhere"] = moments()
''')
    assert out["by_seen"] == [["a" if seen is None else "b", seen] for seen in FIRST]
    assert out["elsewhere"] == [["a" if seen is None else "c", seen] for seen in FIRST]


@pytest.mark.external
@zones
@engines
def test_the_last_day_of_year_9999_is_copied(tmp_path, engine, zone):
    out = _databases(engine, tmp_path, zone, r'''
cur.execute(f"UPDATE {src} SET seen = '9999-12-31 23:59:59+00' WHERE id = 1")
for mode in ("create", "append"):
    copy(f"SELECT * FROM {src} WHERE id = 1", dst, mode)
copy(f"SELECT * FROM {src} WHERE id = 1", dst, "merge", merge_on=["id"])
out["rows"] = moments()
''')
    assert out["rows"] == [["a", "9999-12-31 23:59:59"]]


@pytest.mark.external
@zones
@pytest.mark.parametrize("session", ["", "+05:30", "-05:00", "-05:00 old"])
@pytest.mark.parametrize("engine", [_engine("mysql")])
def test_a_mysql_timestamp_column_holds_the_same_moment(tmp_path, engine, session, zone):
    """MySQL reads what a TIMESTAMP column is given in the session's time zone."""
    out = _databases(engine, tmp_path, zone, r'''
target(f"CREATE TABLE {dst} (id int, seen timestamp NULL, note varchar(20))")
def epochs():
    return [None if r[2] is None else [r[1], int(float(r[2]))] for r in
            target(f"SELECT id, note, UNIX_TIMESTAMP(seen) FROM {dst} ORDER BY id, note")]
copy(f"SELECT * FROM {src}", dst, "append")
out["append"] = epochs()
cur.execute(f"UPDATE {src} SET note = 'b'")
copy(f"SELECT * FROM {src}", dst, "merge", merge_on=["id"])
out["merge"] = epochs()
cur.execute(f"UPDATE {src} SET note = 'c'")
copy(f"SELECT * FROM {src} WHERE seen IS NOT NULL", dst, "merge", merge_on=["seen"])
out["by_seen"] = epochs()
''', session)

    def expect(note):
        return [None if s is None else
                [note, int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())] for s in FIRST]

    assert out == {"append": expect("a"), "merge": expect("b"), "by_seen": expect("c")}


@pytest.mark.external
@zones
@pytest.mark.parametrize("engine", [_engine("mssql")])
def test_sql_server_columns_and_the_other_writers(tmp_path, engine, zone):
    """Copy Data, its staged load, the Warehouse destination, and a column without an offset."""
    out = _databases(engine, tmp_path, zone, r'''
def again(kind):
    target(f"DROP TABLE IF EXISTS {dst}")
    target(f"CREATE TABLE {dst} (id int PRIMARY KEY, seen {kind} NULL, note nvarchar(20))")

again("datetimeoffset")
copy(f"SELECT * FROM {src}", dst, "append")
out["offsets"] = sorted({r[0] for r in target(f"SELECT DATENAME(tz, seen) FROM {dst} WHERE seen IS NOT NULL")})

again("datetime2")
copy(f"SELECT * FROM {src}", dst, "append")
out["datetime2"] = [r[1] for r in moments()]

DST["trust_server_certificate"] = "yes"
for staging in (False, True):
    again("datetimeoffset")
    run([Step(id="c", type=StepType.COPY_DATA, params={
        "source_connection_id": "src", "source_kind": "table", "source_table": src,
        "sink_connection_id": "dst", "sink_table": f"dbo.{dst}", "write_behavior": "upsert",
        "key_columns": ["id"], "enable_staging": staging})])
    out[f"copy_data_{staging}"] = [r[1] for r in moments()]

for mode in ("append", "merge"):
    if mode == "append":  # makes its own table
        target(f"DROP TABLE IF EXISTS {dst}")
    else:
        again("datetimeoffset")
    run([Step(id="read", type=StepType.SOURCE, params={
             "connector_type": "database", "connection_id": "src", "query": f"SELECT * FROM {src}"}),
         Step(id="write", type=StepType.WAREHOUSE_SINK, params={
             "connection_id": "dst", "table_name": dst, "schema": "dbo", "write_mode": mode, "primary_keys": "id"})])
    out[f"warehouse_{mode}"] = [r[1] for r in moments()]
''')
    assert out.pop("offsets") == ["+00:00"]
    assert out == {k: FIRST for k in ("datetime2", "copy_data_False", "copy_data_True",
                                      "warehouse_append", "warehouse_merge")}


@zones
def test_the_last_day_of_year_9999_reaches_sqlite(tmp_path, zone):
    """The value that does not fit comes in UTC, and the row next to it as before."""
    rows = _run(START + r'''
import sqlite3
db = os.path.join(ROOT, "out.db")
sqlite3.connect(db).close()
db_source._get_connection_config = lambda cid, *a, **k: ({}, "postgresql") if cid == "src" else ({"database": db}, "sqlite")
db_source.DbSourceNode._query_postgresql = lambda self, *a, **k: (
    [(1, datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)), (2, None),
     (3, datetime(2026, 11, 4, 1, 0, tzinfo=timezone.utc))], ["id", "seen"])
copy("SELECT id, seen FROM visits", "visits", "create")
print(json.dumps(sqlite3.connect(db).execute("SELECT seen FROM visits ORDER BY id").fetchall()))
''', tmp_path, zone)
    ends = datetime.fromisoformat(rows[0][0])
    assert ends == datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    assert rows[1] == [None]
    assert rows[2] == [{"Asia/Kolkata": "2026-11-04 06:30:00+05:30", "America/New_York": "2026-11-03 20:00:00-05:00"}[zone]]


def test_a_driver_that_drops_the_offset_is_given_utc():
    from revoluzen_flow.nodes._zoned_times import utc_rows

    ist = timezone(timedelta(hours=5, minutes=30))
    plain = datetime(2026, 11, 4, 6, 30)
    rows = [(1, plain.replace(tzinfo=ist), plain, None)]
    for conn_type in ("mysql", "mssql", "synapse"):
        assert utc_rows(rows, conn_type) == [(1, datetime(2026, 11, 4, 1, 0), plain, None)]
    assert utc_rows(rows, "postgresql") is rows  # psycopg2 sends the offset
    assert utc_rows([(1, plain)], "mysql") == [(1, plain)]


def test_an_infinite_date_next_to_one_that_does_not_fit_is_not_lost():
    import duckdb
    from revoluzen_flow.nodes._zoned_times import fetch_rows

    conn = duckdb.connect()
    conn.execute("SET TimeZone = 'Asia/Kolkata'")
    relation = conn.sql(
        "SELECT * FROM (VALUES (1, TIMESTAMPTZ '9999-12-31 23:59:59+00'), (2, 'infinity'::TIMESTAMPTZ), "
        "(3, NULL)) AS t (id, \"see\"\"n\") ORDER BY id")
    try:  # DuckDB 2.0.1 and later return it as text
        assert isinstance(relation.fetchall()[0][1], str)
    except OverflowError:
        pass
    assert fetch_rows(relation, conn) == [
        (1, datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)),
        (2, datetime.max.replace(tzinfo=timezone.utc)), (3, None)]


def test_the_hour_that_comes_twice_is_two_moments():
    """A merge key: both rows show 01:30 on a clock in New York."""
    import duckdb
    from revoluzen_flow.nodes._zoned_times import fetch_rows

    conn = duckdb.connect()
    conn.execute("SET TimeZone = 'America/New_York'")
    rows = fetch_rows(conn.sql(
        "SELECT * FROM (VALUES (1, TIMESTAMPTZ '2026-11-01 05:30+00'), (2, TIMESTAMPTZ '2026-11-01 06:30+00')) "
        "AS t (id, seen) ORDER BY id"), conn)
    assert len({row[1] for row in rows}) == 2
    assert [row[1].isoformat() for row in rows] == ["2026-11-01T01:30:00-04:00", "2026-11-01T01:30:00-05:00"]
    assert [row[1].astimezone(timezone.utc).hour for row in rows] == [5, 6]


@pytest.mark.parametrize("version, takes", [
    ("8.4.9", True), ("8.0.19-log", True), ("8.0.18", False), ("5.7.44", False),
    ("11.4.2-MariaDB-ubu2404", False), ("5.5.5-10.11.6-MariaDB", False), ("unknown", False)])
def test_which_mysql_servers_take_an_offset(version, takes):
    from revoluzen_flow.nodes._zoned_times import _takes_offsets
    assert _takes_offsets(version) is takes
