"""SQLite-backed connection and report store."""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import sqlite3
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from copy import deepcopy
from decimal import Decimal

from .http_auth import ssl_context_for
from .inline_secrets import (
    decrypt_config,
    drop_placeholders,
    encrypt_config,
    holds_a_secret,
    keep_unchanged_secrets,
    mask_config,
)
from .models import Connection, ConnectionReport, ReportParameter, RunReportResult
from .report_query import ReportError, bind_sql, fill_address, parameter_values

logger = logging.getLogger(__name__)


def _demo_seed_enabled() -> bool:
    """Return True if the OSS install should auto-seed demo connections.

    Pre-2026-05-28 behaviour was "always seed on first boot", which
    landed every new install with 3 placeholder connections (Orders
    DB → db.example.com, Oracle Fusion → my-pod.fa.us2.oraclecloud.com,
    Snowflake DW → abc12345.us-east-1) that point at non-existent
    endpoints. The user flagged this on the Dashboard: a fresh
    workspace showed "5 connections" before they'd created any —
    and the 3 demo rows can't actually be used because the hosts
    don't resolve.

    Now: off by default. Set ``REVOLUZEN_FLOW_SEED_DEMO_DATA=1`` (or
    ``true`` / ``yes``) to opt back in — useful for demo
    deployments and screenshots where the user wants something
    populated in the table.

    Existing installs that already have the seeds keep them — the
    upstream caller is ``_seed_if_empty`` which gates on the
    connections table being literally empty, so a populated DB is
    never touched.
    """
    return os.environ.get("REVOLUZEN_FLOW_SEED_DEMO_DATA", "").strip().lower() in ("1", "true", "yes", "on")


def get_store() -> "ConnectionStore":
    """Return the live ConnectionStore from app_state.

    Added 2026-05-22 to repair a broken import: api/execution.py and the
    test_execution_ephemeral.py mock both reference
    ``revoluzen_flow.connections.store.get_store``, but the function never existed
    here — the import failed at runtime on the dry-run code path, and the
    test mock papered over the missing target. This helper now provides
    the canonical entry point.

    Raises ``RuntimeError`` with an actionable message when the lifespan
    hasn't populated app_state — matching the typed-accessor pattern in
    revoluzen_flow.state.
    """
    # Lazy import to avoid the circular dep through revoluzen_flow.main → connections.
    from revoluzen_flow.main import app_state
    store = app_state.get("connection_store")
    if store is None:
        raise RuntimeError(
            "app_state['connection_store'] is not initialized. The lifespan "
            "did not populate it. Check revoluzen_flow.main._populate_state."
        )
    return store


