"""Execution API — run workflows and individual steps.

Execution is CPU-heavy (DuckDB) and must NOT run on the async event-loop.
All blocking work is dispatched to a worker thread via ``anyio.to_thread``.
A concurrency semaphore (sized from ``runtime_config.MAX_CONCURRENT_RUNS``)
limits how many pipelines can run at once so a burst of requests cannot OOM
the single-node process.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request

from revoluzen_flow import runtime_config
from revoluzen_flow.auth.deps import current_workspace_id, require_auth, require_min_rank
from revoluzen_flow.engine.executor import WorkflowExecutor
from revoluzen_flow.engine.resource_monitor import ResourceMonitor
from revoluzen_flow.ir.schema import StepRunResult
from revoluzen_flow.ir.versioning import PublishedVersionMissing
from revoluzen_flow.ir.step_secrets import (
    SECRET_PLACEHOLDER,
    mask_parameter_values,
    prepare_incoming_workflow,
    seal_parameter_values,
)
from revoluzen_flow.monitoring.store import ExecutionRecord, StepLog
from revoluzen_flow.security.step_secret_routes import MaskStepSecretsRoute
from revoluzen_flow.intelligence.pre_validator import PreValidator
from revoluzen_flow.intelligence.error_intel import ErrorIntelligence

logger = logging.getLogger(__name__)


def _canvas_progress_sink(workflow_id: str):
    """Forward executor progress to any canvas watching this pipeline.

    Live per-step progress used to exist only on the WebSocket-initiated
    execution path, through the separate RealtimeExecutor. The Run button
    posts here instead, so nothing reported a step starting or finishing
    and the canvas sat still for the whole run.

    Returns ``None`` when nobody is connected, so an unwatched run — the
    scheduler's, the CLI's — pays nothing at all for this.

    The returned sink is called from the executor's worker thread, so it
    hands the coroutine back to the request's loop rather than touching
    the WebSocket directly. Every failure is swallowed: a dead socket or
    a closed loop must not fail a pipeline run. See WorkflowExecutor._emit.
    """
    try:
        from revoluzen_flow.api.websocket import manager
    except Exception:  # pragma: no cover — websocket router always present
        return None
    if not manager.active_connections.get(workflow_id):
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # pragma: no cover — handlers always have a loop
        return None

    def sink(event: dict) -> None:
        try:
            asyncio.run_coroutine_threadsafe(manager.broadcast(workflow_id, event), loop)
        except Exception:  # noqa: BLE001 — see docstring
            logger.debug("canvas progress sink dropped an event", exc_info=True)

    return sink

# Every execution route requires an authenticated user. Running a pipeline
# resolves configured connections/credentials and writes to sinks, so it must
# never be reachable anonymously — not even on a loopback bind. The public
# trigger surface for *published* pipelines lives in api/gateway.py and is
# gated there by its own per-endpoint API key.
router = APIRouter(
    prefix="/api/execute",
    tags=["execution"],
    dependencies=[Depends(require_auth)],
    route_class=MaskStepSecretsRoute,
)

# Running anything is a pipeline-author capability. A pipeline can carry
# arbitrary DuckDB SQL and absolute file paths, which the threat model allows
# only from the authoring role (developer and up). With login alone as the
# gate, a viewer could POST any workflow IR to /workflow/ephemeral and read
# the master key file and the database through read_text()/read_blob().
# Read-only routes (pre-validate, cached output, edges) keep plain login.
_RUNNER = Depends(require_min_rank("developer"))

# ── Concurrency gate ────────────────────────────────────────────────────
# There used to be a module-level `asyncio.Semaphore(MAX_CONCURRENT_RUNS)`
# here. It gated only this module, so `MAX_CONCURRENT_RUNS=4` capped API
# runs at four while the scheduler (no gate) and backfills (their own
# ThreadPoolExecutor) ran unbounded alongside — and none of those showed
# on the Execution Pool page. Replaced 2026-10-27 by the pool's single
# admission point, which every run path now shares.
#
# It also acquired on the EVENT LOOP, so a queued run held the request
# coroutine open; admission now blocks the worker thread that is about
# to do the work instead.
from revoluzen_flow.engine.admission import run_through_pool as _admit


def _safe_workspace_id(request: Request) -> str:
    try:
        return current_workspace_id(request)
    except HTTPException:
        raise
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("workspace resolve failed")
        raise HTTPException(500, "workspace resolve failed") from exc


def get_store():
    from revoluzen_flow.main import app_state
    return app_state["store"]


def get_data_dir():
    from revoluzen_flow.main import app_state
    return app_state["data_dir"]


def get_execution_store():
    from revoluzen_flow.main import app_state
    return app_state["execution_store"]


@router.post("/workflow/{workflow_id}/pre-validate")
async def pre_validate_workflow(
    workflow_id: str,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Run pre-execution validation on a workflow.

    Performs data-level checks beyond structural validation:
    - Source file existence
    - SQL syntax validation
    - Parameter completeness
    - Connection completeness
    - Output path validation
    - Inter-node schema compatibility (column references)
    """
    v = get_store().get(workflow_id, workspace_id=workspace_id)
    if not v:
        raise HTTPException(404, "Workflow not found")

    data_dir = get_data_dir()
    validator = PreValidator(data_dir=data_dir)

    # Run standard pre-validation
    result = validator.validate(v.workflow)

    # Run inter-node schema validation (executes source nodes with preview_limit=1)
    connection_checks = validator.validate_node_connections(v.workflow, data_dir=data_dir)

    # Merge connection checks into the result
    result.checks.extend(connection_checks)
    conn_errors = [c for c in connection_checks if not c.passed and c.severity == "error"]
    conn_warnings = [c for c in connection_checks if not c.passed and c.severity == "warning"]
    result.errors.extend(conn_errors)
    result.warnings.extend(conn_warnings)

    if conn_errors:
        result.can_execute = False
        result.valid = False
    elif conn_warnings:
        result.valid = False

    return result.model_dump(mode="json")


from pydantic import BaseModel, Field as _Field


class RunWorkflowBody(BaseModel):
    """Optional body for POST /workflow/{id}.

    Lets API callers pass per-run parameter values. Empty body or missing
    fields are tolerated — the legacy query-string-only invocation still
    works for backward compatibility.
    """
    parameter_values: dict[str, Any] = _Field(default_factory=dict)


class EphemeralRunBody(BaseModel):
    """Body for POST /workflow/ephemeral — execute an unsaved workflow IR.

    The full Workflow IR is sent in the body. The server validates it,
    looks up connections by ID against the caller's workspace, then runs
    the pipeline WITHOUT persisting the workflow to the store. Use this
    for canvas Run/Sample buttons before the user clicks Save — this
    honours the no-silent-create rule (2026-05-09) by ensuring Save
    remains the only path that creates a row in the Pipelines list.

    2026-05-26 — No ExecutionRecord is written for ephemeral runs. The
    Executions page is reserved for saved-pipeline runs only. The editor
    receives all step results in the response body for its canvas
    feedback panel; nothing is persisted to the execution log.
    """
    workflow: dict[str, Any] = _Field(...)
    preview_limit: int = 50
    full_run: bool = False
    safety_mode: str = "live"  # live | sample | dry_run | validate_only
    environment: str = "dev"
    parameter_values: dict[str, Any] = _Field(default_factory=dict)


def _sample_kwargs(safety_mode: str, run_key: str, sample_rows: int) -> dict:
    """Executor kwargs that make `safety_mode="sample"` an actual sample.

    Two implementations, because there are two ways to run safely and only
    one of them exists in every build:

    * With the sandbox extension, every sink is rewritten to a scratch
      namespace and every source gets a row-limit hint. The write really
      happens, just somewhere disposable — the better preview, so it wins
      when available.

    * Without it (OSS), those hooks are no-ops. Asking for a sandbox then
      bought NOTHING: the rewrite silently did not happen, so a Sample run
      wrote to the real destinations and read every row — identical to a
      full run apart from a cap that also never applied. Fall back to
      preview mode, where the executor short-circuits every side-effect
      node (R8b in `_run_node_once`), plus an explicit source cap.

    The old code took the sandbox branch unconditionally, which is why
    Sample was indistinguishable from Run on an OSS install.
    """
    if safety_mode != "sample":
        return {}
    from revoluzen_flow.engine.executor import sandbox_rewrites_available
    if sandbox_rewrites_available():
        return {
            "sandbox_namespace": f"sample_{run_key}",
            "sandbox_row_limit": sample_rows,
        }
    return {"preview_mode": True, "sample_row_limit": sample_rows}


