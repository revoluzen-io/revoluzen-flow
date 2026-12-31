"""The Email and API destinations follow the settings their forms save.

The forms saved names the steps did not read, so the message, the attachment
format, the sign-in and the batch size had no effect (fixed 2026-12-31). Each
test runs a pipeline with the settings as ``ConfigPanel.tsx`` saves them.
"""

import base64
import io
import json

import pytest

from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import Workflow
from revoluzen_flow.nodes import db_source, sinks
from revoluzen_flow.sinks.dedupe_store import get_dedupe_store
from revoluzen_flow.storage.database import Database

# A network destination must name a connection. This one is not found, so the
# step's own fields are used; the tests that need a connection give one.
SMTP = {"connector_type": "email", "connection_id": "c", "smtp_host": "mail", "to_addresses": "a@example.com, b@example.com"}
API = {"connector_type": "rest_api", "connection_id": "c", "url": "https://api.example.com/in"}


@pytest.fixture
def run(tmp_path):
    def _run(params, rows=5):
        source = tmp_path / "orders.csv"
        source.write_text("order_id,name\n" + "".join(f"{i},n{i}\n" for i in range(1, rows + 1)), encoding="utf-8")
        workflow = Workflow(
            id="p1", name="p", connections=[{"from_step": "rows", "to_step": "send"}],
            steps=[{"id": "rows", "type": "csv_source", "params": {"file_path": str(source)}},
                   {"id": "send", "type": "destination", "params": params}])
        return WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(workflow, full_run=True)
    return _run


@pytest.fixture
def mail(monkeypatch):
    seen = {"messages": [], "logins": []}

    class Server:
        def __init__(self, *a, **k): pass
        def starttls(self): pass
        def quit(self): pass
        def login(self, *a): seen["logins"].append(a)
        def send_message(self, msg): seen["messages"].append(msg)

    monkeypatch.setattr(sinks.smtplib, "SMTP", Server)
    return seen


@pytest.fixture
def api(monkeypatch):
    sent = []
    monkeypatch.setattr(sinks.ApiSinkNode, "_send_request",
                        lambda self, url, method, headers, body: sent.append((headers, json.loads(body))))
    return sent


def text_of(msg):
    return msg.get_body().get_content().strip()


def files_of(msg):
    return {a.get_filename(): a.get_content() for a in msg.iter_attachments()}


# ── Email ──

def test_email_uses_the_names_the_form_saves(run, mail):
    result = run({**SMTP, "username": "me@example.com", "password": "pw", "body": "Hello team",
                  "attachment_format": "json"})
    assert result.status == "success", result
    [msg] = mail["messages"]
    assert mail["logins"] == [("me@example.com", "pw")]
    assert msg["From"] == "me@example.com"
    assert text_of(msg) == "Hello team"
    assert len(json.loads(files_of(msg)["pipeline_output.json"])) == 5


def test_email_still_reads_the_older_names(run, mail):
    result = run({**SMTP, "smtp_user": "old@example.com", "smtp_password": "pw", "body_text": "Old text",
                  "attach_format": "parquet"})
    assert result.status == "success", result
    [msg] = mail["messages"]
    assert mail["logins"] == [("old@example.com", "pw")]
    assert text_of(msg) == "Old text"
    assert list(files_of(msg)) == ["pipeline_output.parquet"]


def test_what_the_form_saved_wins_over_an_older_name(run, mail):
    run({**SMTP, "body": "New", "body_text": "Old", "attachment_format": "csv", "attach_format": "json"})
    [msg] = mail["messages"]
    assert text_of(msg) == "New"
    assert list(files_of(msg)) == ["pipeline_output.csv"]


def test_email_attaches_an_excel_file(run, mail):
    import openpyxl

    assert run({**SMTP, "attachment_format": "xlsx"}).status == "success"
    sheet = openpyxl.load_workbook(io.BytesIO(files_of(mail["messages"][0])["pipeline_output.xlsx"])).active
    assert [c.value for c in sheet[1]] == ["order_id", "name"]
    assert sheet.max_row == 6


def test_email_without_an_attachment(run, mail):
    assert run({**SMTP, "attachment_format": "none"}).status == "success"
    [msg] = mail["messages"]
    assert files_of(msg) == {}
    assert "Rows: 5" in text_of(msg) and "attached" not in text_of(msg)


