"""The Webhook form, and the saved connections of the API, Webhook and Email destinations.

The Webhook form's Content Type, Signing Key and Payload Template had no effect.
An API connection was only ever used as a Bearer token, and an SMTP connection's
STARTTLS switch was not read (fixed 2026-12-31). Each test runs a pipeline.
"""

import io
import json
import urllib.error
import urllib.parse

import pytest

from revoluzen_flow.connections.tester import ConnectionTester
from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.ir.schema import Workflow
from revoluzen_flow.nodes import db_source, sinks
from revoluzen_flow.sinks.dedupe_store import get_dedupe_store
from revoluzen_flow.storage.database import Database
from revoluzen_flow.triggers.webhook_signing import SignatureError, new_secret, verify

HOOK = {"connector_type": "webhook", "connection_id": "c", "url": "https://hooks.example.com/a/SECRETPATH"}
API = {"connector_type": "rest_api", "connection_id": "c"}
MAIL = {"connector_type": "email", "connection_id": "c", "to_addresses": "a@example.com"}


@pytest.fixture
def run(tmp_path):
    def _run(params):
        source = tmp_path / "orders.csv"
        source.write_text('order_id,name\n1,"a ""b"" & c"\n2,n2\n', encoding="utf-8")
        workflow = Workflow(
            id="p1", name="p", connections=[{"from_step": "rows", "to_step": "send"}],
            steps=[{"id": "rows", "type": "csv_source", "params": {"file_path": str(source)}},
                   {"id": "send", "type": "destination", "params": params}])
        return WorkflowExecutor(data_dir=str(tmp_path)).execute_workflow(workflow, full_run=True)
    return _run


@pytest.fixture
def connection(monkeypatch):
    def _set(config, kind="rest_api"):
        monkeypatch.setattr(db_source, "_get_connection_config", lambda *a, **k: (dict(config), kind))
    return _set


@pytest.fixture
def web(monkeypatch):
    """Everything up to the socket is real: ``requests`` holds what would go out."""
    seen = {"requests": [], "contexts": [], "error": None}

    class Reply(io.BytesIO):
        status = 200

    class Opener:
        def open(self, request, timeout=None):
            seen["requests"].append(request)
            if seen["error"]:
                raise seen["error"]
            return Reply(b"ok")

    def opener(context=None):
        seen["contexts"].append(context)
        return Opener()

    monkeypatch.setattr(sinks, "_ssrf_check_url", lambda url, **k: None)
    monkeypatch.setattr(sinks, "_no_redirect_opener", opener)
    return seen


def header(request, name):
    return request.get_header(name.capitalize())


# ── Webhook ──

def test_webhook_sends_the_template_with_the_rows_filled_in(run, web):
    result = run({**HOOK, "payload_template": '{"text": "{row_count} rows", "rows": {data}}'})
    assert result.status == "success", result
    [request] = web["requests"]
    sent = json.loads(request.data)
    assert sent["text"] == "2 rows"
    assert sent["rows"][0] == {"order_id": 1, "name": 'a "b" & c'}
    assert header(request, "Content-Type") == "application/json"


def test_webhook_without_a_template_sends_the_rows_as_before(run, web):
    assert run(HOOK).status == "success"
    assert [r["order_id"] for r in json.loads(web["requests"][0].data)] == [1, 2]


def test_webhook_sends_form_fields(run, web):
    form = {**HOOK, "content_type": "application/x-www-form-urlencoded"}
    run({**form, "payload_template": "count={row_count}&rows={data}"})
    run(form)
    first, second = web["requests"]
    assert header(first, "Content-Type") == "application/x-www-form-urlencoded"
    fields = dict(urllib.parse.parse_qsl(first.data.decode()))
    assert fields["count"] == "2"
    assert json.loads(fields["rows"])[0]["name"] == 'a "b" & c'
    assert len(json.loads(dict(urllib.parse.parse_qsl(second.data.decode()))["data"])) == 2


def test_webhook_sends_plain_text(run, web):
    run({**HOOK, "content_type": "text/plain", "payload_template": "{row_count} rows"})
    [request] = web["requests"]
    assert request.data == b"2 rows"
    assert header(request, "Content-Type").startswith("text/plain")


def test_webhook_signs_what_it_sends(run, web):
    secret = new_secret()
    assert run({**HOOK, "secret": secret}).status == "success"
    [request] = web["requests"]
    headers = {n: header(request, n) for n in ("webhook-id", "webhook-timestamp", "webhook-signature")}
    assert verify(secret, headers, request.data).message_id
    with pytest.raises(SignatureError):
        verify(secret, headers, request.data + b" ")


