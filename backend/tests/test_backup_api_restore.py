"""The /api/backup restore and preview endpoints, driven end to end.

``test_backup_restore.py`` copies tables with its own loop, so it never
noticed that the endpoint's table filter, ``NOT LIKE '__%'``, matched every
table name of two or more characters (``_`` is a LIKE wildcard). The
endpoint restored nothing and the preview listed nothing. These tests call
the real routes against a real ``Database`` with the full schema.
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

NOW = "2026-11-18T00:00:00Z"


@pytest.fixture
def env(tmp_path, monkeypatch):
    from revoluzen_flow.api import backup as route
    from revoluzen_flow.auth.deps import require_admin
    from revoluzen_flow.main import app_state
    from revoluzen_flow.storage.database import Database

    monkeypatch.setenv("REVOLUZEN_FLOW_DATA_DIR", str(tmp_path))
    db = Database(str(tmp_path / "revoluzen_flow.db"))
    monkeypatch.setitem(app_state, "db", db)
    monkeypatch.setitem(app_state, "data_dir", str(tmp_path))

    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[require_admin] = lambda: None
    try:
        yield SimpleNamespace(
            db=db,
            client=TestClient(app),
            tmp=tmp_path,
            backups=tmp_path / "backups",
        )
    finally:
        db.close()


# ── helpers ──────────────────────────────────────────────────────────


def add_variable(db, vid, key, value):
    db.execute_write(
        "INSERT INTO variables (id, key, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (vid, key, json.dumps({"value": value}), NOW, NOW),
    )


def add_workspace(db, wid):
    db.execute_write(
        "INSERT INTO workspaces (id, name, data, created_at, updated_at) VALUES (?, ?, '{}', ?, ?)",
        (wid, f"Workspace {wid}", NOW, NOW),
    )


def add_member(db, wid, uid):
    db.execute_write(
        "INSERT INTO workspace_members (workspace_id, user_id) VALUES (?, ?)", (wid, uid)
    )


def rows(db, table):
    return sorted(tuple(r) for r in db.conn.execute(f'SELECT * FROM "{table}"').fetchall())


def make_backup(env) -> str:
    reply = env.client.post("/api/backup/create", json={"provider": "local"})
    assert reply.status_code == 200, reply.text
    key = reply.json()["backup_key"]
    assert (env.backups / key).is_file()
    return key


def edit_backup(env, key, *statements):
    conn = sqlite3.connect(str(env.backups / key))
    try:
        for sql in statements:
            conn.execute(sql)
        conn.commit()
    finally:
        conn.close()


def schema_version(db) -> str:
    return db.conn.execute("SELECT value FROM _meta WHERE key = 'schema_version'").fetchone()[0]


# ── restore ──────────────────────────────────────────────────────────


def test_restore_puts_every_table_back_as_it_was(env):
    db = env.db
    add_variable(db, "v1", "region", "eu")
    add_variable(db, "v2", "tier", "gold")
    add_workspace(db, "w2")
    add_member(db, "w2", "u1")
    snapshot = {t: rows(db, t) for t in ("variables", "workspaces", "workspace_members")}
    key = make_backup(env)

    # Drift after the backup: delete, change, add, and a cascading delete.
    db.execute_write("DELETE FROM variables WHERE id = 'v1'")
    db.execute_write("UPDATE variables SET key = 'changed' WHERE id = 'v2'")
    add_variable(db, "v3", "late", "row")
    db.execute_write("DELETE FROM workspaces WHERE id = 'w2'")
    assert rows(db, "workspace_members") == []

    reply = env.client.post("/api/backup/restore", json={"backup_key": key})

    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["status"] == "ok"
    assert body["tables_restored"] >= 3
    assert body["rows_restored"] >= 5
    for table, before in snapshot.items():
        assert rows(db, table) == before, table
    assert db.conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_restore_empties_tables_that_were_empty_in_the_backup(env):
    db = env.db
    assert rows(db, "workspace_members") == []
    workspaces_before = rows(db, "workspaces")
    key = make_backup(env)

    add_workspace(db, "w9")
    add_member(db, "w9", "u9")
    add_variable(db, "v9", "after", "backup")

    reply = env.client.post("/api/backup/restore", json={"backup_key": key})

    assert reply.status_code == 200, reply.text
    assert rows(db, "workspace_members") == []
    assert rows(db, "variables") == []
    assert rows(db, "workspaces") == workspaces_before


def test_restore_keeps_the_live_schema_version(env):
    from revoluzen_flow.storage.database import SCHEMA_VERSION

    key = make_backup(env)
    edit_backup(env, key, "UPDATE _meta SET value = '30' WHERE key = 'schema_version'")

    reply = env.client.post("/api/backup/restore", json={"backup_key": key})

    assert reply.status_code == 200, reply.text
    assert reply.json()["backup_schema_version"] == 30
    assert schema_version(env.db) == str(SCHEMA_VERSION)


def test_restore_refuses_a_backup_from_a_newer_version(env):
    add_variable(env.db, "v1", "keep", "me")
    key = make_backup(env)
    edit_backup(env, key, "UPDATE _meta SET value = '999' WHERE key = 'schema_version'")
    add_variable(env.db, "v2", "also", "kept")
    before = rows(env.db, "variables")

    reply = env.client.post("/api/backup/restore", json={"backup_key": key})

    assert reply.status_code == 409
    assert "newer" in reply.json()["detail"]
    assert rows(env.db, "variables") == before


def test_failed_restore_rolls_back_and_leaves_the_database_usable(env):
    add_variable(env.db, "v1", "original", "row")
    bad = make_backup(env)
    # Without the NOT NULL `data` column every variables insert fails.
    edit_backup(env, bad, "ALTER TABLE variables DROP COLUMN data")
    add_variable(env.db, "v2", "post", "backup")
    before = {t: rows(env.db, t) for t in ("variables", "workspaces")}

    reply = env.client.post("/api/backup/restore", json={"backup_key": bad})

    assert reply.status_code == 409, reply.text
    assert "rolled back" in reply.json()["detail"]
    for table, expected in before.items():
        assert rows(env.db, table) == expected, table

    # The route's connection must not be left inside a transaction.
    good = make_backup(env)
    reply = env.client.post("/api/backup/restore", json={"backup_key": good})
    assert reply.status_code == 200, reply.text


def test_restore_reports_tables_and_columns_it_could_not_place(env):
    key = make_backup(env)
    edit_backup(
        env,
        key,
        "CREATE TABLE legacy_thing (x TEXT)",
        "INSERT INTO legacy_thing VALUES ('old')",
        "ALTER TABLE variables ADD COLUMN retired TEXT",
    )

    reply = env.client.post("/api/backup/restore", json={"backup_key": key})

    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["skipped_tables_unknown_here"] == ["legacy_thing"]
    assert body["dropped_columns"] == {"variables": ["retired"]}
    names = {r[0] for r in env.db.conn.execute("SELECT name FROM sqlite_master")}
    assert "legacy_thing" not in names


def test_restore_accepts_the_nested_body_shape(env):
    add_variable(env.db, "v1", "nested", "shape")
    key = make_backup(env)
    env.db.execute_write("DELETE FROM variables")

    reply = env.client.post(
        "/api/backup/restore",
        json={"request": {"backup_key": key}, "config": {"provider": "local"}},
    )

    assert reply.status_code == 200, reply.text
    assert len(rows(env.db, "variables")) == 1


def test_restore_rejects_a_file_that_is_not_a_database(env):
    env.backups.mkdir(exist_ok=True)
    (env.backups / "junk.db").write_bytes(b"this is not sqlite" * 100)

    reply = env.client.post("/api/backup/restore", json={"backup_key": "junk.db"})

    assert reply.status_code == 400
    assert "not a readable" in reply.json()["detail"]


@pytest.mark.parametrize("make_key", [
    lambda env: "../outside.db",
    lambda env: "..\\outside.db",
    lambda env: str(env.tmp / "outside.db"),
])
def test_backup_keys_cannot_leave_the_backup_folder(env, make_key):
    outside = sqlite3.connect(str(env.tmp / "outside.db"))
    outside.execute("CREATE TABLE stolen (x)")
    outside.commit()
    outside.close()
    make_backup(env)  # creates the backups folder
    key = make_key(env)

    assert env.client.post("/api/backup/restore", json={"backup_key": key}).status_code == 404
    assert env.client.post(f"/api/backup/{key}/preview", json={"provider": "local"}).status_code in (404, 405)
    assert (env.tmp / "outside.db").is_file()


# ── preview ──────────────────────────────────────────────────────────


def test_preview_lists_the_real_tables(env):
    from revoluzen_flow.storage.database import SCHEMA_VERSION

    add_variable(env.db, "v1", "a", 1)
    add_variable(env.db, "v2", "b", 2)
    key = make_backup(env)

    reply = env.client.post(f"/api/backup/{key}/preview", json={"provider": "local"})

    assert reply.status_code == 200, reply.text
    body = reply.json()
    counts = {t["name"]: t["row_count"] for t in body["tables"]}
    assert counts["variables"] == 2
    assert "workspace_members" in counts
    assert "_meta" not in counts and "sqlite_sequence" not in counts
    assert body["table_count"] == len(counts) > 20
    assert body["schema_version"] == SCHEMA_VERSION