# IMPORTANT: this route MUST be declared before /workflow/{workflow_id}
# so FastAPI matches the literal "ephemeral" path before treating it as a
# workflow_id path-parameter value.
@router.post("/workflow/ephemeral", dependencies=[_RUNNER])
async def run_workflow_ephemeral(
    body: EphemeralRunBody,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Execute a workflow IR straight from the request body — no persistence.

    Mirrors the response shape of POST /workflow/{workflow_id} so the
    frontend Run/Sample handlers can swap endpoints without changing
    downstream rendering logic.

    Validation is strict: if ``validate_workflow`` returns any ``severity=
    "error"`` items, this endpoint returns 400 with the full error list
    before attempting execution.
    """
    # ── 1. Parse the IR ─────────────────────────────────────────────────
    from revoluzen_flow.ir.schema import StepRunResult, Workflow
    try:
        wf = Workflow(**body.workflow)
    except Exception as exc:
        raise HTTPException(400, {
            "code": "invalid_workflow_ir",
            "message": f"Could not parse workflow IR: {exc}",
        })

    # Always stamp the caller's workspace — never trust body.workflow.workspace_id.
    wf.workspace_id = workspace_id
    # The editor sends unsaved pipelines here, with stored secrets as dots.
    prepare_incoming_workflow(wf, get_store, workspace_id)

    # ── 2. Structural validation (the "X steps valid" gate) ─────────────
    from revoluzen_flow.ir.validator import validate_workflow as _validate_workflow
    val_items = _validate_workflow(wf)
    fatal = [v for v in val_items if getattr(v, "severity", "error") == "error"]
    warns = [v for v in val_items if getattr(v, "severity", "error") == "warning"]

    if fatal:
        raise HTTPException(400, {
            "code": "validation_failed",
            "message": f"{len(fatal)} validation error(s) — fix the canvas before running.",
            "errors": [e.dict() for e in fatal],
            "warnings": [w.dict() for w in warns],
        })

    # ── 3. Safety mode normalisation ────────────────────────────────────
    safety_mode = (body.safety_mode or "live").lower()
    if safety_mode not in {"live", "sample", "dry_run", "validate_only"}:
        safety_mode = "live"

    full_run = bool(body.full_run)
    if safety_mode == "sample":
        full_run = False

    # ── 4. dry_run / validate_only short-circuit (no execution) ────────
    if safety_mode in ("dry_run", "validate_only"):
        connection_issues: list[dict] = []
        if safety_mode == "dry_run":
            try:
                from revoluzen_flow.connections.store import get_store as _conn_store
                conn_store = _conn_store()
                seen: set[str] = set()
                for s in (getattr(wf, "steps", []) or []):
                    cref = (getattr(s, "params", {}) or {}).get("connection_id")
                    if not cref or cref in seen:
                        continue
                    seen.add(cref)
                    found = conn_store.get(cref, workspace_id=workspace_id)
                    if not found:
                        connection_issues.append({
                            "step_id": getattr(s, "id", ""),
                            "connection_id": cref,
                            "message": f"Connection {cref!r} not found in workspace",
                        })
            except Exception:
                pass
        return {
            "status": "validated" if not connection_issues else "invalid",
            "safety_mode": safety_mode,
            "ephemeral": True,
            "validator": {
                "errors": [],
                "warnings": [w.dict() for w in warns],
            },
            "connection_issues": connection_issues,
            "step_results": {},
            "message": (
                f"{safety_mode}: no issues found" if not connection_issues
                else f"{safety_mode}: {len(connection_issues)} connection issue(s)"
            ),
        }

    # ── 5. Real execution ───────────────────────────────────────────────
    # 2026-05-26 — user feedback: ephemeral runs (unsaved drafts /
    # imported pipelines being tested before Save) must NOT be persisted
    # to the execution log. The Executions page is for saved-pipeline
    # runs only. We still execute the workflow and return the full
    # step_results inline (the editor reads from the response body for
    # its run feedback panel) — we just don't create or record an
    # ExecutionRecord. As a side-effect this removes the "API / Webhook"
    # row that previously appeared in the Executions list after every
    # canvas Run on a draft.
    import uuid as _uuid
    eff_id = wf.id or f"ephemeral_{_uuid.uuid4().hex[:8]}"
    # run_id is needed by the executor for step-IO persistence + realtime
    # event broadcasting. Generate a fresh UUID per run.
    run_id = _uuid.uuid4().hex
    data_dir = get_data_dir()

    start = time.time()
    from revoluzen_flow.main import app_state as _app_state
    executor = WorkflowExecutor(data_dir=data_dir, app_state=_app_state)
    error_intel = ErrorIntelligence(data_dir=data_dir)

    SAMPLE_ROWS = 100
    sample_kwargs: dict = _sample_kwargs(safety_mode, eff_id, SAMPLE_ROWS)

    from revoluzen_flow.security.execution_codes import mint_for_run
    _eph_code = mint_for_run(wf, job_run_id=run_id)
    # Admission happens inside the worker thread, not here: the pool
    # blocks the thread that will do the work, which is the same
    # thread anyio would have parked anyway. Acquiring on the event
    # loop (the old semaphore) instead held the request open while
    # contributing nothing the pool does not now do — and gated only
    # this path, leaving schedules and backfills uncounted.
    with ResourceMonitor() as _resmon:
        result = await anyio.to_thread.run_sync(
            lambda: _admit(
                _app_state,
                run_id=run_id,
                workflow_id=eff_id,
                workflow_name=wf.name or eff_id,
                workspace_id=workspace_id,
                # On this endpoint the environment arrives on the body,
                # not as a query-param local like the saved-run route.
                environment=body.environment,
                triggered_by="manual",
                fn=lambda: executor.execute_workflow(
                    wf, preview_limit=body.preview_limit, full_run=full_run,
                    parameter_values=body.parameter_values or None,
                    run_id=run_id,
                    execution_code=_eph_code,
                    **sample_kwargs,
                ),
            )
        )

    # Error-intelligence enrichment — runs per failed step so the
    # editor can show actionable hints even though the run isn't
    # persisted.
    error_analyses: dict[str, Any] = {}
    for step in wf.steps:
        step_result = result.step_results.get(step.id)
        if step_result and step_result.status == "error" and step_result.error:
            analysis = error_intel.analyze(
                error=step_result.error,
                step_id=step.id,
                step_type=step.type.value if hasattr(step.type, "value") else str(step.type),
                step_params=step.params,
                available_columns=step_result.columns or None,
            )
            error_analyses[step.id] = analysis.model_dump(mode="json")

    response = result.model_dump(mode="json")
    if error_analyses:
        response["error_intelligence"] = error_analyses
    response["ephemeral"] = True
    response["execution_id"] = run_id
    response["validator"] = {
        "errors": [],
        "warnings": [w.dict() for w in warns],
    }
    return response


def _not_a_resume() -> None:
    """Keeps `resume_from_run_id` off the public Run route. Only
    `resume_workflow`, which checks the run first, passes a value."""
    return None


@router.post("/workflow/{workflow_id}", dependencies=[_RUNNER])
async def run_workflow(
    workflow_id: str,
    request: Request,
    preview_limit: int = 50,
    full_run: bool = False,
    environment: str = "dev",
    safety_mode: str = "live",
    draft: bool = False,
    workspace_id: str = Depends(_safe_workspace_id),
    resume_from_run_id: str | None = Depends(_not_a_resume),
):
    """Execute all steps of a workflow — workspace-scoped.

    A published pipeline runs its published version. ``draft=true`` runs the
    newest saved version instead, which is what the Editor shows; it is how a
    change is tried before it is published.

    ``full_run=True`` skips the dev sample-mode row limit and processes
    the entire dataset.  The default (False) limits source nodes to
    ``DEV_SAMPLE_ROWS`` rows in dev mode for fast iteration.

    ``safety_mode`` (Flow Assistant pre-run banner integration):
      - ``live``           — normal run (default)
      - ``sample``         — forces ``full_run=False`` regardless of the param
      - ``dry_run``        — validate IR + connections, skip step execution
      - ``validate_only``  — IR validator only, no connection touching

    Optional JSON body (pipeline-parameter passing):
      {
        "parameter_values": {
          "dataset": "orders_2026_04",
          "batch_size": 5000,
          "run_date": "2026-04-30"
        }
      }
    Values must match the names declared in ``workflow.parameters``. An
    unknown key, a failed type coercion or a missing required parameter
    stops the run before any step starts: the response has status "error"
    and a ``parameter_resolution`` step naming it. (A published endpoint
    answers 400 instead, see api/gateway.py.)
    """
    # Best-effort body parse — empty body / missing Content-Type both fine.
    parameter_values: dict[str, Any] = {}
    try:
        if request.headers.get("content-length") and request.headers.get("content-type", "").startswith("application/json"):
            raw = await request.json()
            if isinstance(raw, dict):
                pv = raw.get("parameter_values") or raw.get("parameters")
                if isinstance(pv, dict):
                    parameter_values = pv
    except Exception:
        # Malformed body shouldn't kill the endpoint — fall through with no
        # overrides. Validation will catch missing-required cases.
        parameter_values = {}

    try:
        v = (
            get_store().get(workflow_id, workspace_id=workspace_id)
            if draft else get_store().live_version(workflow_id, workspace_id=workspace_id)
        )
    except PublishedVersionMissing as exc:
        raise HTTPException(409, str(exc)) from None
    if not v:
        raise HTTPException(404, "Workflow not found")

    wf = v.workflow

    # --- Safety mode short-circuits -----------------------------------------
    safety_mode = (safety_mode or "live").lower()
    if safety_mode not in {"live", "sample", "dry_run", "validate_only"}:
        safety_mode = "live"

    if safety_mode == "sample":
        # User asked for sample mode — force the dev row cap.
        full_run = False

    if safety_mode in ("dry_run", "validate_only"):
        # Both modes return without executing any steps. validate_only is
        # the lightest — IR structure check only. dry_run also probes that
        # connections referenced by the IR resolve in this workspace.
        from revoluzen_flow.ir.validator import validate_workflow as _validate_workflow
        try:
            errors, warnings = _validate_workflow(wf)
        except Exception as e:
            errors = [{"step_id": "", "message": f"Validator crashed: {e}", "severity": "error"}]
            warnings = []

        connection_issues: list[dict] = []
        if safety_mode == "dry_run":
            try:
                from revoluzen_flow.connections.store import get_store as _conn_store
                conn_store = _conn_store()
                seen_conn_ids: set[str] = set()
                for s in (getattr(wf, "steps", []) or []):
                    cref = (getattr(s, "params", {}) or {}).get("connection_id")
                    if not cref or cref in seen_conn_ids:
                        continue
                    seen_conn_ids.add(cref)
                    found = conn_store.get(cref, workspace_id=workspace_id)
                    if not found:
                        connection_issues.append({
                            "step_id": getattr(s, "id", ""),
                            "connection_id": cref,
                            "message": f"Referenced connection {cref!r} not found in this workspace",
                        })
            except Exception:
                pass

        return {
            "status": "validated" if not errors else "invalid",
            "safety_mode": safety_mode,
            "validator": {"errors": errors, "warnings": warnings},
            "connection_issues": connection_issues,
            "step_results": {},
            "message": (
                f"{safety_mode}: {'no issues found' if not errors and not connection_issues else 'issues found'}"
            ),
        }

    from revoluzen_flow.auth.deps import current_user_optional as _cuo
    _run_user = _cuo(request)
    return await run_saved_workflow(
        v,
        workflow_id=workflow_id,
        workspace_id=workspace_id,
        parameter_values=parameter_values,
        preview_limit=preview_limit,
        full_run=full_run,
        environment=environment,
        safety_mode=safety_mode,
        resume_from_run_id=resume_from_run_id,
        run_user_id=getattr(_run_user, "id", None) or "system",
        owner_email=(getattr(_run_user, "email", "") or "") if _run_user else "",
    )


async def run_saved_workflow(
    v,
    *,
    workflow_id: str,
    workspace_id: str,
    parameter_values: dict[str, Any] | None = None,
    preview_limit: int = 50,
    full_run: bool = False,
    environment: str = "dev",
    safety_mode: str = "live",
    resume_from_run_id: str | None = None,
    triggered_by: str = "manual",
    run_user_id: str = "system",
    owner_email: str = "",
    run_metadata: dict[str, Any] | None = None,
    time_limit_seconds: float | None = None,
) -> dict[str, Any]:
    """Run a saved pipeline version and record it. Returns the full result.

    ``time_limit_seconds`` tightens the pipeline's own time limit for this
    run (a published endpoint passes its timeout); the executor stops the run
    and marks it failed when the shorter of the two passes.

    The one path for a real run started over HTTP: overlap policy, the
    execution record, pool admission, step logs, the bell and alert rules.
    The Run button and a published endpoint differ only in what they pass
    here, so a fix to one cannot miss the other.

    ``triggered_by`` is the value the Executions page and the Dashboard read,
    and ``run_metadata`` is stored on the record for whoever audits the run.
    The returned dict carries sample rows, so a caller outside the product
    must reduce it before sending it on. See api/gateway.py.
    """
    wf = v.workflow
    parameter_values = parameter_values or {}
    exe_store = get_execution_store()
    data_dir = get_data_dir()

    # --- Overlap detection ---
    # The pipeline's overlap setting (engine/overlap.py), shared with the event
    # triggers. Cancel Previous stops the running run there and carries on.
    from revoluzen_flow.engine.overlap import check_overlap
    overlap = check_overlap(wf, exe_store, workflow_id, workspace_id)
    if overlap is not None:
        return {
            "status": "skipped" if overlap.policy == "skip" else "queued",
            "message": overlap.message,
            "overlap_detected": True,
            "running_execution_id": overlap.running_execution_id,
            "step_results": {},
        }

    # Create execution record — stamped with caller's workspace_id so
    # the history is correctly attributed. The workflow's own
    # workspace_id would also work, but the caller's is the correct
    # audit identity (same as every other write in the request).
    exe = ExecutionRecord(
        workflow_id=workflow_id,
        workflow_name=wf.name,
        project_id=getattr(wf, "project_id", "default"),
        workspace_id=workspace_id,
        steps_total=len(wf.steps),
        triggered_by=triggered_by,
        workflow_snapshot=wf.model_dump(mode="json"),
        workflow_version=v.version,
    )
    # The saved version this run executes, for nodes that record where their
    # output came from: Managed Table Sink stamps it on the table it writes.
    # The record above is written after the run, so they cannot read it there.
    # This is the run's own copy of the workflow, set after the snapshot.
    wf.metadata = {**(getattr(wf, "metadata", None) or {}), "_run_version": v.version}
    if run_metadata:
        exe.metadata = {**exe.metadata, **run_metadata}
    if resume_from_run_id:
        exe.triggered_by = f"resume:{resume_from_run_id[:8]}"
        exe.metadata = {**exe.metadata, "resumed_from": resume_from_run_id}

    # Recorded now, as running, and again when it ends (the same row). The
    # Executions page lists what is recorded, so a run started with Run or by
    # the API used to appear only once it had finished: nobody could watch it
    # there or stop it from there, and overlap detection, which reads the
    # running rows, never saw it. A scheduled run has always been recorded
    # this way (scheduling/scheduler.py).
    exe.status = "running"
    try:
        exe_store.record(exe)
    except Exception:
        logger.warning("Could not record the run as started", exc_info=True)

    start = time.time()
    from revoluzen_flow.main import app_state as _app_state
    executor = WorkflowExecutor(
        data_dir=data_dir,
        app_state=_app_state,
        on_event=_canvas_progress_sink(workflow_id),
    )
    error_intel = ErrorIntelligence(data_dir=data_dir)

    # Pool registration + the concurrency gate used to live here as two
    # separate mechanisms: a hand-rolled slot claim for the Pool page,
    # and an asyncio.Semaphore for the actual limit. Both are now the
    # pool's job, applied at the `_admit` call around the run below, so
    # a scheduled run and a backfill window are counted and capped by
    # the same thing an API run is.
    metadata = getattr(wf, "metadata", {}) or {}
    priority = metadata.get("priority", 3)

    try:
        # DuckDB is CPU-bound → run off the async event loop so the API
        # thread can still serve /health, /api/auth, and WebSocket frames
        # while the pipeline is crunching data.
        # Wrap the run with a 1Hz resource sampler. Captures peak RSS and
        # cumulative CPU seconds for the process during the pipeline. Cheap;
        # falls through to zeros if psutil isn't installed. Stored on the
        # execution log so the UI can show usage and threshold alerts can
        # fire on the post-run check.
        # Sample-mode isolation (2026-05-11): the PreRunBanner promises
        # "Sample = first N rows, no effect on destinations". That promise
        # was only kept on builds carrying the sandbox extension — the
        # branch below asked for a scratch namespace unconditionally, and
        # in OSS the rewrite hooks are no-ops, so the sinks wrote to their
        # real destinations and the row cap was discarded too. See
        # `_sample_kwargs`, which keeps the promise either way.
        SAMPLE_ROWS = 100
        sample_kwargs: dict = _sample_kwargs(safety_mode, workflow_id, SAMPLE_ROWS)
        # Phase 7: mint a one-time, run-bound execution code for this
        # authorized run and hand it to the executor. No-op unless
        # REVOLUZEN_FLOW_REQUIRE_EXECUTION_CODE is on; the executor enforces it.
        from revoluzen_flow.security.execution_codes import get_execution_code_store
        _exec_code = get_execution_code_store().mint(
            user_id=run_user_id,
            workspace_id=getattr(wf, "workspace_id", None) or "default",
            pipeline_id=workflow_id,
            job_run_id=exe.id,
            action="run",
        )
        with ResourceMonitor() as _resmon:
            result = await anyio.to_thread.run_sync(
                lambda: _admit(
                    _app_state,
                    run_id=exe.id,
                    workflow_id=workflow_id,
                    workflow_name=wf.name or workflow_id,
                    project_id=getattr(wf, "project_id", "default"),
                    workspace_id=workspace_id,
                    environment=environment,
                    triggered_by="resume" if resume_from_run_id else triggered_by,
                    priority=min(max(priority, 1), 5),
                    fn=lambda: executor.execute_workflow(
                        wf, preview_limit=preview_limit, full_run=full_run,
                        parameter_values=parameter_values or None,
                        run_id=exe.id,
                        resume_from_run_id=resume_from_run_id,
                        execution_code=_exec_code,
                        time_limit_seconds=time_limit_seconds,
                        **sample_kwargs,
                    ),
                )
            )

        # Build step logs from result
        step_logs = []
        error_analyses = {}
        resumed_steps = []
        for step in wf.steps:
            step_result = result.step_results.get(step.id)
            if step_result:
                # The executor marks a step loaded from its snapshot with
                # error="resumed-from-snapshot" on a success. It is not an
                # error, and would otherwise become the run's error message.
                resumed = step_result.error == "resumed-from-snapshot"
                if resumed:
                    resumed_steps.append(step.id)
                step_logs.append(StepLog(
                    step_id=step.id,
                    step_name=step.label or step.id,
                    step_type=step.type.value if hasattr(step.type, "value") else str(step.type),
                    status=step_result.status,
                    rows_processed=step_result.row_count,
                    duration_ms=step_result.duration_ms,
                    error_message=None if resumed else step_result.error,
                ))

                # Run error intelligence on failed steps
                if step_result.status == "error" and step_result.error:
                    analysis = error_intel.analyze(
                        error=step_result.error,
                        step_id=step.id,
                        step_type=step.type.value,
                        step_params=step.params,
                        available_columns=step_result.columns or None,
                    )
                    error_analyses[step.id] = analysis.model_dump(mode="json")

        duration = (time.time() - start) * 1000
        exe.status = result.status
        exe.completed_at = datetime.now(timezone.utc)
        exe.duration_ms = round(duration, 1)
        exe.steps_completed = len([s for s in step_logs if s.status == "success"])
        exe.steps_failed = len([s for s in step_logs if s.status == "error"])
        exe.step_logs = step_logs
        # Stash compute/memory usage on metadata so the execution log carries
        # it forward without a schema migration. The Executions UI can read
        # `metadata.peak_memory_mb` / `metadata.cpu_seconds`.
        try:
            md = dict(getattr(exe, "metadata", {}) or {})
            md["engine_duration_ms"] = round(duration, 1)
            md["peak_memory_mb"] = round(_resmon.peak_memory_mb, 2)
            md["cpu_seconds"] = round(_resmon.cpu_seconds, 2)
            md["sample_count"] = _resmon.sample.sample_count
            if parameter_values:
                # Encrypted, not dropped: a replay runs with these again.
                md["parameter_values"] = seal_parameter_values(parameter_values, wf.parameters)
            if resumed_steps:
                md["resumed_steps"] = resumed_steps
            if result.time_limit_seconds:
                md["time_limit_seconds"] = result.time_limit_seconds
            if result.stopped_by_time_limit:
                md["stopped_by_time_limit"] = True
            exe.metadata = md
        except Exception:
            pass
        if result.status == "error":
            failed_steps = [s for s in step_logs if s.error_message]
            if failed_steps:
                exe.error_message = failed_steps[0].error_message
            else:
                # A run refused before any step ran (validation, parameters,
                # capability check) or stopped between steps by its time
                # limit reports through a synthetic step that is not on the
                # canvas. Its text is the real reason. Only failed results
                # count: a step loaded from a snapshot also carries a note.
                refused = [
                    r.error for r in result.step_results.values()
                    if r.status == "error" and r.error
                ]
                exe.error_message = refused[0] if refused else "Unknown error"
        elif result.status == "cancelled":
            # Stopped from the editor, the Executions page or the Pool page.
            exe.error_message = result.stop_message or "Stopped before it finished."

        exe_store.record(exe)

        # Return enhanced result with error intelligence
        response = result.model_dump(mode="json")
        if error_analyses:
            response["error_intelligence"] = error_analyses

        # The editor's toast reads these keys. They used to mean only that a
        # run had finished later than its limit; the limit now stops the run.
        if result.stopped_by_time_limit and result.time_limit_seconds:
            from revoluzen_flow.engine.run_time_limit import describe_limit
            response["timeout_exceeded"] = True
            response["max_runtime_minutes"] = round(result.time_limit_seconds / 60, 1)
            response["actual_runtime_minutes"] = round(duration / 60000, 1)
            response["timeout_message"] = (
                f"Stopped at its time limit of {describe_limit(result.time_limit_seconds)}."
            )

        # Capture per-step status so the alert email can render a
        # lineage diagram with the failed step highlighted (mirrors the
        # in-app Execution Summary view). Best-effort — empty list on
        # any extraction error and the email skips the lineage block.
        # Step IR fields: `id`, `type` (StepType enum), `label`. There
        # is no `name` / `step_type` attribute — using those wrong names
        # used to throw AttributeError silently and the email always
        # skipped the lineage block (the bug reported on 2026-05-09).
        _alert_steps: list[dict] = []
        _alert_failed = ""
        try:
            _step_results = getattr(result, "step_results", {}) or {}
            for s in wf.steps:
                sr = _step_results.get(s.id) if isinstance(_step_results, dict) else None
                s_status = (getattr(sr, "status", "") if sr else "") or ""
                _step_type = getattr(s, "type", "")
                _step_type_str = getattr(_step_type, "value", str(_step_type) if _step_type else "")
                _step_label = getattr(s, "label", "") or s.id
                if s_status == "error" and not _alert_failed:
                    _alert_failed = _step_label
                # 2026-05-21: include the same metrics the in-app Executions
                # Lineage view shows on each node card — rows + duration —
                # so the email lineage reads at parity with the UI.
                _step_rows = 0
                _step_duration_ms = 0
                _sr = _step_results.get(s.id)
                if _sr is not None:
                    _step_rows = int(getattr(_sr, "row_count", 0) or 0)
                    _step_duration_ms = float(getattr(_sr, "duration_ms", 0) or 0)
                _alert_steps.append({
                    "id": s.id,
                    "name": _step_label,
                    "type": _step_type_str,
                    "status": s_status,
                    "rows_processed": _step_rows,
                    "duration_ms": _step_duration_ms,
                })
        except Exception:
            _alert_steps, _alert_failed = [], ""

        # Capture pipeline edges so the alert email can render the
        # real DAG (parallel branches + joins) rather than a flat
        # linear chain. Same {from,to} shape the notifier reads;
        # empty list → email falls back to the linear layout.
        # Best-effort: a malformed connections list never blocks
        # alert dispatch.
        _alert_connections: list[dict] = []
        try:
            for c in (getattr(wf, "connections", None) or []):
                f = getattr(c, "from_step", "") or ""
                t = getattr(c, "to_step", "") or ""
                if f and t:
                    _alert_connections.append({"from": f, "to": t})
        except Exception:
            _alert_connections = []

        # In-app notification (bell + Notifications page). Always fires
        # for terminal outcomes regardless of alert rules — the bell is
        # the ambient signal, alert rules drive external delivery only.
        try:
            from revoluzen_flow.notifications.run_events import emit_run_notification
            from revoluzen_flow.main import app_state as _ns
            emit_run_notification(
                notification_store=_ns.get("notification_store"),
                user_store=_ns.get("user_store"),
                workflow_id=workflow_id,
                workflow_name=wf.name,
                execution_id=exe.id,
                status=result.status,
                workspace_id=workspace_id,
                triggered_by=triggered_by,
                error_message=exe.error_message or "",
                failed_step=_alert_failed,
                duration_ms=round(duration),
            )
        except Exception:
            pass

        # Trigger alert notifications — pass workspace so we only fire
        # rules that live in the caller's workspace. Resource numbers
        # let ON_RESOURCE_THRESHOLD rules evaluate the actual usage.
        # Parameter values flow through so the notification body shows
        # exactly what was passed at trigger time (audit + replay).
        # 2026-05-21: also forward project/folder/owner/trigger/started/
        # rows/steps so the redesigned alert email's Run Details block
        # has the operational metadata it needs (was empty before).
        _alert_rows_total = sum(int(s.rows_processed or 0) for s in step_logs)
        _alert_started_iso = exe.started_at.isoformat() if exe.started_at else ""
        _trigger_pipeline_alerts(
            workflow_id=workflow_id,
            workflow_name=wf.name,
            status=result.status,
            duration_ms=round(duration),
            error_message=exe.error_message or "",
            workspace_id=workspace_id,
            peak_memory_mb=_resmon.peak_memory_mb,
            cpu_seconds=_resmon.cpu_seconds,
            parameter_values=mask_parameter_values(parameter_values, wf.parameters) or None,
            workflow_steps=_alert_steps,
            workflow_connections=_alert_connections,
            first_failed_step=_alert_failed,
            project_id=getattr(wf, "project_id", "") or "",
            folder_id=getattr(wf, "folder_id", "") or "",
            triggered_by=triggered_by,
            started_at=_alert_started_iso,
            rows_processed=_alert_rows_total,
            steps_completed=exe.steps_completed,
            steps_total=exe.steps_total,
            owner_email=owner_email,
        )

        # The Executions page should reflect what the user experiences:
        # click Run -> terminal response. The engine finished above, but
        # in-app notifications, alert rule evaluation, and response prep
        # still happen before the run is actually done from the UI's point
        # of view. Keep the engine-only number in metadata for diagnostics.
        duration = (time.time() - start) * 1000
        exe.completed_at = datetime.now(timezone.utc)
        exe.duration_ms = round(duration, 1)
        try:
            md = dict(getattr(exe, "metadata", {}) or {})
            md.setdefault("engine_duration_ms", response.get("duration_ms"))
            exe.metadata = md
        except Exception:
            pass
        exe_store.record(exe)
        response["duration_ms"] = round(duration, 1)
        response["execution_id"] = exe.id

        return response

    except Exception as e:
        duration = (time.time() - start) * 1000
        exe.status = "error"
        exe.completed_at = datetime.now(timezone.utc)
        exe.duration_ms = round(duration, 1)
        exe.error_message = str(e)
        exe_store.record(exe)

        # In-app notification for the exception path too.
        try:
            from revoluzen_flow.notifications.run_events import emit_run_notification
            from revoluzen_flow.main import app_state as _ns
            emit_run_notification(
                notification_store=_ns.get("notification_store"),
                user_store=_ns.get("user_store"),
                workflow_id=workflow_id,
                workflow_name=wf.name,
                execution_id=exe.id,
                status="error",
                workspace_id=workspace_id,
                triggered_by=triggered_by,
                error_message=str(e),
                duration_ms=round(duration),
            )
        except Exception:
            pass

        # Trigger alert notifications for failures
        _trigger_pipeline_alerts(
            workflow_id=workflow_id,
            workflow_name=wf.name,
            status="error",
            duration_ms=round(duration),
            error_message=str(e),
            workspace_id=workspace_id,
        )

        # Run error intelligence on the exception
        analysis = error_intel.analyze(error=str(e))
        raise HTTPException(
            status_code=500,
            detail={
                "message": str(e),
                "execution_id": exe.id,
                "error_intelligence": analysis.model_dump(mode="json"),
            },
        )
    finally:
        # The slot is released by `_admit` when the run returns, so
        # nothing to free here. Final elapsed time includes result
        # capture and run finalization.
        if exe.status not in ("running", "queued", "pending"):
            try:
                exe.completed_at = datetime.now(timezone.utc)
                exe_store.record(exe)
            except Exception:
                logger.warning("Could not persist final execution timing", exc_info=True)


def _trigger_pipeline_alerts(
    workflow_id: str,
    workflow_name: str,
    status: str,
    duration_ms: int,
    error_message: str,
    workspace_id: str | None = None,
    peak_memory_mb: float = 0.0,
    cpu_seconds: float = 0.0,
    parameter_values: dict | None = None,
    workflow_steps: list[dict] | None = None,
    workflow_connections: list[dict] | None = None,
    first_failed_step: str = "",
    # 2026-05-21: extra context that flows into the alert email's compact
    # header + Run Details section. All optional so older callers (the
    # error-path call site below) keep working unchanged.
    project_id: str = "",
    folder_id: str = "",
    triggered_by: str = "",
    started_at: str = "",
    rows_processed: int | None = None,
    steps_completed: int | None = None,
    steps_total: int | None = None,
    owner_email: str = "",
) -> None:
    """Check alert rules and send notifications after pipeline execution.

    When ``workspace_id`` is provided, only fire rules that live in
    that workspace — this is the common case for user-triggered
    executions. A system-level execution (e.g. scheduler loop) may
    omit it, in which case all matching rules fire (the scheduler
    loops per-workspace separately).
    """
    from revoluzen_flow.main import app_state
    from revoluzen_flow.alerts.models import AlertCondition

    try:
        alert_store = app_state["alert_store"]
        rules = alert_store.list_rules_by_workflow(workflow_id, workspace_id=workspace_id)
        if not rules:
            return

        for rule_dict in rules:
            rule = alert_store.get_rule(rule_dict["id"], workspace_id=workspace_id)
            if not rule or not rule.enabled:
                continue

            conditions = rule.conditions or [rule.condition]
            should_fire = False
            triggered_condition = ""

            for cond in conditions:
                if cond == AlertCondition.ON_FAILURE and status == "error":
                    should_fire = True
                    triggered_condition = "on_failure"
                elif cond == AlertCondition.ON_SUCCESS and status == "success":
                    should_fire = True
                    triggered_condition = "on_success"
                elif cond == AlertCondition.ON_ANY:
                    should_fire = True
                    triggered_condition = "on_any"
                elif cond == AlertCondition.ON_LONG_RUNNING:
                    threshold_ms = rule.long_running_threshold_minutes * 60 * 1000
                    if duration_ms > threshold_ms:
                        should_fire = True
                        triggered_condition = "on_long_running"
                elif cond == AlertCondition.ON_RESOURCE_THRESHOLD:
                    # Memory threshold is interpreted as MB on this machine
                    # (the rule field is `memory_threshold` — the legacy
                    # 'percent' label is misleading for OSS where we measure
                    # the actual process RSS in MB). cpu_threshold is treated
                    # as CPU-seconds for the same reason. Either breach fires.
                    breaches: list[str] = []
                    if peak_memory_mb and rule.memory_threshold and peak_memory_mb > rule.memory_threshold:
                        breaches.append(f"memory={peak_memory_mb:.0f}MB > {rule.memory_threshold}MB")
                    if cpu_seconds and rule.cpu_threshold and cpu_seconds > rule.cpu_threshold:
                        breaches.append(f"cpu={cpu_seconds:.1f}s > {rule.cpu_threshold}s")
                    if breaches:
                        should_fire = True
                        triggered_condition = f"on_resource_threshold ({'; '.join(breaches)})"
                if should_fire:
                    break

            if should_fire:
                from revoluzen_flow.alerts.notifier import NotificationService
                notifier = NotificationService()
                # Build a richer payload so the email/Slack body includes
                # actual failure context (step name, excerpt) + a deep-link
                # to the Executions detail page. The LLM summarize step in
                # notifications/notification_summary.py polishes the prose
                # on top of this when an AI provider is configured.
                # first_failed_step now flows in from the caller (which
                # has access to step_results); fall back to "" so older
                # callers that don't pass it still work.
                _failed_step = first_failed_step or ""
                error_excerpt = (error_message or "")[:300]
                # Format parameter values as a single-line "k=v · k=v" string
                # so it slots into both plain-text and HTML email bodies.
                params_inline = ""
                if parameter_values:
                    params_inline = " · ".join(
                        f"{k}={v}" for k, v in parameter_values.items()
                    )[:300]
                # Run the rule-based diagnoser on the error so the
                # alert email/Teams message carries both the original
                # failure AND a plain-English diagnosis + fix suggestion.
                # Sync + fast — no LLM round-trip blocks the alert path.
                ai_diagnosis = ""
                ai_suggestion = ""
                ai_severity = ""
                ai_powered = False
                if status == "error" and error_excerpt:
                    try:
                        # Real LLM analysis when configured; deterministic
                        # rule-based diagnosis when not. Capped at 12s so
                        # a slow LLM never blocks the alert dispatch.
                        from revoluzen_flow.ai.embedded import analyze_error as _diag
                        d = _diag(
                            error_message=error_excerpt,
                            node_type="",
                            workflow_steps=workflow_steps or [],
                            failed_step=first_failed_step or "",
                            workspace_id=workspace_id,
                        ) or {}
                        ai_diagnosis = (d.get("diagnosis") or "")[:500]
                        ai_suggestion = (d.get("suggestion") or "")[:500]
                        ai_severity = d.get("severity") or ""
                        ai_powered = bool(d.get("ai_powered"))
                    except Exception:
                        # Diagnoser shouldn't ever block an alert. If
                        # it crashes for any reason, send the alert
                        # without the AI section.
                        pass

                payload = {
                    "workflow_name": workflow_name,
                    "workflow_id": workflow_id,
                    "status": status,
                    "duration_ms": duration_ms,
                    "duration_s": round(duration_ms / 1000.0, 2),
                    "error_message": error_excerpt,
                    "first_failed_step": _failed_step,
                    "workflow_steps": workflow_steps or [],
                    # Edges between steps — drives the layered DAG
                    # lineage in the alert email so parallel branches
                    # and joins render correctly instead of being
                    # flattened into a single misleading chain. Empty
                    # list = the renderer falls back to the legacy
                    # linear layout.
                    "workflow_connections": workflow_connections or [],
                    "peak_memory_mb": round(peak_memory_mb or 0, 1),
                    "cpu_seconds": round(cpu_seconds or 0, 2),
                    "triggered_condition": triggered_condition,
                    "parameter_values": parameter_values or {},
                    "parameter_values_inline": params_inline,
                    # AI-side enrichment for the failure body. Empty
                    # strings on success runs (or when the diagnoser
                    # didn't match a known pattern).
                    "ai_diagnosis": ai_diagnosis,
                    "ai_suggestion": ai_suggestion,
                    "ai_severity": ai_severity,
                    "ai_powered": ai_powered,
                    # 2026-05-21: Run Details fields. Empty strings/None on
                    # call sites that didn't yet forward them — the email
                    # template skips empty rows so older paths stay quiet.
                    "project_id": project_id,
                    "folder_id": folder_id,
                    "triggered_by": triggered_by,
                    "started_at": started_at,
                    "rows_processed": rows_processed,
                    "steps_completed": steps_completed,
                    "steps_total": steps_total,
                    "owner_email": owner_email,
                    "workspace_id": workspace_id or "",
                    # Deep-link the recipient straight into the Executions
                    # detail panel for this workflow. App URL falls back to
                    # localhost in dev; admin can override via env.
                    "deep_link": f"{os.environ.get('REVOLUZEN_FLOW_APP_URL', 'http://localhost:5174')}/#executions?workflow={workflow_id}",
                }
                log = notifier.send(rule, payload)
                alert_store.add_log(log)
    except Exception as e:
        import logging
        logging.getLogger("revoluzen_flow.execution").error(f"Alert trigger failed: {e}")


@router.post("/replay/{execution_id}", dependencies=[_RUNNER])
async def replay_execution(
    execution_id: str,
    request: Request,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Re-run a finished execution with the SAME parameter_values + IR snapshot.

    Power-user feature: closes the audit loop by letting an operator
    re-trigger an exact prior run for debugging or scheduled-event
    replay. The captured `workflow_snapshot` becomes the IR (so the
    rerun sees the SAME steps the original run saw, even if the
    pipeline has been edited since), and `metadata.parameter_values`
    becomes the override dict.

    Optionally accepts a JSON body `{ "parameter_values": {...} }` to
    override individual values for the replay (the rest still inherit
    from the original run). Empty body = exact replay.
    """
    # No import here: `get_execution_store` is defined at the top of this
    # module (it reads the live store out of app_state). This line used to
    # be `from revoluzen_flow.monitoring.store import get_execution_store`,
    # which shadowed it with a name that module does not define — it has
    # only the `ExecutionStore` class. Every Replay therefore raised
    # ImportError and returned 500 before doing anything. The sibling
    # call sites (the saved-run endpoint, `_require_execution`) always
    # used the module-level helper, which is why only Replay was broken.
    exe_store = get_execution_store()

    original = exe_store.get(execution_id, workspace_id=workspace_id)
    if not original:
        raise HTTPException(404, "Execution not found")

    # Original IR snapshot — falls back to current saved workflow if the
    # snapshot wasn't captured (pre-feature runs).
    snapshot = getattr(original, "workflow_snapshot", None)
    if not snapshot and isinstance(original, dict):
        snapshot = original.get("workflow_snapshot")
    if not snapshot:
        raise HTTPException(
            400,
            "Original execution did not capture a workflow snapshot; cannot replay. "
            "Trigger a fresh run from the Pipelines page instead.",
        )

    # Pull captured parameter_values; merge with any caller-supplied overrides.
    original_params: dict[str, Any] = {}
    md = getattr(original, "metadata", None)
    if md is None and isinstance(original, dict):
        md = original.get("metadata")
    if isinstance(md, dict):
        captured = md.get("parameter_values") or {}
        if isinstance(captured, dict):
            original_params = captured

    overrides: dict[str, Any] = {}
    try:
        if request.headers.get("content-length"):
            raw = await request.json()
            if isinstance(raw, dict):
                pv = raw.get("parameter_values") or raw.get("parameters")
                if isinstance(pv, dict):
                    overrides = pv
    except Exception:
        overrides = {}

    # Dots in an override are a value shown back to the caller, not a new one.
    merged_param_values = {
        **original_params,
        **{k: v for k, v in overrides.items() if v != SECRET_PLACEHOLDER},
    }

    # Hydrate Workflow from the snapshot. The snapshot may be a dict
    # straight from `model_dump`; pass it back through the pydantic
    # constructor for validation.
    from revoluzen_flow.ir.schema import Workflow
    try:
        wf = Workflow(**snapshot) if isinstance(snapshot, dict) else snapshot
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning("Snapshot did not validate as a Workflow: %s", e)
        raise HTTPException(400, "Snapshot did not validate as a Workflow") from e

    workflow_id = wf.id

    exe_store_obj = exe_store
    data_dir = get_data_dir()
    from revoluzen_flow.main import app_state as _app_state
    executor = WorkflowExecutor(data_dir=data_dir, app_state=_app_state)

    exe = ExecutionRecord(
        workflow_id=workflow_id,
        workflow_name=wf.name,
        project_id=getattr(wf, "project_id", "default"),
        workspace_id=workspace_id,
        steps_total=len(wf.steps),
        triggered_by=f"replay:{execution_id[:8]}",
        workflow_snapshot=wf.model_dump(mode="json"),
        workflow_version=getattr(original, "workflow_version", None),
    )

    start = time.time()
    try:
        from revoluzen_flow.security.execution_codes import mint_for_run
        _replay_code = mint_for_run(wf, job_run_id=exe.id)
        with ResourceMonitor() as _resmon:
            result = await anyio.to_thread.run_sync(
                lambda: _admit(
                    _app_state,
                    run_id=exe.id,
                    workflow_id=getattr(wf, "id", "") or "",
                    workflow_name=getattr(wf, "name", "") or "replay",
                    workspace_id=getattr(exe, "workspace_id", None) or "default",
                    environment=getattr(exe, "environment", None) or "dev",
                    triggered_by="replay",
                    fn=lambda: executor.execute_workflow(
                        wf,
                        parameter_values=merged_param_values or None,
                        run_id=exe.id,
                        execution_code=_replay_code,
                    ),
                )
            )

        duration = (time.time() - start) * 1000
        exe.status = result.status
        exe.completed_at = datetime.now(timezone.utc)
        exe.duration_ms = round(duration, 1)
        try:
            exe.metadata = {
                **(getattr(exe, "metadata", {}) or {}),
                "peak_memory_mb": round(_resmon.peak_memory_mb, 2),
                "cpu_seconds": round(_resmon.cpu_seconds, 2),
                "parameter_values": seal_parameter_values(merged_param_values, wf.parameters),
                "replay_of": execution_id,
            }
        except Exception:
            pass
        exe_store_obj.record(exe)

        return {
            "execution_id": exe.id,
            "replay_of": execution_id,
            "workflow_id": workflow_id,
            "status": result.status,
            "duration_ms": round(duration, 1),
            "parameter_values": mask_parameter_values(merged_param_values, wf.parameters),
            "step_results": result.model_dump(mode="json").get("step_results", {}),
        }
    except Exception as e:
        duration = (time.time() - start) * 1000
        exe.status = "error"
        exe.duration_ms = round(duration, 1)
        exe.error_message = f"{type(e).__name__}: {str(e)[:300]}"
        exe.completed_at = datetime.now(timezone.utc)
        try:
            exe_store_obj.record(exe)
        except Exception:
            pass
        import logging
        logging.getLogger(__name__).exception("Replay failed")
        raise HTTPException(500, "Replay failed") from e


class EphemeralStepRunBody(BaseModel):
    """Body for POST /workflow/ephemeral/step/{step_id}.

    Sibling of EphemeralRunBody (whole-workflow) for the Test Node case:
    the user wants to test a single step's config against the current
    canvas state WITHOUT being forced to name + save the pipeline first.

    Honors the same no-silent-create rule (2026-05-09) — no row in the
    Pipelines list is created, no execution_history entry is written.
    Pure ephemeral preview against the inline workflow IR.
    """
    workflow: dict[str, Any] = _Field(...)
    preview_limit: int = 50


# IMPORTANT — this route MUST be registered BEFORE
# /workflow/{workflow_id}/step/{step_id} below. FastAPI matches routes
# in registration order, and a literal segment like "ephemeral" will
# otherwise be eaten by the parameterised {workflow_id} pattern,
# resulting in a 404 "Workflow not found" lookup against an id of
# "ephemeral". Mirrors the ordering of /workflow/ephemeral (whole-run)
# vs /workflow/{workflow_id} earlier in this file.
@router.post("/workflow/ephemeral/step/{step_id}", dependencies=[_RUNNER])
async def run_step_ephemeral(
    step_id: str,
    body: EphemeralStepRunBody,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Run a single step against an inline workflow IR — no persistence.

    Frontend Test Node uses this path when the pipeline hasn't been
    saved yet, so users can iterate on a step's config without the
    name-prompt friction.
    """
    from revoluzen_flow.ir.schema import Workflow
    try:
        wf = Workflow(**body.workflow)
    except Exception as exc:
        raise HTTPException(400, {
            "code": "invalid_workflow_ir",
            "message": f"Could not parse workflow IR: {exc}",
        })
    # Stamp the caller's workspace — never trust body content.
    wf.workspace_id = workspace_id
    prepare_incoming_workflow(wf, get_store, workspace_id)

    # Validate (same gate as the ephemeral whole-run endpoint) so a
    # broken canvas surfaces structured errors instead of a 500.
    from revoluzen_flow.ir.validator import validate_workflow as _validate_workflow
    val_items = _validate_workflow(wf)
    fatal = [v for v in val_items if getattr(v, "severity", "error") == "error"]
    if fatal:
        raise HTTPException(400, {
            "code": "validation_failed",
            "message": f"{len(fatal)} validation error(s) — fix the canvas before testing.",
            "errors": [e.dict() for e in fatal],
        })

    from revoluzen_flow.main import app_state as _app_state
    executor = WorkflowExecutor(data_dir=get_data_dir(), app_state=_app_state)
    trace = await anyio.to_thread.run_sync(
        lambda: executor.execute_step_trace(wf, step_id, preview_limit=body.preview_limit)
    )
    selected = trace.step_results.get(step_id)
    if selected is None:
        selected = StepRunResult(step_id=step_id, status="error", error="Step not found")
    payload = selected.model_dump(mode="json")
    payload["step_results"] = {
        sid: res.model_dump(mode="json")
        for sid, res in trace.step_results.items()
    }
    payload["workflow_status"] = trace.status
    payload["workflow_duration_ms"] = trace.duration_ms
    return payload


class JoinKeysBody(BaseModel):
    """Body for POST /workflow/ephemeral/step/{step_id}/join-keys."""
    workflow: dict[str, Any] = _Field(...)
    sample_rows: int = 2000


@router.post("/workflow/ephemeral/step/{step_id}/join-keys", dependencies=[_RUNNER])
async def suggest_join_keys_ephemeral(
    step_id: str,
    body: JoinKeysBody,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Suggest the keys for a Join or Lookup Join step on the canvas as it is.

    Samples both inputs the way Test Node runs them (preview, upstream first,
    no writes) and ranks column pairs by shared values, names, types and
    uniqueness. Returns names and percentages only, never the sampled rows.
    The canvas is not validated first: a join with no keys yet is exactly
    what this is for.
    """
    from revoluzen_flow.intelligence.join_discovery import suggest_for_step
    from revoluzen_flow.ir.schema import Workflow
    from revoluzen_flow.main import app_state as _app_state

    try:
        wf = Workflow(**body.workflow)
    except Exception as exc:
        raise HTTPException(400, f"Could not read the pipeline: {exc}") from None
    wf.workspace_id = workspace_id
    prepare_incoming_workflow(wf, get_store, workspace_id)
    sample = max(100, min(int(body.sample_rows or 2000), 10000))
    try:
        return await anyio.to_thread.run_sync(
            lambda: suggest_for_step(
                wf, step_id, app_state=_app_state, data_dir=get_data_dir(), sample_rows=sample,
            )
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/workflow/{workflow_id}/step/{step_id}", dependencies=[_RUNNER])
async def run_step(
    workflow_id: str,
    step_id: str,
    preview_limit: int = 50,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Execute a single step (with dependencies) for preview — workspace-scoped."""
    v = get_store().get(workflow_id, workspace_id=workspace_id)
    if not v:
        raise HTTPException(404, "Workflow not found")

    from revoluzen_flow.main import app_state as _app_state
    executor = WorkflowExecutor(data_dir=get_data_dir(), app_state=_app_state)
    trace = await anyio.to_thread.run_sync(
        lambda: executor.execute_step_trace(v.workflow, step_id, preview_limit=preview_limit)
    )
    selected = trace.step_results.get(step_id)
    if selected is None:
        selected = StepRunResult(step_id=step_id, status="error", error="Step not found")
    payload = selected.model_dump(mode="json")
    payload["step_results"] = {
        sid: res.model_dump(mode="json")
        for sid, res in trace.step_results.items()
    }
    payload["workflow_status"] = trace.status
    payload["workflow_duration_ms"] = trace.duration_ms
    return payload


@router.post("/workflow/{workflow_id}/resume", dependencies=[_RUNNER])
async def resume_workflow(
    workflow_id: str,
    run_id: str,
    request: Request,
    preview_limit: int = 50,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Resume a previously-failed workflow run from the first non-success step.

    Sprint A: takes the prior `run_id` (failed mid-run), reads
    `pipeline_checkpoints` for that run, loads parquet snapshots for every
    step that succeeded, and re-executes only the rest. The new run has
    its own fresh `run_id`, so a future resume can chain off this one.

    Goes through `run_workflow` so a resume is a real run: admitted to the
    pool, recorded in history, and followed by the usual notifications.
    """
    prior = get_execution_store().get(run_id, workspace_id=workspace_id)
    if not prior or prior.workflow_id != workflow_id:
        raise HTTPException(404, "Run not found for this pipeline")

    return await run_workflow(
        workflow_id,
        request,
        preview_limit=preview_limit,
        full_run=True,
        environment="dev",
        safety_mode="live",
        workspace_id=workspace_id,
        resume_from_run_id=run_id,
    )


@router.post("/workflow/{workflow_id}/step/{step_id}/resume", dependencies=[_RUNNER])
async def resume_from_step(
    workflow_id: str,
    step_id: str,
    preview_limit: int = 50,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Rerun from here — reuses cached upstream outputs when fresh.

    Dependencies whose params and ancestors are unchanged since the last
    successful run are loaded from the on-disk Parquet cache; the rest are
    re-executed. The target step always runs.
    """
    v = get_store().get(workflow_id, workspace_id=workspace_id)
    if not v:
        raise HTTPException(404, "Workflow not found")

    from revoluzen_flow.main import app_state as _app_state
    executor = WorkflowExecutor(data_dir=get_data_dir(), app_state=_app_state)
    result = await anyio.to_thread.run_sync(
        lambda: executor.execute_step_resume(v.workflow, step_id, preview_limit=preview_limit)
    )
    return result.model_dump(mode="json")


@router.get("/workflow/{workflow_id}/cache")
async def cache_summary(
    workflow_id: str,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Per-step cache state — which nodes have a fresh cached output."""
    from revoluzen_flow.engine.step_cache import StepCache
    v = get_store().get(workflow_id, workspace_id=workspace_id)
    if not v:
        raise HTTPException(404, "Workflow not found")
    from revoluzen_flow.main import app_state as _app_state
    executor = WorkflowExecutor(data_dir=get_data_dir(), app_state=_app_state)
    input_map = executor._build_input_map(v.workflow)
    cache = StepCache(get_data_dir(), workflow_id)
    return cache.summary(v.workflow, input_map)


@router.delete("/workflow/{workflow_id}/cache", dependencies=[_RUNNER])
async def clear_cache(
    workflow_id: str,
    step_id: str | None = None,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Clear the step cache — all steps, or a single step if step_id is given."""
    from revoluzen_flow.engine.step_cache import StepCache
    v = get_store().get(workflow_id, workspace_id=workspace_id)
    if not v:
        raise HTTPException(404, "Workflow not found")
    cache = StepCache(get_data_dir(), workflow_id)
    if step_id:
        cache.clear_step(step_id)
    else:
        cache.clear()
    return {"status": "ok", "step_id": step_id or "all"}


@router.post("/preview", dependencies=[_RUNNER])
async def preview_file(file_path: str, limit: int = 50):
    """Preview a data file (CSV/Parquet/JSON)."""

    data_dir = get_data_dir()
    if not os.path.isabs(file_path):
        file_path = os.path.join(data_dir, file_path)

    if not os.path.exists(file_path):
        raise HTTPException(404, f"File not found: {file_path}")

    from revoluzen_flow.engine import spill_folder
    conn = spill_folder.connect()
    try:
        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".csv":
            rel = conn.read_csv(file_path)
        elif ext == ".parquet":
            rel = conn.read_parquet(file_path)
        elif ext == ".json":
            rel = conn.read_json(file_path)
        else:
            raise HTTPException(400, f"Unsupported file type: {ext}")

        from revoluzen_flow.engine.preview import preview_relation
        return preview_relation(rel, limit=limit)
    finally:
        conn.close()


# ── Per-source preview — F11 gap (the "Test / Preview" button on every
# source config panel). Build a synthetic 1-step workflow with the given
# step_type + params, run it through the executor with a row cap, and
# return sample rows + columns + schema for the UI to render.
#
# Pure read path: no writes happen because we only execute SOURCE-type
# nodes (sinks would be rejected). Safe even for connection-less previews
# (e.g. CSV from local path) and for connection-backed previews (DB / API
# / S3) — the connection's own permissions still apply.

@router.post("/preview-source", dependencies=[_RUNNER])
async def preview_source(payload: dict, request: Request):
    """Preview the rows a configured source node would produce.

    Request body: `{step_type: str, params: dict, limit: int = 20}`.
    Returns the same shape as `preview_relation()` —
    `{total_rows, columns, sample_data, schema_info}`. Errors surface
    as `{error: "..."}` with a 200 so the UI can render them inline
    rather than triggering a fetch failure.
    """
    from revoluzen_flow.engine.preview import preview_relation
    from revoluzen_flow.ir.schema import StepType, Step, Workflow

    step_type_raw = (payload.get("step_type") or "").strip().lower()
    params = payload.get("params") or {}
    limit = int(payload.get("limit") or 20)
    if limit < 1 or limit > 500:
        limit = 20

    if not step_type_raw:
        raise HTTPException(400, "step_type is required")

    # Resolve into the StepType enum. Unknown / non-source types are
    # refused — preview is intentionally read-only.
    try:
        step_type = StepType(step_type_raw)
    except ValueError:
        raise HTTPException(400, f"Unknown step_type: {step_type_raw!r}")

    # Whitelist source-y types. The matrix's F11 gap is about file +
    # data sources; sinks / writes / control nodes are NOT preview-eligible.
    SOURCE_PREVIEW_ALLOWED = {
        "csv_source", "json_source", "excel_source", "parquet_source",
        "db_source", "api_source", "s3_source",
    }
    if step_type.value not in SOURCE_PREVIEW_ALLOWED:
        raise HTTPException(
            400,
            f"Preview not supported for step_type={step_type.value!r}. "
            f"Only source nodes can be previewed.",
        )

    # Build a synthetic workflow with one step. Use the existing executor
    # so any per-dialect quirks (CSV header detection, DB connection
    # reuse, parameter substitution) match what a real run would do.
    workflow = Workflow(
        id="__preview__",
        name="__preview__",
        steps=[Step(id="src", type=step_type, label="Preview source", params=params)],
        connections=[],
    )

    data_dir = get_data_dir()
    workspace_id = current_workspace_id(request)
    app_state = getattr(request.app.state, "revoluzen_flow_state", None) or {}
    if not app_state:
        from revoluzen_flow.main import app_state as _app_state
        app_state = _app_state
    executor = WorkflowExecutor(data_dir=data_dir, app_state=app_state)
    try:
        result = await anyio.to_thread.run_sync(
            lambda: executor.execute_step(workflow, "src", preview_limit=limit)
        )
    except Exception as e:  # noqa: BLE001 — surface to UI as inline error
        return {"error": f"Preview failed: {e}", "step_type": step_type.value}

    if result.status != "success":
        return {
            "error": result.error or "Preview failed",
            "step_type": step_type.value,
            "status": result.status,
        }

    return {
        "step_type": step_type.value,
        "total_rows": result.row_count,
        "columns": result.columns,
        "sample_data": result.sample_data,
        "schema_info": result.schema_info,
        "duration_ms": result.duration_ms,
    }


# ── Step IO replay endpoints ────────────────────────────────────────────
# Surfaces the captures written by StepOutputStore at run-time. The UI
# uses these to build the per-node IO drawer (Schema / Table / JSON tabs
# + search + export) and the per-edge row-count labels on the lineage
# graph for a historical execution.

def get_step_output_store():
    from revoluzen_flow.main import app_state
    return app_state["step_output_store"]


def _require_execution(execution_id: str, workspace_id: str):
    exe = get_execution_store().get(execution_id, workspace_id=workspace_id)
    if exe is None:
        raise HTTPException(404, "Execution not found")
    return exe


def _failure_input(exe, source: str) -> dict | None:
    """What an On Failure or Always link gave the next step in this run: the
    row about the failed step. None when that step did not fail."""
    log = next((entry for entry in (exe.step_logs or []) if entry.step_id == source), None)
    if log is None or log.status != "error":
        return None
    label = log.step_name or source
    row = {"step": label, "step_id": source, "error": log.error_message or "", "run_id": exe.id}
    return {
        "source_step_id": source, "label": label, "row_count": 1,
        "sample_rows": [row], "sample_truncated": False, "sample_pruned": False,
        "schema": [{"name": name, "type": "VARCHAR"} for name in row],
        "missing": False, "availability": "available",
    }


@router.get("/execution/{execution_id}/step/{step_id}/output")
async def get_step_output(
    execution_id: str,
    step_id: str,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Captured output sample + schema + counts for one step in one execution."""
    from revoluzen_flow.engine.history_output import historical_output
    exe = _require_execution(execution_id, workspace_id)
    record = historical_output(exe, step_id, get_step_output_store())
    if record is None:
        raise HTTPException(404, 'Step not found in this execution')
    return record


@router.get("/execution/{execution_id}/step/{step_id}/input")
async def get_step_input(
    execution_id: str,
    step_id: str,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """This step's input(s), derived from upstream output(s) via the run's IR snapshot.

    Multi-parent steps (joins, unions) return multiple inputs.
    Root steps return an empty inputs list. Upstream captures that were
    TTL-pruned still appear with `sample_pruned=true`; row_count + schema
    remain so the UI can render the structural context.
    """
    exe = _require_execution(execution_id, workspace_id)

    snapshot = exe.workflow_snapshot or {}
    connections = snapshot.get("connections", []) or []
    links_in = [c for c in connections if c.get("to_step") == step_id and c.get("from_step")]

    store = get_step_output_store()
    from revoluzen_flow.engine.history_output import historical_output

    # Existence is a property of the RUN'S GRAPH, not of having produced a
    # capture. A root step, a step whose sample was TTL-pruned, and a step that
    # has not run yet all exist and all have a well-defined (possibly empty)
    # input list -- gating this endpoint on historical_output() 404'd every one
    # of them. A step id that appears nowhere in the run is still a 404, so an
    # unknown id is never silently reported as a root step with no inputs.
    known_step_ids = set()
    for s in (snapshot.get("steps") or []):
        if isinstance(s, dict):
            known_step_ids.add(s.get("id") or s.get("step_id"))
    for c in connections:
        known_step_ids.add(c.get("from_step"))
        known_step_ids.add(c.get("to_step"))
    known_step_ids.discard(None)
    if step_id not in known_step_ids and historical_output(exe, step_id, store) is None:
        raise HTTPException(status_code=404, detail="Step not found in execution")

    inputs = []
    for link in links_in:
        upstream_id = link["from_step"]
        condition = link.get("condition")
        told = _failure_input(exe, upstream_id) if condition in ("failure", "always") else None
        if told is not None:
            inputs.append(told)
            continue
        # An On Failure link carries nothing when the step before it worked.
        upstream = None if condition == "failure" else historical_output(exe, upstream_id, store)
        if upstream is None:
            inputs.append({
                "source_step_id": upstream_id,
                "label": upstream_id,
                "row_count": None,
                "sample_rows": [],
                "sample_truncated": False,
                "sample_pruned": False,
                "schema": [],
                "missing": True,
                "availability": "not_captured",
            })
            continue
        inputs.append({
            "source_step_id": upstream_id,
            "label": upstream.get("label") or upstream_id,
            "row_count": upstream.get("row_count"),
            "sample_rows": upstream.get("sample_rows", []),
            "sample_truncated": upstream.get("sample_truncated", False),
            "sample_pruned": upstream.get("sample_pruned", False),
            "schema": upstream.get("schema", []),
            "missing": upstream.get('missing', False),
            "availability": upstream.get('availability'),
        })

    return {
        "execution_id": execution_id,
        "step_id": step_id,
        "inputs": inputs,
    }


@router.get("/execution/{execution_id}/edges")
async def get_execution_edges(
    execution_id: str,
    workspace_id: str = Depends(_safe_workspace_id),
):
    """Per-edge metadata for the lineage view's row-count labels."""
    exe = _require_execution(execution_id, workspace_id)

    snapshot = exe.workflow_snapshot or {}
    connections = snapshot.get("connections", []) or []

    outputs = {
        o["step_id"]: o
        for o in get_step_output_store().list_for_execution(execution_id)
    }

    edges = []
    for conn in connections:
        from_step = conn.get("from_step")
        to_step = conn.get("to_step")
        upstream = outputs.get(from_step) or {}
        row_count = upstream.get("row_count", 0)
        if conn.get("condition") in ("failure", "always"):
            # The one row that says what went wrong, or nothing.
            failed = _failure_input(exe, from_step) is not None
            row_count = 1 if failed else (0 if conn["condition"] == "failure" else row_count)
        edges.append({
            "from_step": from_step,
            "to_step": to_step,
            "row_count": row_count,
            "from_status": upstream.get("status", "unknown"),
        })

    return {
        "execution_id": execution_id,
        "edges": edges,
    }


@router.get("/execution/{execution_id}/step/{step_id}/output/export")
async def export_step_output(
    execution_id: str,
    step_id: str,
    workspace_id: str = Depends(_safe_workspace_id),
    fmt: str = "csv",
):
    """Download the captured sample as CSV or JSON.

    Query: ?fmt=csv (default) or ?fmt=json. The UI surfaces a truncation
    banner when sample_truncated=true so users know they're exporting a
    sample, not the full dataset (full export = Plus feature).
    """
    from fastapi.responses import Response

    from revoluzen_flow.engine.history_output import historical_output
    exe = _require_execution(execution_id, workspace_id)
    record = historical_output(exe, step_id, get_step_output_store())
    if record is None:
        raise HTTPException(404, 'Step not found in this execution')
    if record.get('sample_pruned'):
        raise HTTPException(410, 'Historical sample expired after 30 days')
    if record.get('missing'):
        raise HTTPException(404, 'No historical sample was captured for this step')

    rows = record.get("sample_rows", []) or []
    schema = record.get("schema", []) or []
    safe_label = (record.get("label") or step_id).replace("/", "_").replace("\\", "_").replace(" ", "_")
    short_exec = execution_id[:8]

    fmt = (fmt or "csv").lower()
    if fmt == "json":
        import json as _json
        body = _json.dumps(rows, indent=2, default=str)
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_label}_{short_exec}.json"',
            },
        )

    if fmt == "csv":
        import csv as _csv
        import io as _io
        buf = _io.StringIO()
        cols = [c.get("name") for c in schema if c.get("name")]
        if not cols and rows:
            cols = list(rows[0].keys())
        if cols:
            writer = _csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k) for k in cols})
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_label}_{short_exec}.csv"',
            },
        )

    raise HTTPException(400, f"Unsupported fmt={fmt!r}; use 'csv' or 'json'")
