"""System Inventory Report + built-in documentation API.

Generates beautiful, industry-style documents describing the live
state of an Revoluzen Flow installation. Admins get a full view; other users
get an ACL-filtered view of just what they can see.

Also exposes the /api/docs endpoints that the Help page uses to
render the minimum enterprise documentation (docs/readme.md, user
guides, admin runbook) inside the application without the user
leaving the UI.

Formats: docx (Microsoft Word), pdf (ReportLab), json (programmatic).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from revoluzen_flow.auth.deps import current_workspace_id, require_auth

logger = logging.getLogger("revoluzen_flow.api.reports")


def _persist_report_to_storage(
    workspace_id: str,
    blob: bytes,
    base_name: str,
    ext: str,
    scope: str,
    env: str,
    description: str | None = None,
) -> tuple[str | None, str | None]:
    """Write a generated report into the workspace storage tree so it
    appears in the Storage page (Files tab) for later re-download.

    Returns ``(object_id, error)``:
      * On success: ``(obj.id, None)``
      * On failure: ``(None, "stage: message")`` — the caller surfaces
        the error via the ``X-Storage-Error`` response header so frontend
        and ops can diagnose without trawling backend logs. The download
        path keeps working either way.

    Reports land under the uploads/ tree with kind=file. They are
    distinguished from user uploads by the ``report`` tag and a
    descriptive name.
    """
    # Stage by stage so the error message tells us exactly where it broke.
    try:
        from revoluzen_flow.datastore.store import get_store
        from revoluzen_flow.datastore.models import StorageObject, OBJECT_KIND_FILE
        from revoluzen_flow.datastore.paths import workspace_paths, format_from_filename
        from revoluzen_flow.main import app_state
    except Exception as exc:
        msg = f"import: {type(exc).__name__}: {exc}"
        logger.exception(msg)
        return None, msg

    try:
        data_dir = app_state.get("data_dir")
        if not data_dir:
            return None, "data_dir: app_state has no 'data_dir' key"
        paths = workspace_paths(data_dir, workspace_id).ensure()
        stored = f"{base_name}{ext}"
        abs_path = paths.upload_abs(stored)
    except Exception as exc:
        msg = f"paths: {type(exc).__name__}: {exc}"
        logger.exception(msg)
        return None, msg

    try:
        with open(abs_path, "wb") as out:
            out.write(blob)
    except Exception as exc:
        msg = f"write: {type(exc).__name__}: {exc}"
        logger.exception(msg)
        return None, msg

    try:
        obj = StorageObject(
            workspace_id=workspace_id,
            kind=OBJECT_KIND_FILE,
            name=f"{base_name}{ext}",
            path=paths.relative_to_data_dir(abs_path),
            format=format_from_filename(stored),
            size_bytes=len(blob),
            tags=["report", f"scope:{scope}", f"env:{env}"],
            description=description or (
                f"Generated inventory report — scope={scope}, env={env}"
            ),
        )
    except Exception as exc:
        msg = f"model: {type(exc).__name__}: {exc}"
        logger.exception(msg)
        return None, msg

    try:
        get_store().save_object(obj)
    except Exception as exc:
        msg = f"save: {type(exc).__name__}: {exc}"
        logger.exception(msg)
        return None, msg

    return obj.id, None

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _safe_workspace_id(request: Request) -> str:
    try:
        return current_workspace_id(request)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            500, f"workspace resolve failed: {type(exc).__name__}: {exc}",
        )


_ADMIN_ROLES = {"super_admin", "admin"}
_PROD_VIEWING_ROLES = {"super_admin", "admin", "lead"}
# Apr 27 2026: dropped 'all'. DEV and PROD reports show fundamentally
# different sections (build phase vs operate phase / audit), so the
# choice is binary. Legacy callers passing 'all' get downgraded to 'dev'
# for back-compat rather than a hard 4xx — same data they'd see today
# is still in DEV mode.
_ALLOWED_ENVS = {"dev", "prod"}


def _detect_tier() -> str:
    """Return "plus" or "free" based on the license manager state.

    Free-tier users still get a fully-formed report — just without the
    Plus-only sections (Users, Approval Gates) and with an Upgrade CTA.
    """
    try:
        from revoluzen_flow.main import app_state
        lm = app_state.get("license_manager")
        return "plus" if (lm and getattr(lm, "is_plus", False)) else "free"
    except Exception:
        return "free"


def _can_see_prod(user) -> bool:
    """Governance rule: developers are DEV-only by default.

    True iff the caller is an admin/lead OR has been explicitly granted
    `prod_permissions.can_view` by an admin. Everyone else sees DEV
    only — this matches the rest of the product (DEV/PROD env split on
    the main pages) and prevents developers from side-channelling PROD
    data out via the report endpoint.
    """
    role = getattr(user, "role", None) or ""
    if role in _PROD_VIEWING_ROLES:
        return True
    prod_perms = getattr(user, "prod_permissions", None) or {}
    if isinstance(prod_perms, dict) and prod_perms.get("can_view"):
        return True
    return False


def _enforce_env_access(user, requested_env: str) -> str:
    """Silently downgrade the caller's env choice to 'dev' if they are
    not allowed to see PROD. Returns the env_filter that will actually
    be applied.

    Front-ends also hide the PROD option for restricted users, but this
    is the security-critical enforcement — a caller hitting the API
    directly still ends up with DEV-only data.
    """
    if _can_see_prod(user):
        return requested_env
    # Developer without PROD permission → force DEV.
    return "dev"


@router.get("/inventory")
async def generate_inventory(
    format: str = "docx",
    scope: str = "admin",
    env: str = "all",
    scope_id: str | None = None,
    user=Depends(require_auth),
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Generate the System Inventory Report.

    Query params:
      format    = docx | pdf | json                  (default: docx)
      scope     = admin | user | project | pipeline  (default: admin)
                  - admin: full workspace; admin role required
                  - user: caller's view only
                  - project: filter to a single project (requires scope_id)
                  - pipeline: filter to a single pipeline (requires scope_id)
      scope_id  = the project_id / pipeline_id / user_id when scope ∈
                  {project, pipeline, user-with-explicit-target}

    Non-admin callers requesting `admin` scope are silently downgraded
    to `user`. project / pipeline scope filters use the InventoryCollector's
    existing scope_id_filter param.
    """
    # Normalise scope — extended set: admin, user, project, pipeline.
    normalized_scope = scope.lower()
    if normalized_scope not in ("admin", "user", "project", "pipeline"):
        raise HTTPException(400, "scope must be 'admin', 'user', 'project', or 'pipeline'")
    if normalized_scope == "admin" and getattr(user, "role", None) not in _ADMIN_ROLES:
        normalized_scope = "user"
    # project / pipeline require a scope_id
    if normalized_scope in ("project", "pipeline") and not scope_id:
        raise HTTPException(400, f"scope_id is required when scope='{normalized_scope}'")

    normalized_format = format.lower()
    if normalized_format not in ("docx", "pdf", "json"):
        raise HTTPException(400, "format must be 'docx', 'pdf', or 'json'")

    # Environment / report mode — dev|prod. Each renders a different
    # template (build phase vs operate phase / audit). Legacy 'all' is
    # silently downgraded to 'dev' for back-compat with old curl scripts.
    normalized_env = env.lower()
    if normalized_env == "all":
        normalized_env = "dev"
    if normalized_env not in _ALLOWED_ENVS:
        raise HTTPException(400, "env must be 'dev' or 'prod'")

    # Governance: developers are DEV-only by default (see _enforce_env_access).
    # The client ALSO hides the PROD button for restricted users, but this
    # is the security-critical layer — a developer cURLing the endpoint
    # still gets a DEV-only document, never PROD data.
    normalized_env = _enforce_env_access(user, normalized_env)

    # Detect tier — drives which sections render. Free tier skips Users
    # and Approval Gates and appends an Upgrade CTA.
    tier = _detect_tier()

    # Assemble the report.
    from revoluzen_flow.main import app_state
    from revoluzen_flow.reports.inventory import InventoryCollector

    try:
        collector = InventoryCollector(
            app_state=app_state,
            caller=user if normalized_scope == "user" else None,
            scope=normalized_scope,
            workspace_id=workspace_id,
            tier=tier,
            env_filter=normalized_env,
            # New (Apr 27 2026): for project/pipeline scopes the collector
            # filters its rollups against scope_id. Legacy admin/user paths
            # ignore it (kwarg defaults to None inside the collector).
            scope_id_filter=scope_id if normalized_scope in ("project", "pipeline", "user") else None,
        )
        report = collector.collect()
    except Exception as exc:
        logger.exception("inventory collection failed")
        raise HTTPException(500, "inventory collection failed") from exc

    # JSON: short-circuit, no rendering.
    if normalized_format == "json":
        return JSONResponse(report.to_dict())

    # File formats — render and stream.
    filename_stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    safe_ws = "".join(
        c if c.isalnum() or c in ("-", "_") else "_"
        for c in (report.workspace_name or "workspace")
    )
    base_name = f"revoluzen_flow-inventory-{safe_ws}-{filename_stamp}"

    if normalized_format == "docx":
        try:
            from revoluzen_flow.reports.inventory_docx import render_docx
            blob = render_docx(report)
        except Exception as exc:
            logger.exception("docx render failed")
            raise HTTPException(500, "docx render failed") from exc
        # Persist a copy into Storage so the user can re-download or
        # share it later from the Storage page without regenerating.
        # Storage write is best-effort; the immediate download path keeps
        # working even if persistence fails.
        object_id, storage_err = _persist_report_to_storage(
            workspace_id, blob, base_name, ".docx",
            normalized_scope, normalized_env,
        )
        resp_headers = {
            "Content-Disposition":
                f'attachment; filename="{base_name}.docx"',
        }
        exposed = ["Content-Disposition"]
        if object_id:
            resp_headers["X-Storage-Object-Id"] = object_id
            exposed.append("X-Storage-Object-Id")
        if storage_err:
            resp_headers["X-Storage-Error"] = storage_err[:256]
            exposed.append("X-Storage-Error")
        resp_headers["Access-Control-Expose-Headers"] = ", ".join(exposed)
        return Response(
            content=blob,
            media_type=(
                "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document"
            ),
            headers=resp_headers,
        )

    # PDF
    try:
        from revoluzen_flow.reports.inventory_pdf import render_pdf
        blob = render_pdf(report)
    except Exception as exc:
        logger.exception("pdf render failed")
        raise HTTPException(500, "pdf render failed") from exc
    object_id, storage_err = _persist_report_to_storage(
        workspace_id, blob, base_name, ".pdf",
        normalized_scope, normalized_env,
    )
    resp_headers = {
        "Content-Disposition": f'attachment; filename="{base_name}.pdf"',
    }
    exposed = ["Content-Disposition"]
    if object_id:
        resp_headers["X-Storage-Object-Id"] = object_id
        exposed.append("X-Storage-Object-Id")
    if storage_err:
        resp_headers["X-Storage-Error"] = storage_err[:256]
        exposed.append("X-Storage-Error")
    resp_headers["Access-Control-Expose-Headers"] = ", ".join(exposed)
    return Response(
        content=blob,
        media_type="application/pdf",
        headers=resp_headers,
    )