def test_a_signing_key_that_cannot_sign_stops_the_run(run, web):
    result = run({**HOOK, "secret": "my secret"})
    assert result.status != "success" and "Signing Key" in str(result)
    assert web["requests"] == []


def test_webhook_settings_left_in_an_api_step_are_not_used(run, web):
    run({**API, "url": "https://api.example.com/in", "secret": new_secret(), "payload_template": "x",
         "content_type": "text/plain"})
    [request] = web["requests"]
    assert len(json.loads(request.data)) == 2
    assert header(request, "webhook-signature") is None


def test_webhook_uses_the_address_of_a_slack_connection(run, web, connection):
    connection({"webhook_url": "https://hooks.example.com/slack", "username": "Bot"}, "slack")
    assert run({**HOOK, "url": "", "payload_template": '{"text": "hi"}'}).status == "success"
    [request] = web["requests"]
    assert request.full_url == "https://hooks.example.com/slack"
    assert header(request, "Authorization") is None


def test_an_error_does_not_show_a_webhook_address_or_a_key(run, web, connection):
    web["error"] = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
    hook = str(run(HOOK))
    connection({"base_url": "https://api.example.com", "auth_type": "api_key_query", "token": "QKEY"})
    api = str(run({**API, "url": "/orders"}))
    assert "404 from hooks.example.com" in hook and "SECRETPATH" not in hook
    assert "404 from https://api.example.com/orders" in api and "QKEY" not in api


# ── API connections ──

@pytest.mark.parametrize("sign_in, name, value", [
    ({"auth_type": "bearer", "token": "T"}, "Authorization", "Bearer T"),
    ({"token": "T"}, "Authorization", "Bearer T"),
    ({"auth_type": "oauth2", "token": "T"}, "Authorization", "Bearer T"),
    ({"auth_type": "api_key", "token": "K", "api_key_header": "X-Key"}, "X-Key", "K"),
    ({"auth_type": "basic", "username": "u", "password": "p"}, "Authorization", "Basic dTpw"),
    ({"auth_type": "custom_header", "custom_header_name": "X-Auth", "custom_header_value": "V"}, "X-Auth", "V"),
    ({"auth_type": "none", "token": "left over", "headers": "X-Team: data"}, "X-Team", "data"),
    ({"auth_type": "none", "token": "left over"}, "Authorization", None),
])
def test_api_signs_in_the_way_its_connection_says(run, web, connection, sign_in, name, value):
    connection({"base_url": "https://api.example.com/v1/", **sign_in})
    assert run({**API, "url": "/orders"}).status == "success"
    [request] = web["requests"]
    assert request.full_url == "https://api.example.com/v1/orders"
    assert header(request, name) == value


def test_api_key_in_the_address(run, web, connection):
    connection({"base_url": "https://api.example.com", "auth_type": "api_key_query", "api_key_param": "k", "token": "K"})
    run({**API, "url": "https://api.example.com/in?x=1"})
    assert web["requests"][0].full_url == "https://api.example.com/in?x=1&k=K"


def test_a_connections_sign_in_is_not_sent_to_another_site(run, web, connection):
    elsewhere = {**API, "url": "https://other.example.org/in"}
    connection({"base_url": "https://api.example.com", "auth_type": "basic", "username": "u", "password": "p"})
    result = run(elsewhere)
    assert result.status != "success" and "different site" in str(result)
    assert web["requests"] == []
    connection({"base_url": "https://api.example.com", "auth_type": "none"})
    assert run(elsewhere).status == "success"  # nothing secret goes with it


def test_oauth_client_credentials(run, web, connection, monkeypatch):
    from revoluzen_flow.connections import http_auth

    monkeypatch.setattr(http_auth, "_client_credentials_token", lambda *a: "FETCHED")
    connection({"base_url": "https://api.example.com", "auth_type": "oauth2_cc"})
    run(API)
    assert header(web["requests"][0], "Authorization") == "Bearer FETCHED"


def test_the_steps_own_sign_in_replaces_the_connections(run, web, connection):
    connection({"base_url": "https://api.example.com", "auth_type": "api_key", "api_key_header": "X-Key",
                "token": "K", "headers": "X-Team: data"})
    run({**API, "auth_type": "bearer", "bearer_token": "STEP"})
    [request] = web["requests"]
    assert header(request, "Authorization") == "Bearer STEP"
    assert header(request, "X-Key") is None and header(request, "X-Team") == "data"


def test_verify_ssl_of_the_connection_is_followed(run, web, connection):
    connection({"base_url": "https://api.example.com"})
    run(API)
    connection({"base_url": "https://api.example.com", "ssl_verify": False})
    run(API)
    assert web["contexts"][0] is None and web["contexts"][1].check_hostname is False


