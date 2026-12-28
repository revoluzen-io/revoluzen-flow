# Reliability: what Flow guarantees, and how to check it yourself

The hard part of a data pipeline is not the run that works. It is the run that fails halfway, the run someone starts twice, and the backfill of last month. This page says what Flow does in each of those cases, gives you scripts to check it on your own machine, and lists what it does **not** yet do.

Everything here can be reproduced in a few minutes. If you find a case where it does not hold, please [open an issue](https://github.com/revoluzen-io/revoluzen-flow/issues). That is the most useful thing you can send us.

## Run the checks

You need Python 3.11 or newer and a checkout of this repository.

```
pip install revoluzen-flow
python examples/reliability/01_rerun_no_duplicates.py
python examples/reliability/02_crash_and_resume.py
python examples/reliability/03_backfill_same_result.py
```

From a source checkout you can skip the `pip install`: the scripts find the code in `backend/` on their own.

Each script builds a throwaway Flow home in a temporary folder, prints what it does, and ends with `All checks passed.` (exit code 0) or a list of failures (exit code 1). The scripts send nothing over the network and touch nothing outside that temporary folder. They drive Flow's engine directly, without the web server. The Run button, the scheduler and the backfill API all call this same engine.

## 1. Re-run a pipeline: no duplicate rows

**What Flow does.** A managed table written in **merge** mode (on a key) or **replace** mode ends up the same however many times you run the pipeline. **Append** mode adds the rows again on every run. That is what append means, so Flow flags append destinations as not safe to re-run, and the backfill API refuses them unless you say otherwise.

**The script** (`01_rerun_no_duplicates.py`) loads 10,000 orders three times in merge mode and three times in replace mode. After each run it checks the row count, checks for duplicate keys, and hashes the table's content. Then it runs append mode twice to show the duplicates, and shows the safety check flagging it.

Output from 17 Dec 2026, Windows 11, Python 3.11:

```
Mode: merge — three runs of the same pipeline
  run 1: status=success rows=10000 distinct=10000 hash=b6ecab991e374cd6
  run 2: status=success rows=10000 distinct=10000 hash=b6ecab991e374cd6
  run 3: status=success rows=10000 distinct=10000 hash=b6ecab991e374cd6
  [PASS] table content identical after every run
...
Mode: append — what a plain re-run does (shown, not hidden)
  after 2 runs: rows=20000 distinct=10000
  [PASS] backfill safety check flags the append sink and would refuse the backfill
```

**For messages, webhooks and API calls**, re-running would send them again. Set an `idempotency_key` on the destination and Flow skips any row it has already sent, whichever run sent it. See [idempotency.md](idempotency.md).

## 2. Crash mid-run: the table is never half-written, and the run resumes

**What Flow does.**
- A **replace** or **merge** write goes to a separate staging file first. Only when the file is complete is it swapped in, in one step. If the process dies before that, the old table is untouched.
- Each step's output is saved as the step finishes. Resuming a failed run reuses the steps that already finished and runs only the rest.

**The script** (`02_crash_and_resume.py`) loads a 200,000-row table. Then it starts a run that replaces the table with 3,000,000 rows, in a separate process, and kills that process hard (TerminateProcess on Windows, SIGKILL elsewhere) at five points during the run. After each kill it reads the table and checks that it is the complete old table or the complete new table. Then it resumes the killed run in a fresh process and checks the result.

```
Trial 4: kill at about 75% of the run
  after kill: rows=200000 table=old  leftover files=['staging-c2101dfa….parquet']
  [PASS] table is complete (old or new), never partial
  [PASS] exactly one data file is visible
  resume: status=success reused steps=['read', 'filter'] rows=3000000
  [PASS] after resume the table is the complete new table
```

In trial 4 the kill landed during the write itself: the staging file was half-written, and the table still read as the complete old version. The resume reused the two steps that had finished and ran only the write.

## 3. Backfill: the same result every time

**What Flow does.** A backfill runs the same pipeline once per window, with `${param.window_start}` and `${param.window_end}` filled in for each one. It goes through the same engine as a normal run. Before the first window runs, it checks every destination and refuses if one is not safe to re-run.

**The script** (`03_backfill_same_result.py`) backfills a week of orders one day at a time into a table merged on `order_id`. Then it backfills the same week again, and also loads the whole week in a single run into a second table. All three must match exactly.

```
Backfill 1: 1-7 Dec, daily windows
  status=success windows=7 ok=7 rows=14000 hash=0cf3b437d124654c
Backfill 2: the same week again
  status=success ok=7 rows=14000 hash=0cf3b437d124654c
One run over the whole week, into a second table
  status=success rows=14000 hash=0cf3b437d124654c
  [PASS] backfilled table matches a single full run
```

## Every run keeps a snapshot of the pipeline

When a run starts, Flow saves a copy of the pipeline as it is at that moment, with the run (`workflow_snapshot`, in `backend/revoluzen_flow/api/execution.py`). If you edit the pipeline tomorrow, yesterday's run still shows what actually ran. **Replay** re-runs a finished run with its own snapshot and the same parameter values, not with today's version of the pipeline.

## What Flow does not do yet

We would rather you read this here than find it in production.

- **Append is not protected on a plain re-run.** Only backfills refuse append destinations. If you re-run an append pipeline by hand, the rows are added again. Use merge or replace for loads you may need to re-run.
- **An interrupted write leaves a staging file behind.** It is named `staging-<id>.parquet`, next to the table. Readers never see it, but nothing deletes it later, so repeated crashes waste disk space. You can delete these files by hand while no run is writing. *(Found by script 2; a fix is planned.)*
- **Replacing a table that has append parts has a short gap.** If a table was written in append mode and is later written in replace or merge mode, Flow swaps in the new file first and then deletes the old append files. A crash between those two steps would leave the old append files visible beside the new data. *(Found by reading the code, not yet reproduced by a script; a fix is planned.)*
- **The backfill preflight only looks at source steps.** If the window parameters are used in a later step, as in script 3 where a CSV is read and then filtered by date, the preflight reports them as unused. The API then asks you to pass `acknowledge_no_cursor_usage=true`.
- **External destinations need a key to be safe.** Without an `idempotency_key`, re-running sends emails, webhooks, API calls and Kafka messages again. Backfills refuse these destinations by default.
- **These scripts cover Flow's managed tables.** Database and warehouse destinations have their own write modes, and they are not yet covered by a public script.

## The automated tests behind this

These tests run in CI on every push and pull request, as part of the backend test suite (`.github/workflows/ci.yml`). The three scripts above do not run in CI yet. To run the tests yourself, go to the `backend/` folder and run:

```
python -m pytest -q tests/test_local_table_concurrent.py tests/test_local_table_node.py \
  tests/test_executor_resume.py tests/test_backfill.py tests/test_backfill_api.py \
  tests/test_backfill_preflight.py tests/test_backfill_resume.py tests/test_sink_idempotency.py \
  tests/test_engine_retry_policy.py tests/test_executor_retry_policy_integration.py \
  tests/test_stop_run.py tests/test_scheduler_lease.py
```

On 17 Dec 2026: 186 passed.

| What | Tests |
|---|---|
| A failed replace keeps the old data; parallel writers leave a true row count | `test_local_table_concurrent.py` |
| Replace, append and merge modes | `test_local_table_node.py` |
| Resume reuses finished steps and continues from the first failure | `test_executor_resume.py` |
| Backfill windows, the safety check on destinations, and the API refusing unsafe ones | `test_backfill.py`, `test_backfill_api.py`, `test_backfill_preflight.py` |
| Resuming a backfill from the window that failed | `test_backfill_resume.py` |
| Skipping rows already sent to external destinations | `test_sink_idempotency.py` |
| Retry policy: which errors are retried, and when retries stop | `test_engine_retry_policy.py`, `test_executor_retry_policy_integration.py` |
| Stopping a run part-way | `test_stop_run.py` |
| Only one scheduler fires a schedule, even with two instances | `test_scheduler_lease.py` |
