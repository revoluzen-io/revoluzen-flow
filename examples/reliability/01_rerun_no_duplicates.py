"""Re-run a pipeline and check that no row is duplicated.

What it does:
  1. Writes a deterministic orders.csv (10,000 rows).
  2. Builds a two-step pipeline: read the CSV, then write a managed table.
  3. Runs it three times in "merge on order_id" mode and three times in
     "replace" mode, and checks that the table is identical after every run:
     same row count, no duplicate keys, same content hash.
  4. Runs it twice in "append" mode to show what Flow does NOT protect you
     from on a plain re-run: append adds the rows again. The backfill safety
     check flags exactly this mode, and the script shows that too.

Run it:
  python examples/reliability/01_rerun_no_duplicates.py

Exit code 0 means every check passed.
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
from _common import Checks, open_home, table_facts, write_orders_csv  # noqa: E402

from revoluzen_flow.backfills.idempotency import find_unsafe_sinks  # noqa: E402
from revoluzen_flow.ir.schema import Step, StepConnection, StepType, Workflow  # noqa: E402

ROWS = 10_000


def pipeline(table: str, mode: str) -> Workflow:
    sink_params = {"schema_name": "default", "table_name": table, "mode": mode}
    if mode == "merge":
        sink_params["merge_on"] = ["order_id"]
    return Workflow(
        id=f"rerun-{mode}",
        name=f"Re-run check ({mode})",
        steps=[
            Step(id="read", type=StepType.CSV_SOURCE, label="Read orders",
                 params={"file_path": "orders.csv"}),
            Step(id="write", type=StepType.LOCAL_TABLE_SINK, label=f"Write ({mode})",
                 params=sink_params),
        ],
        connections=[StepConnection(from_step="read", to_step="write")],
    )


def main() -> int:
    checks = Checks()
    with tempfile.TemporaryDirectory(prefix="flow-rerun-", ignore_cleanup_errors=True) as root:
        home = open_home(root)
        write_orders_csv(os.path.join(home.data_dir, "orders.csv"), ROWS)

        for mode in ("merge", "replace"):
            print(f"\nMode: {mode} — three runs of the same pipeline")
            wf = pipeline(f"orders_{mode}", mode)
            seen = []
            for n in range(1, 4):
                result = home.executor().execute_workflow(wf, full_run=True, run_id=f"{mode}-{n}")
                facts = table_facts(home.table_dir(f"orders_{mode}"))
                seen.append(facts)
                print(f"  run {n}: status={result.status} rows={facts['rows']} "
                      f"distinct={facts['distinct_keys']} hash={facts['hash']}")
                checks.check(result.status == "success", f"run {n} succeeded")
            last = seen[-1]
            checks.check(last["rows"] == ROWS, "row count equals the source", f"{last['rows']} of {ROWS}")
            checks.check(last["distinct_keys"] == last["rows"], "no duplicate order_id")
            checks.check(len({f["hash"] for f in seen}) == 1, "table content identical after every run")
            checks.check(find_unsafe_sinks(wf.steps) == [], "backfill safety check accepts this sink")

        print("\nMode: append — what a plain re-run does (shown, not hidden)")
        wf = pipeline("orders_append", "append")
        for n in range(1, 3):
            home.executor().execute_workflow(wf, full_run=True, run_id=f"append-{n}")
        facts = table_facts(home.table_dir("orders_append"))
        print(f"  after 2 runs: rows={facts['rows']} distinct={facts['distinct_keys']}")
        checks.check(facts["rows"] == 2 * ROWS, "append adds the rows again on a re-run (expected)",
                     "use merge or replace for re-runnable loads")
        unsafe = find_unsafe_sinks(wf.steps)
        checks.check(bool(unsafe) and unsafe[0]["idempotency"] == "append_risky",
                     "backfill safety check flags the append sink and would refuse the backfill",
                     str(unsafe))
    return checks.finish()


if __name__ == "__main__":
    raise SystemExit(main())