class ConnectionStore:
    """Connection and report store backed by SQLite.

    Passwords and keys typed into a connection's own settings are encrypted
    at rest, like Credentials (see ``inline_secrets``). ``get`` returns them
    decrypted for server-side use; ``list_all`` and every API response
    return them masked.
    """

    def __init__(self, db=None):
        self._db = db
        if db:
            self._seed_if_empty()

    def _get_encryptor(self):
        """The always-on encryptor from app_state, the one Credentials use.

        None only when REVOLUZEN_FLOW_DISABLE_ENCRYPTION=1 (test-only) or
        before startup has populated app_state; secrets are then stored as
        typed, the same fallback as CredentialStore.
        """
        try:
            from revoluzen_flow.main import app_state
            return app_state.get("encryptor")
        except Exception:
            return None

    def set_db(self, db):
        self._db = db
        self._seed_if_empty()

    # ── Version history (see versions.py) ──

    @property
    def versions(self):
        from .versions import ConnectionVersions
        return ConnectionVersions(self._db)

    def _snapshot(self, connection: Connection):
        """What the history would keep of ``connection`` now; None if that
        cannot be worked out (the save goes ahead without a version)."""
        try:
            from .versions import snapshot
            return snapshot(connection, self._get_encryptor())
        except Exception:  # noqa: BLE001
            logger.warning("Connection %s: could not read it for its version history", connection.id, exc_info=True)
            return None

    def _record_version(self, connection: Connection, **kwargs) -> int | None:
        """Keep a version after a save. A failure here never undoes the save:
        it is logged, and the next save records the change."""
        try:
            return self.versions.record(connection, self._get_encryptor(), **kwargs)
        except Exception:  # noqa: BLE001
            logger.warning("Connection %s: the change was saved but no version was kept", connection.id, exc_info=True)
            return None

    def _seed_if_empty(self):
        """Seed with example data if no connections exist.

        Gated on the ``REVOLUZEN_FLOW_SEED_DEMO_DATA`` env var as of 2026-05-28.
        Default is off — a fresh OSS install lands with an empty
        connections table so the Dashboard's "Connections" tile reads
        zero until the user actually creates one. Set the env var
        to opt back into the original demo-data seed (used by demo
        deployments + screenshot harnesses).

        Either way the gate is "table is empty AND opt-in is set",
        so a populated DB is never re-seeded and an opt-in flag on
        a non-empty workspace is a no-op.
        """
        if self._db.count("connections") == 0 and _demo_seed_enabled():
            self._seed()

    def _save_connection(self, connection: Connection):
        data = connection.model_dump(mode="json")
        data["config"] = encrypt_config(data.get("config") or {}, connection.type, self._get_encryptor())
        self._db.insert_json(
            "connections", connection.id, data,
            name=connection.name,
            type=connection.type,
            project_id=connection.project_id,
            workspace_id=connection.workspace_id or "default",
            created_at=connection.created_at.isoformat(),
            updated_at=connection.updated_at.isoformat(),
        )

    def _save_report(self, report: ConnectionReport):
        data = report.model_dump(mode="json")
        self._db.insert_json(
            "connection_reports", report.id, data,
            connection_id=report.connection_id,
            created_at=report.created_at.isoformat(),
            updated_at=report.updated_at.isoformat(),
        )

    # ── Connections CRUD ──

    def create(self, connection: Connection, *, actor: str | None = None) -> Connection:
        """Save a new connection and keep it as version 1 of its history,
        noting ``actor`` (the signed-in user's name) as its author."""
        # Store-layer uniqueness (May 6 2026) — auto-suffix the name if
        # another connection in the same workspace already uses it.
        # Catches every entry path (API create / import / programmatic).
        try:
            from revoluzen_flow.common.unique_name import ensure_unique_name
            ws_id = getattr(connection, "workspace_id", None) or "default"
            existing_names: set[str] = set()
            for c in self.list(workspace_id=ws_id):
                n = getattr(c, "name", None) or (c.get("name") if isinstance(c, dict) else None)
                if n:
                    existing_names.add(n)
            if connection.name:
                connection.name = ensure_unique_name(connection.name, existing_names)
        except Exception:  # noqa: BLE001
            pass
        # A placeholder copied from a masked response has no stored value
        # behind it on a new connection; never save it as the password.
        connection.config = drop_placeholders(connection.config)
        self._save_connection(connection)
        self._record_version(connection, created_by=actor or "user", note="Created")
        return connection

    def get(
        self,
        connection_id: str,
        workspace_id: str | None = None,
    ) -> Connection | None:
        """Fetch a connection by id, optionally scoped to a workspace.

        When ``workspace_id`` is provided, a connection that belongs
        to a different workspace returns None — callers should
        surface that as 404, not 403, so tenant boundaries don't
        leak through error codes.

        Secrets come back decrypted, for the server-side callers that
        hand them to a driver. Never return this object's config to a
        client as it is: use ``inline_secrets.connection_response``.
        """
        data = self._db.get_json("connections", connection_id)
        if data is None:
            return None
        if workspace_id is not None and (data.get("workspace_id") or "default") != workspace_id:
            return None
        data["config"] = decrypt_config(
            data.get("config") or {}, data.get("type"), self._get_encryptor(),
            connection_id=connection_id,
        )
        return Connection(**data)

    def list_all(
        self,
        conn_type: str | None = None,
        project_id: str | None = None,
        scope: str | None = None,
        workspace_id: str | None = None,
    ) -> list[dict]:
        """List connections with optional filters.

        When ``workspace_id`` is provided the query uses the indexed
        column so cross-tenant rows never reach the Python filter
        layer. The legacy filters (conn_type, project_id, scope)
        still apply on top of the workspace scope.

        Secrets are masked: nothing that lists connections needs them,
        and this list goes straight to the API.
        """
        if workspace_id is not None:
            items = self._db.list_json(
                "connections",
                where="workspace_id = ?",
                params=(workspace_id,),
            )
        else:
            items = self._db.list_json("connections")
        result = []
        for c in items:
            if conn_type and c.get("type") != conn_type:
                continue
            if scope == "global" and c.get("project_id") is not None:
                continue
            if scope == "project" and c.get("project_id") is None:
                continue
            if project_id and c.get("project_id") is not None and c.get("project_id") != project_id:
                continue
            c["config"] = mask_config(c.get("config") or {}, c.get("type"))
            # Count reports
            c["report_count"] = self._db.count(
                "connection_reports", "connection_id = ?", (c["id"],)
            )
            result.append(c)
        return sorted(result, key=lambda x: x.get("name", ""))

    def update(
        self,
        connection_id: str,
        updates: dict,
        workspace_id: str | None = None,
        *,
        actor: str | None = None,
        note: str = "",
        kind: str = "saved",
    ) -> Connection | None:
        """Apply a partial update to a connection.

        2026-05-22 (audit G2): the API layer now passes ``exclude_unset=True``
        from Pydantic, so ``updates`` only contains keys the caller
        actually wrote in the request body. Inside this method we honour
        explicit None (clear the field) for the keys where that makes
        sense — previously every None was silently dropped, so a user
        couldn't move a connection back from a project scope to global.

        Keys where None means "clear":
          * project_id  — None ⇒ global
          * credential_id — None ⇒ inline config only
          * environment — None ⇒ unscoped / all envs

        Other keys still ignore None (e.g. name, type), since clearing
        them would put the connection into an invalid state.

        A ``config`` that carries the masked placeholder for a secret keeps
        the stored secret there; a new value replaces it.

        A change to anything the history records (see ``versions.py``) keeps
        a new version, by ``actor`` with ``note``; a save that changes none of
        it (a connection test writing its result) keeps none.
        """
        connection = self.get(connection_id, workspace_id=workspace_id)
        if not connection:
            return None
        before = self._snapshot(connection)
        before_at = connection.updated_at.isoformat() if connection.updated_at else None
        _NULLABLE_KEYS = ("project_id", "credential_id", "environment")
        for key, value in updates.items():
            # Refuse to let the request body reassign the workspace —
            # the workspace_id is pinned to the row that already exists.
            if key == "workspace_id":
                continue
            if not hasattr(connection, key):
                continue
            if value is None and key not in _NULLABLE_KEYS:
                # Backward-compat: skip None for non-nullable keys.
                continue
            if key == "config" and isinstance(value, dict):
                # The edit form sends each stored secret back as the
                # placeholder it was shown, unless the user replaced it.
                value = keep_unchanged_secrets(value, connection.config)
            setattr(connection, key, value)
        connection.updated_at = datetime.now(timezone.utc)
        self._save_connection(connection)
        self._record_version(
            connection, before=before, before_at=before_at,
            created_by=actor or "user", note=note, kind=kind,
        )
        return connection

    def delete(
        self,
        connection_id: str,
        workspace_id: str | None = None,
    ) -> bool:
        # Enforce tenant boundary before the delete — otherwise a
        # caller that guesses a connection_id in a foreign workspace
        # could wipe it.
        if workspace_id is not None:
            existing = self.get(connection_id, workspace_id=workspace_id)
            if not existing:
                return False
        # Cascade-delete reports
        self._db.execute_write(
            "DELETE FROM connection_reports WHERE connection_id = ?",
            (connection_id,),
        )
        result = self._db.delete_row("connections", connection_id)
        if result:
            try:
                self.versions.delete_all(connection_id)
            except Exception:  # noqa: BLE001
                logger.warning("Connection %s: deleted, but its version history was not", connection_id, exc_info=True)
        return result

    def count(self) -> int:
        return self._db.count("connections")

    # ── Reports CRUD ──

    def create_report(self, report: ConnectionReport) -> ConnectionReport:
        self._save_report(report)
        return report

    def get_report(self, report_id: str) -> ConnectionReport | None:
        data = self._db.get_json("connection_reports", report_id)
        if data is None:
            return None
        return ConnectionReport(**data)

    def list_reports(self, connection_id: str) -> list[dict]:
        return self._db.list_json(
            "connection_reports", "connection_id = ?", (connection_id,),
        )

    def update_report(self, report_id: str, updates: dict) -> ConnectionReport | None:
        report = self.get_report(report_id)
        if not report:
            return None
        for key, value in updates.items():
            if value is not None and hasattr(report, key):
                setattr(report, key, value)
        report.updated_at = datetime.now(timezone.utc)
        self._save_report(report)
        return report

    def delete_report(self, report_id: str) -> bool:
        return self._db.delete_row("connection_reports", report_id)

    # ── Run Report ──

    def run_report(self, connection_id: str, report_id: str, params: dict) -> RunReportResult:
        """Run a report on its own connection.

        A report that cannot run has status ``error`` and the reason, never
        rows. Until 2026-12-30 a type without reports gave made-up rows, and a
        failed database query was tried in the server's own DuckDB.
        """
        connection = self.get(connection_id)
        report = self.get_report(report_id)

        def failed(reason: str) -> RunReportResult:
            return RunReportResult(
                connection_id=connection_id, report_id=report_id, status="error", error=reason,
            )

        if not connection or not report:
            return failed("Connection or report not found")
        if report.connection_id != connection_id:
            return failed("Report does not belong to this connection")

        try:
            values = parameter_values(report.parameters, params or {})
            columns, rows, duration_ms = self._execute_report(connection, report.query_template, values)
        except ReportError as exc:
            logger.info("Report %s on connection %s failed: %s", report_id, connection_id, exc)
            return failed(str(exc))
        except Exception as exc:  # noqa: BLE001 - its own words can hold the password
            logger.warning("Report %s on connection %s failed: %s", report_id, connection_id, type(exc).__name__)
            return failed("The report could not run. Test the connection, then check the query.")

        return RunReportResult(
            connection_id=connection_id,
            report_id=report_id,
            status="success",
            row_count=len(rows),
            columns=columns,
            sample_data=rows,
            duration_ms=max(duration_ms, 1),
        )

    # ── Report execution ──

    # A report only reads: one SELECT, WITH, SHOW or PRAGMA. The rule is checked
    # on the saved query. The values of its parameters are not part of that text:
    # the driver sends them beside it (report_query.py).
    _MAX_QUERY_LEN = 16 * 1024
    _ALLOWED_LEADING_KEYWORDS = ("select", "with", "show", "pragma")

    @classmethod
    def _validate_report_sql_policy(cls, query: str) -> None:
        """Raise ValueError if ``query`` violates the read-only policy.

        Caller is expected to surface the ValueError as a RunReportResult
        with status=error so the user sees the real reason.
        """
        if not query or not query.strip():
            raise ValueError("Report query is empty")
        if len(query) > cls._MAX_QUERY_LEN:
            raise ValueError(
                f"Report query is too long ({len(query)} > {cls._MAX_QUERY_LEN} chars)"
            )

        # Strip line + block comments before policy checks so a
        # comment can't carry a `;` past the multi-statement gate.
        # This is a deliberately simple stripper — production
        # databases parse SQL much more thoroughly, but for the
        # report-template surface we only need to defeat trivial
        # comment-shadowing tricks.
        import re as _re
        cleaned = _re.sub(r"--[^\n]*", "", query)        # line comments
        cleaned = _re.sub(r"/\*.*?\*/", "", cleaned, flags=_re.S)  # block comments
        cleaned = cleaned.strip().rstrip(";").strip()
        if not cleaned:
            raise ValueError("Report query is empty after stripping comments")

        # Statement-type gate.
        first_word = cleaned.split(None, 1)[0].lower()
        if first_word not in cls._ALLOWED_LEADING_KEYWORDS:
            raise ValueError(
                f"Report queries must be read-only — got {first_word.upper()!r}. "
                f"Allowed: {', '.join(k.upper() for k in cls._ALLOWED_LEADING_KEYWORDS)}."
            )

        # Multi-statement gate. After trimming trailing semicolons we
        # forbid any further ; so a payload can't stack a DML/DDL
        # after the SELECT.
        if ";" in cleaned:
            raise ValueError(
                "Multi-statement SQL is not allowed in reports. "
                "Submit one SELECT (or WITH/SHOW/PRAGMA) per report."
            )

    def _get_credential(self, connection: Connection) -> dict | None:
        """Retrieve raw credential config for a connection, if available.

        2026-05-22 (audit O4) — workspace-aware. The API layer now
        validates ``credential_id`` against the caller's workspace at
        create/update time (audit G1), but this helper is called from
        report-execution paths that have the connection in hand and
        not the original API request. Without the workspace gate
        here, a legacy bad row that references a credential in a
        different workspace would still resolve at run time.

        Policy:
          * If the credential exists AND belongs to the same workspace
            as the connection → return its config.
          * If the credential exists in a different workspace OR
            doesn't exist → log a warning and return None. Returning
            None makes the caller fall back to inline `connection.config`
            (or fail closed when no config), which is the safer of the
            two options.
          * No credential_id on the connection → return None silently
            (inline-config-only path).
        """
        if not connection.credential_id:
            return None
        try:
            from revoluzen_flow.main import app_state
            cred_store = app_state.get("credential_store")
            if not cred_store:
                return None
            cred = cred_store.get_raw(connection.credential_id)
            if cred is None:
                logger.warning(
                    "Connection %s references missing credential %s — "
                    "falling back to inline config.",
                    connection.id, connection.credential_id,
                )
                return None
            # Workspace boundary check. Legacy credential rows without
            # workspace_id back-fill to 'default' (per the v6 migration
            # contract), so missing == 'default'.
            conn_ws = (getattr(connection, "workspace_id", None) or "default")
            cred_ws = (getattr(cred, "workspace_id", None) or "default")
            if cred_ws != conn_ws:
                logger.warning(
                    "Cross-workspace credential refused: connection %s "
                    "(workspace=%r) references credential %s "
                    "(workspace=%r). Falling back to inline config; fix "
                    "the connection's credential_id to a credential in "
                    "the same workspace.",
                    connection.id, conn_ws,
                    connection.credential_id, cred_ws,
                )
                return None
            return cred.config if cred else None
        except Exception as exc:
            logger.warning(
                "Credential resolution failed for connection %s: %s",
                getattr(connection, "id", "?"), exc,
            )
            return None

    def _execute_report(
        self, connection: Connection, template: str, values: dict,
    ) -> tuple[list[str], list[dict], int]:
        if not template.strip():
            raise ReportError("The report has no query.")
        config = dict(connection.config or {})
        if connection.type in ("rest_api", "oracle_api", "oracle_fusion"):
            return self._execute_rest_query(connection, fill_address(template, values))
        if connection.type in ("postgresql", "mysql", "mssql", "sqlite"):
            try:
                self._validate_report_sql_policy(template)
            except ValueError as exc:
                raise ReportError(f"Report SQL rejected by policy: {exc}") from None
        if connection.type == "sqlite":
            return self._execute_sqlite(config, *bind_sql("sqlite", template, values))
        if connection.type in ("postgresql", "mysql", "mssql"):
            cred = self._get_credential(connection)
            if cred:
                from .credentials import apply_linked_credential
                apply_linked_credential(config, dict(cred))
            return self._execute_db(connection.type, config, *bind_sql(connection.type, template, values))
        raise ReportError(
            "Reports cannot run on this type of connection. They run on PostgreSQL, MySQL, SQL Server, "
            "SQLite and REST API connections.")

    @staticmethod
    def _read_rows(db_type: str, config: dict, conn, query: str, values: list) -> tuple[list[str], list[dict], int]:
        """Run the query on an open connection. The database's own reason is
        shown, because it says what to correct, unless it repeats a password."""
        start = time.time()
        try:
            cursor = conn.cursor()
            # Without values the drivers must get none, or they would read a % in the query.
            cursor.execute(query, values) if values else cursor.execute(query)
            columns = [desc[0] for desc in cursor.description or []]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()] if columns else []
        except Exception as exc:  # noqa: BLE001 - every driver has its own error classes
            reason = " ".join(str(exc.args[-1] if exc.args else "").split("\nLINE ")[0].split())[:500]
            if not reason or holds_a_secret(reason, config, db_type):
                raise ReportError("The database could not run the query. Check the query.") from None
            raise ReportError(f"The database could not run the query: {reason}") from None
        if not columns:
            raise ReportError("The query returned no table. A report needs a query that reads data, such as SELECT.")
        return columns, rows, int((time.time() - start) * 1000)

    def _execute_sqlite(
        self, config: dict, query: str, values: list,
    ) -> tuple[list[str], list[dict], int]:
        import os

        from revoluzen_flow.security.sql_sandbox import is_own_database

        from .sqlite_path import _data_dir, sqlite_db_path

        db_path = sqlite_db_path(config)
        if not db_path or not os.path.isfile(db_path):
            raise ReportError("The database file was not found.")
        if is_own_database(db_path, _data_dir()):
            raise ReportError("This file belongs to Flow itself. A report cannot read it.")

        conn = sqlite3.connect(db_path)
        try:
            # sqlite3 takes no Decimal.
            values = [float(v) if isinstance(v, Decimal) else v for v in values]
            return self._read_rows("sqlite", config, conn, query, values)
        finally:
            conn.close()

    def _execute_db(
        self, db_type: str, config: dict, query: str, values: list,
    ) -> tuple[list[str], list[dict], int]:
        if not config.get("host") or not config.get("database"):
            raise ReportError("The connection needs a host and a database.")
        try:
            conn = self._connect_db(db_type, config)
        except ImportError:
            raise ReportError("The driver for this database is not installed on the server.") from None
        except Exception as exc:  # noqa: BLE001 - its own words can hold the password
            logger.info("A report could not connect to its %s database: %s", db_type, type(exc).__name__)
            raise ReportError(
                "Flow could not connect to the database. Test the connection to see the reason.") from None
        try:
            return self._read_rows(db_type, config, conn, query, values)
        finally:
            conn.close()

    @staticmethod
    def _connect_db(db_type: str, config: dict):
        host = config.get("host")
        port = config.get("port")
        database = config.get("database")
        user = config.get("user") or config.get("username")
        password = config.get("password")

        if db_type == "postgresql":
            import psycopg2  # type: ignore
            schema = config.get("schema")
            return psycopg2.connect(
                host=host, port=port or 5432,
                dbname=database, user=user, password=password,
                connect_timeout=5,
                options=f"-c search_path={schema}" if schema else None,
            )
        if db_type == "mysql":
            import pymysql  # type: ignore
            return pymysql.connect(
                host=host, port=int(port or 3306),
                database=database, user=user, password=password,
                connect_timeout=5,
            )
        import pyodbc  # type: ignore

        from revoluzen_flow.connections.mssql_odbc import build_mssql_odbc_conn_str
        # The whole config: encryption, certificate and Windows sign-in count here too.
        return pyodbc.connect(build_mssql_odbc_conn_str(
            {**config, "port": port or 1433, "user": user}, pyodbc, timeout=5), timeout=5)

    def _execute_rest_query(
        self, connection: Connection, resolved_query: str
    ) -> tuple[list[str], list[dict], int]:
        config = connection.config or {}
        cred = self._get_credential(connection)

        base_url = config.get("base_url", "").rstrip("/")
        if not base_url:
            raise ReportError("The connection has no base URL.")

        match = re.match(r"^(GET|POST)\s+(.+)$", resolved_query.strip())
        if not match:
            raise ReportError("A report on an API starts with GET or POST and a path, for example GET /orders.")

        method = match.group(1)
        path = match.group(2).strip()
        url = f"{base_url}{path}" if path.startswith("/") else f"{base_url}/{path}"

        headers = {"Accept": "application/json", "User-Agent": "Revoluzen Flow/0.5.0"}

        auth_config = cred or config
        if auth_config.get("api_key"):
            headers["Authorization"] = f"Bearer {auth_config['api_key']}"
        elif auth_config.get("token"):
            headers["Authorization"] = f"Bearer {auth_config['token']}"

        start = time.time()
        try:
            req = urllib.request.Request(url, method=method, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                answer = resp.read()
        except urllib.error.HTTPError as exc:
            raise ReportError(f"The API refused the request (HTTP {exc.code}).") from None
        except Exception as exc:  # noqa: BLE001 - its own words can hold the address with a key
            logger.info("A report could not reach its API: %s", type(exc).__name__)
            raise ReportError("Flow could not reach the API. Test the connection to see the reason.") from None
        try:
            body = json.loads(answer.decode("utf-8"))
        except ValueError:
            raise ReportError("The API did not answer with JSON.") from None

        duration_ms = int((time.time() - start) * 1000)

        if isinstance(body, list):
            rows = body
        elif isinstance(body, dict):
            for key in ("data", "results", "items", "records", "rows"):
                if key in body and isinstance(body[key], list):
                    rows = body[key]
                    break
            else:
                rows = [body]
        else:
            raise ReportError("The API did not answer with a list of records.")

        clean_rows = [r for r in rows if isinstance(r, dict)]
        if rows and not clean_rows:
            raise ReportError("The API did not answer with a list of records.")
        columns = list(clean_rows[0].keys()) if clean_rows else []
        return columns, clean_rows, duration_ms

    # ── Test Connection (real) ──

    def test_connection(self, connection_id: str) -> dict:
        try:
            connection = self.get(connection_id)
            if not connection:
                return {"status": "error", "message": "Connection not found"}

            config = dict(connection.config)
            if connection.credential_id:
                try:
                    from revoluzen_flow.main import app_state
                    cred_store = app_state["credential_store"]
                    cred = cred_store.get_raw(connection.credential_id)
                    if cred and cred.config:
                        from .credentials import apply_linked_credential
                        apply_linked_credential(config, cred.config)
                except Exception:
                    pass

            conn_type = connection.type.lower()

            if conn_type == "custom":
                return {
                    "status": "ok",
                    "message": "Custom connections cannot be auto-tested. Marked as reachable.",
                    "latency_ms": 0,
                }

            # 2026-05-23: HTTP-flavoured fallbacks. The proper testers
            # (in connections/tester.py) own the Oracle/SAP product
            # families; this branch is for legacy code paths that still
            # round-trip through the older "is the URL reachable" probe.
            if conn_type in ("rest_api", "graphql", "oracle_api", "oracle_fusion", "oracle_bip"):
                base_url = config.get("base_url") or config.get("url") or config.get("endpoint")
                if not base_url:
                    return {"status": "error", "message": "No base_url configured for HTTP test"}
                return self._test_http(base_url, connection, ssl_context_for(config))

            host, port = self._resolve_host_port(conn_type, config)
            if not host:
                return {"status": "error", "message": f"No host configured for {conn_type} connection"}

            return self._test_tcp(host, port, connection)

        except Exception as exc:
            return {"status": "error", "message": f"Connection test error: {exc}"}

    def _resolve_host_port(self, conn_type: str, config: dict) -> tuple[str | None, int]:
        defaults = {
            "postgresql": 5432, "mysql": 3306, "mssql": 1433, "oracle": 1521,
            "sqlite": 0, "mongodb": 27017, "s3": 443, "gcs": 443,
            "azure_blob": 443, "kafka": 9092, "ftp": 21, "snowflake": 443,
            "bigquery": 443, "redshift": 5439, "databricks": 443,
        }

        if conn_type == "sqlite":
            return ("localhost", 0)

        if conn_type == "s3":
            endpoint = config.get("endpoint") or config.get("endpoint_url")
            if endpoint:
                return self._parse_url_host_port(endpoint, 443)
            region = config.get("region", "us-east-1")
            return (f"s3.{region}.amazonaws.com", 443)

        if conn_type == "gcs":
            endpoint = config.get("endpoint")
            if endpoint:
                return self._parse_url_host_port(endpoint, 443)
            return ("storage.googleapis.com", 443)

        if conn_type == "azure_blob":
            account = config.get("account_name") or config.get("account")
            if account:
                return (f"{account}.blob.core.windows.net", 443)
            endpoint = config.get("endpoint")
            if endpoint:
                return self._parse_url_host_port(endpoint, 443)
            return (None, 443)

        if conn_type == "snowflake":
            account = config.get("account", "")
            if account:
                host = account if "." in account and "snowflake" in account else f"{account}.snowflakecomputing.com"
                return (host, 443)
            return (config.get("host"), 443)

        if conn_type == "bigquery":
            return ("bigquery.googleapis.com", 443)

        if conn_type == "databricks":
            workspace = config.get("host") or config.get("workspace_url") or config.get("endpoint")
            if workspace:
                return self._parse_url_host_port(workspace, 443)
            return (None, 443)

        if conn_type == "redshift":
            host = config.get("host") or config.get("endpoint")
            return (host, int(config.get("port", defaults.get(conn_type, 5439))))

        if conn_type == "kafka":
            brokers = config.get("brokers") or config.get("bootstrap_servers") or config.get("host")
            if brokers:
                first = str(brokers).split(",")[0].strip()
                if ":" in first:
                    parts = first.rsplit(":", 1)
                    return (parts[0], int(parts[1]))
                return (first, 9092)
            return (None, 9092)

        host = config.get("host") or config.get("server")
        port = int(config.get("port", defaults.get(conn_type, 0)))
        return (host, port)

    @staticmethod
    def _parse_url_host_port(url: str, default_port: int) -> tuple[str, int]:
        clean = url
        for prefix in ("https://", "http://"):
            if clean.lower().startswith(prefix):
                clean = clean[len(prefix):]
                break
        clean = clean.split("/")[0]
        if ":" in clean:
            parts = clean.rsplit(":", 1)
            try:
                return (parts[0], int(parts[1]))
            except ValueError:
                return (parts[0], default_port)
        return (clean, default_port)

    @staticmethod
    def _test_tcp(host: str, port: int, connection) -> dict:
        if connection.type.lower() == "sqlite":
            return {
                "status": "ok",
                "message": f"SQLite connection '{connection.name}' validated (file-based, no network test needed)",
                "latency_ms": 0,
            }

        start = time.time()
        try:
            sock = socket.create_connection((host, port), timeout=5)
            latency_ms = int((time.time() - start) * 1000)
            sock.close()
            return {
                "status": "ok",
                "message": f"TCP connection to {host}:{port} succeeded for '{connection.name}'",
                "latency_ms": max(latency_ms, 1),
            }
        except socket.timeout:
            return {"status": "error", "message": f"Connection timed out reaching {host}:{port} (5s timeout)"}
        except OSError as exc:
            return {"status": "error", "message": f"Connection failed to {host}:{port}: {exc}"}

    @staticmethod
    def _test_http(url: str, connection, context: ssl.SSLContext | None = None) -> dict:
        """The server's certificate is checked unless ``context`` says otherwise."""
        start = time.time()
        try:
            req = urllib.request.Request(url, method="HEAD")
            resp = urllib.request.urlopen(req, timeout=5, context=context)
            latency_ms = int((time.time() - start) * 1000)
            return {
                "status": "ok",
                "message": f"HTTP {resp.status} from {url} for '{connection.name}'",
                "latency_ms": max(latency_ms, 1),
            }
        except urllib.error.HTTPError as exc:
            latency_ms = int((time.time() - start) * 1000)
            if exc.code in (401, 403, 405):
                return {
                    "status": "ok",
                    "message": f"Server reachable (HTTP {exc.code}) at {url} — auth required",
                    "latency_ms": max(latency_ms, 1),
                }
            return {"status": "error", "message": f"HTTP error {exc.code} from {url}: {exc.reason}"}
        except urllib.error.URLError as exc:
            return {"status": "error", "message": f"Cannot reach {url}: {exc.reason}"}
        except socket.timeout:
            return {"status": "error", "message": f"HTTP request timed out for {url} (5s timeout)"}
        except Exception as exc:
            return {"status": "error", "message": f"HTTP test failed for {url}: {exc}"}

    # ── Seed Data ──

    def _seed(self):
        orders_conn = Connection(
            id="conn_orders_db",
            name="Orders DB",
            type="postgresql",
            project_id=None,
            config={
                "host": "db.example.com",
                "port": 5432,
                "database": "orders",
                "schema": "public",
            },
            description="Production orders database (Global)",
            tags=["production", "orders", "global"],
        )
        self._save_connection(orders_conn)

        r1 = ConnectionReport(
            id="rpt_recent_orders",
            connection_id=orders_conn.id,
            name="Recent Orders",
            description="Fetch recent orders with optional status filter",
            query_template="SELECT * FROM orders WHERE status = '{{status}}' ORDER BY order_date DESC LIMIT {{limit}}",
            parameters=[
                ReportParameter(name="status", type="string", default="completed", required=False),
                ReportParameter(name="limit", type="integer", default=25, required=False),
            ],
        )
        r2 = ConnectionReport(
            id="rpt_order_summary",
            connection_id=orders_conn.id,
            name="Order Summary by Customer",
            description="Aggregate order totals grouped by customer",
            query_template="SELECT customer, COUNT(*) as order_count, SUM(amount) as total FROM orders WHERE order_date >= '{{start_date}}' GROUP BY customer ORDER BY total DESC LIMIT {{limit}}",
            parameters=[
                ReportParameter(name="start_date", type="date", default="2025-01-01", required=True),
                ReportParameter(name="limit", type="integer", default=10, required=False),
            ],
        )
        self._save_report(r1)
        self._save_report(r2)

        # 2026-05-23 (T4 + U1): seed targets the canonical oracle_fusion
        # type now that the family was split. Legacy installs that saved
        # under `oracle_api` continue to load via the DEPRECATED_TYPE_ALIASES
        # resolver — no migration sweep needed.
        erp_conn = Connection(
            id="conn_oracle_erp",
            name="Oracle Fusion (sample)",
            type="oracle_fusion",
            project_id="default",
            config={
                "base_url": "https://my-pod.fa.us2.oraclecloud.com",
                "api_family": "fscm",
                "auth_type": "basic",
                "timeout_seconds": 30,
            },
            description="Oracle Fusion Cloud REST API — placeholder seed.",
            tags=["erp", "oracle", "fusion", "finance"],
        )
        self._save_connection(erp_conn)

        snow_conn = Connection(
            id="conn_snowflake_dw",
            name="Snowflake Data Warehouse",
            type="snowflake",
            project_id=None,
            config={
                "account": "abc12345.us-east-1",
                "warehouse": "COMPUTE_WH",
                "database": "ANALYTICS",
                "schema": "PUBLIC",
            },
            description="Shared Snowflake warehouse for analytics (Global)",
            tags=["analytics", "snowflake", "global"],
        )
        self._save_connection(snow_conn)

        r3 = ConnectionReport(
            id="rpt_open_invoices",
            connection_id=erp_conn.id,
            name="Open Invoices",
            description="List open invoices from Oracle ERP above a threshold",
            query_template="GET /invoices?status=open&min_amount={{min_amount}}&limit={{limit}}",
            parameters=[
                ReportParameter(name="min_amount", type="float", default=1000.0, required=False),
                ReportParameter(name="limit", type="integer", default=20, required=False),
            ],
        )
        r4 = ConnectionReport(
            id="rpt_payment_status",
            connection_id=erp_conn.id,
            name="Payment Status",
            description="Check payment status for a specific customer",
            query_template="GET /payments?customer_id={{customer_id}}&from_date={{from_date}}",
            parameters=[
                ReportParameter(name="customer_id", type="string", required=True),
                ReportParameter(name="from_date", type="date", default="2025-01-01", required=False),
            ],
        )
        self._save_report(r3)
        self._save_report(r4)
