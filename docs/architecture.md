# Architecture

How Flow works inside, for people who want to run it, check it or change it.

Flow is one Python program. It serves the web app, runs the schedules and does the work
with DuckDB, all in one process.

```
+-----------------------------------------------------------------+
|  Frontend (React 18 + Vite + React Flow + Zustand)              |
|  Canvas -> ConfigPanel -> PreviewPanel -> Flow Assistant        |
+--------------------------+--------------------------------------+
                           | REST API + WebSocket
+--------------------------v--------------------------------------+
|  Backend (FastAPI + SQLite + DuckDB)                            |
|                                                                 |
|  +---------+  +----------+  +---------+  +------------------+   |
|  |   API   |  | Planner  |  | Engine  |  |       IR         |   |
|  | Routes  |->| (Rule +  |->| DuckDB  |  |  Schema + Ver +  |   |
|  |         |  |  AI opt.)|  | Executor|  |  Workflow snap   |   |
|  +---------+  +----------+  +---------+  +------------------+   |
|                                                                 |
|  +------------------+  +--------------+  +-----------------+    |
|  |   Worker Pool    |  |  Scheduler   |  | Notification    |    |
|  | (priority queue, |  | (cron, dep,  |  |   Service       |    |
|  |  governor, P1-P5)|  |  backfill)   |  | (email, Slack..)|    |
|  +------------------+  +--------------+  +-----------------+    |
|                                                                 |
|  +------------------+  +--------------+  +-----------------+    |
|  |   AI Agent       |  |  AI Helpers  |  |   Trace Store   |    |
|  | (governed tools) |  |  (inline)    |  | (per-run logs)  |    |
|  +------------------+  +--------------+  +-----------------+    |
+-----------------------------------------------------------------+
```

## Key design decisions

- **A pipeline is a JSON document.** Flow saves, exports and runs that document. The canvas is one way to look at it.
- **DuckDB execution.** All data processing happens in-process via DuckDB. Fast, zero-config, scales comfortably on a tuned single node. See [scaling](scaling.md).
- **Rule-based planner.** Natural language to pipeline IR happens via deterministic rules — no LLM required. AI is an optional accelerator.
- **Per-node preview.** Each node can be executed independently for instant feedback in the editor.
- **SQLite persistence.** A small set of stores (workflows, projects, schedules, alerts, executions, users, variables, credentials, connections, AI config, schema contracts) live in a single database file at `$REVOLUZEN_FLOW_DATA_DIR/revoluzen_flow.db`.
- **WebSocket for live data.** Execution logs stream through a single WebSocket per pipeline run.
- **Priority-aware worker pool.** Pipelines run on a thread-backed pool with five priority lanes (P1 highest, P5 lowest) and a resource governor.

## Lifespan

`revoluzen_flow.main:app` boots via FastAPI lifespan in this order:

1. Architecture invariant test (worker-role guard, etc.)
2. Database open and schema migrate
3. Storage layer (Workflow / Project / Schedule / Alert / Execution / User / Variable / Credential / Connection / AI config / Schema contract stores)
4. Engine layer (Worker Pool + Resource Governor + Execution Manager)
5. Scheduler + Backup Scheduler
6. Notification Service
7. AI subsystem (Trace Store + Wallet Guard + Idempotency + Prompt Signer + Agent Runner)
8. API routes registered
9. Health endpoints come online

Shutdown reverses the order: worker pool drain, scheduler stop, backup scheduler stop, DB close. This prevents mid-write-to-closed-DB crashes during container `stop` signals.

## Repository layout

Top-level directories you'll encounter:

- `backend/revoluzen_flow/` — Python package: API routes, planner, engine, storage, scheduler, AI subsystem
- `frontend/` — React 18 + Vite app
- `docs/` — user and developer documentation (you are here)
- `backend/tests/` — Python test suite, including architecture-invariant tests
- `samples/` and `examples/` — pipelines and scripts to try

## Storage schema versioning

Every schema change is a numbered migration in `storage/database.py`, where `SCHEMA_VERSION` is the current number. A newer Flow upgrades an older database when it starts. It cannot go back, so make a backup before you upgrade.

## Threading model

Revoluzen Flow uses one Python process with a small set of long-running threads:

- **Main async loop** — FastAPI request handlers, WebSockets
- **Scheduler thread** — checks schedules every 30 seconds
- **Worker pool threads** — sized by `REVOLUZEN_FLOW_MAX_CONCURRENT_RUNS` (default 4 in prod, 0/uncapped in dev)
- **Worker pool watchdog** — checks deadlines and long-running thresholds every 5 seconds
- **Backup scheduler** — daily snapshots

Each pipeline gets its own DuckDB connection so concurrent runs don't contend for memory. DuckDB itself is multithreaded; the per-pipeline thread cap is `REVOLUZEN_FLOW_DUCKDB_THREADS` (default = half of available CPUs).

## Why single-node?

Two reasons:

1. **Simplicity.** Many teams move gigabytes each night, not petabytes. For that, one computer is easier to run and to debug than a cluster.
2. **DuckDB.** DuckDB is fast on one computer and can use the disk when memory is full.

To use more than one server, see [Enterprise](editions.md).

## Steward

Steward looks at your pipelines and their history to find problems. It runs beside the
engine and never blocks a run. It only reads: it cannot change pipelines, connections or
schedules. The checks are plain code and do not need AI.

See [what it finds](steward/overview.md) and [how it is built](steward/architecture.md).

## See also

- [Developer guide](dev-guide.md) — code conventions and how to extend Revoluzen Flow
- [AI boundary contract](ai-boundary-contract.md) — agent invariants
- [Free and Enterprise](editions.md)
