"""When a link lets the step after it run: On Success, On Failure or Always.

The rules a run follows (``engine/executor.py`` asks, nothing here runs a step):

* **On Success** (every link unless someone changes it): the step runs when the
  step before it worked. A failed step stops the pipeline.
* **On Failure**: the step runs only when the step before it failed. It gets one
  row that says what went wrong (:func:`failure_row`). With several On Failure
  links into one step, any one of those failures starts it.
* **Always**: the step runs either way. It gets the rows when the step before it
  worked and the failure row when it failed. A destination is not given the
  failure row this way, or it could replace a table with an error message.

After a failure only the steps on an On Failure or Always path still run, and
only when everything else they wait for has arrived. The run itself still ends
as failed, so alerts go out and the saved read position does not move.

A step that failed but is set to continue does not stop the run. Its On Failure
links fire too, and its other links carry no rows, as before.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from revoluzen_flow.ir.schema import StepConnection, StepRunResult, StepType, Workflow

SUCCESS, FAILURE, ALWAYS = "success", "failure", "always"


def conditional_links(workflow: Workflow) -> list[StepConnection]:
    """The links that are not plain On Success."""
    return [c for c in workflow.connections if c.condition != SUCCESS]


def conditional_labels(workflow: Workflow) -> str:
    """The steps those links leave from, named as people see them."""
    labels = {s.id: (s.label or s.id) for s in workflow.steps}
    return ", ".join(f"'{labels.get(i, i)}'" for i in sorted({c.from_step for c in conditional_links(workflow)}))


def is_destination(step: Any) -> bool:
    kind = getattr(step.type, "value", step.type)
    return kind.endswith("_sink") or kind in ("destination", "output", "pipeline_output")


def failure_row(conn: Any, *, step_id: str, label: str, error: str | None,
                error_type: Any = None, pipeline: str = "", run_id: str = "") -> Any:
    """One row about a failed step, as a relation the next step reads."""
    kind = getattr(error_type, "value", error_type)
    values = {
        "step": label or step_id,
        "step_id": step_id,
        "error": error or "unknown error",
        "error_type": str(kind or ""),
        "pipeline": pipeline or "",
        "run_id": run_id or "",
        "failed_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    }

    def text(value: str) -> str:
        return "'" + str(value).replace("\x00", "").replace("'", "''") + "'"

    return conn.sql("SELECT " + ", ".join(
        f"CAST({text(v)} AS {'TIMESTAMP' if k == 'failed_at' else 'VARCHAR'}) AS {k}" for k, v in values.items()
    ))


class LinkGate:
    """Decides, step by step, what one run still does.

    ``active`` is False for a pipeline with only On Success links. The run loop
    then never asks, and works exactly as it did before links had conditions.
    """

    def __init__(self, workflow: Workflow, results: dict[str, StepRunResult]):
        self._results = results
        self._name = workflow.name or ""
        self._labels = {s.id: (s.label or s.type.value) for s in workflow.steps}
        self._into: dict[str, list[StepConnection]] = {}
        for link in workflow.connections:
            self._into.setdefault(link.to_step, []).append(link)
        self.active = bool(conditional_links(workflow))
        # A step failed and stopped the pipeline: only failure paths go on.
        self.stopped = False
        # Steps that ran because something failed, and those after them. Their
        # output is about the failure, so it is never kept for a later run.
        self.failure_path: set[str] = set()
        # Those of them that hold a failure row that came by an Always link.
        self._error_rows: set[str] = set()

    # ── what happened to a step ──

    def failed(self, step_id: str) -> bool:
        result = self._results.get(step_id)
        # A step set to continue on error reports "skipped" with an error type;
        # a step that was switched off has none.
        return result is not None and (
            result.status == "error" or (result.status == "skipped" and result.error_type is not None)
        )

    def _stopped_on(self, step_id: str) -> bool:
        result = self._results.get(step_id)
        return result is not None and result.status == "error"

    def _arrived(self, link: StepConnection) -> bool:
        result = self._results.get(link.from_step)
        if result is None:
            return False
        if result.status == "success" or (result.status == "skipped" and result.error_type is not None):
            return True
        return link.condition == ALWAYS and result.status == "error"

    # ── decisions ──

    def why_not(self, step: Any) -> str | None:
        """Why ``step`` does not run, in words for the run page; ``""`` when the
        pipeline stopped before it (it then has no result, as after any
        failure); None when it runs."""
        links = self._into.get(step.id, [])
        if step.type == StepType.RETRY_HANDLER and any(self._stopped_on(link.from_step) for link in links):
            # A Retry step has to say that the retries ran out: its own On
            # Failure link waits for that.
            return None
        on_failure = [link for link in links if link.condition == FAILURE]
        fired = [link for link in on_failure if self.failed(link.from_step)]
        others = [link for link in links if link.condition != FAILURE]
        by_always = [link for link in others if link.condition == ALWAYS and self._stopped_on(link.from_step)]

        if self.stopped:
            on_path = fired or by_always or any(link.from_step in self.failure_path for link in others)
            if not on_path or (on_failure and not fired) or not all(self._arrived(link) for link in others):
                return ""
        elif on_failure and not fired:
            names = ", ".join(f"'{self._labels.get(link.from_step, link.from_step)}'" for link in on_failure)
            return f"Not needed: this step runs only when {names} fails"

        carries_error = bool(by_always) or any(link.from_step in self._error_rows for link in others)
        if carries_error and not fired and is_destination(step):
            return "Not run: a step before it failed, so there are no rows to write"

        if fired or by_always or any(link.from_step in self.failure_path for link in others):
            self.failure_path.add(step.id)
        if carries_error and not fired:
            self._error_rows.add(step.id)
        return None

    # ── what the step reads ──

    @contextmanager
    def feed(self, step: Any, ctx: Any, input_map: dict[str, list[str]]) -> Iterator[dict[str, list[str]]]:
        """While ``step`` runs, put the failure row in place of what the failed
        step would have given it, and leave out links that did not fire. Every
        other step keeps seeing the real results."""
        sources: list[str] = []
        ports: list[tuple[str, str, str]] = []
        rows: dict[str, Any] = {}
        for link in self._into.get(step.id, []):
            failed = (self.failed(link.from_step) if link.condition == FAILURE
                      else link.condition == ALWAYS and self._stopped_on(link.from_step))
            if link.condition == FAILURE and not failed:
                continue
            if failed:
                result = self._results[link.from_step]
                rows[link.from_step] = failure_row(
                    ctx.conn, step_id=link.from_step, label=self._labels.get(link.from_step, ""),
                    error=result.error, error_type=result.error_type,
                    pipeline=self._name, run_id=str(getattr(ctx, "run_id", "") or ""),
                )
            sources.append(link.from_step)
            ports.append((link.from_step, "output" if failed else (link.from_port or "output"),
                          link.to_port or "input"))
        with _given(step, ctx, rows, ports):
            yield {**input_map, step.id: sources}


@contextmanager
def _given(step: Any, ctx: Any, rows: dict[str, Any], ports: list[tuple[str, str, str]]) -> Iterator[None]:
    """``rows`` stand in for those steps' results while ``step`` runs."""
    kept_ports, kept = step.params.get("_input_step_ports"), {i: ctx._results.get(i) for i in rows}
    step.params["_input_step_ports"] = ports
    ctx._results.update(rows)
    try:
        yield
    finally:
        step.params["_input_step_ports"] = kept_ports or []
        for step_id, relation in kept.items():
            if relation is None:
                ctx._results.pop(step_id, None)
            else:
                ctx._results[step_id] = relation


