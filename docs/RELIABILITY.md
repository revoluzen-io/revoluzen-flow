# Reliability

Pipelines fail halfway, get started twice, and need last month loaded again.
This page says what Flow does in each case, how to check it on your own
computer, and what Flow does not do yet.

| What happens | What Flow does | Check it |
|---|---|---|
| You run a pipeline again | Merge and replace give the same table every time. Append adds the rows again. | [Script 1](#running-a-pipeline-again) |
| The process is killed during a run | The table is the complete old one or the complete new one. You can resume the run. | [Script 2](#a-crash-during-a-run) |
| You backfill the same dates twice | The table is the same as after one full load. | [Script 3](#backfilling-the-same-dates) |

This is for Flow's managed tables. Please also read the
[known limits](#known-limits). For lineage, retry rules and late rows, see
[Lineage, retries and backfills](reliability-1.2.md).

## Run the checks

You need Python 3.11 or newer and a copy of this repository.

```bash
git clone https://github.com/revoluzen-io/revoluzen-flow.git
cd revoluzen-flow
pip install revoluzen-flow

python examples/reliability/01_rerun_no_duplicates.py
python examples/reliability/02_crash_and_resume.py
python examples/reliability/03_backfill_same_result.py
```

Each script ends with `All checks passed.` or a list of what failed. The scripts
work in a temporary folder, send nothing over the network and change nothing
else. They use the same engine as the Run button, the scheduler and backfills.

If a check fails for you, please
[open an issue](https://github.com/revoluzen-io/revoluzen-flow/issues) with the
output. That is the most useful thing you can send us.

## Running a pipeline again

- **Merge** (on a key) and **replace** leave the same table however many times
  you run the pipeline.
- **Append** adds the rows again on every run. Flow marks append destinations as
  not safe to run again, and a backfill refuses them unless you allow it.
- **Messages, webhooks and API calls** are sent again. Flow does not remember
  which ones it has sent. After a failure, resume the run instead of starting a
  new one. [Avoiding duplicates](idempotency.md) shows how a pipeline can keep its
  own list.

Script 1 loads 10,000 orders three times in each mode, then compares the row
count, the keys and the content of the table:

```text
Mode: merge — three runs of the same pipeline
  run 1: status=success rows=10000 distinct=10000 hash=b6ecab991e374cd6
  run 2: status=success rows=10000 distinct=10000 hash=b6ecab991e374cd6
  run 3: status=success rows=10000 distinct=10000 hash=b6ecab991e374cd6
  [PASS] table content identical after every run
```

## A crash during a run

- Replace and merge write to a separate file first. Flow puts it in place in one
  step, and only when it is complete. If the process stops before that, the old
  table is not touched.
- Flow saves the output of each step when the step finishes. When you resume a
  failed run, it uses the finished steps and runs only the rest.

Script 2 replaces a table of 200,000 rows with 3,000,000 rows and kills the
process at five different points. Here the kill came in the middle of the write:

```text
Trial 4: kill at about 75% of the run
  after kill: rows=200000 table=old  leftover files=['staging-c2101dfa….parquet']
  [PASS] table is complete (old or new), never partial
  [PASS] exactly one data file is visible
  resume: status=success reused steps=['read', 'filter'] rows=3000000
  [PASS] after resume the table is the complete new table
```

## Backfilling the same dates

A backfill runs the pipeline once for each period and fills in
`${param.window_start}` and `${param.window_end}`. Before the first period, Flow
checks every destination and refuses the backfill if one is not safe to run
again.

Script 3 backfills one week, day by day, two times. Then it loads the same week
in one run and compares all three:

```text
Backfill 1: 1-7 Dec, daily windows
  status=success windows=7 ok=7 rows=14000 hash=0cf3b437d124654c
Backfill 2: the same week again
  status=success ok=7 rows=14000 hash=0cf3b437d124654c
One run over the whole week, into a second table
  status=success rows=14000 hash=0cf3b437d124654c
  [PASS] backfilled table matches a single full run
```

## Seeing what an old run did

Flow saves a copy of the pipeline with every run. If you change the pipeline
tomorrow, yesterday's run still shows what ran. **Replay** runs that saved copy
again with the same parameter values.

## Known limits

We would rather you read this here than find it in production.

- **Append is not protected when you run a pipeline by hand.** Only backfills
  refuse it. Use merge or replace for loads that you may run again.
- **A killed write leaves a file behind.** It is named `staging-<id>.parquet` and
  sits next to the table. Readers never see it, but Flow does not delete it. You
  can delete it when no run is writing. A fix is planned.
- **There is a short gap when you replace a table that was written with append.**
  Flow puts the new file in place, then deletes the old ones. A crash between
  those two steps would leave old rows next to the new ones. We found this by
  reading the code and have not reproduced it. A fix is planned.
- **The backfill check looks for the dates in source steps only.** If you use
  them in a later step, it says they are not used. To continue, pass
  `acknowledge_no_cursor_usage=true` to the API.
- **Messages can be sent twice.** A second run sends emails, webhooks, API calls
  and Kafka messages again. A destination with **Send Each Row Once, by Key** leaves
  out the rows it sent before, but a run that stops right after a send can still
  repeat some. See [Avoid sending things twice](idempotency.md).
- **The scripts test managed tables only.** Databases and warehouses have their
  own write modes, and no public script covers them yet.

## Automated tests

These tests run on every push and pull request. The three scripts above do not
yet.

| What is tested | File in `backend/tests` |
|---|---|
| A failed replace keeps the old data, and parallel writes keep the right row count | `test_local_table_concurrent.py` |
| Replace, append and merge | `test_local_table_node.py` |
| Resume uses the finished steps | `test_executor_resume.py` |
| Backfill periods | `test_backfill.py` |
| Backfills refuse unsafe destinations | `test_backfill_api.py`, `test_backfill_preflight.py` |
| A backfill resumes from the period that failed | `test_backfill_resume.py` |
| Which errors are tried again, and when that stops | `test_engine_retry_policy.py`, `test_executor_retry_policy_integration.py` |
| Stopping a run | `test_stop_run.py` |
| Two servers do not start the same schedule twice | `test_scheduler_lease.py` |

To run them, go to the `backend` folder:

```bash
python -m pytest -q tests/test_local_table_concurrent.py tests/test_local_table_node.py \
  tests/test_executor_resume.py tests/test_backfill.py tests/test_backfill_api.py \
  tests/test_backfill_preflight.py tests/test_backfill_resume.py \
  tests/test_engine_retry_policy.py tests/test_executor_retry_policy_integration.py \
  tests/test_stop_run.py tests/test_scheduler_lease.py
```

The outputs on this page are from 17 December 2026, on Windows 11 with Python
3.11.
