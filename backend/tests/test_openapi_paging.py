"""A connector generated from an OpenAPI spec reads every page (2026-12-07).

Found while filming: an endpoint `GET /deliveries` with `limit` and `offset`
became a connector with no paging and no parameters, so a pipeline read 100 of
240 rows and a `limit` set on the step went nowhere. The draft now declares the
operation's query and path parameters and the common ways an API pages, and
warns when it cannot tell how to reach the next page.
"""

from __future__ import annotations

import asyncio
import csv
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import duckdb
import pytest

from revoluzen_flow.connectors import rest_framework as rf
from revoluzen_flow.connectors.openapi_import import manifest_from_openapi

DELIVERIES = [{"id": i, "status": "open" if i % 2 else "closed"} for i in range(240)]
SEEN: list[dict[str, str]] = []

_ROWS = {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "integer"}}}}


def _spec(base: str = "https://api.partner.test", parameters=None, reply=None, headers=None) -> dict:
    if parameters is None:
        parameters = [
            {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 100, "maximum": 500}},
            {"name": "offset", "in": "query", "schema": {"type": "integer", "default": 0}},
            {"name": "status", "in": "query", "description": "Only deliveries in this state",
             "schema": {"type": "string", "enum": ["open", "closed"]}},
        ]
    ok = {"description": "ok", "content": {"application/json": {"schema": reply or {
        "type": "object", "properties": {"items": _ROWS, "total": {"type": "integer"}}}}}}
    if headers:
        ok["headers"] = headers
    return {
        "openapi": "3.0.0",
        "info": {"title": "Partner API"},
        "servers": [{"url": base}],
        "paths": {"/deliveries": {"get": {"operationId": "listDeliveries", "summary": "List deliveries",
                                          "parameters": parameters, "responses": {"200": ok}}}},
    }


def _stream(spec: dict, warnings: list[str] | None = None) -> tuple[dict, dict]:
    manifest = manifest_from_openapi(spec, connector_id="partner", warnings=warnings)
    return manifest, manifest["streams"][0]


# ── What the draft declares ──────────────────────────────────────────────────

def test_limit_and_offset_become_offset_paging():
    manifest, stream = _stream(_spec())
    assert stream["data_path"] == "items"
    assert stream["pagination"] == {"type": "offset_limit", "offset_param": "offset", "limit_param": "limit",
                                    "page_size": 100, "max_pages": 500}
    # The runtime fills offset itself; limit and status are settings on the step.
    assert stream["query"] == {"limit": "{limit}", "status": "{status}"}
    params = {p["name"]: p for p in manifest["params"]}
    assert "offset" not in params
    assert params["limit"]["in"] == "query" and params["limit"]["streams"] == ["listdeliveries"]
    assert "page size" in params["limit"]["label"]
    assert params["limit"]["default"] == "100"
    assert params["status"]["options"] == ["open", "closed"]
    assert params["status"]["description"] == "Only deliveries in this state"
    assert params["status"]["required"] is False


def test_page_size_is_kept_within_the_spec_maximum():
    parameters = [{"name": "limit", "in": "query", "schema": {"type": "integer", "default": 1000, "maximum": 200}},
                  {"name": "offset", "in": "query", "schema": {"type": "integer"}}]
    assert _stream(_spec(parameters=parameters))[1]["pagination"]["page_size"] == 200


def test_page_numbers_counting_from_zero():
    parameters = [{"name": "page", "in": "query", "schema": {"type": "integer", "minimum": 0}},
                  {"name": "per_page", "in": "query", "schema": {"type": "integer", "default": 25}}]
    pagination = _stream(_spec(parameters=parameters))[1]["pagination"]
    assert pagination["type"] == "page_number"
    assert (pagination["page_param"], pagination["page_size_param"]) == ("page", "per_page")
    assert (pagination["start_page"], pagination["page_size"]) == (0, 25)


def test_a_page_parameter_without_a_size_sends_no_size():
    parameters = [{"name": "page", "in": "query", "schema": {"type": "integer"}}]
    pagination = _stream(_spec(parameters=parameters))[1]["pagination"]
    assert pagination["page_size_param"] == "" and pagination["start_page"] == 1