@contextmanager
def example_failures(workflow: Workflow, step: Any, ctx: Any) -> Iterator[None]:
    """For Test Node and the column lookup, where nothing failed: a step behind
    an On Failure link is shown an example of the row it would get. A run never
    uses this, not even a Sample run, which has the real error."""
    waited = set(waits_for_failure(workflow, step.id))
    if not waited:
        yield
        return
    labels = {s.id: (s.label or s.type.value) for s in workflow.steps}
    rows = {i: failure_row(ctx.conn, step_id=i, label=labels.get(i, i), error="Example: the error message",
                           error_type="unknown", pipeline=workflow.name, run_id="preview") for i in waited}
    ports = [(c.from_step, "output" if c.from_step in waited else (c.from_port or "output"), c.to_port or "input")
             for c in workflow.connections if c.to_step == step.id]
    with _given(step, ctx, rows, ports):
        yield


def example_failure(workflow: Workflow, step_id: str) -> StepRunResult:
    """The same example as a step result, for a preview that runs no steps."""

    label = next((s.label or s.type.value for s in workflow.steps if s.id == step_id), step_id)
    from revoluzen_flow.engine import spill_folder
    with spill_folder.connect() as conn:
        row = failure_row(conn, step_id=step_id, label=label, error="Example: the error message",
                          error_type="unknown", pipeline=workflow.name, run_id="preview")
        sample = [dict(zip(row.columns, values)) for values in row.fetchall()]
    return StepRunResult(step_id=step_id, status="success", row_count=1, sample_data=sample)


def waits_for_failure(workflow: Workflow, step_id: str) -> list[str]:
    """The steps ``step_id`` waits to fail; empty when it has no On Failure link."""
    return [c.from_step for c in workflow.connections if c.to_step == step_id and c.condition == FAILURE]


def failure_only_steps(workflow: Workflow) -> set[str]:
    """The steps that run only when something fails: those behind an On Failure
    link, and those that get all their input from such steps."""
    into: dict[str, list[StepConnection]] = {}
    for link in workflow.connections:
        into.setdefault(link.to_step, []).append(link)
    found = {c.to_step for c in workflow.connections if c.condition == FAILURE}
    grew = bool(found)
    while grew:
        more = {i for i, links in into.items() if i not in found and all(c.from_step in found for c in links)}
        found |= more
        grew = bool(more)
    return found
