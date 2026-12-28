"""Backup and restore API — data portability for Revoluzen Flow.

Local backup (SQLite file copy) and optional cloud destinations
(S3, Azure Blob, GCS, MinIO).

Tenant model
------------
A backup is a snapshot of the *entire* SQLite database — it legitimately
contains data for every workspace on the install. That makes it an
**instance-level** operation, not a workspace-level one. Every endpoint
in this router therefore requires ``require_admin`` (super_admin or
admin), not a workspace membership check, so that:

  - A workspace admin (non-instance-admin) cannot exfiltrate rows from
    tenants they don't belong to via ``/export`` or ``/list``.
  - A restore cannot overwrite another tenant's state based only on
    workspace-level credentials.

If we ever add per-workspace export (a scoped JSON dump), it will live
on a separate route like ``/api/backup/workspace/{id}/export`` and use
``_safe_workspace_id`` — not this router.
"""

from __future__ import annotations

import os
import json
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, model_validator
from typing import Any

import sqlite3

from revoluzen_flow.auth.deps import require_admin

# All backup write/destructive operations are admin-only.
# Listing/exporting still requires no special role since the data is already
# accessible to authenticated users via the regular CRUD APIs.
router = APIRouter(prefix="/api/backup", tags=["backup"])
logger = logging.getLogger(__name__)


class BackupResponse(BaseModel):
    status: str
    message: str
    backup_key: str = ""
    size_bytes: int = 0


class StorageConfigRequest(BaseModel):
    provider: str = "local"  # local | s3 | azure_blob | gcs | minio
    bucket: str = ""
    container: str = ""
    prefix: str = "revoluzen_flow-backups/"
    region: str = "us-east-1"
    endpoint_url: str = ""
    access_key: str = ""
    secret_key: str = ""
    connection_string: str = ""
    account_name: str = ""
    account_key: str = ""
    credentials_path: str = ""
    backup_dir: str = ""


class RestoreRequest(BaseModel):
    """Body of ``POST /api/backup/restore``: ``{"backup_key", "config"?}``.

    This is the flat shape the frontend client sends. Until 2026-11-18 the
    route declared two body models, so FastAPI only accepted them nested as
    ``{"request": {...}, "config": {...}}`` and answered the client with 422.
    The nested shape is still accepted for API callers who adapted to it.
    """

    backup_key: str
    config: StorageConfigRequest | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_nested_shape(cls, data: Any) -> Any:
        if isinstance(data, dict) and "backup_key" not in data and isinstance(data.get("request"), dict):
            return {**data["request"], "config": data.get("config")}
        return data


# ── Table selection shared by restore and preview ──

# ``_meta`` records the schema version of the code that is running, so it
# must keep describing the live tables after a restore. Restoring an older
# value would make the next boot re-run migrations against tables that
# already have those columns.
_NEVER_RESTORED = frozenset({"_meta"})


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _data_tables(conn: sqlite3.Connection) -> list[str]:
    """Tables a restore copies and a preview lists.

    Skips SQLite's own tables (``sqlite_*``), scratch tables named ``__*``
    and ``_meta``. The underscores are escaped because ``_`` is a LIKE
    wildcard: the old filter ``NOT LIKE '__%'`` matched every name of two or
    more characters, so restore copied nothing and preview listed nothing.
    """
    names = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' "
        "AND name NOT LIKE '\\_\\_%' ESCAPE '\\' "
        "ORDER BY name"
    ).fetchall()
    return [n[0] for n in names if n[0] not in _NEVER_RESTORED]


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [c[1] for c in conn.execute(f"PRAGMA table_info({_quote(table)})").fetchall()]


def _schema_version(conn: sqlite3.Connection) -> int | None:
    try:
        row = conn.execute("SELECT value FROM _meta WHERE key = 'schema_version'").fetchone()
        return int(row[0]) if row else None
    except (sqlite3.Error, ValueError, TypeError):
        return None


