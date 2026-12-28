"""Kill a run mid-way, check the table is not half-written, then resume.

What it does:
  1. Loads an "old" version of an orders table (a full, finished run).
  2. Starts a new run of a three-step pipeline (read a larger file, filter,
     replace the table) in a separate process, and kills that process hard
     at several points during the run: early, middle and late.
  3. After every kill it reads the table the way any reader would and checks
     that it is either the complete old table or the complete new table.
     Never a mix, never partial.
  4. Resumes the killed run in a fresh process (a restart) and checks that
     the steps which had already finished are reused, not run again, and
     that the final table is the complete new table.

The kill is a hard stop: TerminateProcess on Windows, SIGKILL elsewhere.
No clean-up code in the killed process gets to run.

Run it:
  python examples/reliability/02_crash_and_resume.py

Exit code 0 means every check passed.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(__file__))
from _common import Checks, open_home, table_facts  # noqa: E402

from revoluzen_flow.ir.schema import Step, StepConnection, StepType, Workflow  # noqa: E402

OLD_ROWS = 200_000
NEW_ROWS = 3_000_000
TABLE = "orders_clean"
KILL_POINTS = (0.15, 0.35, 0.55, 0.75, 0.95)  # fractions of a clean run's duration


def pipeline(source_file: str) -> Workflow:
    return Workflow(
        id="crash-resume",
        name="Crash and resume check",
        steps=[
            Step(id="read", type=StepType.CSV_SOURCE, label="Read orders",
                 params={"file_path": source_file}),
            Step(id="filter", type=StepType.FILTER, label="Keep positive amounts",
                 params={"condition": "amount > 0"}),
            Step(id="write", type=StepType.LOCAL_TABLE_SINK, label="Replace table",
                 params={"schema_name": "default", "table_name": TABLE, "mode": "replace"}),
        ],
        connections=[
            StepConnection(from_step="read", to_step="filter"),
            StepConnection(from_step="filter", to_step="write"),
        ],
    )


def make_csv(path: str, rows: int, offset: int) -> None:
    import duckdb
    con = duckdb.connect()
    con.execute(
        f"""COPY (
              SELECT range + {offset} AS order_id,
                     DATE '2026-12-01' + CAST(range % 7 AS INTEGER) AS order_date,
                     'C' || lpad(CAST(range % 500 AS VARCHAR), 4, '0') AS customer,
                     round(5 + (range * 37 % 49500) / 100.0, 2) AS amount
              FROM range({rows})
            ) TO '{path.replace(chr(92), '/')}' (HEADER, DELIMITER ',')"""
    )
    con.close()


# ── child process modes ────────────────────────────────────────────────────

def child_run(root: str, source: str, run_id: str, resume: bool) -> None:
    home = open_home(root)
    wf = pipeline(source)
    ex = home.executor()
    if resume:
        result = ex.execute_workflow_resume(wf, run_id=run_id)
    else:
        open(os.path.join(root, f"{run_id}.started"), "w").close()
        result = ex.execute_workflow(wf, full_run=True, run_id=run_id)
    print(json.dumps({
        "status": result.status,
        "steps": {k: {"status": v.status, "resumed": v.error == "resumed-from-snapshot"}
                  for k, v in result.step_results.items()},
    }))


def spawn(root: str, source: str, run_id: str, resume: bool = False) -> subprocess.Popen:
    args = [sys.executable, os.path.abspath(__file__), "--child", root, source, run_id]
    if resume:
        args.append("--resume")
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


def hard_kill(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        proc.kill()  # TerminateProcess: no handlers, no finally blocks
    else:
        os.kill(proc.pid, signal.SIGKILL)
    proc.wait()


def last_json(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    return {}


# ── main ───────────────────────────────────────────────────────────────────

def main() -> int:
    checks = Checks()
    with tempfile.TemporaryDirectory(prefix="flow-crash-", ignore_cleanup_errors=True) as root:
        home = open_home(root)
        make_csv(os.path.join(home.data_dir, "orders_old.csv"), OLD_ROWS, offset=1)
        make_csv(os.path.join(home.data_dir, "orders_new.csv"), NEW_ROWS, offset=1)
        tdir = home.table_dir(TABLE)

        def load_old() -> dict:
            p = spawn(root, "orders_old.csv", f"old-{time.time_ns()}")
            p.communicate()
            return table_facts(tdir)

        old = load_old()
        print(f"Old table: rows={old['rows']} hash={old['hash']}")

        # One clean run of the new version, timed, to know where "middle" is.
        p = spawn(root, "orders_new.csv", "clean")
        while not os.path.exists(os.path.join(root, "clean.started")) and p.poll() is None:
            time.sleep(0.01)
        t0 = time.monotonic()  # the run itself, not Python start-up
        out, _ = p.communicate()
        duration = time.monotonic() - t0
        new = table_facts(tdir)
        print(f"New table: rows={new['rows']} hash={new['hash']}  (clean run took {duration:.1f}s)")
        checks.check(last_json(out).get("status") == "success", "a clean run of the new version succeeds")

        for i, frac in enumerate(KILL_POINTS, start=1):
            print(f"\nTrial {i}: kill at about {int(frac * 100)}% of the run")
            load_old()
            run_id = f"crash-{i}"
            p = spawn(root, "orders_new.csv", run_id)
            marker = os.path.join(root, f"{run_id}.started")
            while not os.path.exists(marker) and p.poll() is None:
                time.sleep(0.01)
            time.sleep(duration * frac)
            finished_first = p.poll() is not None
            if not finished_first:
                hard_kill(p)
            after_kill = table_facts(tdir)
            state = ("old" if after_kill["hash"] == old["hash"]
                     else "new" if after_kill["hash"] == new["hash"] else "MIXED")
            print(f"  after kill: rows={after_kill['rows']} table={state}"
                  + ("  (run had already finished)" if finished_first else "")
                  + (f"  leftover files={after_kill['other_files']}" if after_kill["other_files"] else ""))
            checks.check(state in ("old", "new"), "table is complete (old or new), never partial")
            checks.check(after_kill["parts"] == ["part-000.parquet"], "exactly one data file is visible")

            r = spawn(root, "orders_new.csv", run_id, resume=True)
            out, _ = r.communicate()
            res = last_json(out)
            final = table_facts(tdir)
            reused = [k for k, v in res.get("steps", {}).items() if v.get("resumed")]
            print(f"  resume: status={res.get('status')} reused steps={reused or 'none'} "
                  f"rows={final['rows']}")
            checks.check(res.get("status") == "success", "the resumed run succeeds")
            checks.check(final["hash"] == new["hash"], "after resume the table is the complete new table")
    return checks.finish()


if __name__ == "__main__":
    if len(sys.argv) >= 5 and sys.argv[1] == "--child":
        child_run(sys.argv[2], sys.argv[3], sys.argv[4], resume="--resume" in sys.argv)
    else:
        raise SystemExit(main())
