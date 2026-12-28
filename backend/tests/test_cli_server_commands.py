"""The commands that talk to a server, against a real one on a real port."""
from __future__ import annotations

import json
import socket
import sys
import threading
import time

import pytest

from revoluzen_flow import cli
from revoluzen_flow.cli import server_call
from tests.conftest_fixtures_v2 import (  # noqa: F401
    data_dir, db_fixture, app_v2, client, admin_token, authed_client,
)


@pytest.fixture
def flow(app_v2, authed_client, tmp_path, monkeypatch):
    """The test app served over HTTP, an account, and a way to make pipelines."""
    import uvicorn
    from revoluzen_flow.auth.models import User
    from revoluzen_flow.engine.global_governor import Tier
    from revoluzen_flow.main import app_state

    # Flow refuses a run when this computer is short of memory; that has its own tests.
    monkeypatch.setattr("revoluzen_flow.engine.global_governor.GlobalResourceGovernor.check",
                        lambda self, kind, *, queueable: Tier.GREEN)
    users = app_state["user_store"]
    admin = next(u for u in users.list_users() if u["role"] in ("super_admin", "admin"))
    password = "Command-line-7391"
    users.set_password(admin["id"], User.hash_password(password))

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app_v2, host="127.0.0.1", port=port, lifespan="off", log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    monkeypatch.setenv(server_call.EMAIL_ENV, admin["email"])
    monkeypatch.setenv(server_call.PASSWORD_ENV, password)
    url = f"http://127.0.0.1:{port}"

    def pipeline(source="in.csv"):
        (tmp_path / "in.csv").write_text("id\n1\n2\n", encoding="utf-8")
        r = authed_client.post("/api/workflows/", json={
            "name": "From the command line",
            "steps": [{"id": "src", "type": "csv_source", "params": {"file_path": str(tmp_path / source)}},
                      {"id": "out", "type": "csv_sink", "params": {"file_path": str(tmp_path / "out.csv")}}],
            "connections": [{"from_step": "src", "to_step": "out"}]})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def command(*args):
        """The exit code: 0 when the command just ends."""
        monkeypatch.setenv("REVOLUZEN_FLOW_URL", url)  # --url writes it, so the test puts it back
        monkeypatch.setattr(sys, "argv", ["flow", "--url", url, *args])
        try:
            cli.main()
        except SystemExit as done:
            return done.code
        return 0

    def runs(wid):
        return authed_client.get("/api/monitor/executions", params={"workflow_id": wid}).json()

    yield type("Flow", (), dict(pipeline=staticmethod(pipeline), command=staticmethod(command), runs=staticmethod(runs),
                                out=tmp_path / "out.csv", api=authed_client, password=password, port=port))
    server.should_exit = True
    thread.join(10)


def _no_account(monkeypatch):
    monkeypatch.delenv(server_call.EMAIL_ENV)
    monkeypatch.delenv(server_call.PASSWORD_ENV)
    monkeypatch.setattr(sys, "stdin", None)


def test_run(flow, capsys):
    wid = flow.pipeline()
    assert flow.command("run", wid, "--wait") == 0
    said = capsys.readouterr()
    assert "success (2 of 2 steps)" in said.out and flow.password not in said.out + said.err
    assert flow.runs(wid)[0]["id"] in said.out
    assert flow.out.read_text(encoding="utf-8").split() == ["id", "1", "2"]


def test_a_sample_run_writes_nothing(flow, capsys):
    assert flow.command("run", flow.pipeline(), "--sample") == 0, capsys.readouterr().err
    assert not flow.out.exists()


def test_run_reads_every_row(flow, tmp_path, capsys):
    wid = flow.pipeline()
    (tmp_path / "in.csv").write_text("id\n" + "\n".join(map(str, range(25000))) + "\n", encoding="utf-8")
    assert flow.command("run", wid) == 0, capsys.readouterr().err
    assert len(flow.out.read_text(encoding="utf-8").split()) == 25001


def test_a_failed_run_says_why_and_ends_with_1(flow, capsys):
    assert flow.command("run", flow.pipeline("missing.csv")) == 1
    said = capsys.readouterr()
    assert "missing.csv" in said.err and "success" not in said.out