def _open_backup(path: str) -> sqlite3.Connection:
    """Open a downloaded backup, or raise 400 if it is not a sound SQLite file."""
    conn = sqlite3.connect(path)
    try:
        check = conn.execute("PRAGMA quick_check").fetchone()
        if not check or check[0] != "ok":
            raise sqlite3.DatabaseError(check[0] if check else "quick_check returned nothing")
    except sqlite3.Error as exc:
        conn.close()
        raise HTTPException(
            status_code=400,
            detail=f"The backup is not a readable Revoluzen Flow database: {exc}",
        ) from exc
    return conn


def _remove_temp(path: str) -> None:
    for p in (path, path + "-wal", path + "-shm", path + "-journal"):
        try:
            if os.path.isfile(p):
                os.remove(p)
        except OSError:
            logger.warning("Could not remove temporary backup file %s", p)


def _get_db():
    from revoluzen_flow.main import app_state
    return app_state["db"]


def _get_provider(config: dict | None = None):
    from revoluzen_flow.storage.providers import create_provider
    if config:
        return create_provider(config)
    # Default: local provider
    from revoluzen_flow.main import app_state
    data_dir = app_state.get("data_dir", "data")
    return create_provider({"provider": "local", "backup_dir": os.path.join(data_dir, "backups")})


# ── Backup endpoints ──

@router.post("/create", response_model=BackupResponse)
async def create_backup(
    config: StorageConfigRequest | None = None,
    _user = Depends(require_admin),
):
    """Create a backup of the Revoluzen Flow database. Admin only."""
    db = _get_db()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_key = f"revoluzen_flow_backup_{timestamp}.db"

    provider_config = config.model_dump() if config else {"provider": "local"}
    provider = _get_provider(provider_config)

    # Create a temp backup file
    from revoluzen_flow.main import app_state
    data_dir = app_state.get("data_dir", "data")
    temp_path = os.path.join(data_dir, f".backup_temp_{timestamp}.db")

    try:
        db.backup_to(temp_path)
        size = os.path.getsize(temp_path)

        # Upload to provider
        success = provider.upload(temp_path, backup_key)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to upload backup")

        return BackupResponse(
            status="ok",
            message=f"Backup created: {backup_key}",
            backup_key=backup_key,
            size_bytes=size,
        )
    finally:
        # Clean up temp file
        if os.path.isfile(temp_path):
            os.remove(temp_path)


@router.get("/list")
async def list_backups(
    provider: str = "local",
    _user = Depends(require_admin),
):
    """List available backups. Admin only — a backup name/timestamp
    is itself a piece of leaked activity metadata for other tenants,
    so we don't expose the list to non-admins."""
    storage = _get_provider({"provider": provider})
    return storage.list_backups()


class _RestoreConflict(Exception):
    """The backup's rows cannot be placed in this database as they are."""


@router.post("/restore")
async def restore_backup(
    request: RestoreRequest,
    _user = Depends(require_admin),
):
    """Replace the live data with a backup's. Admin only.

    One transaction: if anything fails it rolls back and the live data is
    untouched (HTTP 409). How tables are matched:

    - A table in both databases is emptied and refilled from the backup,
      including tables that are empty in the backup.
    - A live table the backup lacks (added by a later version) is left alone.
    - A backup table this version does not have is skipped and reported.
    - Backup columns this version does not have are dropped and reported.
      Live columns the backup lacks take their defaults.
    - ``_meta`` keeps the live schema version.
    - A backup from a newer schema version is refused.
    """
    from revoluzen_flow.storage.database import SCHEMA_VERSION

    db = _get_db()
    provider_config = request.config.model_dump() if request.config else {"provider": "local"}
    provider = _get_provider(provider_config)

    from revoluzen_flow.main import app_state
    data_dir = app_state.get("data_dir", "data")
    temp_path = os.path.join(data_dir, f".restore_temp_{uuid.uuid4().hex}.db")

    try:
        if not provider.download(request.backup_key, temp_path):
            raise HTTPException(status_code=404, detail=f"Backup not found: {request.backup_key}")
        backup = _open_backup(temp_path)
        try:
            result = _restore_from(db, backup, SCHEMA_VERSION)
        finally:
            backup.close()
    finally:
        _remove_temp(temp_path)

    logger.info(
        "Restored backup %s: %d tables, %d rows",
        request.backup_key, result["tables_restored"], result["rows_restored"],
    )
    return {
        "status": "ok",
        "message": (
            f"Restored from: {request.backup_key}. Restart Revoluzen Flow so "
            "services that loaded data at startup pick up the restored data."
        ),
        **result,
    }


