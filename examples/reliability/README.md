# Reliability scripts

Three scripts that check Flow's behaviour when things go wrong. Each one runs in a temporary folder, prints what it checks, and exits with 0 if everything held.

| Script | What it checks |
|---|---|
| `01_rerun_no_duplicates.py` | Re-running a pipeline in merge or replace mode leaves the table identical, with no duplicate rows. Append mode adds the rows again, and the backfill safety check flags it. |
| `02_crash_and_resume.py` | A run killed hard at five points never leaves a half-written table, and resuming reuses the steps that already finished. |
| `03_backfill_same_result.py` | Backfilling a week twice gives the same table, which also matches loading the week in one run. |

```
python examples/reliability/01_rerun_no_duplicates.py
python examples/reliability/02_crash_and_resume.py
python examples/reliability/03_backfill_same_result.py
```

What each result means, and the known gaps, are in [docs/RELIABILITY.md](../../docs/RELIABILITY.md).