def test_email_fills_in_the_row_count_and_the_date(run, mail):
    run({**SMTP, "subject": "Orders {date}", "body": "{row_count} rows"})
    [msg] = mail["messages"]
    assert text_of(msg) == "5 rows"
    assert msg["Subject"].startswith("Orders 20") and "{" not in msg["Subject"]


def test_an_attachment_format_the_step_does_not_have_stops_the_run(run, mail):
    result = run({**SMTP, "attachment_format": "pdf"})
    assert result.status != "success"
    assert mail["messages"] == []
    assert "'pdf'" in str(result)


# ── API ──

def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


@pytest.mark.parametrize("sign_in, header, value", [
    ({"auth_type": "bearer", "bearer_token": "T"}, "Authorization", "Bearer T"),
    ({"auth_type": "basic", "username": "u", "password": "p"}, "Authorization", basic("u", "p")),
    ({"auth_type": "api_key", "api_key_value": "K"}, "X-API-Key", "K"),
    ({"auth_type": "api_key", "api_key_value": "K", "api_key_header": "X-Key"}, "X-Key", "K"),
])
def test_api_signs_in_with_what_the_form_saves(run, api, sign_in, header, value):
    assert run({**API, **sign_in}).status == "success"
    [(headers, _)] = api
    assert headers[header] == value


def test_sign_in_left_over_from_another_choice_is_not_sent(run, api):
    run({**API, "auth_type": "none", "bearer_token": "T"})
    run({**API, "connector_type": "webhook", "auth_type": "bearer", "bearer_token": "T"})
    assert len(api) == 2
    assert all("Authorization" not in headers for headers, _ in api)


def test_a_typed_header_wins_then_the_step_then_the_connection(run, api, monkeypatch):
    monkeypatch.setattr(db_source, "_get_connection_config",
                        lambda *a, **k: ({"base_url": "https://api.example.com", "token": "CONN"}, "rest_api"))
    signed = {**API, "auth_type": "bearer", "bearer_token": "STEP"}
    run(API)
    run(signed)
    run({**signed, "headers": {"Authorization": "TYPED"}})
    assert [headers["Authorization"] for headers, _ in api] == ["Bearer CONN", "Bearer STEP", "TYPED"]


def test_api_sends_as_many_rows_in_a_request_as_batch_size(run, api):
    assert run({**API, "batch_size": 2}).status == "success"
    assert [[r["order_id"] for r in body] for _, body in api] == [[1, 2], [3, 4], [5]]


@pytest.mark.parametrize("size", [None, "", 0])
def test_without_a_batch_size_all_rows_go_in_one_request(run, api, size):
    assert run({**API, "batch_size": size}).status == "success"
    assert [len(body) for _, body in api] == [5]


@pytest.mark.parametrize("size", [-1, "many"])
def test_a_batch_size_that_is_not_a_number_of_rows_stops_the_run(run, api, size):
    result = run({**API, "batch_size": size})
    assert result.status != "success"
    assert api == []


def test_no_rows_is_still_one_request(run, api):
    assert run({**API, "batch_size": 2}, rows=0).status == "success"
    assert [body for _, body in api] == [[]]


def test_a_failure_part_way_repeats_only_the_batches_not_sent(run, monkeypatch, tmp_path):
    store = get_dedupe_store()
    before, db = store._db, Database(str(tmp_path / "flow.db"))
    store.set_db(db)
    sent, broken = [], [True]

    def send(self, url, method, headers, body):
        ids = [r["order_id"] for r in json.loads(body)]
        if broken[0] and 3 in ids:
            raise ValueError("the server is down")
        sent.append(ids)

    monkeypatch.setattr(sinks.ApiSinkNode, "_send_request", send)
    try:
        settings = {**API, "batch_size": 2, "idempotency_key": "{order_id}"}
        assert run(settings).status != "success"
        broken[0] = False
        assert run(settings).status == "success"
        assert sent == [[1, 2], [3, 4], [5]]
    finally:
        store.set_db(before)
        db.close()


def test_the_step_lists_only_settings_it_uses():
    api_names = {p["name"] for p in sinks.ApiSinkNode.param_schema()}
    assert "on_error" not in api_names and "on_error" not in sinks.ApiSinkNode.default_params()
    assert {"batch_size", "auth_type", "bearer_token", "username", "password", "api_key_header",
            "api_key_value"} <= api_names
    assert {"username", "password", "body", "attachment_format"} <= {
        p["name"] for p in sinks.EmailSinkNode.param_schema()}
