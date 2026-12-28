"""A full run reads every row of its source, or fails (2026-12-23).

Several steps kept part of the data and reported success: Microsoft Graph and
API Source at Max Pages, Lookup at Max Rows, MongoDB and a new warehouse step
at 1,000 rows, a source over REVOLUZEN_FLOW_MAX_SOURCE_ROWS, and Copy Data,
which dropped the whole write when "Skip incompatible rows" was on. Each test
feeds a step one more than its limit.
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import threading
import types
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import duckdb
import pytest

from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import Workflow
from revoluzen_flow.nodes import guardrails
from revoluzen_flow.nodes.base import ExecutionContext

KINDS = ("csv", "json", "parquet")


def _ctx(full_run=True):
    return ExecutionContext(duckdb.connect(), data_dir=".", full_run=full_run, app_state={})


# ── files ───────────────────────────────────────────────────────────────────
def _source(folder: Path, kind: str, rows: int) -> str:
    path = folder / f"in.{kind}"
    fmt = {"csv": "FORMAT CSV, HEADER", "json": "FORMAT JSON", "parquet": "FORMAT PARQUET"}[kind]
    duckdb.connect().execute(f"COPY (SELECT range AS id FROM range({rows})) TO '{path.as_posix()}' ({fmt})")
    return str(path)


def _run(tmp_path, kind, rows):
    """A plain live run, as a schedule or the API starts it: no full_run flag."""
    out = tmp_path / "out.csv"
    wf = Workflow.model_validate({
        "id": "p", "name": "p",
        "steps": [{"id": "src", "type": f"{kind}_source", "params": {"file_path": _source(tmp_path, kind, rows)}},
                  {"id": "out", "type": "csv_sink", "params": {"file_path": str(out)}}],
        "connections": [{"from_step": "src", "to_step": "out"}]})
    run = WorkflowExecutor(data_dir=str(tmp_path), app_state={}).execute_workflow(wf)
    written = duckdb.connect().read_csv(str(out)).aggregate("count(*)").fetchall()[0][0] if out.exists() else None
    return run, written


@pytest.mark.parametrize("kind", KINDS)
def test_a_source_over_the_limit_fails_the_run_and_writes_nothing(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(guardrails.runtime_config, "MAX_SOURCE_ROWS", 1000)
    run, written = _run(tmp_path, kind, 1001)
    assert run.status == "error" and written is None
    assert "more than 1,000 rows" in run.step_results["src"].error


@pytest.mark.parametrize("kind", KINDS)
def test_a_source_of_exactly_the_limit_is_read_whole(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(guardrails.runtime_config, "MAX_SOURCE_ROWS", 1000)
    run, written = _run(tmp_path, kind, 1000)
    assert run.status == "success" and written == 1000


# ── API Source paging, against a local server ───────────────────────────────
class Api:
    """An API of ``total`` rows whose own page size is ``size``."""

    def __init__(self, total, size, *, bare=False, past_end=None, ignores_paging=False, key="data",
                 empty_page=None, omit_empty=False, limit_after=None, short_page=None, error_page=None,
                 link_header="Link"):
        self.rows = [{"id": i} for i in range(total)]
        self.size, self.bare, self.past_end, self.ignores = size, bare, past_end, ignores_paging
        self.key, self.empty_page, self.omit_empty, self.limit_after = key, empty_page, omit_empty, limit_after
        self.short_page, self.error_page, self.link_header = short_page, error_page, link_header
        self.asked: list[dict] = []

    def reply(self, path, base):
        q = {k: v[0] for k, v in parse_qs(urlsplit(path).query).items()}
        self.asked.append(q)
        number = len(self.asked) - 1
        start = int(float(q.get("offset") or q.get("cursor") or (int(q.get("page", 1)) - 1) * self.size))
        if self.ignores:
            start = 0
        if self.limit_after is not None and start >= self.limit_after:
            return 400, {}, {"error": "too deep"}
        if self.error_page == number:
            return 200, {}, {"error": "try later"}
        size = self.size - 1 if self.short_page == number else self.size
        page = self.rows[start:start + size]
        if not page and self.past_end:
            return self.past_end, {}, {}
        end = start + size
        more = end < len(self.rows)
        link = f"{base}/x?offset={end}"
        if self.bare:
            headers = {self.link_header: f'<{base}/x?offset=0>; rel="first", <{link}>; title="n"; rel="next"'}
            return 200, headers if more else {}, page
        if self.empty_page == number:
            return 200, {}, {self.key: [], "next": base + path + "&again=1", "next_cursor": str(start) + ".0"}
        body = {self.key: page, "next": link if more else None, "next_cursor": str(end) if more else None}
        if self.omit_empty and not page:
            del body[self.key]
        return 200, {}, body


@pytest.fixture
def read(monkeypatch):
    from revoluzen_flow.nodes.activities import ApiSourceNode

    monkeypatch.setenv("REVOLUZEN_FLOW_API_SOURCE_ALLOW_PRIVATE", "1")
    servers = []

    def start(api, *, full_run=True, query="", **params):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # noqa: N802
                code, headers, body = api.reply(self.path, f"http://127.0.0.1:{self.server.server_address[1]}")
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        node = ApiSourceNode({"url": f"http://127.0.0.1:{server.server_address[1]}/x{query}", "max_retries": 0,
                              **params})
        return sorted(r[0] for r in node.execute(_ctx(full_run)).fetchall())

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


STYLES = ("offset", "page", "cursor", "link")


@pytest.mark.parametrize("style", STYLES)
def test_every_page_is_read_once(read, style):
    assert read(Api(350, 100), pagination=style) == list(range(350))


@pytest.mark.parametrize("style", STYLES)
def test_more_pages_than_max_pages_fail_a_full_run_but_not_a_sample(read, style):
    with pytest.raises(ValueError, match="more than 3 pages"):
        read(Api(301, 100), pagination=style, max_pages=3)
    assert read(Api(300, 100), pagination=style, max_pages=3) == list(range(300)), "exactly three is complete"
    assert read(Api(301, 100), pagination=style, max_pages=3, full_run=False) == list(range(300))


def test_a_short_page_in_the_middle_is_not_the_end(read):
    """Some APIs filter a page after cutting it, so its size varies."""
    assert read(Api(300, 100, short_page=1), pagination="offset") == list(range(300))


@pytest.mark.parametrize("header", ["Link", "link"])
def test_the_link_header_is_read_whatever_its_case_and_extra_fields(read, header):
    assert read(Api(130, 50, bare=True, link_header=header), pagination="link") == list(range(130))


@pytest.mark.parametrize("style", ["offset", "page"])
@pytest.mark.parametrize("total", [100, 130])
def test_not_found_for_a_page_past_the_end_means_the_end(read, style, total):
    assert read(Api(total, 50, past_end=404), pagination=style) == list(range(total))
    with pytest.raises(urllib.error.HTTPError):
        read(Api(total, 50, past_end=401), pagination=style)


def test_an_api_that_refuses_to_page_deeper_fails_the_run(read):
    """Search APIs often stop at 10,000 rows with a 400."""
    with pytest.raises(urllib.error.HTTPError):
        read(Api(500, 50, limit_after=200), pagination="offset")


def test_a_later_page_that_is_an_error_fails_the_run(read):
    with pytest.raises(ValueError, match="page 2 came back as an error"):
        read(Api(500, 50, error_page=1), pagination="offset")


def test_an_api_that_ignores_paging_fails_instead_of_keeping_one_page(read):
    with pytest.raises(ValueError, match="same page twice"):
        read(Api(500, 20, ignores_paging=True), pagination="page")
    assert read(Api(500, 20, ignores_paging=True), pagination="page", full_run=False) == list(range(20))


@pytest.mark.parametrize("style", ["cursor", "link"])
def test_an_empty_page_with_more_after_it_is_not_the_end(read, style):
    assert read(Api(150, 50, empty_page=1), pagination=style, query="?a=1") == list(range(150))


def test_a_last_page_without_its_list_adds_no_row(read):
    assert read(Api(100, 50, omit_empty=True), pagination="page") == list(range(100))


def test_records_under_an_unknown_name_need_the_data_key(read):
    with pytest.raises(ValueError, match="Set Data Key"):
        read(Api(100, 50, key="orders"), pagination="page")
    assert read(Api(100, 50, key="orders"), pagination="page", data_key="orders") == list(range(100))


def test_the_address_can_start_later(read):
    assert read(Api(200, 50), pagination="offset", query="?offset=50", page_size=50) == list(range(50, 200))
    assert read(Api(200, 50), pagination="page", query="?page=2", page_size=50) == list(range(50, 200))


# ── Microsoft Graph, MongoDB, warehouses, Lookup ────────────────────────────
@pytest.mark.skipif(importlib.util.find_spec("pandas") is None, reason="pandas is not installed")
def test_microsoft_graph_fails_when_pages_remain(monkeypatch):
    from revoluzen_flow.nodes import cloud_files

    def http(method, url, headers=None, **kw):
        n = int(parse_qs(urlsplit(url).query).get("p", ["0"])[0])
        body = {"value": [{"id": n}]}
        if n < 2:
            body["@odata.nextLink"] = f"https://graph.test/users?p={n + 1}"
        return 200, json.dumps(body).encode(), {}

    monkeypatch.setattr(cloud_files, "_get_connection", lambda cid: {"base_url": "https://graph.test"})
    monkeypatch.setattr(cloud_files, "_http_request", http)
    cls = next(c for c in vars(cloud_files).values()
               if isinstance(c, type) and getattr(c, "display_name", "") == "Microsoft Graph")
    monkeypatch.setattr(cls, "_get_graph_token", lambda self, config: "t")

    def rows(pages, full=True, **params):
        node = cls({"connection_id": "c", "resource_path": "/users", "max_pages": pages, **params})
        return len(node.execute(_ctx(full)).fetchall())

    assert rows(3) == 3
    with pytest.raises(ValueError, match="more than 2 pages"):
        rows(2)
    assert rows(2, full=False) == 2
    assert rows(2, paginate=False) == 1, "one page was asked for"


def test_mongodb_without_a_limit_reads_every_document(monkeypatch):
    from revoluzen_flow.connectors.jdbc_dialects import _mongodb_reader

    class Cursor(list):
        def limit(self, n):
            return Cursor(self[:n]) if n else self

    docs = Cursor({"id": i} for i in range(1001))
    coll = types.SimpleNamespace(find=lambda q: docs)

    class Client(dict):
        def __init__(self, uri):
            super().__init__(db={"c": coll})

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "pymongo", types.SimpleNamespace(MongoClient=Client))
    cfg = {"uri": "mongodb://x", "database": "db"}
    assert len(_mongodb_reader(cfg, None, "c", None)[1]) == 1001
    assert len(_mongodb_reader(cfg, None, "c", 10)[1]) == 10


def test_a_new_warehouse_step_has_no_limit_in_a_full_run(monkeypatch):
    from revoluzen_flow.connectors import jdbc
    from revoluzen_flow.nodes.db_source import DEV_SAMPLE_ROWS

    asked = []
    dialect = types.SimpleNamespace(reader=lambda cfg, q, t, limit: (asked.append(limit), (["id"], [(1,)]))[1])
    monkeypatch.setattr(jdbc, "get_dialect", lambda name: dialect)
    params = {**jdbc.JdbcSourceNode.default_params(), "dialect": "snowflake", "table": "t"}
    jdbc.JdbcSourceNode(params).execute(_ctx())
    jdbc.JdbcSourceNode(params).execute(_ctx(full_run=False))
    jdbc.JdbcSourceNode({**params, "limit": 5}).execute(_ctx())
    assert asked == [None, DEV_SAMPLE_ROWS, 5]


def test_a_lookup_over_max_rows_fails_a_full_run():
    from revoluzen_flow.nodes.control_extras import LookupActivityNode

    def look(rows, full=True):
        ctx = _ctx(full)
        node = LookupActivityNode({"first_row_only": False, "max_rows": 5, "output_var": "v",
                                   "_input_step_ids": ["a"]})
        ctx.set_result("a", ctx.conn.sql(f"SELECT * FROM range({rows})"))
        found = len(node.execute(ctx).fetchall())
        assert ctx.vars["v"]["count"] == found
        return found

    assert look(5) == 5
    with pytest.raises(ValueError, match="more than 5 rows"):
        look(6)
    assert look(6, full=False) == 5


# ── Copy Data ───────────────────────────────────────────────────────────────
def _copy(monkeypatch, db, sql="SELECT 1 AS id, 'new' AS v", *, kind="sqlite", **params):
    from revoluzen_flow.nodes import db_source, flow_control

    monkeypatch.setattr(db_source, "_get_connection_config", lambda *a, **k: ({"database": str(db)}, kind))
    ctx = _ctx()
    ctx.set_result("a", ctx.conn.sql(sql))
    return flow_control.CopyDataNode(
        {"_input_step_ids": ["a"], "sink_connection_id": "c", "sink_table": "t", **params}).execute(ctx)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "t.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE t (id INTEGER, v TEXT)")
        conn.executemany("INSERT INTO t VALUES (?, ?)", [(1, "old"), (2, "keep")])
    conn.close()
    return path


def _table(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT id, v FROM t ORDER BY id, v").fetchall()
    finally:
        conn.close()


def test_a_failed_copy_fails_even_where_an_old_pipeline_said_skip(monkeypatch, db):
    with pytest.raises(sqlite3.OperationalError):
        _copy(monkeypatch, db, "SELECT 1 AS id, 'x' AS no_such_column", skip_on_error=True)
    assert _table(db) == [(1, "old"), (2, "keep")]


def test_a_copy_mapping_of_a_missing_column_is_refused(monkeypatch, db):
    with pytest.raises(ValueError, match="no such column"):
        _copy(monkeypatch, db, mapping_mode="explicit", mappings=[{"source": "idd", "target": "id"}])
    # An empty source stays a way to add an empty column on purpose.
    _copy(monkeypatch, db, mapping_mode="explicit",
          mappings=[{"source": "id", "target": "id", "type": "BIGINT"}, {"source": "", "target": "v"}])
    assert _table(db) == [(1, None), (1, "old"), (2, "keep")]


@pytest.mark.parametrize("keys", [["id"], "id"])
def test_copy_upsert_replaces_by_key(monkeypatch, db, keys):
    """The keys never reached the writer, so every upsert without staging failed."""
    _copy(monkeypatch, db, write_behavior="upsert", key_columns=keys)
    assert _table(db) == [(1, "new"), (2, "keep")]


@pytest.mark.parametrize("sql, keys, message", [
    ("SELECT 1 AS id, 'a' AS v", [], "Key Columns"),
    ("SELECT 1 AS id, 'a' AS v", ["idd"], "not in"),
    ("SELECT 1 AS id, 'a' AS v UNION ALL SELECT NULL, 'b'", ["id"], "empty merge key"),
    ("SELECT 1 AS id, range::VARCHAR AS v FROM range(2)", ["id"], "not unique"),
])
def test_copy_upsert_refuses_keys_that_cannot_identify_a_row(monkeypatch, db, sql, keys, message):
    with pytest.raises(ValueError, match=message):
        _copy(monkeypatch, db, sql, write_behavior="upsert", key_columns=keys)
    assert _table(db) == [(1, "old"), (2, "keep")]


def test_a_copy_script_that_cannot_run_stops_the_copy_before_it_writes(monkeypatch, db):
    from revoluzen_flow.nodes.activities import DbSinkNode

    wrote = []
    monkeypatch.setattr(DbSinkNode, "_write_real", lambda self, *a, **k: wrote.append(1))
    for script in ("pre_copy_script", "post_copy_script"):
        with pytest.raises(ValueError, match="can't run on a snowflake connection"):
            _copy(monkeypatch, db, kind="snowflake", **{script: "DELETE FROM t"})
    assert not wrote


# ── Database writes that repeated rows ──────────────────────────────────────
class _NoDelete:
    """A SQLite connection whose user may insert but not delete."""

    def __init__(self, conn):
        self.conn = conn

    def cursor(self):
        cur = self.conn.cursor()

        def execute(sql, *a):
            if sql.startswith("DELETE"):
                raise PermissionError("DELETE permission denied")
            return cur.execute(sql, *a)

        return types.SimpleNamespace(execute=execute, executemany=cur.executemany)


def test_truncate_fails_when_the_old_rows_cannot_be_deleted():
    from revoluzen_flow.nodes.activities import DbSinkNode

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (id INTEGER)")
    conn.execute("INSERT INTO t VALUES (1)")
    with pytest.raises(PermissionError):
        DbSinkNode({})._write_with_conn(_NoDelete(conn), "t", ["id"], [(2,)], "truncate", "?")
    assert conn.execute("SELECT id FROM t").fetchall() == [(1,)]


def test_merge_refuses_rows_with_an_empty_key():
    """`key = NULL` matches nothing, so such a row was added again by every run."""
    from revoluzen_flow.nodes.activities import DbSinkNode

    conn = sqlite3.connect(":memory:")
    kinds = ["INTEGER", "VARCHAR"]
    for rows in ([(1, "a")], [(1, "b")]):
        DbSinkNode({})._write_with_conn(conn, "t", ["id", "v"], rows, "merge", "?", types=kinds, merge_on=["id"])
    assert conn.execute("SELECT id, v FROM t").fetchall() == [(1, "b")]
    with pytest.raises(ValueError, match="1 row.* empty merge key"):
        DbSinkNode({})._write_with_conn(
            conn, "t", ["id", "v"], [(2, "c"), (None, "d")], "merge", "?", types=kinds, merge_on=["id"])
    assert conn.execute("SELECT count(*) FROM t").fetchone() == (1,)


def test_merge_finds_repeated_keys_in_a_large_batch():
    """The check was skipped from 5,000 rows up, and both rows were written."""
    from revoluzen_flow.nodes.activities import DbSinkNode

    rows = [(i, "a") for i in range(6000)] + [(5, "b")]
    with pytest.raises(ValueError, match="not unique"):
        DbSinkNode({})._write_with_conn(sqlite3.connect(":memory:"), "t", ["id", "v"], rows, "merge", "?",
                                        types=["INTEGER", "VARCHAR"], merge_on=["id"])