def test_what_cannot_start_is_said_in_words(flow, monkeypatch, capsys):
    assert flow.command("run", "no-such-pipeline") == 1
    assert capsys.readouterr().err.strip() == "Workflow not found"
    monkeypatch.setenv(server_call.PASSWORD_ENV, "wrong")
    assert flow.command("run", "any") == 1
    assert "Sign-in failed: Invalid email or password" in capsys.readouterr().err
    _no_account(monkeypatch)
    assert flow.command("run", "any") == 1
    assert server_call.PASSWORD_ENV in capsys.readouterr().err


def test_list_status_and_logs(flow, capsys):
    good, bad = flow.pipeline(), flow.pipeline("missing.csv")
    assert flow.command("run", good) == 0
    assert flow.command("run", bad) == 1
    capsys.readouterr()

    assert flow.command("list") == 0
    said = capsys.readouterr().out
    assert good in said and bad in said and "pipeline(s)" in said

    good_run, bad_run = flow.runs(good)[0]["id"], flow.runs(bad)[0]["id"]
    assert flow.command("status", good) == 0
    said = capsys.readouterr().out
    assert good_run in said and "success" in said and bad_run not in said

    assert flow.command("logs", good_run) == 0
    said = capsys.readouterr().out
    assert said.startswith("From the command line") and ": success" in said and "src" in said and "2 rows" in said
    assert flow.command("logs", bad_run) == 0
    assert "missing.csv" in capsys.readouterr().out
    assert flow.command("logs", "no-such-run") == 1
    assert "Execution not found" in capsys.readouterr().err


def test_an_account_is_asked_for_only_when_the_server_needs_it(flow, monkeypatch, capsys):
    wid = flow.pipeline()
    _no_account(monkeypatch)
    for args in (("export", wid), ("health",)):
        assert flow.command(*args) == 0, (args, capsys.readouterr().err)
    assert flow.command("list") == 1
    assert server_call.EMAIL_ENV in capsys.readouterr().err


def test_a_shared_server_asks_for_the_account(flow, monkeypatch, capsys):
    monkeypatch.setattr("revoluzen_flow.runtime_config.IS_SERVER_MODE", True)
    wid = flow.pipeline()
    assert flow.command("export", wid) == 0, capsys.readouterr().err
    _no_account(monkeypatch)
    assert flow.command("export", wid) == 1
    assert server_call.EMAIL_ENV in capsys.readouterr().err


def test_export_and_import_keep_the_pipeline(flow, tmp_path, capsys):
    made = flow.api.post("/api/workflows/", json={
        "name": "Übersicht 売上",
        "steps": [{"id": "a", "type": "csv_source", "params": {"file_path": "in.csv"}},
                  {"id": "b", "type": "csv_sink", "params": {"file_path": "out.csv"}}],
        "connections": [{"from_step": "a", "to_step": "b", "condition": "failure"}],
        "areas": [{"id": "x", "title": "Load", "x": 0, "y": 0, "width": 300, "height": 200}]})
    assert made.status_code == 200, made.text
    saved = str(tmp_path / "pipeline.json")
    assert flow.command("export", made.json()["id"], "-o", saved) == 0
    capsys.readouterr()
    assert flow.command("import", saved) == 0
    new_id = capsys.readouterr().out.split()[1]
    assert new_id != made.json()["id"]

    def shape(wid):
        assert flow.command("export", wid) == 0
        wf = json.loads(capsys.readouterr().out)
        return {k: wf.get(k) for k in ("steps", "connections", "areas")} | {"name": wf["name"][:12]}
    assert shape(new_id) == shape(made.json()["id"])
    assert shape(new_id)["areas"] and shape(new_id)["connections"][0]["condition"] == "failure"

    assert flow.command("import", str(tmp_path / "nothing.json")) == 1
    assert "Cannot read" in capsys.readouterr().err


def test_deploy_is_not_in_this_edition(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["flow", "deploy", "p"])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 2 and "invalid choice" in capsys.readouterr().err


def test_health_and_doctor_read_the_server(flow, capsys):
    assert flow.command("health") == 0
    said = capsys.readouterr().out
    assert "Status:    ok" in said and "Scheduler: running" in said
    assert flow.command("doctor", "--port", str(flow.port)) == 0
    assert f"127.0.0.1:{flow.port} responding (ok" in capsys.readouterr().out