@router.get("/inventory/summary")
async def inventory_summary(
    scope: str = "admin",
    env: str = "dev",
    user=Depends(require_auth),
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Lightweight inventory summary — totals + health, no per-project detail.

    Used by the Reports page to show a preview before the user downloads
    the full document. ~10x faster than the full collection because it
    skips per-pipeline enrichment.
    """
    normalized_scope = scope.lower()
    if normalized_scope == "admin" and getattr(user, "role", None) not in _ADMIN_ROLES:
        normalized_scope = "user"
    # Mode is binary now (dev|prod). Legacy 'all' downgrades to 'dev'.
    raw_env = env.lower()
    if raw_env == "all":
        raw_env = "dev"
    normalized_env = raw_env if raw_env in _ALLOWED_ENVS else "dev"
    # Apply the same governance enforcement the full-report endpoint uses,
    # so the preview reflects exactly what the download will contain.
    normalized_env = _enforce_env_access(user, normalized_env)
    tier = _detect_tier()

    from revoluzen_flow.main import app_state
    from revoluzen_flow.reports.inventory import InventoryCollector

    collector = InventoryCollector(
        app_state=app_state,
        caller=user if normalized_scope == "user" else None,
        scope=normalized_scope,
        workspace_id=workspace_id,
        tier=tier,
        env_filter=normalized_env,
    )
    report = collector.collect()
    audit = report.operational_audit
    return {
        "workspace_id": report.workspace_id,
        "workspace_name": report.workspace_name,
        "generated_at": report.generated_at,
        "generated_by": report.generated_by,
        "scope": report.scope,
        "tier": report.tier,
        "env_filter": report.env_filter,
        # Governance envelope — the UI uses this to disable the PROD
        # button and show a restriction note for DEV-locked users.
        "env_restrictions": {
            "can_see_prod": _can_see_prod(user),
            "role": getattr(user, "role", ""),
        },
        "revoluzen_flow_version": report.revoluzen_flow_version,
        "schema_version": report.schema_version,
        "totals": report.totals,
        "health": report.health,
        "project_count": len(report.projects),
        "connection_count": len(report.connections),
        "user_count": len(report.users),
        # Compact operational snapshot — preview only; the full
        # Operational Audit section lives in the downloaded report.
        "operational": {
            "window_hours": audit.window_hours,
            "total_executions": audit.total_executions,
            "successful_executions": audit.successful_executions,
            "failed_executions": audit.failed_executions,
            "success_rate_pct": audit.success_rate_pct,
            "recent_failure_count": len(audit.recent_failures),
            "upcoming_run_count": len(audit.next_runs),
            "next_run_at": audit.next_runs[0].next_fire_at if audit.next_runs else "",
        },
    }


# ═══════════════════════════════════════════════════════════════════════
# Built-in documentation endpoints — serves the six minimum docs to
# the Help page so users can read them without leaving the UI.
# ═══════════════════════════════════════════════════════════════════════


# Fixed catalogue: path (relative to repo docs/) → title + audience.
# Explicit allow-list so a user-supplied `path` query can never read
# arbitrary files off disk.
#
# Tier-gating (May 3 2026 fix):
#   - admin_only=True → only super_admin/admin/lead see in catalog + content
#   - plus_only=True  → only Revoluzen Flow Enterprise instances see at all (OSS Free hides
#     entirely; otherwise the OSS solo-developer admin would see Plus-only
#     content describing 5-tier RBAC / approval gates / DEV→PROD that don't
#     exist in their installation)
_DOC_CATALOG: list[dict] = [
    {
        # docs/readme.md, NOT the repo-root README. The repo README is the
        # GitHub landing page: it opens with centred raw HTML (logo, badges)
        # which the in-app viewer escapes by design, so a reader got a wall of
        # markup instead of an index. docs/readme.md is purpose-written for
        # this entry — it opens "the entry point to every document available
        # from the Help page" and carries the guide tables.
        #
        # Lower-case, matching the tracked filename. Spelled "README.md" this
        # resolved fine on Windows and failed in CI on Linux, where the
        # filesystem is case-sensitive — a class of bug that cannot be caught
        # by developing on Windows alone (fixed 2026-10-21).
        "path": "readme.md",
        "title": "Documentation Overview",
        "audience": "Everyone",
        "summary": "Entry point — map of every available document.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "quickstart.md",
        "title": "Quickstart",
        "audience": "All users",
        "summary": "Install, run your first pipeline in 5 minutes, set up AI.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "architecture.md",
        "title": "Architecture overview",
        "audience": "All users",
        "summary": "How Revoluzen Flow fits together: IR-first, DuckDB execution, lifespan ordering, open-core boundary.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "editions.md",
        "title": "Revoluzen Flow vs Revoluzen Flow Enterprise",
        "audience": "All users",
        "summary": "Open-core boundary — what's free, what's paid, when to upgrade.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/projects.md",
        "title": "Projects",
        "audience": "All users",
        "summary": "Keep pipelines and connections for one subject together.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/pipelines.md",
        "title": "Pipelines",
        "audience": "All users",
        "summary": "Build, test, validate, run, schedule, monitor, archive, clone, export.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "pipeline-documentation.md",
        "title": "Describe a pipeline",
        "audience": "All users",
        "summary": "Write down why a pipeline exists, and make a document from it.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/connections.md",
        "title": "Connections",
        "audience": "All users",
        "summary": "Create, test and look after connections, and see how passwords are stored.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/mainframe-and-legacy-files.md",
        "title": "Mainframe and Older Files",
        "audience": "All users",
        "summary": "Read fixed-width text, EBCDIC, COBOL copybook records and PGP-encrypted files, also from a Windows file share.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/streaming-and-change-data-capture.md",
        "title": "Streams, Queues and Change Data Capture",
        "audience": "All users",
        "summary": "Read events from streams and queues, and changes from databases.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/reports.md",
        "title": "Reports",
        "audience": "All users",
        "summary": "Design the reports you need from real run, usage and build data, then send them on a schedule by email, Slack, Teams or webhook, and see whether each one went out.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/external-triggers.md",
        "title": "Triggering Pipelines from External Systems",
        "audience": "Integrators, developers, CI/CD owners",
        "summary": "Let another application start a pipeline from the Triggers page, with an endpoint and an API key, or through the authenticated API. Covers passing values and what each answer means.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "storage.md",
        "title": "Storage",
        "audience": "All users",
        "summary": "Files you upload, managed tables and the files that runs create.",
        "admin_only": False,
        "plus_only": False,
    },
    # Node reference is its own top-level Help tab — removed from the
    # Documentation sidebar to avoid the same content appearing twice
    # (May 6 2026, user-reported redundancy).
    {
        "path": "connectors.md",
        "title": "Connectors",
        "audience": "All users",
        "summary": "Every connector, and what its status means.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "connector-authoring.md",
        "title": "Make a connector from an API",
        "audience": "All users",
        "summary": "Turn an API you tested, or its OpenAPI file, into a connector.",
        "admin_only": False,
        "plus_only": False,
    },
    # 2026-05-29: extensibility doc set — surfaces the "you can build any
    # connector / node you need" path as a first-class story in Help, not
    # just a deep link buried in connector-authoring.md. Theme: OSS flips
    # the connector-gap weakness into a strength.
    {
        "path": "extend/build-a-connector.md",
        "title": "Build a connector",
        "audience": "All users",
        "summary": "Write a connector in one file, with a working example.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "extend/build-a-node.md",
        "title": "Build a step",
        "audience": "Developers",
        "summary": "When SQL is enough, and how to add your own step in the source code.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        # 2026-06-01: added to catalog. The 130 KB exhaustive node
        # reference is linked from extend/build-a-node.md (line: "see
        # ../nodes-and-canvas-reference.md") but was missing — clicks
        # surfaced "isn't part of the in-app documentation catalog".
        "path": "nodes-and-canvas-reference.md",
        "title": "Steps and canvas in detail",
        "audience": "Pipeline authors",
        "summary": "What each step takes and gives, and every action and shortcut in the editor.",
        "admin_only": False,
        "plus_only": False,
    },
    # 2026-06-05 — Steward (Archeologist 1.1). The OSS headline
    # differentiator: a read-only background reliability + learning
    # layer that every other open-source orchestrator lacks. Two docs
    # — `overview.md` for users (what + how to use) and
    # `architecture.md` for builders / reviewers (why + design
    # rationale). Surfaced under "Core Concepts" so evaluators land on
    # it next to architecture / editions, not buried elsewhere.
    {
        "path": "steward/overview.md",
        "title": "Steward",
        "audience": "All users",
        "summary": "What Steward finds in your pipelines, and what to do with it.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "steward/architecture.md",
        "title": "How Steward is built",
        "audience": "Contributors, evaluators, technical reviewers",
        "summary": "The design of Steward, for developers.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "steward/memory-layer.md",
        "title": "Steward lessons",
        "audience": "All users",
        "summary": "Write down what fixed a problem, and see it again when the problem returns.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "vs-talend.md",
        "title": "Flow and Talend",
        "audience": "Evaluators",
        "summary": "What is different, and when to choose which.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        # 2026-06-01: added to catalog. Was referenced from vs-talend.md
        # (See also section, line 103) but missing here — clicking the link
        # showed "isn't part of the in-app documentation catalog".
        "path": "vs-airbyte.md",
        "title": "Flow and Airbyte",
        "audience": "Evaluators",
        "summary": "What is different, and when to choose which.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        # 2026-06-01: added to catalog. Referenced from README.md ("nodes.md")
        # but missing — clicking from Documentation surfaced the not-in-catalog
        # banner.
        "path": "nodes.md",
        "title": "Steps",
        "audience": "Pipeline authors",
        "summary": "Every step you can use in a pipeline, and what it does.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        # 2026-06-01: added to catalog. Referenced from connectors.md and
        # faq.md but missing — explains the idempotency-key + sink-dedupe
        # story that operators ask about when scheduling pipelines.
        "path": "idempotency.md",
        "title": "Avoiding duplicates",
        "audience": "Operators",
        "summary": "How to run a pipeline again without writing the same rows twice.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "ai.md",
        "title": "AI in Flow",
        "audience": "All users",
        "summary": "Set up a model on your computer or a cloud provider, and what Flow Assistant can do.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "scaling.md",
        "title": "Large data on one computer",
        "audience": "Operators",
        "summary": "Memory, disk and other settings for bigger pipelines.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "dashboard-metrics.md",
        "title": "Dashboard",
        "audience": "All users",
        "summary": "Where each number on the Dashboard comes from.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "deployment.md",
        "title": "Run it on a server",
        "audience": "Operators",
        "summary": "Install, upgrade, back up and restore a server.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "security-deployment.md",
        "title": "Security for a server",
        "audience": "Operators",
        "summary": "Read this before other computers can reach Flow.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "api.md",
        "title": "API reference",
        "audience": "Developers",
        "summary": "Every HTTP endpoint, request and response shapes, status codes.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "dev-guide.md",
        "title": "Developer guide",
        "audience": "Developers",
        "summary": "Run Flow from its source code, and find your way in it.",
        "admin_only": False,
        "plus_only": False,
    },
    # NOTE: execution-architecture.md was catalogued here until May 9 2026,
    # then withdrawn because it misled OSS users — it read as a Plus-tier
    # enterprise workload pitch: it claimed process-per-pipeline isolation
    # (the not-yet-shipped Revoluzen Flow Enterprise Stage 5 design; OSS runs a THREAD pool),
    # and listed RBAC + audit trail + PROD env as included. The file itself
    # was deleted on 2026-07-16 — withdrawing it from this catalog had left
    # it readable in the repo, still asserting isolation guarantees the
    # engine does not provide ("Pipeline A can't crash Pipeline B" is not
    # true of threads). If the OSS execution model is documented again, it
    # must describe the thread pool that actually ships.
    {
        "path": "testing.md",
        "title": "Tests",
        "audience": "Developers",
        "summary": "How to run the tests and add one.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        # CHANGELOG.md lives at the repo root (one level above docs/) so the
        # content handler reads it via the `repo_root` flag below. Surfacing
        # it here gives the Help → Documentation tab a "what's new" entry.
        "path": "CHANGELOG.md",
        "title": "Changelog",
        "audience": "All users",
        "summary": "What changed in each version.",
        "admin_only": False,
        "plus_only": False,
        "repo_root": True,
    },
    {
        "path": "eval-harness.md",
        "title": "How AI answers are tested",
        "audience": "Developers",
        "summary": "A set of questions with fixed checks, for developers.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "trust.md",
        "title": "Trust and your data",
        "audience": "All users",
        "summary": "What stays with you, and what an AI provider receives.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "ai-boundary-contract.md",
        "title": "AI data rules",
        "audience": "Developers",
        "summary": "What the AI features may see and do, and the tests that guard it.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "performance.md",
        "title": "Performance",
        "audience": "Operators",
        "summary": "Make a pipeline faster, and the settings that help.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "faq.md",
        "title": "Questions and answers",
        "audience": "All users",
        "summary": "Short answers about installing, pipelines, connectors, AI and privacy.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "supported-models.md",
        "title": "Supported AI models",
        "audience": "Operators",
        "summary": "Which model to use on your computer or in the cloud.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "compliance.md",
        "title": "Facts for a compliance review",
        "audience": "Compliance reviewers",
        "summary": "Where data is, how it is protected, and where to check it.",
        "admin_only": False,
        "plus_only": False,
    },
    # 2026-06-02: install + operations + roadmap surface.
    # These shipped in this release and were missing from the Help →
    # Documentation tab catalog. Adding them so the in-app docs reader
    # is the complete entry point for everything user-facing in docs/.
    {
        "path": "install/readme.md",
        "title": "Install and run",
        "audience": "All users",
        "summary": "Install with pip, Docker or from source, run in the background, uninstall.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "install/troubleshooting.md",
        "title": "Install troubleshooting",
        "audience": "All users",
        "summary": "Fix an install that failed, by the message you see.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guide.md",
        "title": "User guide",
        "audience": "All users",
        "summary": "From the first connection to scheduled pipelines, in order.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "NODE_REFERENCE.md",
        "title": "Step settings",
        "audience": "Pipeline authors",
        "summary": "Every setting of every step.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "RELIABILITY.md",
        "title": "Reliability",
        "audience": "All users",
        "summary": "What happens when a run fails, runs twice or is backfilled, and how to check it.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "mcp.md",
        "title": "Connect an AI assistant (MCP)",
        "audience": "All users",
        "summary": "Let Claude Code, Cursor or another assistant read your pipelines and runs.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "install/security-hardening.md",
        "title": "Protection on your own computer",
        "audience": "Operators",
        "summary": "Who can open Flow, how to change it, and how to run it without internet.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "install/database-drivers.md",
        "title": "Database drivers",
        "audience": "Operators",
        "summary": "Which databases need a driver, and how to install it.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "run-as-service.md",
        "title": "Keep Flow running in the background",
        "audience": "Operators",
        "summary": "Start Flow with the computer on Windows, macOS, Linux or Docker.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "customer-faq.md",
        "title": "Questions from security and IT teams",
        "audience": "Evaluators, buyers",
        "summary": "Short answers for a review, with links to the details.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "ai-ops-contract.md",
        "title": "How the AI features behave",
        "audience": "Developers, Operators",
        "summary": "Limits, records and errors of the AI features, for developers.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "releases/release-notes-1.0.md",
        "title": "Version 1.0",
        "audience": "All users",
        "summary": "What was new in version 1.0.",
        "admin_only": False,
        "plus_only": False,
    },
    {
        "path": "user-guides/users-and-access.md",
        "title": "Your account",
        "audience": "All users",
        "summary": "Keep your account safe, and use Flow from scripts.",
        "admin_only": False,
        "plus_only": False,
    },
]


def _is_admin_like(user) -> bool:
    """Matches the Reports-side rule (_PROD_VIEWING_ROLES) so Documentation
    and Reports agree on who counts as an admin-like caller."""
    return getattr(user, "role", "") in _PROD_VIEWING_ROLES


def _docs_root() -> Path:
    """Resolve docs/ for source checkouts and PyPI wheel installs."""
    here = Path(__file__).resolve()
    packaged_docs = here.parents[1] / "docs"
    if packaged_docs.is_dir():
        return packaged_docs

    # backend/revoluzen_flow/api/reports.py -> backend/revoluzen_flow/api
    # -> ../../.. = repo root; repo_root/docs.
    repo_root = here.parents[3]   # revoluzen_flow-revoluzen-flow/
    return repo_root / "docs"


@router.get("/docs/catalog")
async def list_docs(user=Depends(require_auth)):
    """List every markdown doc available via the Help page.

    Tier + role filtering (May 3 2026):
      - plus_only docs   → hidden on Revoluzen Flow Free (entire installation lacks
                           the features they describe)
      - admin_only docs  → hidden for non-admin callers
    Both filters apply: a Plus-tier admin sees plus_only+admin_only docs;
    a Free admin sees neither.
    """
    is_admin = _is_admin_like(user)
    is_plus = _detect_tier() == "plus"
    visible = [
        d for d in _DOC_CATALOG
        if (is_admin or not d.get("admin_only", False))
        and (is_plus or not d.get("plus_only", False))
    ]
    return {"docs": visible}


@router.get("/docs/content")
async def get_doc_content(
    path: str = Query(..., description="Path from the catalog (e.g. 'user-guides/projects.md')"),
    user=Depends(require_auth),
):
    """Return raw markdown for one of the catalogued docs.

    Only paths listed in _DOC_CATALOG are servable — prevents any
    ../ traversal or arbitrary-file-read attack. Admin-only and plus-only
    docs are refused with 404 (not 403) for ineligible callers so the
    existence of those paths doesn't leak via status-code probing.
    """
    entry = next((d for d in _DOC_CATALOG if d["path"] == path), None)
    if entry is None:
        raise HTTPException(404, "Document not found in catalog")
    if entry.get("admin_only") and not _is_admin_like(user):
        raise HTTPException(404, "Document not found in catalog")
    if entry.get("plus_only") and _detect_tier() != "plus":
        raise HTTPException(404, "Document not found in catalog")

    # Most catalog entries live under docs/. A small allow-list of repo-root
    # files (e.g. CHANGELOG.md) is opted in via `repo_root: True` so they
    # can be served alongside the docs/ tree without losing the traversal
    # guard — the resolved path is still constrained to its declared root.
    root = _docs_root().parent if entry.get("repo_root") else _docs_root()
    target = root / path
    # Belt and braces — resolve and verify the file is inside the
    # entry-declared root.
    try:
        resolved = target.resolve()
        if not str(resolved).startswith(str(root.resolve())):
            raise HTTPException(404, "Document not found")
    except (OSError, RuntimeError):
        raise HTTPException(404, "Document not found")

    if not resolved.is_file():
        raise HTTPException(404, "Document file missing on disk")

    try:
        content = resolved.read_text(encoding="utf-8")
    except OSError as exc:
        logger.exception("Failed to read doc %s", path)
        raise HTTPException(500, "Failed to read document") from exc

    return PlainTextResponse(content, media_type="text/markdown; charset=utf-8")
