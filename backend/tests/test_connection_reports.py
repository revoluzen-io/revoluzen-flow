"""The reports on the Connections page tell the truth (2026-12-30).

A report whose query failed could run in the server's own DuckDB, which reads
files on the server, and a type without reports came back as "success" with
made-up rows. SQLite answers for real here. The live tests need a database of their own:

    FLOW_SPLIT_PG=host:port:user:password:database
    FLOW_SPLIT_MYSQL=host:port:user:password:database
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

import revoluzen_flow.main as main_module
from revoluzen_flow.api import connections as connections_api
from revoluzen_flow.auth.deps import require_auth
from revoluzen_flow.connections.store import ConnectionStore
from revoluzen_flow.security.encryptor import fresh_encryptor_for_tests
from revoluzen_flow.storage.database import Database

SECRET = "synthetic pass/word-42"
UNREACHABLE = {"host": "127.0.0.1", "port": 1, "database": "d", "user": "u", "password": SECRET}
NO_CONNECTION = "Flow could not connect to the database. Test the connection to see the reason."
ATTACK = "x' OR '1'='1"


@pytest.fixture
def data_dir(tmp_path):
    return str(tmp_path)


@pytest.fixture
def role():
    return SimpleNamespace(id="u1", email="tester@example.test", role="admin", is_active=True)


@pytest.fixture
def admin_client(data_dir, role, monkeypatch):
    db, encryptor = Database(os.path.join(data_dir, "revoluzen_flow.db")), fresh_encryptor_for_tests()
    store = ConnectionStore(db=db)
    monkeypatch.setattr(store, "_get_encryptor", lambda: encryptor)
    for key, value in {"db": db, "encryptor": encryptor, "connection_store": store, "credential_store": None,
                       "data_dir": data_dir}.items():
        monkeypatch.setitem(main_module.app_state, key, value)
    app = FastAPI()
    app.include_router(connections_api.router)
    app.dependency_overrides[require_auth] = lambda: role
    app.dependency_overrides[connections_api._safe_workspace_id] = lambda: "default"
    with TestClient(app) as client:
        yield client
    db.close()


def _add(client, kind, config, **more):
    made = client.post("/api/connections/", json={
        "name": f"report {uuid.uuid4().hex[:8]}", "type": kind, "config": config, **more})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def _run(client, conn, query, params=None, **types):
    """Save a report and run it as the page does: only ``params`` in the body."""
    made = client.post(f"/api/connections/{conn}/reports", json={
        "name": "Orders", "query_template": query,
        "parameters": [{"name": name, "type": kind} for name, kind in types.items()]})
    assert made.status_code == 200, made.text
    return client.post(f"/api/connections/{conn}/reports/{made.json()['id']}/run", json={"params": params or {}})


def _rows(answer):
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "success" and answer.json()["error"] is None
    return answer.json()["sample_data"]


def _reason(answer):
    assert answer.status_code == 400, answer.text
    assert "sample_data" not in answer.json() and SECRET not in answer.text
    return answer.json()["detail"]


@pytest.fixture
def shop(admin_client, data_dir):
    db = sqlite3.connect(os.path.join(data_dir, "reports_shop.db"))
    db.execute("CREATE TABLE orders (id INTEGER, customer TEXT, amount REAL, day TEXT)")
    db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", [
        (1, "O'Brien", 10.5, "2026-01-01"), (2, "Smith", 20.0, "2026-02-01"), (3, "50% club", 30.0, "2026-03-01")])
    db.commit()
    db.close()
    return _add(admin_client, "sqlite", {"file_path": "reports_shop.db"})


# ── A report that works, and one that does not ──────────────────────────────


def test_a_report_shows_the_rows_of_the_database(admin_client, shop):
    answer = _run(admin_client, shop, "SELECT id, customer FROM orders ORDER BY id")
    assert _rows(answer)[0] == {"id": 1, "customer": "O'Brien"}
    assert answer.json()["columns"] == ["id", "customer"] and answer.json()["row_count"] == 3


def test_a_report_without_rows_still_has_its_columns(admin_client, shop):
    answer = _run(admin_client, shop, "SELECT id FROM orders WHERE id > 100")
    assert _rows(answer) == [] and answer.json()["columns"] == ["id"]


@pytest.mark.parametrize("kind", ["postgresql", "mysql", "mssql"])
def test_an_unreachable_database_is_an_error(admin_client, kind):
    conn = _add(admin_client, kind, UNREACHABLE)
    assert _reason(_run(admin_client, conn, "SELECT 1")) == NO_CONNECTION


def test_the_store_says_error_and_gives_no_rows(admin_client):
    from revoluzen_flow.connections.models import ConnectionReport
    from revoluzen_flow.main import app_state
    store, conn = app_state["connection_store"], _add(admin_client, "postgresql", UNREACHABLE)
    report = store.create_report(ConnectionReport(connection_id=conn, name="Orders", query_template="SELECT 1"))
    result = store.run_report(conn, report.id, {})
    assert (result.status, result.error, result.sample_data, result.row_count) == ("error", NO_CONNECTION, [], 0)


def test_a_wrong_query_says_what_is_wrong(admin_client, shop):
    reason = _reason(_run(admin_client, shop, "SELECT * FROM nothere"))
    assert reason == "The database could not run the query: no such table: nothere"
    assert "read-only" in _reason(_run(admin_client, shop, "DELETE FROM orders"))
    assert "Multi-statement" in _reason(_run(admin_client, shop, "SELECT 1; DELETE FROM orders"))
    assert len(_rows(_run(admin_client, shop, "SELECT id FROM orders"))) == 3, "a report changes nothing"


@pytest.mark.parametrize("said", [f"wrong: {SECRET}", "at pg://u:synthetic%20pass%2Fword-42@db"])
@pytest.mark.parametrize("where", ["connect", "query"])
def test_no_error_repeats_the_password(admin_client, monkeypatch, caplog, said, where):

    class Broken:
        def cursor(self):
            raise RuntimeError(said)

        def close(self):
            pass

    def connect(*_):
        if where == "connect":
            raise RuntimeError(said)
        return Broken()
    monkeypatch.setattr(ConnectionStore, "_connect_db", staticmethod(connect))
    answer = _run(admin_client, _add(admin_client, "postgresql", UNREACHABLE), "SELECT 1")
    assert said not in _reason(answer) and "synthetic" not in answer.text
    assert said not in caplog.text


def test_a_type_that_has_no_reports_says_so(admin_client):
    conn = _add(admin_client, "snowflake", {"account": "a"})
    assert "cannot run on this type of connection" in _reason(_run(admin_client, conn, "SELECT 1"))


# ── No way to the server's own files ────────────────────────────────────────


def test_a_report_never_reads_a_file_of_the_server(admin_client, role, data_dir):
    marker = os.path.join(data_dir, "marker.key")
    with open(marker, "w", encoding="utf-8") as f:
        f.write("MARKER-CONTENT")
    query = f"SELECT content FROM read_text('{marker}')".replace("\\", "/")
    role.role = "developer"
    answer = _run(admin_client, _add(admin_client, "postgresql", UNREACHABLE), query)
    assert _reason(answer) == NO_CONNECTION and "MARKER-CONTENT" not in answer.text


def test_a_report_never_reads_the_database_of_flow(admin_client, data_dir):
    os.makedirs(os.path.join(data_dir, "backups"), exist_ok=True)
    sqlite3.connect(os.path.join(data_dir, "backups", "monday.db")).close()
    for path in ("revoluzen_flow.db", "backups/../revoluzen_flow.db", "backups/monday.db"):
        conn = _add(admin_client, "sqlite", {"file_path": path})
        assert "belongs to Flow itself" in _reason(_run(admin_client, conn, "SELECT * FROM users")), path


def test_a_viewer_cannot_run_a_report(admin_client, role, shop):
    role.role = "viewer"
    assert admin_client.post(f"/api/connections/{shop}/reports/x/run", json={"params": {}}).status_code == 403


def test_a_credential_of_another_workspace_is_not_used(admin_client, monkeypatch):
    from revoluzen_flow.credentials.models import Credential
    theirs = Credential(name="theirs", type="database", config={"username": "u", "password": SECRET})
    monkeypatch.setitem(main_module.app_state, "credential_store", SimpleNamespace(
        get_raw=lambda _id, workspace_id=None: theirs, get=lambda _id, workspace_id=None: theirs))
    conn = _add(admin_client, "postgresql", {"host": "db.example.com", "database": "d"}, credential_id=theirs.id)
    seen = []

    def connect(_kind, config):
        seen.append(config.get("password"))
        raise RuntimeError("stop here")
    monkeypatch.setattr(ConnectionStore, "_connect_db", staticmethod(connect))
    _run(admin_client, conn, "SELECT 1")
    theirs.workspace_id = "another-workspace"
    _run(admin_client, conn, "SELECT 1")
    assert seen == [SECRET, None]


# ── Parameters are values ───────────────────────────────────────────────────


@pytest.mark.parametrize("query", [
    "SELECT id FROM orders WHERE customer = '{{who}}'", "SELECT id FROM orders WHERE customer = {{who}}"])
def test_a_quote_in_a_parameter_is_part_of_the_value(admin_client, shop, query):
    assert _rows(_run(admin_client, shop, query, {"who": "O'Brien"}, who="string")) == [{"id": 1}]
    assert _rows(_run(admin_client, shop, query, {"who": ATTACK}, who="string")) == []


def test_a_parameter_inside_a_longer_text(admin_client, shop):
    query = "SELECT id FROM orders WHERE customer LIKE '%{{part}}%' -- {{part}}"
    assert _rows(_run(admin_client, shop, query, {"part": "'Br"}, part="string")) == [{"id": 1}]


def test_numbers_and_dates(admin_client, shop):
    query = "SELECT id FROM orders WHERE amount > {{least}} AND day < {{until}} ORDER BY id LIMIT {{rows}}"
    kinds = {"least": "number", "until": "date", "rows": "number"}
    good = {"least": "10.4", "until": "2026-02-15", "rows": "1"}
    assert _rows(_run(admin_client, shop, query, good, **kinds)) == [{"id": 1}]
    for name, bad, wanted in (("least", "0 OR 1=1", "number"), ("least", "nan", "number"), ("until", "soon", "date")):
        reason = _reason(_run(admin_client, shop, query, {**good, name: bad}, **kinds))
        assert reason.startswith(f"Parameter '{name}' must be a {wanted}")
    assert _reason(_run(admin_client, shop, query, {**good, "rows": ""}, **kinds)) == "Missing required parameter: rows"


def test_a_parameter_cannot_name_a_table(admin_client, shop):
    reason = _reason(_run(admin_client, shop, 'SELECT * FROM "{{table}}"', {"table": "orders"}, table="string"))
    assert "stands for a value" in reason


@pytest.mark.parametrize("database, query, text, bound", [
    ("postgresql", "SELECT '5%' , {{a}}", "SELECT '5%%' , %s", ["A"]),
    ("postgresql", "SELECT E'{{a}}', '{{a}}''s', \"q'q\", {{n}}", "SELECT %s, %s, \"q'q\", %s", ["A", "A's", 7]),
    ("postgresql", "SELECT $$ it's $$, {{a}} /* {{a}}' */", "SELECT $$ it's $$, %s /* {{a}}' */", ["A"]),
    ("mysql", "SELECT \"{{a}}\", 'it\\'s', {{n}} # {{a}}'", "SELECT %s, 'it\\'s', %s # {{a}}'", ["A", 7]),
    ("mysql", "SELECT 5--{{n}}", "SELECT 5--%s", [7]),
    ("mssql", "SELECT N'{{a}}', [it's], '%{{n}}%'", "SELECT ?, [it's], ?", ["A", "%7%"]),
    ("sqlite", "SELECT '5%', {{unknown}}", "SELECT '5%', {{unknown}}", []),
])
def test_what_the_driver_gets(database, query, text, bound):
    from revoluzen_flow.connections.report_query import bind_sql
    assert bind_sql(database, query, {"a": "A", "n": 7}) == (text, bound)


@pytest.mark.parametrize("database, query", [
    ("postgresql", "SELECT 'open, {{a}}"), ("postgresql", "SELECT $x$ {{a}} $x$"), ("postgresql", "SELECT E'\\n{{a}}'"),
    ("mysql", "SELECT '\\n{{a}}'"), ("mysql", "SELECT `{{a}}`"), ("mssql", "SELECT [{{a}}]"), ("sqlite", "SELECT 1 /* {{a}}")])
def test_a_query_that_cannot_be_read_safely_is_refused(database, query):
    from revoluzen_flow.connections.report_query import ReportError, bind_sql
    with pytest.raises(ReportError):
        bind_sql(database, query, {"a": "A"})


# ── Reports on an API ───────────────────────────────────────────────────────


def test_a_report_on_an_api(admin_client):
    asked = []

    class Api(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            status = 500 if self.path.startswith("/broken") else 200
            body = b"<html>" if self.path == "/page" else json.dumps({"data": [{"id": 1}]}).encode()
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass
    server = HTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = _add(admin_client, "rest_api", {"base_url": f"http://127.0.0.1:{server.server_port}", "token": SECRET})
        assert _rows(_run(admin_client, conn, "GET /orders?who={{who}}", {"who": "a&admin=1 /../'"}, who="string")) == [{"id": 1}]
        assert asked == ["/orders?who=a%26admin%3D1%20%2F..%2F%27"]
        assert "cannot be '..'" in _reason(_run(admin_client, conn, "GET /a/{{who}}/b", {"who": ".."}, who="string"))
        assert _reason(_run(admin_client, conn, "GET /broken")) == "The API refused the request (HTTP 500)."
        assert "JSON" in _reason(_run(admin_client, conn, "GET /page"))
        assert "GET or POST" in _reason(_run(admin_client, conn, "SELECT 1"))
    finally:
        server.shutdown()
        server.server_close()
    assert "could not reach the API" in _reason(_run(admin_client, conn, "GET /orders"))


# ── Real databases ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind, setting", [("postgresql", "FLOW_SPLIT_PG"), ("mysql", "FLOW_SPLIT_MYSQL")])
def test_live(admin_client, kind, setting):
    raw = os.environ.get(setting, "")
    if not raw:
        pytest.skip(f"set {setting}")
    host, port, user, password, database = raw.split(":")
    login = {"host": host, "port": int(port), "user": user, "password": password}
    if kind == "postgresql":
        import psycopg2
        db = psycopg2.connect(dbname=database, **login)
    else:
        import pymysql
        db = pymysql.connect(database=database, **login)
    table, cur = f"report_{uuid.uuid4().hex[:8]}", db.cursor()
    try:
        cur.execute(f"CREATE TABLE {table} (id int, customer varchar(50), amount numeric(10,2), day date)")
        cur.executemany(f"INSERT INTO {table} VALUES (%s, %s, %s, %s)", [
            (1, "O'Brien", Decimal("10.50"), "2026-01-01"), (2, "a\\b 50%", Decimal("20"), "2026-02-01")])
        db.commit()
        conn = _add(admin_client, kind, {**login, "database": database})
        assert _rows(_run(admin_client, conn, f"SELECT id, customer FROM {table} WHERE customer LIKE 'O%' ORDER BY id")) == [
            {"id": 1, "customer": "O'Brien"}]
        for query in ("customer = '{{who}}'", "customer = {{who}}", "customer LIKE '%{{who}}%' AND id % 2 = 1"):
            answer = _run(admin_client, conn, f"SELECT id FROM {table} WHERE {query}", {"who": "O'Brien"}, who="string")
            assert _rows(answer) == [{"id": 1}], query
            assert _rows(_run(admin_client, conn, f"SELECT id FROM {table} WHERE {query}", {"who": ATTACK}, who="string")) == []
        for value in ("\\' OR 1=1 -- ", "a\\b 50%"):
            answer = _run(admin_client, conn, f"SELECT id FROM {table} WHERE customer = '{{{{who}}}}'", {"who": value}, who="string")
            assert _rows(answer) == ([{"id": 2}] if value == "a\\b 50%" else [])
        answer = _run(admin_client, conn, f"SELECT id FROM {table} WHERE amount > {{{{least}}}} AND day >= {{{{since}}}} LIMIT {{{{rows}}}}",
                      {"least": "10.5", "since": "2026-01-15", "rows": "5"}, least="number", since="date", rows="number")
        assert _rows(answer) == [{"id": 2}]
        reason = _reason(_run(admin_client, conn, f"SELECT nothere FROM {table}"))
        assert reason.startswith("The database could not run the query: ") and "nothere" in reason
        wrong = _add(admin_client, kind, {**login, "database": database, "password": SECRET})
        assert _reason(_run(admin_client, wrong, "SELECT 1")) == NO_CONNECTION
    finally:
        cur.execute(f"DROP TABLE {table}")
        db.commit()
        db.close()
