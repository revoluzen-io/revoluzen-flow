"""REVOLUZEN_FLOW_AIR_GAPPED=1 suppresses every call the product makes on its own.

Each test turns the flag on and replaces every way out of the process
(httpx transports, urllib, raw sockets / DNS, http.client, subprocess) with a
stand-in that records the attempt and raises. Many call sites swallow errors
on purpose (telemetry, update check), so the tests assert on the recorded
attempts, not only on exceptions.

The list of call sites here matches the "What the flag turns off" table in
docs/install/security-hardening.md. Add a test here when you add a row there.
"""

from __future__ import annotations

import asyncio
import http.client
import socket
import subprocess
import sys
import types
import urllib.request

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from revoluzen_flow.connections import runtime
from revoluzen_flow.connections.runtime import AIR_GAPPED_STATUS, AirGappedError


@pytest.fixture
def air_gapped(monkeypatch):
    monkeypatch.setenv("REVOLUZEN_FLOW_AIR_GAPPED", "1")


@pytest.fixture
def no_network(monkeypatch):
    """Every outbound path records the attempt and fails loudly."""
    attempts: list[str] = []

    def _record(kind, args):
        target = repr(args)
        # Loopback never leaves the machine (the Ollama autoprobe on
        # 127.0.0.1:11434 is allowed air-gapped). Act as if nothing listens.
        if any(h in target for h in ("127.0.0.1", "'localhost'", "//localhost", "::1")):
            raise ConnectionRefusedError("air-gap test: nothing listens on loopback")
        attempts.append(f"{kind}: {target[:200]}")
        raise AssertionError(f"air-gap test: network attempt via {kind}")

    def refuse(kind):
        def _refuse(*args, **kwargs):
            _record(kind, args)
        return _refuse

    async def refuse_async(*args, **kwargs):
        _record("httpx async", args)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse("httpx"))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)
    monkeypatch.setattr(urllib.request, "urlopen", refuse("urlopen"))
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", refuse("urllib opener"))
    monkeypatch.setattr(socket, "getaddrinfo", refuse("getaddrinfo"))
    monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
    monkeypatch.setattr(http.client.HTTPConnection, "connect", refuse("http.client"))
    # Only pip is refused: on Windows platform.machine() shells out to `ver`.
    real_run = subprocess.run

    def pip_refusing_run(cmd, *args, **kwargs):
        if "pip" in " ".join(map(str, cmd if isinstance(cmd, (list, tuple)) else [cmd])):
            attempts.append(f"pip: {cmd}")
            raise AssertionError("air-gap test: pip run while air-gapped")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", pip_refusing_run)
    return attempts


# ── The flag itself ──────────────────────────────────────────────────


def test_air_gap_blocks_is_off_by_default(monkeypatch):
    monkeypatch.delenv("REVOLUZEN_FLOW_AIR_GAPPED", raising=False)
    assert runtime.air_gap_blocks("anything") is False


def test_air_gap_blocks_logs_once_per_kind(air_gapped, caplog, monkeypatch):
    monkeypatch.setattr(runtime, "_air_gap_logged", set())
    with caplog.at_level("DEBUG", logger=runtime.logger.name):
        assert runtime.air_gap_blocks("air_gap test call") is True
        assert runtime.air_gap_blocks("air_gap test call") is True
    infos = [r for r in caplog.records if r.levelname == "INFO"]
    assert len(infos) == 1 and "air-gapped: skipped air_gap test call" in infos[0].getMessage()


# ── Telemetry ────────────────────────────────────────────────────────


def test_air_gap_telemetry_is_never_queued(air_gapped, no_network, monkeypatch):
    from revoluzen_flow.telemetry import sender

    sender._reset_for_tests()
    monkeypatch.setattr(sender, "is_telemetry_enabled", lambda db: True)  # consent given
    queued = asyncio.run(sender.send_event("startup", db=None, revoluzen_flow_version="1.0.0"))
    assert queued is False
    assert sender.get_queue().size() == 0
    assert no_network == []
    sender._reset_for_tests()


def test_air_gap_telemetry_send_never_posts(air_gapped, no_network):
    from revoluzen_flow.telemetry import sender

    class LoudClient:
        posted = 0

        async def post(self, *a, **k):
            LoudClient.posted += 1
            raise AssertionError("telemetry POST while air-gapped")

    ok = asyncio.run(sender._send_one(LoudClient(), sender._QueuedEvent(payload={})))
    assert ok is False and LoudClient.posted == 0
    assert no_network == []