def _restore_from(db, backup: sqlite3.Connection, live_version: int) -> dict:
    backup_version = _schema_version(backup)
    if backup_version is not None and backup_version > live_version:
        raise HTTPException(
            status_code=409,
            detail=(
                f"The backup was made by a newer version of Revoluzen Flow "
                f"(schema v{backup_version}; this install is v{live_version}). "
                "Upgrade this install first, then restore."
            ),
        )

    backup_tables = set(_data_tables(backup))
    live_tables = _data_tables(db.conn)
    tables = [t for t in live_tables if t in backup_tables]
    if not tables:
        raise HTTPException(
            status_code=400,
            detail="The backup has no tables this version of Revoluzen Flow recognises.",
        )

    dropped: dict[str, list[str]] = {}
    rows_restored = 0

    # Another async handler on this thread may have written through
    # Database.execute without committing; flush that first so BEGIN works
    # and a rollback here cannot discard someone else's acknowledged write.
    if db.conn.in_transaction:
        db.conn.commit()
    try:
        with db.transaction() as tx:
            # IMMEDIATE takes the write lock now, so a busy database fails
            # before anything is deleted rather than halfway through.
            tx.execute("BEGIN IMMEDIATE")
            # Tables are cleared and refilled in name order, so a child row
            # may arrive before its parent. Check foreign keys at the end.
            tx.execute("PRAGMA defer_foreign_keys = ON")
            for table in tables:
                tx.execute(f"DELETE FROM {_quote(table)}")
            for table in tables:
                live_cols = set(_columns(db.conn, table))
                backup_cols = _columns(backup, table)
                cols = [c for c in backup_cols if c in live_cols]
                extra = [c for c in backup_cols if c not in live_cols]
                if extra:
                    dropped[table] = extra
                if not cols:
                    continue
                col_sql = ", ".join(_quote(c) for c in cols)
                insert = (
                    f"INSERT INTO {_quote(table)} ({col_sql}) "
                    f"VALUES ({', '.join('?' * len(cols))})"
                )
                cursor = backup.execute(f"SELECT {col_sql} FROM {_quote(table)}")
                while batch := cursor.fetchmany(1000):
                    tx.executemany(insert, batch)
                    rows_restored += len(batch)
            broken = sorted({
                row[0]
                for table in tables
                for row in tx.execute(f"PRAGMA foreign_key_check({_quote(table)})").fetchall()
            })
            if broken:
                raise _RestoreConflict(
                    f"Rows in {', '.join(broken)} refer to rows the backup does not contain."
                )
    except (sqlite3.Error, _RestoreConflict) as exc:
        # transaction() rolls back when the block raises, but not when the
        # final COMMIT itself fails (a deferred foreign key from a table the
        # backup lacks). Never leave this thread's connection mid-transaction.
        if db.conn.in_transaction:
            db.conn.rollback()
        logger.warning("Backup restore rolled back: %s", exc)
        raise HTTPException(
            status_code=409,
            detail=f"Restore rolled back; the live data was not changed. {exc}",
        ) from exc

    return {
        "tables_restored": len(tables),
        "rows_restored": rows_restored,
        "backup_schema_version": backup_version,
        "skipped_tables_unknown_here": sorted(backup_tables.difference(live_tables)),
        "tables_not_in_backup": [t for t in live_tables if t not in backup_tables],
        "dropped_columns": dropped,
    }


@router.delete("/{backup_key}")
async def delete_backup(
    backup_key: str,
    provider: str = "local",
    _user = Depends(require_admin),
):
    """Delete a specific backup. Admin only."""
    storage = _get_provider({"provider": provider})
    success = storage.delete(backup_key)
    if not success:
        raise HTTPException(status_code=404, detail=f"Backup not found: {backup_key}")
    return {"status": "ok", "message": f"Deleted: {backup_key}"}


# ── Export/Import (JSON format for cross-platform portability) ──