def test_a_cursor_parameter_with_a_cursor_in_the_reply():
    parameters = [{"name": "page_token", "in": "query", "schema": {"type": "string"}}]
    reply = {"type": "object", "properties": {"items": _ROWS, "meta": {
        "type": "object", "properties": {"next_page_token": {"type": "string"}}}}}
    stream = _stream(_spec(parameters=parameters, reply=reply))[1]
    assert stream["pagination"]["type"] == "cursor"
    assert stream["pagination"]["cursor_param"] == "page_token"
    assert stream["pagination"]["cursor_field"] == "meta.next_page_token"
    assert "query" not in stream


def test_a_next_link_in_the_reply():
    reply = {"type": "object", "properties": {"items": _ROWS, "next": {"type": "string", "format": "uri"}}}
    pagination = _stream(_spec(parameters=[], reply=reply))[1]["pagination"]
    assert pagination == {"type": "url", "next_url_path": "next", "max_pages": 500}


def test_a_link_header():
    pagination = _stream(_spec(parameters=[], headers={"Link": {"schema": {"type": "string"}}}))[1]["pagination"]
    assert pagination["type"] == "link_header"


def test_paging_it_cannot_follow_is_a_clear_warning():
    # Stripe-style: `starting_after` takes the last record's id, which no
    # reply field names. The draft must say a run reads one page.
    parameters = [{"name": "limit", "in": "query", "schema": {"type": "integer"}},
                  {"name": "starting_after", "in": "query", "schema": {"type": "string"}}]
    reply = {"type": "object", "properties": {"data": _ROWS, "has_more": {"type": "boolean"}}}
    warnings: list[str] = []
    stream = _stream(_spec(parameters=parameters, reply=reply), warnings)[1]
    assert "pagination" not in stream
    assert stream["query"] == {"limit": "{limit}", "starting_after": "{starting_after}"}
    assert len(warnings) == 1
    assert "listdeliveries" in warnings[0] and "first page only" in warnings[0]


def test_an_endpoint_with_no_paging_signs_gets_no_warning():
    warnings: list[str] = []
    stream = _stream(_spec(parameters=[], reply=_ROWS), warnings)[1]
    assert "pagination" not in stream and warnings == []


def test_path_parameters_and_awkward_names():
    spec = _spec(parameters=[
        {"name": "page[size]", "in": "query", "schema": {"type": "integer"}},
        {"name": "stream", "in": "query", "schema": {"type": "string"}},
    ])
    spec["paths"]["/depots/{depot-id}/deliveries"] = {
        "parameters": [{"name": "depot-id", "in": "path", "required": True, "schema": {"type": "string"}}],
        "get": {"operationId": "depotDeliveries"},
    }
    manifest = manifest_from_openapi(spec)
    params = {p["name"]: p for p in manifest["params"]}
    first, second = manifest["streams"]
    # Step settings keep to names a template can hold and never clash with the step's own.
    assert first["query"] == {"page[size]": "{page_size}", "stream": "{q_stream}"}
    assert second["path"] == "/depots/{depot_id}/deliveries"
    assert params["depot_id"]["in"] == "path" and params["depot_id"]["required"] is True
    assert params["depot_id"]["streams"] == ["depotdeliveries"]


def test_a_query_key_from_the_sign_in_is_not_asked_twice():
    spec = _spec(parameters=[{"name": "apikey", "in": "query", "schema": {"type": "string"}}])
    spec["components"] = {"securitySchemes": {"Key": {"type": "apiKey", "in": "query", "name": "apikey"}}}
    spec["security"] = [{"Key": []}]
    manifest, stream = _stream(spec)
    assert "query" not in stream
    assert not any(p.get("in") for p in manifest["params"])


def test_the_draft_endpoint_shows_the_warning():
    from revoluzen_flow.api.connector_authoring import FromOpenApiRequest, author_from_openapi

    parameters = [{"name": "limit", "in": "query", "schema": {"type": "integer"}}]
    reply = {"type": "object", "properties": {"data": _ROWS, "has_more": {"type": "boolean"}}}
    result = asyncio.run(author_from_openapi(FromOpenApiRequest(
        connector_id="partner", openapi_spec=_spec(parameters=parameters, reply=reply))))
    assert any("first page only" in w for w in result.validation["warnings"])


