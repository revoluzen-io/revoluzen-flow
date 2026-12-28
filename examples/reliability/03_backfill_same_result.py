"""Backfill a week, then backfill it again, and compare with one full run.

What it does:
  1. Writes a deterministic orders.csv covering 1-7 December 2026.
  2. Builds a pipeline that reads only the rows inside the run's window
     (${param.window_start} to ${param.window_end}) and merges them into a
     managed table on order_id.
  3. Runs Flow's backfill runner over the week, one window per day: the same
     code the backfill API uses, with the same safety check first.
  4. Runs the same backfill again over the same week, and checks that the
     table is identical: same rows, same content hash.
  5. Loads the whole week in one run into a second table and checks that it
     matches the backfilled table exactly.
  6. Shows that the same pipeline with an "append" destination is refused by
     the backfill safety check before any window runs.

Run it:
  python examples/reliability/03_backfill_same_result.py

Exit code 0 means every check passed.
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
from _common import Checks, open_home, table_facts, write_orders_csv  # noqa: E402

from revoluzen_flow.backfills.idempotency import find_unsafe_sinks  # noqa: E402
from revoluzen_flow.backfills.models import BackfillRun, BackfillStatus, WindowSize  # noqa: E402
from revoluzen_flow.backfills.orchestrator import run_backfill_sync  # noqa: E402
from revoluzen_flow.backfills.preflight import check_cursor_param_usage  # noqa: E402
from revoluzen_flow.backfills.store import BackfillStore  # noqa: E402
from revoluzen_flow.backfills.windows import generate_windows  # noqa: E402
from revoluzen_flow.ir.schema import (  # noqa: E402
    Step, StepConnection, StepType, Workflow, WorkflowParameter,
)
from revoluzen_flow.monitoring.store import ExecutionStore  # noqa: E402

ROWS = 14_000  # 2,000 orders a day for 7 days
START, END = "2026-12-01", "2026-12-07"


def pipeline(table: str, mode: str = "merge") -> Workflow:
    in_window = (
        "order_date >= CAST(substr('${param.window_start}', 1, 10) AS DATE) "
        "AND order_date < CAST(substr('${param.window_end}', 1, 10) AS DATE)"
    )
    sink = {"schema_name": "default", "table_name": table, "mode": mode}
    if mode == "merge":
        sink["merge_on"] = ["order_id"]
    return Workflow(
        id=f"backfill-{table}",
        name="Backfill check",
        parameters=[
            WorkflowParameter(name="window_start", default="2026-12-01T00:00:00+00:00"),
            WorkflowParameter(name="window_end", default="2026-12-08T00:00:00+00:00"),
        ],
        steps=[
            Step(id="read", type=StepType.CSV_SOURCE, label="Read orders",
                 params={"file_path": "orders.csv"}),
            Step(id="window", type=StepType.FILTER, label="Rows in this window",
                 params={"condition": in_window}),
            Step(id="write", type=StepType.LOCAL_TABLE_SINK, label=f"Write ({mode})", params=sink),
        ],
        connections=[
            StepConnection(from_step="read", to_step="window"),
            StepConnection(from_step="window", to_step="write"),
        ],
    )


def backfill(home, wf: Workflow, store: BackfillStore, exe_store: ExecutionStore):
    """Create the parent and one child per day, as POST /api/backfills does, then run it."""
    windows = generate_windows(START, END, WindowSize.DAILY)
    parent = BackfillRun(
        pipeline_id=wf.id, parent_backfill_id="",
        window_start=windows[0].start.isoformat(), window_end=windows[-1].end.isoformat(),
        status=BackfillStatus.PENDING, window_size=WindowSize.DAILY,
        total_windows=len(windows),
    )
    store.create_parent(parent)
    store.create_children(parent.id, [
        BackfillRun(pipeline_id=wf.id, parent_backfill_id=parent.id,
                    window_start=w.start.isoformat(), window_end=w.end.isoformat(),
                    status=BackfillStatus.PENDING)
        for w in windows
    ])
    return run_backfill_sync(parent.id, store=store, executor=home.executor(),
                             workflow=wf, exe_store=exe_store)


def main() -> int:
    checks = Checks()
    with tempfile.TemporaryDirectory(prefix="flow-backfill-", ignore_cleanup_errors=True) as root:
        home = open_home(root)
        write_orders_csv(os.path.join(home.data_dir, "orders.csv"), ROWS, days=7)
        store, exe_store = BackfillStore(db=home.db), ExecutionStore(db=home.db)

        wf = pipeline("orders_backfilled")
        checks.check(find_unsafe_sinks(wf.steps) == [], "safety check: the merge destination is re-runnable")
        # Known gap, shown rather than hidden: the preflight looks for the
        # window parameters in SOURCE steps only. This pipeline reads a CSV
        # (no query to put them in) and filters by window in the next step,
        # so the preflight reports them as unused and the API asks you to
        # pass acknowledge_no_cursor_usage=true. The data checks below show
        # the windows are in fact applied.
        violation = check_cursor_param_usage(wf, ["window_start", "window_end"])
        print("  note: preflight "
              + ("passed" if violation is None else
                 "reports the window as unused because the filter is not in the source step "
                 "(known gap; the API needs acknowledge_no_cursor_usage=true here)"))

        print("\nBackfill 1: 1-7 Dec, daily windows")
        b1 = backfill(home, wf, store, exe_store)
        first = table_facts(home.table_dir("orders_backfilled"))
        print(f"  status={b1.status.value} windows={b1.total_windows} ok={b1.succeeded_windows} "
              f"rows={first['rows']} hash={first['hash']}")
        checks.check(b1.succeeded_windows == 7, "all 7 windows succeeded")
        checks.check(first["rows"] == ROWS and first["distinct_keys"] == ROWS,
                     "every order loaded exactly once", f"{first['rows']} rows")

        print("\nBackfill 2: the same week again")
        b2 = backfill(home, wf, store, exe_store)
        second = table_facts(home.table_dir("orders_backfilled"))
        print(f"  status={b2.status.value} ok={b2.succeeded_windows} rows={second['rows']} hash={second['hash']}")
        checks.check(second["hash"] == first["hash"] and second["rows"] == first["rows"],
                     "a second backfill leaves the table identical")

        print("\nOne run over the whole week, into a second table")
        full_wf = pipeline("orders_full")
        result = home.executor().execute_workflow(full_wf, full_run=True, run_id="full-week")
        full = table_facts(home.table_dir("orders_full"))
        print(f"  status={result.status} rows={full['rows']} hash={full['hash']}")
        checks.check(full["hash"] == first["hash"], "backfilled table matches a single full run")

        print("\nThe same pipeline with an append destination")
        unsafe = find_unsafe_sinks(pipeline("orders_append", mode="append").steps)
        print(f"  safety check result: {unsafe}")
        checks.check(bool(unsafe), "the backfill is refused before any window runs",
                     "POST /api/backfills returns 400 unsafe_for_backfill unless you acknowledge it")
    return checks.finish()


if __name__ == "__main__":
    raise SystemExit(main())
