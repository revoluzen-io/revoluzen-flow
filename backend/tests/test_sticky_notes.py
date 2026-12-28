"""Sticky notes on the canvas: saved with the pipeline, never part of a run.

A note used to be sent as a step without a type, and the server refused the
whole pipeline. It now has a place of its own (`areas`), follows the pipeline
through versions, export, import, copies and templates, and a pipeline without
notes is stored exactly as before.
"""
from __future__ import annotations

from revoluzen_flow.ir.schema import Workflow
from revoluzen_flow.ir.versioning import compute_workflow_hash, definition_hash
from tests.conftest_fixtures_v2 import (  # noqa: F401
    admin_token, app_v2, authed_client, client, data_dir, db_fixture,
)

NOTE = {"id": "n1", "kind": "note", "text": "Runs after 6 am.\nAsk before changing.", "color": "yellow",
        "x": 60, "y": 400, "width": 180, "height": 120}
# A named area made in Flow Enterprise. Not drawn here, but never lost.
AREA = {"id": "a1", "name": "Bronze", "color": "orange", "x": 60, "y": 36, "width": 400, "height": 260}
STEPS = [{"id": "src", "type": "source", "label": "Orders", "params": {"file_path": "orders.csv"},
          "position": {"x": 100, "y": 100}}]


def _wf(**extra) -> Workflow:
    return Workflow.model_validate({
        "id": "wf1", "name": "Orders", "steps": STEPS, "connections": [],
        "created_at": "2026-12-01T00:00:00+00:00", **extra,
    })


# ── The model ───────────────────────────────────────────────────────────────

def test_a_pipeline_without_notes_is_written_as_before():
    """No new key, so stored fingerprints of every version stay the same."""
    for wf in (_wf(), _wf(areas=[]), _wf(areas=None)):
        assert "areas" not in wf.model_dump(mode="json")
        assert "areas" not in wf.model_dump_json()
        assert compute_workflow_hash(wf) == compute_workflow_hash(_wf())


def test_a_note_is_part_of_a_version_but_not_of_what_runs():
    plain, noted = _wf(), _wf(areas=[NOTE])
    assert len(noted.steps) == 1
    assert compute_workflow_hash(plain) != compute_workflow_hash(noted)
    assert definition_hash(plain) == definition_hash(noted)


def test_notes_and_enterprise_areas_come_back_as_saved():
    wf = _wf(areas=[AREA, NOTE])
    assert wf.model_dump(mode="json")["areas"] == [AREA, NOTE]
    assert Workflow.model_validate_json(wf.model_dump_json()).areas == wf.areas


def test_a_note_that_makes_no_sense_never_stops_a_pipeline():
    (note,) = _wf(areas=[{"kind": "NOTE", "text": None, "color": "octarine", "x": "far", "y": float("inf"),
                          "width": -5, "height": None}, "x"]).areas
    assert (note.kind, note.text, note.color, note.x, note.y) == ("note", "", "grey", 0, 0)
    assert note.width == 40 and note.height == 280 and note.id


# ── The API ─────────────────────────────────────────────────────────────────

def _ok(response) -> dict:
    assert response.status_code in (200, 201), response.text
    return response.json()


def _create(client, name, **extra) -> str:
    return _ok(client.post("/api/workflows/", json={"name": name, "steps": STEPS, "connections": [], **extra}))["id"]


def _read(client, wid, version=None) -> dict:
    return _ok(client.get(f"/api/workflows/{wid}" + (f"?version={version}" if version else "")))


def _save(client, wid, name="Orders", **fields) -> dict:
    return _ok(client.put(f"/api/workflows/{wid}", json={"workflow": {
        "id": wid, "name": name, "steps": STEPS, "connections": [], **fields}}))


def test_versions_keep_the_notes_they_were_saved_with(authed_client):
    wid = _create(authed_client, "Note versions")
    first = _read(authed_client, wid)
    assert "areas" not in first["workflow"]
    _save(authed_client, wid, areas=[NOTE])
    second = _read(authed_client, wid)
    assert second["workflow"]["areas"] == [NOTE] and second["version"] > first["version"]
    # A save that does not mention notes keeps them; an empty list removes them.
    _save(authed_client, wid, name="Renamed")
    assert _read(authed_client, wid)["workflow"]["areas"] == [NOTE]
    _save(authed_client, wid, areas=[])
    assert "areas" not in _read(authed_client, wid)["workflow"]
    assert "areas" not in _read(authed_client, wid, first["version"])["workflow"]
    assert _read(authed_client, wid, second["version"])["workflow"]["areas"] == [NOTE]


def test_export_import_and_copy_keep_the_notes(authed_client):
    wid = _create(authed_client, "Noted", areas=[NOTE, AREA])
    exported = _ok(authed_client.get(f"/api/workflows/{wid}/export"))["pipeline"]
    assert exported["areas"] == [NOTE, AREA]
    for made in (
        _ok(authed_client.post("/api/workflows/import", json={"pipeline": exported, "rename": "Noted import"})),
        _ok(authed_client.post(f"/api/workflows/{wid}/clone")),
    ):
        new_id = made.get("id") or made["workflow"]["id"]
        assert new_id != wid and _read(authed_client, new_id)["workflow"]["areas"] == [NOTE, AREA]


def test_an_export_without_notes_has_no_new_key(authed_client):
    wid = _create(authed_client, "No notes")
    assert "areas" not in _ok(authed_client.get(f"/api/workflows/{wid}/export"))["pipeline"]


def test_templates_keep_the_notes(authed_client):
    _ok(authed_client.post("/api/templates/user", json={
        "name": "Note template", "steps": STEPS, "connections": [], "areas": [NOTE]}))
    found = next(t for t in _ok(authed_client.get("/api/templates/user"))["templates"] if t["name"] == "Note template")
    assert found["areas"] == [NOTE]
    wid = _create(authed_client, "Shared", areas=[NOTE])
    shared = _ok(authed_client.post(f"/api/templates/export/{wid}"))
    made = _ok(authed_client.post("/api/templates/import", json={**shared, "name": "Shared again"}))
    assert made["workflow"]["areas"] == [NOTE]


def test_a_file_preparation_keeps_the_notes(authed_client):
    draft = {"name": "Prepare orders", "steps": STEPS, "connections": [], "areas": [NOTE]}
    made = _ok(authed_client.post("/api/storage/preparations", json={"workflow": draft}))
    assert _read(authed_client, made["workflow_id"])["workflow"]["areas"] == [NOTE]


def test_a_note_on_a_published_pipeline_is_saved_and_is_no_waiting_change(authed_client):
    from revoluzen_flow.ir.schema import PipelineStatus
    from revoluzen_flow.main import app_state

    wid = _create(authed_client, "Live orders")
    store = app_state["store"]
    live = store.get(wid).workflow
    live.status = PipelineStatus.PUBLISHED
    live.published_version = store.get(wid).version
    store.save(live, change_summary="Published", created_by="test")
    _save(authed_client, wid, name="Live orders", areas=[NOTE])
    saved = _read(authed_client, wid)["workflow"]
    assert saved["areas"] == [NOTE] and saved["status"] == "published"
    assert not saved["has_unpublished_changes"]