# ── The runtime ──────────────────────────────────────────────────────────────

def test_page_number_without_a_size_and_from_zero(monkeypatch):
    urls: list[str] = []

    def request(url, headers, **kwargs):
        urls.append(url)
        page = int(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["page"])
        return {"items": [{"id": page}] if page < 3 else []}, {}

    monkeypatch.setattr(rf, "_http_request", request)
    manifest = rf.RestConnectorManifest(id="t", name="t", base_url="https://api.partner.test")
    stream = {"path": "/x", "data_path": "items",
              "pagination": {"type": "page_number", "page_param": "page", "page_size_param": "", "start_page": 0}}
    rows = rf._execute_stream(manifest, stream, {})
    assert [r["id"] for r in rows] == [0, 1, 2]
    queries = [urllib.parse.urlsplit(u).query for u in urls]
    assert queries == ["page=0", "page=1", "page=2", "page=3"]


# ── A pipeline run against a local partner API ──────────────────────────────

class _Partner(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        parts = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(parts.query))
        SEEN.append(q)
        if parts.path != "/deliveries":
            self.send_response(404)
            self.end_headers()
            return
        rows = [d for d in DELIVERIES if d["status"] == q["status"]] if q.get("status") else DELIVERIES
        offset, limit = int(q.get("offset", 0)), min(int(q.get("limit", 100)), 500)
        body = json.dumps({"items": rows[offset:offset + limit], "total": len(rows)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def partner(monkeypatch, tmp_path):
    monkeypatch.setenv(rf.API_SOURCE_ALLOW_PRIVATE_ENV, "1")
    monkeypatch.setattr(rf, "_USER_MANIFEST_DIR", str(tmp_path / "manifests"))
    http = ThreadingHTTPServer(("127.0.0.1", 0), _Partner)
    thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    SEEN.clear()
    base = f"http://127.0.0.1:{http.server_address[1]}"
    rf.save_user_manifest(manifest_from_openapi(_spec(base), connector_id="partner_api"))
    try:
        yield base
    finally:
        http.shutdown()
        http.server_close()
        monkeypatch.undo()
        rf.load_manifests(force=True)


def _run(tmp_path, **step_params) -> list[dict]:
    from revoluzen_flow.engine.executor import WorkflowExecutor
    from revoluzen_flow.ir.schema import Step, StepConnection, StepType, Workflow

    out = tmp_path / "deliveries.csv"
    source = Step(id="src", type=StepType.SAAS_CONNECTOR,
                  params={"connector_id": "partner_api", "stream": "listdeliveries", **step_params})
    write = Step(id="out", type=StepType.DESTINATION, params={"connector_type": "csv", "file_path": str(out)})
    workflow = Workflow(id="wf-openapi-paging", name="partner deliveries", steps=[source, write],
                        connections=[StepConnection(from_step="src", to_step="out")])
    result = WorkflowExecutor(data_dir=str(tmp_path), app_state={"data_dir": str(tmp_path)}).execute_workflow(workflow)
    assert result.status == "success", result.step_results
    with open(out, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_a_pipeline_reads_every_delivery(partner, tmp_path):
    rows = _run(tmp_path)
    assert sorted(int(r["id"]) for r in rows) == list(range(240))
    assert [q.get("offset", "0") for q in SEEN] == ["0", "100", "200"]


def test_limit_on_the_step_sets_the_page_size_and_every_page_is_still_read(partner, tmp_path):
    rows = _run(tmp_path, limit="50")
    assert len(rows) == 240
    assert {q["limit"] for q in SEEN} == {"50"}
    assert len(SEEN) == 5


def test_a_filter_on_the_step_is_sent(partner, tmp_path):
    rows = _run(tmp_path, status="open")
    assert len(rows) == 120 and {r["status"] for r in rows} == {"open"}
    assert all(q["status"] == "open" for q in SEEN)


def test_the_node_reads_every_delivery_without_the_executor(partner):
    from types import SimpleNamespace

    ctx = SimpleNamespace(conn=duckdb.connect(), app_state={}, preview_mode=False)
    rel = rf.SaaSConnectorNode({"connector_id": "partner_api", "stream": "listdeliveries"}).execute(ctx)
    assert len(rel.fetchall()) == 240
