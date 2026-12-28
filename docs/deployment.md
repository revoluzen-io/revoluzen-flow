# Revoluzen Flow — Deployment & Upgrade Runbook

**Audience:** the solo developer or small team running Revoluzen Flow on their
own laptop, VPS, or single-node server.

This is the **canonical operator guide**. The README quickstart is
deliberately short; the scaling guide is about capacity. This document
is about **install, upgrade, backup, and recovery** — the four things
that decide whether your deployment survives Monday morning.

---

## 1. What you are actually running

A single Revoluzen Flow install is **three independently-versioned components**:

| # | Component         | Versioned by             | Lives in                          |
|---|-------------------|--------------------------|-----------------------------------|
| 1 | Revoluzen Flow itself    | `REVOLUZEN_FLOW_IMAGE_TAG`       | `revoluzen/flow:<tag>` image     |
| 2 | Ollama runtime    | `OLLAMA_IMAGE_TAG`       | `ollama/ollama:<tag>` image       |
| 3 | Ollama models     | pulled in-app on demand  | `ollama_data` volume              |

Treat them as independent. Revoluzen Flow 1.0.0 will keep working when you bump
Ollama 0.5.7 → 0.6.x, and vice versa. The only constraint is the
**Tested with** matrix in `changelog.md` — that is the combination CI
green-lit. Anything else is best-effort.

For Revoluzen Flow Enterprise deployments add a fourth component: **PostgreSQL**, pinned
via `POSTGRES_IMAGE_TAG`. Same rules apply.

### 1.1 Supported topologies — read this before you scale out

Revoluzen Flow is a **single-node** orchestrator. You can run more than one
process of it, but only in the shapes below. This section exists because
every one of these limits is silent: nothing errors, the UI looks fine, and
the behaviour is simply wrong.

| Topology | Supported | What you must know |
|---|:-:|---|
| One process, SQLite on local disk | ✅ | The default. Nothing to configure. |
| Several processes, one host, SQLite on **local** disk | ✅ | Set `REVOLUZEN_FLOW_TRUSTED_PROXIES`. See the caveats below. |
| Several processes, SQLite on **NFS / SMB / any network share** | ❌ | SQLite's WAL mode relies on shared-memory locking that network filesystems do not implement correctly. You will get corruption, not an error message. |
| Several **hosts**, any SQLite | ❌ | Same reason — the hosts cannot share the lock. |
| Several hosts, PostgreSQL metastore | ⚠️ | The metastore is shared, but the two caveats below still apply. Enterprise. |

**What works correctly across processes**

* *Scheduling.* A durable lease means exactly one process fires schedules.
  The others skip their tick. No duplicate runs.
* *Sessions.* Held in the metastore, so your load balancer needs **no**
  sticky sessions.
* *The AI quota.* Set `REVOLUZEN_FLOW_AI_RATE_STORE=shared` (or leave it on
  `auto` in server mode) so all processes share one window. On `memory`,
  N processes allow N× the configured quota.

**What does not, yet**

* *Live run progress.* WebSocket connections are held per process. A browser
  attached to process A sees no events for a run executing on process B.
  Until there is a shared fan-out, route `/api/ws/*` to a single process, or
  accept that the run log only tails for some users.
* *Everything else in memory.* The pool's run-metadata cache is per process,
  so pool views can be briefly stale across instances.

**Behind a reverse proxy or load balancer**, set:

```bash
REVOLUZEN_FLOW_TRUSTED_PROXIES=10.0.0.0/8      # your proxy's address(es)
```

Without it the server believes every request comes from the proxy, which
quietly breaks three things: login throttling collapses into one shared
bucket, so a single attacker locks out every user; audit rows all record the
proxy instead of the caller; and — if the proxy is on the same host — the
loopback-only check that protects `POST /api/system/shutdown` sees
`127.0.0.1` and lets it through from anywhere. Nothing is trusted by
default, so this is opt-in and must be set deliberately.

---

## 2. Install

### 2.1 Recommended: Docker Compose

```bash
git clone https://github.com/revoluzen-io/revoluzen-flow
cd revoluzen-flow
cp .env.example .env          # edit if you need overrides
docker compose up -d          # Revoluzen Flow only
# or
docker compose --profile ai up -d   # Revoluzen Flow + Ollama
```