# ── Email connections ──

@pytest.fixture
def mail(monkeypatch):
    seen = []

    def server(kind):
        class Server:
            def __init__(self, host, port, timeout=None):
                self.log = {"kind": kind, "host": host, "port": port, "starttls": False, "login": None}
                seen.append(self.log)
            def ehlo(self): return 250, b"mail"
            def starttls(self): self.log["starttls"] = True
            def login(self, *a): self.log["login"] = a
            def send_message(self, msg): self.log["from"] = msg["From"]
            def sendmail(self, *a): pass
            def quit(self): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
        return Server

    monkeypatch.setattr(sinks.smtplib, "SMTP", server("plain"))
    monkeypatch.setattr(sinks.smtplib, "SMTP_SSL", server("ssl"))
    return seen


@pytest.mark.parametrize("config, kind, starttls", [
    ({"tls": True}, "plain", True), ({"tls": "true"}, "plain", True), ({}, "plain", True),
    ({"tls": False}, "plain", False), ({"tls": "false"}, "plain", False),
    ({"port": 465}, "ssl", False),
])
def test_starttls_is_the_connections(run, mail, connection, config, kind, starttls):
    smtp = {"host": "mail", "port": 25, "username": "u", "password": "p", **config}
    connection(smtp, "smtp")
    assert run({**MAIL, "use_tls": not starttls}).status == "success"
    ConnectionTester()._test_smtp(smtp)
    assert [(m["kind"], m["starttls"], m["login"]) for m in mail] == [(kind, starttls, ("u", "p"))] * 2


def test_sendgrid_connection(run, mail, connection):
    connection({"api_key": "SG.x", "from_email": "me@example.com", "from_name": "My Team"}, "sendgrid")
    assert run(MAIL).status == "success"
    [m] = mail
    assert (m["host"], m["port"], m["starttls"]) == ("smtp.sendgrid.net", 587, True)
    assert m["login"] == ("apikey", "SG.x") and m["from"] == "My Team <me@example.com>"

# ── Send Each Row Once, with signing and templates ──

@pytest.fixture
def memory(tmp_path):
    store = get_dedupe_store()
    before, db = store._db, Database(str(tmp_path / "flow.db"))
    store.set_db(db)
    yield
    store.set_db(before)
    db.close()


ONCE = {**HOOK, "batch_mode": "per_record", "idempotency_key": "{order_id}", "max_retries": 0,
        "payload_template": '{"n": {row_count}, "rows": {data}}'}


def sent_ids(web):
    return [json.loads(r.data)["rows"][0]["order_id"] for r in web["requests"]]


def test_signing_and_templates_do_not_change_which_rows_are_left_out(run, web, memory):
    assert run({**ONCE, "secret": new_secret()}).status == "success"
    assert run({**ONCE, "secret": new_secret()}).status == "success"
    assert run({**ONCE, "content_type": "text/plain", "payload_template": "other {data}"}).status == "success"
    assert sent_ids(web) == [1, 2]


def test_rows_are_remembered_only_after_a_successful_send(run, web, memory):
    assert run({**ONCE, "secret": "not a key"}).status != "success"  # stopped before the send
    web["error"] = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
    assert run({**ONCE, "secret": new_secret()}).status != "success"
    web["error"], web["requests"][:] = None, []
    assert run({**ONCE, "secret": new_secret()}).status == "success"
    assert sent_ids(web) == [1, 2]


# ── No secret in a run result or a log ──

@pytest.mark.parametrize("step, config", [
    ({**HOOK, "url": "https://hooks.example.com/a/TOPSECRET b"}, None),
    ({**HOOK, "secret": "TOPSECRET"}, None),
    ({**HOOK, "headers": {"X-Key": "TOPSECRET\nx"}}, None),
    ({**API, "url": "https://api.example.com/in", "auth_type": "bearer", "bearer_token": "TOPSECRET\nx"}, None),
    (API, {"base_url": "https://api.example.com", "auth_type": "custom_header",
           "custom_header_name": "X-Auth", "custom_header_value": "TOPSECRET\nx"}),
    (API, {"base_url": "https://api.example.com/a b", "auth_type": "api_key_query", "token": "TOPSECRET"}),
])
def test_no_secret_in_errors_or_logs(run, connection, monkeypatch, caplog, step, config):
    """The real HTTP library refuses these before it opens a connection."""
    monkeypatch.setattr(sinks, "_ssrf_check_url", lambda url, **k: None)
    if config:
        connection(config)
    caplog.set_level("DEBUG")
    result = run({**step, "max_retries": 0})
    assert result.status != "success"
    assert "TOPSECRET" not in str(result) and "TOPSECRET" not in caplog.text