# ── Update check ─────────────────────────────────────────────────────


def test_air_gap_update_check_reports_disabled(air_gapped, no_network):
    from revoluzen_flow.api import app_meta as app_meta_api

    body = asyncio.run(app_meta_api.update_check())
    assert body["checked"] is False
    assert body["air_gapped"] is True
    assert body["reason"] == AIR_GAPPED_STATUS
    assert no_network == []


# ── OpenRouter price feed + model list ───────────────────────────────


def _ai_client():
    from revoluzen_flow.api import ai as ai_api

    ai_api._OR_CACHE["data"] = None
    ai_api._OR_CACHE["fetched_at"] = 0.0
    ai_api._OR_MODELS_CACHE["data"] = None
    ai_api._OR_MODELS_CACHE["fetched_at"] = 0.0
    app = FastAPI()
    app.include_router(ai_api.router)
    return TestClient(app)


def test_air_gap_openrouter_models_skipped(air_gapped, no_network):
    resp = _ai_client().get("/api/ai/openrouter/models?force=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "unavailable"
    assert body["notice"] == AIR_GAPPED_STATUS
    assert no_network == []


def test_air_gap_provider_compare_uses_fallback(air_gapped, no_network, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    resp = _ai_client().get("/api/ai/providers/compare?force=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "fallback"
    assert body["notice"] == AIR_GAPPED_STATUS
    assert no_network == []


# ── Ollama model pull ────────────────────────────────────────────────


def test_air_gap_ollama_pull_refused_with_403(air_gapped, no_network, monkeypatch):
    from revoluzen_flow.api import ollama as ollama_api

    monkeypatch.setattr(ollama_api, "_require_model_management", lambda request: None)
    resp = asyncio.run(ollama_api.ollama_pull(ollama_api.PullRequest(model="llama3"), request=None))
    assert resp.status_code == 403
    assert b'"status":"disabled: air-gapped"' in resp.body
    assert no_network == []


# ── API Explorer reference specs ─────────────────────────────────────


def test_air_gap_explorer_reference_refused_with_403(air_gapped, no_network):
    from revoluzen_flow.api import api_explorer as explorer

    with pytest.raises(HTTPException) as info:
        asyncio.run(explorer.import_reference(explorer.ReferenceRequest(reference="stripe")))
    assert info.value.status_code == 403
    assert AIR_GAPPED_STATUS in info.value.detail
    assert no_network == []


# ── HuggingFace model downloads (sentence-transformers) ─────────────


@pytest.fixture
def fake_sentence_transformers(monkeypatch):
    """A stand-in module: records constructor kwargs, never downloads."""
    calls: list[tuple[str, dict]] = []

    class _Vectors(list):
        def tolist(self):
            return [list(v) for v in self]

    class SentenceTransformer:
        def __init__(self, name, **kwargs):
            calls.append((name, kwargs))

        def encode(self, texts, **kwargs):
            return _Vectors([[0.1, 0.2] for _ in texts])

    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = SentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    # Restore HF_* afterwards even though the helper only setdefault()s them.
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    return calls


def test_air_gap_vector_db_embeddings_load_local_only(air_gapped, no_network, fake_sentence_transformers):
    import os

    from revoluzen_flow.connectors import vector_db

    vectors = vector_db._embed_texts(["a"], "sentence_transformers", "", "")
    assert vectors == [[0.1, 0.2]]
    assert fake_sentence_transformers == [("all-MiniLM-L6-v2", {"local_files_only": True})]
    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert no_network == []


def test_air_gap_embedder_node_loads_local_only(air_gapped, no_network, fake_sentence_transformers):
    from revoluzen_flow.nodes import ai as ai_nodes

    ai_nodes._embed_batch("sentence_transformers", "", ["a"], 2)
    assert fake_sentence_transformers == [("all-MiniLM-L6-v2", {"local_files_only": True})]
    assert no_network == []


def test_hf_download_allowed_when_not_air_gapped(monkeypatch, fake_sentence_transformers):
    monkeypatch.delenv("REVOLUZEN_FLOW_AIR_GAPPED", raising=False)
    from revoluzen_flow.connectors import vector_db

    vector_db._embed_texts(["a"], "sentence_transformers", "my-model", "")
    assert fake_sentence_transformers == [("my-model", {})]


# ── Driver add-ons (pip) ─────────────────────────────────────────────


@pytest.fixture
def installer(monkeypatch):
    from revoluzen_flow.connections import addon_installer

    monkeypatch.setattr(addon_installer, "_jobs", {})
    monkeypatch.setattr(addon_installer, "installs_allowed", lambda: True)
    monkeypatch.setattr(addon_installer, "pip_available", lambda: True)
    monkeypatch.delenv("PIP_INDEX_URL", raising=False)
    return addon_installer


def test_air_gap_addon_install_from_pypi_refused(air_gapped, no_network, installer, tmp_path):
    with pytest.raises(installer.AddonError, match="air-gapped"):
        installer.start_install(tmp_path, "hdbcli", accepted=True)
    assert installer.status(tmp_path)["index_installs_allowed"] is False
    assert installer._jobs == {}
    assert no_network == []


def test_air_gap_addon_install_from_uploaded_wheels_allowed(air_gapped, no_network, installer, tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(installer, "_run", lambda package, target, wheels, job, on_done: ran.append(wheels))
    wheels = installer.wheels_folder(tmp_path, "hdbcli")
    wheels.mkdir(parents=True)
    (wheels / "hdbcli-2.19.0-cp311-none-win_amd64.whl").write_bytes(b"")
    installer.start_install(tmp_path, "hdbcli", accepted=True, from_uploads=True)
    installer._jobs.clear()
    assert ran == [wheels]
    assert "--no-index" in installer.pip_command("hdbcli", tmp_path / "t", wheels)
    assert no_network == []


def test_air_gap_addon_install_from_company_mirror_allowed(air_gapped, installer, tmp_path, monkeypatch):
    monkeypatch.setenv("PIP_INDEX_URL", "https://pypi.mirror.internal/simple")
    monkeypatch.setattr(installer, "_run", lambda *a: None)
    installer.start_install(tmp_path, "hdbcli", accepted=True)
    assert installer.status(tmp_path)["index_installs_allowed"] is True


# ── DuckDB extensions ────────────────────────────────────────────────


class _NoExtensionConn:
    def __init__(self):
        self.sql: list[str] = []

    def execute(self, sql):
        self.sql.append(sql)
        if sql.startswith("LOAD"):
            raise RuntimeError("extension not installed")


def test_air_gap_duckdb_extension_never_installed(air_gapped, no_network):
    conn = _NoExtensionConn()
    with pytest.raises(AirGappedError, match="disabled: air-gapped"):
        runtime.ensure_duckdb_extension(conn, "httpfs")
    assert conn.sql == ["LOAD httpfs"]
    assert no_network == []


def test_duckdb_extension_installed_when_not_air_gapped(monkeypatch):
    monkeypatch.delenv("REVOLUZEN_FLOW_AIR_GAPPED", raising=False)
    conn = _NoExtensionConn()
    with pytest.raises(RuntimeError):  # the second LOAD still fails in the stand-in
        runtime.ensure_duckdb_extension(conn, "httpfs")
    assert conn.sql == ["LOAD httpfs", "INSTALL httpfs", "LOAD httpfs"]


def test_air_gap_cloud_storage_node_explains_missing_extension(air_gapped, no_network):
    from revoluzen_flow.nodes.cloud_storage import _CloudStorageBase

    class _AzureNode(_CloudStorageBase):
        cloud_kind = "azure"

        def execute(self, ctx):  # pragma: no cover — not run
            raise NotImplementedError

    node = _AzureNode.__new__(_AzureNode)
    conn = _NoExtensionConn()
    with pytest.raises(RuntimeError, match="Docker image"):
        node._ensure_extension(conn)
    assert not any(s.startswith("INSTALL") for s in conn.sql)


def test_air_gap_pipeline_connection_disables_extension_autoinstall(air_gapped, no_network):
    from revoluzen_flow.engine.executor import _open_duckdb

    conn = _open_duckdb()
    try:
        value = conn.execute("SELECT current_setting('autoinstall_known_extensions')").fetchone()[0]
    finally:
        conn.close()
    assert value is False
    assert no_network == []


# ── Connector source-watch probes ────────────────────────────────────


def test_air_gap_source_watch_never_probes(air_gapped, no_network):
    from revoluzen_flow.connectors import source_watch

    with pytest.raises(AirGappedError):
        source_watch.default_fetcher("https://api.example.com/openapi.json")
    assert no_network == []