Open <http://localhost:8001>.

`.env` is the **only place** you should change image tags. Editing
`docker-compose.yml` directly works but means your tag overrides walk
away on the next `git pull`.

### 2.2 PyPI install

For a local, non-Docker install on a machine with Python 3.11+:

```bash
# Windows
py -m pip install --upgrade revoluzen-flow
py -m revoluzen_flow open

# macOS / Linux
python -m pip install --upgrade revoluzen-flow
python -m revoluzen_flow open
```

`python -m revoluzen_flow open` defaults to `8001`, falls back if that port is already in
use, and prints the exact URL to open. If it says `using 8003 instead`,
use `http://localhost:8003` and check `http://localhost:8003/api/health`.

On Windows, `revoluzen open` is only shorthand for the generated
`Scripts\revoluzen.exe` command. If PowerShell says `revoluzen` is not recognized,
keep using `py -m revoluzen_flow open`; it runs the installed package without needing a
PATH change.

### 2.3 From source (development)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e .[dev]
cd frontend && npm ci && npm run build && cd ..
python -m revoluzen_flow serve            # serves on :8001
```

You are off the tested matrix the moment you run a Python or Node
version not in the CHANGELOG. Fine for hacking; not recommended for
production.

### 2.4 Run in the background (as a service)

`python -m revoluzen_flow serve` / `python -m revoluzen_flow open` run in the foreground — they stop when the
terminal closes. For an always-on install that survives terminal close,
logout, and reboot, register the OS-native supervisor:

```bash
python -m revoluzen_flow install-service     # Windows Scheduled Task · macOS launchd · Linux user systemd
python -m revoluzen_flow service-status      # is it running?
python -m revoluzen_flow uninstall-service   # remove it (data is left intact)
```

- **Windows** — Scheduled Task at logon (`schtasks`); runs hidden, restarts on crash. Current 1.0.x builds request highest privileges for the task, so run PowerShell as Administrator if registration fails with `REGISTER_FAIL: Access is denied`.
- **macOS** — launchd LaunchAgent; auto-starts at login, `KeepAlive` restart.
- **Linux** — user-mode `systemd` unit; add `loginctl enable-linger $USER` to keep it running after logout.

Under **Docker** you don't need this — `docker compose up -d` is already
detached and the compose file's restart policy brings the container back on
reboot/crash. Full walkthrough + per-OS table:
[README → "Run it in the background"](../README.md#run-it-in-the-background-as-a-service).

### 2.5 Servers without internet access (air-gapped)

Set `REVOLUZEN_FLOW_AIR_GAPPED=1` in the server's environment (`.env` for
Docker Compose) and restart. Revoluzen Flow then makes no outbound call on
its own initiative. It skips, with one log line each and a
`disabled: air-gapped` status where an API answers:

- crash / startup telemetry (`telemetry.revoluzen.io`)
- the update check (`api.github.com`)
- the OpenRouter price feed and model list (`openrouter.ai`)
- in-app Ollama model pulls (`registry.ollama.ai`)
- HuggingFace model downloads for the Embedder node and vector-database
  embeddings (`huggingface.co`); models load from the local cache only
- driver add-on installs from `pypi.org` (uploaded wheels and a
  `PIP_INDEX_URL` mirror still work)
- DuckDB extension downloads (`extensions.duckdb.org`), including
  DuckDB's on-demand autoinstall in pipelines
- API Explorer reference-spec downloads (`raw.githubusercontent.com`)
- connector source-watch probes

Connections, pipelines and the AI providers you configure still reach the
hosts you point them at; that is the product working. Calls to
`127.0.0.1` (the Ollama auto-detect) are not outbound and stay on.

Before going offline, bring in what those calls would have fetched:

- **Ollama models**: `ollama pull` on a connected machine, then copy
  `~/.ollama/models` (or the `ollama_data` volume) to the server.
- **HuggingFace model** (`all-MiniLM-L6-v2`): load it once on a
  connected machine and copy `~/.cache/huggingface` (or `HF_HOME`).
- **Driver add-ons**: `pip download` the wheels, then upload them on
  Settings > Add-ons and install from the uploaded files.
- **DuckDB extensions**: use the Docker image (§2.1), which ships
  `httpfs`, `azure` and `spatial`.

The full table (code locations, API responses, exact commands) is in
[install/security-hardening.md → Air-gapped mode](install/security-hardening.md#air-gapped-mode-revoluzen_flow_air_gapped1).

---

## 3. Upgrade — the three flows

### 3.1 Upgrading Revoluzen Flow

```bash
git pull                                          # get the new compose + .env.example
# read changelog.md → Tested with → check Ollama tag still matches
docker compose pull revoluzen-flow
docker compose up -d flow
```

**Always read `changelog.md` before pulling.** Specifically the *Tested
with* and *Known limitations* sections. If Revoluzen Flow 1.1.0 was tested
with Ollama 0.6.x and you are pinned to 0.5.7, bump Ollama in the same
maintenance window (section 3.2).

If your `.env` predates the new release, diff `.env.example` against it
and add any new variables before restarting.

### 3.2 Upgrading Ollama (the runtime)

Independent of Revoluzen Flow. Edit `.env`:

```env
OLLAMA_IMAGE_TAG=0.6.0
```

Then:

```bash
docker compose pull ollama
docker compose up -d ollama
```

Models live in the `ollama_data` volume and survive container
replacement. No re-download.

### 3.3 Upgrading Ollama models (in-app)

Open **Insights → AI Provider → Ollama Models**. Each installed model
shows a pill; the picker pulls a new model on demand. The CLI fallback:

```bash
docker exec revoluzen-flow-ollama ollama pull qwen2.5:7b
```

Models are independent of both Revoluzen Flow and Ollama versions. The
`qwen2.5:7b` default is the 2026-05-19 tool-use floor — ~6 GB RAM at
Q4_K_M, 30–60 s per agent turn on CPU. Sub-7B models advertise tool
schemas but can't reliably drive the agent loop; the in-app banner
catches that and offers a one-click upgrade. Switch to `llama3.1:8b`
or `phi-4` for equivalent floor behavior, or bump to `qwen2.5:14b` if
you have a 12 GB+ GPU.

### 3.4 Upgrade order, when you bump everything at once

1. Stop traffic (or expect read-only behavior during the window).
2. **Backup first** (section 4).
3. `docker compose pull` (all images).
4. `docker compose up -d`.
5. Smoke-test: open the app, run a Sample-mode pipeline, check
   `/api/health` returns 200 and `/api/health/memory` shows the
   feature flags you expect.

---

## 4. Backup

Two volumes hold all state worth backing up:

| Volume        | Contents                                            |
|---------------|-----------------------------------------------------|
| `revoluzen_flow_data` | SQLite database, uploaded files, encryption keys, run history |
| `ollama_data` | Pulled LLM models (regenerable; skip if disk-tight) |

**Daily snapshot (recommended cron):**

```bash
docker run --rm \
  -v revoluzen_flow_data:/data:ro \
  -v "$PWD/backups":/backups \
  alpine \
  tar czf /backups/revoluzen-flow-$(date +%F).tgz -C /data .