@router.get("/export")
async def export_json(_user = Depends(require_admin)):
    """Export entire database as JSON. Admin only — this dump spans
    every workspace on the install, so it's the single most sensitive
    endpoint in the product. Under no circumstances should a
    non-instance-admin be able to call it."""
    db = _get_db()
    return db.export_all()


@router.post("/import")
async def import_json(
    data: dict[str, Any],
    _user = Depends(require_admin),
):
    """Import data from a JSON export. Merges with existing data. Admin only."""
    db = _get_db()
    db.import_all(data)
    tables = data.get("_tables", {})
    return {
        "status": "ok",
        "message": f"Imported {len(tables)} tables",
        "tables": list(tables.keys()),
    }


# ── Storage provider test ──

@router.post("/test-provider")
async def test_storage_provider(
    config: StorageConfigRequest,
    _user = Depends(require_admin),
):
    """Test connectivity to a storage provider. Admin only — the
    request body carries provider credentials (access keys, service
    account blobs, etc.), so we don't want a non-admin probing the
    endpoint and getting free credential validation."""
    provider = _get_provider(config.model_dump())
    return provider.test_connection()


# ── Backup schedule & settings ──

class BackupScheduleRequest(BaseModel):
    enabled: bool = False
    frequency: str = "daily"        # hourly | daily | weekly
    daily_time: str = "02:00"       # HH:MM UTC
    weekly_day: int = 0             # 0=Monday
    retention_count: int = 5
    provider: StorageConfigRequest | None = None


@router.get("/settings")
async def get_backup_settings(_user = Depends(require_admin)):
    """Get current backup schedule and provider config. Admin only."""
    from revoluzen_flow.storage.backup_scheduler import BackupScheduler
    return BackupScheduler.get_settings()


@router.put("/settings")
async def update_backup_settings(
    body: BackupScheduleRequest,
    _user = Depends(require_admin),
):
    """Update backup schedule and provider config. Admin only."""
    from revoluzen_flow.storage.backup_scheduler import BackupScheduler

    settings = BackupScheduler.get_settings()
    settings["enabled"] = body.enabled
    settings["frequency"] = body.frequency
    settings["daily_time"] = body.daily_time
    settings["weekly_day"] = body.weekly_day
    settings["retention_count"] = body.retention_count
    if body.provider:
        settings["provider"] = body.provider.model_dump()
    BackupScheduler.save_settings(settings)
    return {"status": "ok", "settings": settings}


@router.get("/status")
async def get_backup_status(_user = Depends(require_admin)):
    """Get backup health: last backup time, next scheduled, status."""
    from revoluzen_flow.main import app_state
    scheduler = app_state.get("backup_scheduler")
    if scheduler:
        return scheduler.get_status()
    # Fallback if scheduler not wired
    from revoluzen_flow.storage.backup_scheduler import BackupScheduler
    return BackupScheduler.get_settings()


@router.post("/{backup_key}/preview")
async def preview_backup(
    backup_key: str,
    config: StorageConfigRequest | None = None,
    _user = Depends(require_admin),
):
    """Preview a backup before restoring — shows tables, row counts,
    and size without modifying any data. Admin only."""
    provider_config = config.model_dump() if config else {"provider": "local"}
    provider = _get_provider(provider_config)

    from revoluzen_flow.main import app_state
    data_dir = app_state.get("data_dir", "data")
    temp_path = os.path.join(data_dir, f".preview_temp_{uuid.uuid4().hex}.db")

    try:
        success = provider.download(backup_key, temp_path)
        if not success:
            raise HTTPException(status_code=404, detail=f"Backup not found: {backup_key}")

        conn = _open_backup(temp_path)
        try:
            tables = []
            total_rows = 0
            for name in _data_tables(conn):
                count = conn.execute(f"SELECT COUNT(*) FROM {_quote(name)}").fetchone()[0]
                total_rows += count
                tables.append({"name": name, "row_count": count})

            file_size = os.path.getsize(temp_path)

            return {
                "backup_key": backup_key,
                "file_size_bytes": file_size,
                "schema_version": _schema_version(conn),
                "table_count": len(tables),
                "total_rows": total_rows,
                "tables": sorted(tables, key=lambda t: t["row_count"], reverse=True),
            }
        finally:
            conn.close()
    finally:
        _remove_temp(temp_path)
