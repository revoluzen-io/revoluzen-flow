# Performance

How fast a pipeline runs depends on your data, your computer and the systems it reads
from. This page shows how to find the slow part, and which settings help.

For how much data one computer can handle, see [Scaling](scaling.md).

## Find the slow part

1. Open **Executions** and click the run.
2. Compare the times of the steps. The slow one is often a source, which waits for
   another system.
3. Look at the peak memory of the run. **Pool → Configuration** shows it for each
   pipeline.

## Make a pipeline faster

- **Read less.** Choose only the columns and rows you need in the source query.
- **Read only new rows** with an incremental source.
- **Filter early**, before joins and totals.
- **Let the database work.** If the data is already in a warehouse, use the
  **Execute SQL** step there.
- **Use Parquet** instead of CSV for files that you read often.

## Settings

Set these as environment variables, then restart Flow. "In production" means with
`REVOLUZEN_FLOW_MODE=prod`.

| Setting | Default | What it does |
|---|---|---|
| `REVOLUZEN_FLOW_DUCKDB_MEMORY_LIMIT` | `4GB` | Memory for each run. Above it, Flow uses the disk. |
| `REVOLUZEN_FLOW_DUCKDB_TEMP_DIR` | `duckdb_spill` in the data folder | Where that disk space is. Use a fast disk. |
| `REVOLUZEN_FLOW_DUCKDB_THREADS` | Half of the processors in production, otherwise all | Processors for each run |
| `REVOLUZEN_FLOW_MAX_CONCURRENT_RUNS` | `4` in production, otherwise no limit | Runs at the same time |
| `REVOLUZEN_FLOW_MAX_SOURCE_ROWS` | No limit | Fails a run that reads more rows than this |

Multiply the memory limit by the number of runs at the same time. The result should fit
in your computer's memory.

## Limits for Flow Assistant

| Limit | Cloud model | Model on your computer |
|---|---|---|
| Time for one answer | 120 seconds | 300 seconds |
| Rounds of tool use in one answer | 6 | 3 |

There is also a limit of tokens for each day: 1,000,000 for a person and 10,000,000 for
the workspace. Change them with `REVOLUZEN_FLOW_AGENT_DAILY_TOKENS_USER` and
`REVOLUZEN_FLOW_AGENT_DAILY_TOKENS_WORKSPACE`.

## Watch it with Prometheus

Flow has metrics for Prometheus at `/api/metrics`. The most useful ones are:

| Metric | What it shows |
|---|---|
| `revoluzen_flow_http_requests_total` | Requests |
| `revoluzen_flow_http_request_duration_seconds` | How long requests take |
| `revoluzen_flow_process_rss_bytes` | Memory in use |
| `revoluzen_flow_process_threads` | Threads |
| `revoluzen_flow_process_uptime_seconds` | Time since the start |

## Measurements

We compared Flow with other tools on loading data into PostgreSQL. The numbers, the
computer and the steps to repeat it are in
[the benchmark](benchmarks/postgres-competitive-2026-11.md).
