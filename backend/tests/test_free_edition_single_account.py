"""The free edition is one account per install (2026-12-09).

Before this, the free build allowed any number of accounts: the seat check in
`/register` and `/invite` only ran under an Enterprise licence, so a free
install with no licence had no limit at all, while `docs/editions.md` said
"a single admin account". These tests pin the three ways an account can be
added:

1. `/invite` — team administration, Enterprise only.
2. `/register` — only the first account, even if an old install stored
   `allow_self_registration=True` (the reversed v3 migration did that).
3. `REVOLUZEN_FLOW_BOOTSTRAP_ADMIN=1` — seeds only into an empty install.

Each Enterprise counterpart is pinned too, so the gate cannot be "fixed" by
breaking the licensed path.
"""

from __future__ import annotations

import json
import uuid

import pytest

from tests.conftest_fixtures_v2 import (  # noqa: F401
    data_dir, db_fixture, app_v2, client, admin_token, authed_client,
)


class _Licence:
    """Stands in for the Enterprise licence manager that Plus injects."""
    is_plus = True
    tier = "enterprise"
    seats = 1000


@pytest.fixture
def enterprise(monkeypatch):
    from revoluzen_flow.main import app_state
    monkeypatch.setitem(app_state, "license_manager", _Licence())


@pytest.fixture
def stored_signup_open():
    """An install whose admin_settings still says sign-up is open."""
    from datetime import datetime, timezone
    from revoluzen_flow.main import app_state
    db = app_state["db"]
    row = db.fetchone("SELECT data FROM settings WHERE id = 'admin_settings'")
    before = row["data"] if row else None
    data = json.loads(before) if before else {}
    data["allow_self_registration"] = True
    db.execute(
        "INSERT OR REPLACE INTO settings (id, data, created_at) VALUES ('admin_settings', ?, ?)",
        (json.dumps(data), datetime.now(timezone.utc).isoformat()),
    )
    db.commit()
    yield
    if before is None:
        db.execute("DELETE FROM settings WHERE id = 'admin_settings'")
    else:
        db.execute("UPDATE settings SET data = ? WHERE id = 'admin_settings'", (before,))
    db.commit()


def _user_count() -> int:
    from revoluzen_flow.main import app_state
    return len(app_state["user_store"].list_users())


def _email() -> str:
    return f"second-{uuid.uuid4().hex[:8]}@example.test"


# ── /invite ──────────────────────────────────────────────────────────────────


def test_free_edition_refuses_invites(authed_client):
    before = _user_count()
    r = authed_client.post("/api/auth/invite", json={"email": _email(), "role": "developer"})
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "enterprise_required"
    assert _user_count() == before


def test_enterprise_still_invites(authed_client, enterprise):
    before = _user_count()
    r = authed_client.post("/api/auth/invite", json={"email": _email(), "role": "developer"})
    assert r.status_code == 200, r.text
    assert _user_count() == before + 1


# ── /register ────────────────────────────────────────────────────────────────


def test_free_edition_ignores_a_stored_open_signup(authed_client, client, stored_signup_open):
    assert client.get("/api/auth/signup-policy").json()["allow_self_registration"] is False
    before = _user_count()
    r = client.post("/api/auth/register", json={
        "email": _email(), "password": "Correct-Horse-Battery-9!", "name": "Second"})
    assert r.status_code == 403, r.text
    assert _user_count() == before


def test_enterprise_honours_a_stored_open_signup(authed_client, client, stored_signup_open, enterprise):
    assert client.get("/api/auth/signup-policy").json()["allow_self_registration"] is True


# ── REVOLUZEN_FLOW_BOOTSTRAP_ADMIN ───────────────────────────────────────────


def _fresh_store(tmp_path):
    from revoluzen_flow.auth.store import UserStore
    from revoluzen_flow.storage.database import Database
    return UserStore(db=Database(str(tmp_path / "revoluzen_flow.db")))


def test_bootstrap_admin_is_seeded_into_an_empty_install(tmp_path, monkeypatch):
    monkeypatch.setenv("REVOLUZEN_FLOW_BOOTSTRAP_ADMIN", "1")
    store = _fresh_store(tmp_path)
    assert [u["id"] for u in store.list_users()] == ["admin"]


def test_bootstrap_admin_is_not_added_next_to_an_existing_account(tmp_path, monkeypatch):
    from revoluzen_flow.auth.models import User
    monkeypatch.delenv("REVOLUZEN_FLOW_BOOTSTRAP_ADMIN", raising=False)
    store = _fresh_store(tmp_path)
    store.create_user(User(email="owner@example.test", name="Owner",
                           password_hash=User.hash_password("Correct-Horse-Battery-9!"),
                           role="super_admin"))
    monkeypatch.setenv("REVOLUZEN_FLOW_BOOTSTRAP_ADMIN", "1")
    store._ensure_admin()
    assert [u["email"] for u in store.list_users()] == ["owner@example.test"]
