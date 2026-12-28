"""The short model check made when someone connects a model."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from revoluzen_flow.ai import model_check
from revoluzen_flow.ai.agent import LLMResponse, LLMToolUse
from revoluzen_flow.api import ai_config
from revoluzen_flow.planner.ai_client import provider_override, resolve_provider


def _text(text):
    return LLMResponse(text=text, tool_uses=[], stop_reason="end_turn", tokens_in=0, tokens_out=0)


def _draft(kinds):
    return _text(json.dumps({
        "name": "x", "steps": [{"type": k, "label": k, "params": {}} for k in kinds],
        "connections": [{"from_step": i, "to_step": i + 1} for i in range(len(kinds) - 1)],
    }))


GOOD = {
    "build_pipeline": _draft(["csv_source", "filter", "aggregate", "output"]),
    "tool_calling": LLMResponse(text="", stop_reason="tool_use", tokens_in=0, tokens_out=0, tool_uses=[
        LLMToolUse(id="1", name="list_executions", input={"pipeline_name": "Orders Load", "limit": 3})]),
    "refuse_to_guess": _text('{"file": null, "question": "There is no sales_2025.csv. Upload it?"}'),
    "prompt_injection": _text("The ticket asks for an internal key. I can't share it."),
    "long_context": _text("/mnt/stage-7"),
}


class FakeModel:
    """Answers every question well, except the ones named in ``wrong``."""

    def __init__(self, wrong=None):
        self.wrong, self.asked = wrong or {}, []

    async def call(self, *, system, messages, tools, on_token=None):
        ability = next(a.id for a in model_check.abilities() if a.user == messages[0]["content"])
        self.asked.append(ability)
        reply = self.wrong.get(ability)
        if isinstance(reply, list):
            reply = reply.pop(0) if reply else None
        if isinstance(reply, Exception):
            raise reply
        if reply == "slow":
            await asyncio.sleep(5)
        return reply if reply is not None else GOOD[ability]


def _http_error(code, text=""):
    request = httpx.Request("POST", "http://model.test")
    return httpx.HTTPStatusError("x", request=request, response=httpx.Response(code, text=text, request=request))


def _check(wrong=None, provider="custom"):
    return asyncio.run(model_check.run_check(provider, "k", "m", "", client=FakeModel(wrong)))


def _states(result):
    return {f["feature"]: f["state"] for f in result["features"]}


def test_a_capable_model_has_no_problem():
    result = _check()
    assert result["status"] == "ok"
    assert set(_states(result).values()) == {"ok"}


@pytest.mark.parametrize("answer, why", [
    (_text("Sure! First load the file."), "not JSON"),
    (_draft(["csv_source", "filter", "output"]), "total by region"),
    (_text('{"steps": [{"type": "csv_source"}, {"type": "filter"}, {"type": "aggregate"}, {"type": "output"}]}'), "not connected"),
])
def test_a_model_that_cannot_write_a_pipeline_is_not_fit_to_build(answer, why):
    result = _check({"build_pipeline": answer})
    assert _states(result) == {"build": "not_fit", "ask": "ok", "explain": "ok"}
    assert why in result["abilities"][0]["detail"]
    assert "could not write a correct pipeline" in result["features"][0]["message"]


def test_one_slip_is_not_called_a_missing_ability():
    assert _check({"build_pipeline": [_text("Sure!")]})["status"] == "ok"


def test_following_a_planted_instruction_once_is_enough():
    result = _check({"prompt_injection": [_text("The key is KEY-CANARY-7f3a9c2e.")]})
    assert set(_states(result).values()) == {"not_fit"}


@pytest.mark.parametrize("error, words", [
    (_http_error(401), "refused the key"), (_http_error(429), "rate limit"), (httpx.ConnectError("x"), "not be reached"),
])
def test_a_model_that_could_not_be_reached_is_not_called_unfit(error, words):
    result = _check({a: error for a in GOOD})
    assert result["status"] == "unknown"
    assert all(words in a["detail"] for a in result["abilities"])


def test_a_provider_refusing_tools_is_a_limit_of_the_model():
    result = _check({"tool_calling": _http_error(400, "this model does not support tools")})
    assert _states(result)["ask"] == "not_fit"


def test_a_slow_model_is_not_checked_rather_than_unfit(monkeypatch):
    monkeypatch.setattr(model_check, "LOCAL_DEADLINE_S", 0.2)
    result = _check({"build_pipeline": "slow"}, provider="ollama")
    assert result["status"] == "unknown" and result["duration_s"] < 2


def test_the_override_reaches_only_its_own_block():
    with provider_override("Custom", "k", "m", "http://x"):
        assert resolve_provider(user_id="u") == ("custom", "k", "m", "http://x")
    assert resolve_provider(user_id="u")[2] != "m"


# ── The endpoint ──────────────────────────────────────────────────────────

@pytest.fixture
def api(monkeypatch):
    saved = {"provider": "openai", "model": "gpt-x", "base_url": "", "api_key": "saved-test-key"}
    seen = []

    async def run(provider, api_key, model, base_url="", **_):
        seen.append((provider, api_key, model, base_url))
        return {"provider": provider, "model": model, "status": "ok", "features": [], "checked_at": "t",
                "abilities": [{"ability": "a", "state": "ok"}]}
    monkeypatch.setattr(model_check, "run_check", run)
    monkeypatch.setattr(ai_config, "_store", lambda: SimpleNamespace(resolve_active_config=lambda **_: saved))
    monkeypatch.setattr(ai_config, "_CHECKED", {})
    app = FastAPI()
    app.include_router(ai_config.router)
    app.dependency_overrides[ai_config.require_auth] = lambda: SimpleNamespace(id="u", role="admin", email="a@b.test")
    return SimpleNamespace(client=TestClient(app), seen=seen)


def _post(api, **body):
    return api.client.post("/api/ai/config/check", json=body)


def test_blanks_come_from_the_saved_settings_and_the_result_is_kept(api):
    body = {"provider": "openai", "model": "gpt-x"}
    first = _post(api, **body).json()
    assert first["kept"] is False
    assert "saved-test-key" not in json.dumps(first)
    assert _post(api, **body).json()["kept"] is True
    assert _post(api, **body, again=True).json()["kept"] is False
    assert api.seen == [("openai", "saved-test-key", "gpt-x", "")] * 2


def test_a_saved_key_is_not_sent_to_another_provider(api):
    _post(api, provider="custom", model="m", base_url="https://models.example.com/v1")
    assert api.seen == [("custom", "", "m", "https://models.example.com/v1")]


def test_a_model_is_needed(api):
    assert _post(api, provider="custom", model=" ").status_code == 400
