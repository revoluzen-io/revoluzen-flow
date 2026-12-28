"""Revoluzen Flow is a single-operator install: self-service registration is OFF
by default. Only an Enterprise licence lets an operator turn it on; the free
edition is one account per install (test_free_edition_single_account.py).

Two things had to change to make that true, and both are pinned here:
  1. `_read_signup_policy()` must DEFAULT to allow_self_registration=False.
  2. The v2->v3 migration must NOT force-enable signup (it historically flipped
     False -> True "without admin consent" — reversed for single-operator).
"""
from __future__ import annotations

import json
import sqlite3

import revoluzen_flow.api.auth as auth
from revoluzen_flow.main import app_state
from revoluzen_flow.storage.database import Database


class _NoSettingsDB:
    """A fresh install: no admin_settings row yet."""

    def fetchone(self, *a, **k):
        return None


class _ExplicitEnableDB:
    """An operator who explicitly turned self-registration ON."""

    def fetchone(self, *a, **k):
        return {"data": json.dumps({"allow_self_registration": True})}


class _OneUserStore:
    """Non-empty user table -> NOT first-user bootstrap."""

    def list_users(self):
        return [object()]


def test_signup_policy_defaults_off(monkeypatch):
    monkeypatch.setitem(app_state, "db", _NoSettingsDB())
    monkeypatch.setitem(app_state, "user_store", _OneUserStore())
    policy = auth._read_signup_policy()
    assert policy["allow_self_registration"] is False
    assert policy["first_user_bootstrap"] is False


class _EnterpriseLicence:
    is_plus = True
    tier = "enterprise"
    seats = 1000


def test_signup_policy_honors_explicit_enable_only_with_a_licence(monkeypatch):
    monkeypatch.setitem(app_state, "db", _ExplicitEnableDB())
    monkeypatch.setitem(app_state, "user_store", _OneUserStore())
    monkeypatch.setitem(app_state, "license_manager", None)
    assert auth._read_signup_policy()["allow_self_registration"] is False
    monkeypatch.setitem(app_state, "license_manager", _EnterpriseLicence())
    assert auth._read_signup_policy()["allow_self_registration"] is True


def test_v3_migration_no_longer_force_enables_signup():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE _meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE TABLE settings (id TEXT PRIMARY KEY, data TEXT)")
    conn.execute(
        "INSERT INTO settings (id, data) VALUES ('admin_settings', ?)",
        (json.dumps({"allow_self_registration": False}),),
    )
    conn.commit()

    Database.__new__(Database)._migrate_v3_signup_default(conn)

    # The migration must LEAVE the value alone (was False -> stays False).
    row = conn.execute(
        "SELECT data FROM settings WHERE id = 'admin_settings'"
    ).fetchone()
    assert json.loads(row[0])["allow_self_registration"] is False

    # ...but still record the idempotency marker so it never re-runs.
    marker = conn.execute(
        "SELECT value FROM _meta WHERE key = 'signup_default_v3'"
    ).fetchone()
    assert marker is not None and marker[0] == "1"