```

Rotate to 7 daily / 4 weekly / 12 monthly. `revoluzen_flow_data` is
typically <1 GB for solo-dev usage; the tarball compresses well.

The `revoluzen_flow_data` volume contains the encryption-key material that
unlocks stored connection credentials. **Treat backups like
credentials** — encrypt at rest, restrict access.

---

## 5. Disaster recovery

### 5.1 Container died, volumes intact

```bash
docker compose up -d
```

That is the entire procedure. Volumes are durable; container state is
not. If this does not bring the app back, jump to section 5.3.

### 5.2 Volume corrupted, backup intact

```bash
docker compose down
docker volume rm revoluzen-flow_revoluzen_flow_data
docker volume create revoluzen-flow_revoluzen_flow_data
docker run --rm \
  -v revoluzen-flow_revoluzen_flow_data:/data \
  -v "$PWD/backups":/backups:ro \
  alpine \
  tar xzf /backups/revoluzen-flow-2026-06-01.tgz -C /data
docker compose up -d
```

Verify by logging in, opening one pipeline, and running it in
Sample mode. If credentials decrypt correctly the keystream survived.

### 5.3 Whole host gone

You need three things from the old host: the `revoluzen_flow_data` tarball,
your `.env`, and the Revoluzen Flow version tag from `changelog.md`. With
those, section 5.2 reconstructs the install on any host.

Without `.env`, you lose any environment-variable-only configuration
(DuckDB tuning, CORS allowlists, telemetry consent). The data
survives — Revoluzen Flow rebuilds defaults — but operator config does not.
**Back up `.env` alongside the data tarball.**

---

## 6. Troubleshooting

| Symptom                                       | Likely cause                              | Fix                                              |
|-----------------------------------------------|-------------------------------------------|--------------------------------------------------|
| `docker compose pull` errors with `manifest unknown` | Tag in `.env` does not exist on Docker Hub | Check the tag in `changelog.md` Tested-with     |
| Agent panel shows "no provider"               | Ollama container not running or unreachable | `docker compose --profile ai up -d ollama`      |
| Agent times out at 30s on first message       | Cold model load on CPU                    | First request warms the model; retry, or switch to GPU model |
| Pipeline run hangs at "Acquiring pool slot"   | DuckDB pool exhausted                     | Check `REVOLUZEN_FLOW_MAX_CONCURRENT_RUNS` in `.env`    |
| `/api/health` 200 but UI 502                  | Frontend build stale                      | `docker compose pull revoluzen-flow && docker compose up -d` |

For everything else: `docker compose logs -f revoluzen-flow` and the
`/api/health/memory` flags surface.

---

## 6.5. Database schema versions

Revoluzen Flow uses a SQLite database under `${REVOLUZEN_FLOW_DATA_DIR}/revoluzen_flow.db`.
Schema is automatically migrated forward on every boot — there is no
manual migration step. Current head version: **31**. Each migration is
additive only and idempotent on re-run.

Highlights for operators upgrading from older installs:

| Version | Added | Why it matters |
|---|---|---|
| v27 | `settings.updated_at` column | fixes an `INSERT … ON CONFLICT` drift the auth router relied on |
| v28 | `schema_history` table | per-table column shape history for managed sink writes |
| v29 | `backfill_runs` table | parent + per-window status for chunked replays |
| v30 | `sink_idempotency` table | per-(pipeline, sink, key_hash) marker for external-sink dedup |
| v31 | `sync_state` table | per-(workflow, source-step) cursor watermark for incremental sources — db_source + api_source auto-load it at the top of each run when `sync_mode=incremental`, auto-save the new max at the end |

Migration code lives in `backend/revoluzen_flow/storage/database.py` (search for
`_migrate_vNN_*` methods). The migration runner records every applied
version in the `_meta` table so re-boots skip cleanly.

## 7. Backfill & schedule safety checks

`POST /api/backfills` and `POST /api/schedules/` perform preflight checks
on the pipeline being scheduled or replayed. When a check trips, the
endpoint returns **HTTP 400** with a machine-readable `code` plus the
exact `acknowledge_*` flag the caller must set to override:

| Code | Endpoint | Override flag |
|---|---|---|
| `unsafe_for_backfill` | `/api/backfills` | `acknowledge_side_effects=true` |
| `no_source_uses_cursor_param` | `/api/backfills` | `acknowledge_no_cursor_usage=true` |
| `unsafe_for_schedule` | `/api/schedules/` | `acknowledge_side_effects=true` |

`unsafe_for_*` fires when the pipeline contains external sinks (email,
webhook, Slack, etc.) that would replay side-effects. `no_source_uses_cursor_param`
fires when none of the pipeline's sources actually consume the backfill
window parameter — i.e. the replay would re-read the same data instead
of the historical slice. Set the acknowledgement flag explicitly to
confirm intent; otherwise leave it off so the preflight stays a
guardrail.

---

## 8. Revoluzen Flow Enterprise deltas

The Plus deployment adds PostgreSQL, splits API and worker, and adds a
worker-role guard (`REVOLUZEN_FLOW_WORKER_PLACEHOLDER_ACK`). The pinning
discipline, three-component-update model, and backup procedure are
identical — see the Plus deployment guide for the worker-specific bits.

---

## See also

- `changelog.md` — the *Tested with* matrix per release
- `docs/scaling.md` — capacity planning, not install
- `docs/security-deployment.md` — credential encryption and key rotation
- `docs/architecture.md` — what the binary actually contains
