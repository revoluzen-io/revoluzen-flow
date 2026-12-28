# How do I…? — Revoluzen Flow step-by-step reference

Each entry below is a self-contained Q&A pair. RAG retrieval scores best
when chunk text matches the question shape, so this file is structured
explicitly as questions the operator types into Flow Assistant.

**Convention:** every answer is a numbered step list using the EXACT UI
labels the user sees. No invented terminology. If a step doesn't exist
in the OSS Free build, it is marked **(Plus only)**.

---

## How do I add a pipeline?

1. Click **Pipelines** in the left sidebar (or press `g` then `p` from anywhere).
2. Click the **+ New Pipeline** button at the top-right of the Pipelines page.
3. Optionally pick a starter template (27 templates ship in OSS — simple ETL, dedup, aggregation, data quality, etc.). To start blank, click **Blank pipeline**.
4. The editor opens. The empty canvas shows a **HeroPromptCard** prompting "describe what you want to build".
5. **Either** type a description like *"Read sales.csv, dedupe on order_id, write to Parquet"* and press Enter — Flow Assistant drafts a pipeline. If you left out where the data comes from or where it goes, it asks first, offering your real connections, uploaded files and managed tables, and you can create a missing connection in the chat. **Or** drag node types from the left palette onto the canvas and connect them by hand.
6. Configure each node by double-clicking it (opens **ConfigPanel**, docked along the bottom of the editor, with that node's params; a single click only selects the node).
7. Save with `Ctrl+S` / `Cmd+S` or by clicking **Save** in the top toolbar. Auto-save fires 2 seconds after the last edit if **Auto-save canvas** is enabled in Settings → General → Editor Preferences (default ON).

The **Dashboard page** (sidebar → first entry) is the home / landing page — greeting, hero KPIs, system usage, recent-activity feeds. The **Pipelines page** is where you list, edit, run, and manage individual pipelines. They are two different pages.

## How do I upload a data file to Revoluzen Flow?

1. Click **Storage** in the left sidebar (stacked-cylinders icon). URL: `#storage`.
2. Click **+ Upload file** at the top right of the page.
3. The upload dialog opens:
   - **Scope**: pick **Global** (visible to every project) or **Project** (scoped to one project).
   - If Project: pick from the **Project** dropdown (defaults to your active project context if one is set).
   - Optional: pick a **Folder** under that project (1-level deep).
   - Optional: add a short **Description**.
   - Drag a file into the drop zone, or click to browse.
4. Click **Upload**. Toast confirms the landing spot — e.g. *"Uploaded orders.csv to Sales / Q1 2026"*.
5. The file appears in the **Files** tab with its scope chip, size, and "Used by 0 pipelines" until something references it.

Allowed formats: CSV, TSV, JSON, NDJSON, Parquet, Excel (.xlsx / .xls), XML. Max size 100 MB by default (override via `REVOLUZEN_FLOW_UPLOAD_MAX_MB`).

**Storage holds data files only.** Pipeline definitions (`*.json` workflow exports) belong under **Workflows → Import**, not Storage. If you accidentally upload a pipeline JSON, the preview banner detects it and offers **Open in Editor** as a one-click recovery.

## How do I promote a file to a managed table?

A managed table is a Parquet-backed table that pipelines can read by `schema.name` (no file paths). Promote any uploaded file to one:

1. **Storage** page → **Files** tab.
2. Click the **Promote** icon on the file's row (the small cylinders icon, green hover).
3. The dialog asks:
   - **Schema** — pick an existing one (e.g. `default`, `sales`) or click **+ New schema** to create one.
   - **Table name** — auto-suggested from the filename (lowercase, snake-cased). Edit if you want.
   - **Description** — optional note shown on the table row.
   - **Column renames** — optional `old:new, old2:new2` pairs to clean up vendor-stamped column names.
4. Click **Promote to table**. Toast: *"Created sales.orders (1,250 rows)"*. The page switches to the **Managed Tables** tab so you see your new table.
5. The table lives at `$REVOLUZEN_FLOW_DATA_DIR/tables/{workspace_id}/{schema}/{name}/part-000.parquet`.

To use the table in a pipeline: drag a **Source** node, set `connector_type='local_table'`, set `schema_name + table_name`. Or use the dedicated **Managed Table Source** node from the palette. Same shape for writes via **Managed Table Sink** (modes: replace / append / merge).

Promote also saves the table's **preparation**, a pipeline that reproduces it (`Source → Data Wrangler → Managed Table Sink`), so even a table promoted as is can be changed later: see the next question. Older promoted tables show **Make it editable** in their row.

## How do I change how a managed table is prepared?

**Storage** → **Managed Tables**: under the table's name, **Prepared by** names the pipeline that writes it and the version whose result the table holds. Click the name (or the wand in the row) to open it in Data Prep, change it, and click **Load to Managed Table**: the steps are saved as a new version, the table reloads, and its **History** tab lists the load with that version. If it was saved without being loaded, the row says *edited to vN, not run yet*.

**Load to Managed Table** always saves the preparation first, as a pipeline named after the table; loading the same table again adds a version to it. A table loaded before this was the case shows **Make it editable**: click it, or the wand, to save the steps the table kept as a pipeline.

## How do I save a pipeline's result as a file in Storage?

Add a **Pipeline Output** node (Editor → Nodes → Publish) after the step whose rows you want, give it a name and pick CSV, Parquet or JSON. Each run replaces the file in **Storage** → **Pipeline Outputs**, under this pipeline.

## How do I clean a file (or source dataset) that has many issues?

Use **Clean & promote** instead of plain Promote.

**From an uploaded file (Storage):**

1. **Storage** → **Files** tab → click the **wand icon** (amber hover) on the file's row.
2. Revoluzen Flow scaffolds a 3-node pipeline in the Editor: `Source → Data Wrangler → Managed Table Sink`. The Wrangler starts empty.
3. Add cleanup sub-steps to the Wrangler — `filter`, `select`, `rename`, `cast`, `derive` (`TRIM`, `COALESCE`, `LOWER`, `REGEXP_REPLACE`), `dedupe`, `group_by`, `sort`, `sample`, `flatten`. All compile to a single DuckDB query.
4. Click **Load to Managed Table**. Your steps are saved as the table's preparation (a pipeline named after the table), and the cleaned rows land in the managed table named by the sink (default: `default.<filename>`). Original file is untouched.

**From a database / SaaS source (Connections):**

There is no one-click wand on the Connections page. Build the same shape manually in the **Editor**:

1. Drag a **Source** node and pick the saved connection. Set its stream / table / query.
2. Drag a **Data Wrangler** node and connect it to the source.
3. Drag a **Managed Table Sink** node, set `schema_name + table_name`, connect it to the Wrangler.
4. Save and run.

The 4 clicks-add up the same shape the file-side wand emits. Backend endpoint for the file path: `POST /api/storage/scaffold-cleanup` — returns a workflow JSON; the frontend stashes it in `sessionStorage['revoluzen_flow_pending_import']` and navigates to `#editor` where the canvas renders it.

## How do I see which pipelines reference a file or managed table?

1. Open **Storage**. Each row on Files / Managed Tables has a **"Used by"** column.
2. Rows with references show a blue pill like **"Used by 3"**. Rows with zero references show an em-dash.
3. Click the pill. A popover opens listing every referencing pipeline with name + **Open →** link.
4. The scanner detects four reference shapes:
   - `local_table_source` / `local_table_sink` steps matching `schema.name`
   - Generic `source` / `destination` nodes with `connector_type='local_table'`
   - File-path-based sources matching `storage_object.path`
   - Promote-to-table provenance — a file that seeded a managed table inherits the table's pipeline list (so deleting the original file warns about downstream damage)

Destructive actions (Delete file, Drop table, Replace bytes) all surface the usage list before proceeding so a downstream pipeline doesn't break silently.

## How do I replace the bytes of an existing uploaded file?

1. **Storage** → **Files** tab.
2. Click the **Replace** icon on the file's row (upload-arrow icon, indigo hover).
3. Pick the new file in the browser dialog. Extension must match the original — switching `.csv` to `.parquet` would break downstream pipelines silently.
4. Toast confirms: *"Replaced orders.csv"*. Downstream pipelines see the new bytes on their next run; no `connection_id` or `object_id` changes.
5. If the file is referenced by N pipelines, the action shows a confirm first listing them.

## How do I see what pipeline templates / sample pipelines are available?

1. Click **Pipelines** in the left sidebar.
2. Click **+ New Pipeline** at the top-right.
3. The template chooser opens with all 27 OSS templates: simple ETL, dedup, aggregation, data quality + DLQ, SCD Type 2 dimension, API ingest with pagination, profile a source, daily aggregation with schedule, Slack alert on failure, database replication via Bulk Loader, and more.
4. Click any template to spawn a new pipeline pre-wired with that shape (edit freely from there). Click **Blank pipeline** at the bottom to start empty.

**Templates are different from pipelines:** templates are starters, pipelines are your actual workflows. The Pipelines page lists your pipelines; the template chooser inside "+ New Pipeline" lists templates. Plus adds a private template marketplace + parameter discovery on saved pipelines.

## How do I run a pipeline?

1. Open the pipeline (Pipelines page → click the row).
2. In the editor, click **Run** in the top toolbar. The PreRunBanner appears with a 4-mode safety picker: **Live** / **Sample** / **Dry-run** / **Validate-only**. Default is set in Settings → General → Default Run Behavior.
3. Pick a mode and click **Run**.
4. Watch live progress in the **Executions panel** at the bottom of the editor (or open Executions page for the full history).

To run from outside the editor: Pipelines page → row → **⋯** menu → **Run now**.

## How do I schedule a pipeline?

1. Open the pipeline.
2. Click **Settings** (gear icon in the editor toolbar) → **Schedule** tab.
3. Pick a schedule type: `cron` (full cron expression), `daily` (HH:MM), `hourly`, `interval` (every N minutes), `once`.
4. Set **Environment** — DEV or PROD (PROD is **Revoluzen Flow Enterprise only**; in OSS Free schedules fire in DEV).
5. **Save**. The schedule appears on the pipeline's row on the Pipelines page. There is no separate Schedules page.

The scheduler polls every 30 s; expect first fire within 30 s of the configured time. A cron schedule fires once in a matching minute.

In a cron expression the last field is the day of the week, as in standard cron: 0 or 7 is Sunday, 1 is Monday, 6 is Saturday. `0 9 * * 1-5` is 9 AM on weekdays.

## How do I pause a pipeline?

1. **Pipelines** page → the pipeline's row → **⋯** menu → **Deactivate**. The row shows a **Paused** badge.
2. While it is paused, its schedules are skipped and its endpoints on the Triggers page answer `423`. You can still run it by hand, so you can test a fix.
3. **⋯** menu → **Activate** switches it back on.

## How do I let another application start a pipeline?

1. **Workflows → Triggers** (or the row's **⋯** menu → **Run from another app**).
2. **New endpoint**: pick a saved pipeline and check the URL path.
3. **New API key**: name it after the application. The full key is shown once.
4. Copy the command under **Ready-to-use command**, or send the same request from your application. The JSON body holds the pipeline's parameter values.

The run appears on the Executions page with the trigger **API**. Full guide: `docs/user-guides/external-triggers.md`.

## How do I upload a file over FTP or SFTP?

1. Add a **Destination** node and pick your FTP or SFTP connection.
2. Set **Remote Path**, such as `/uploads/orders.csv`. The folder must already exist on the server.
3. Choose the **File Format** (csv, json or parquet).

FTP and FTPS need nothing extra. SFTP needs the `paramiko` package.

## How do I copy or move a file inside a pipeline?

1. Add a **File System** node and pick an **Operation**.
2. Set the paths. A relative path means inside the data folder, so `outbox/orders.csv` lands there. Missing folders are created.

It works on the machine running Revoluzen Flow only, not on remote servers or cloud storage.

## How do I read from a SaaS application?

1. Drag a **SaaS Connector** node from the palette's **Import** group.
2. Pick the connector and a **Stream / Endpoint**. The list holds the built-in connectors and any you saved from **Insights → API Explorer**.
3. If it needs a key, pick it under **Saved credential**. The pipeline stores only which credential to use.

## How do I add a credential (database password / API key)?

1. **Credentials** page in the sidebar (or inside a project: project → **Credentials** tab for project-scoped credentials).
2. Click **+ New Credential**.
3. **Name** — human-readable label, e.g. `prod-postgres`.
4. **Type** — `postgresql`, `mysql`, `mssql`, `sqlite`, `api_key`, `oauth2`, `bearer_token`, `ssh_key`.
5. **Config** — type-specific fields (host/port/database/user/password for databases; key + header for API keys; client_id/secret/scopes for OAuth).
6. **Save**. Revoluzen Flow encrypts the secret at rest using **Fernet (AES-128-CBC + HMAC-SHA256)** with the master key at `~/.revoluzen-flow/secret.key`. The frontend never sees plaintext after save.

To use the credential: pick it under **Saved credential** on a connection or a SaaS Connector step. The fields it holds fill themselves.

To be warned before it lapses: set its **Expiry date**. Administrators get a warning on the bell and by email a week ahead, a day ahead and when it expires.

**External vaults (HashiCorp Vault, AWS Secrets Manager, Azure Key Vault) are Revoluzen Flow Enterprise only** via the Vault-Ref pattern. OSS Free uses the built-in Credentials page exclusively.

## How do I rotate a credential?

1. **Credentials** page → click the credential row → **Edit**.
2. Replace the secret value (other fields can be left as-is).
3. **Save**. Revoluzen Flow re-encrypts. Pipelines pick up the new value on the next run — no pipeline edits needed.

## How do I add a database connection?

1. **Connections** page in the sidebar.
2. **+ New Connection**.
3. **Name** + **Type** (postgresql / mysql / mssql / sqlite).
4. Fill the connection config, or pick one under **Saved credential**: the fields it holds fill themselves.
5. Click **Test Connection** to verify reachability before saving.
6. **Save**.

Pipelines reference connections by ID via the Database Source / Database Sink / Bulk Loader nodes.

## How do I configure the Flow Assistant?

1. **Insights → AI Provider** (or click the **Configure »** chip in the chat dock header).
2. Choose a provider:
   - **Local** (recommended): pick **Ollama**, set the URL if Ollama isn't on `localhost:11434`, click **Save**. Revoluzen Flow auto-detects the recommended model `qwen2.5:7b` (the 2026-05-19 tool-use floor). If not installed — or if your current Ollama install is on a sub-floor model like `qwen2.5:1.5b` / `:3b` — the **first-launch banner** at the top of the screen offers a one-click upgrade.
   - **Cloud opt-in**: pick Anthropic / OpenAI / OpenRouter / Gemini / DeepSeek / Groq / Mistral / Azure → enter API key → **Test connection** → **Save**. **Cloud means prompts and tool inputs leave the host** — you're consenting to that explicitly.
3. The dock header shows the active provider + model + tool count + daily token cap (% used).

## How do I switch AI models?

1. **Insights → AI Provider** → change **Model** dropdown → **Save**.
2. For Ollama: the dropdown lists every model your local Ollama daemon knows about. Use the **+ Pull model** input to download a new one (e.g. `qwen2.5:14b` if you have GPU/RAM).

## How do I set up an alert?

1. Open the pipeline → **Alerts** tab in the editor.
2. **+ New Alert Rule**.
3. **Condition** — `ON_FAILURE`, `ON_LONG_RUNNING`, `ON_SCHEDULE_MISS`.
4. **Channel** — in-app / email / Slack / Discord / generic webhook.
5. Channel-specific config (Slack webhook URL, etc. — pulled from the Notifications page).
6. **Save**.

The watchdog polls at the schedule cadence; expect first alert fire within ~30 s of the trigger.

**Plus-only alert features**: quiet hours, debounce, daily digest, escalation. Free fires every alert immediately to the configured channel.

## How do I configure email / Slack / Discord / webhook for notifications?

1. **Settings → Notifications** tab.
2. Pick the channel section (Email SMTP, Slack, Teams, Discord, Webhook).
3. Enter the channel-specific config (SMTP host/port/from for email; webhook URL for Slack/Discord/generic).
4. Click **Test** to verify.
5. **Save**.

Then any alert rule pointing at that channel will use the configured destination.

## How do I design a report?

1. **Insights → Reports** → **+ New report**, or pick a template under **Start from**.
2. **What goes in**: add sections (Run summary, Runs over time, Failures, Successful pipelines, Slowest pipelines, How runs were started, Steps that fail most, Usage, Busiest pipelines, Storage, AI use, Environment, What's in the workspace, New builds, Schedules, Alerts sent, A table you design, A note) and put them in order.
3. **Narrow it**: period, projects, pipelines, and whether to count all runs or only automatic ones. Community has one environment, Development.
4. Name it and **Save report**. The preview shows real numbers while you work.

"New builds" means new pipelines, new saved versions (not auto-saves), and anything published or deployed.

## How do I send a report on a schedule or to my team?

1. Open the report → **Edit** → **Schedule and share**.
2. Add email addresses. Optionally post the headlines to Slack or Teams (a webhook address, or empty to use the one in Settings → Notifications), or send the full report to a webhook.
3. Tick **Send this report automatically**: daily, chosen days of the week, or a day of the month from 1 to 28, at a time in the report's time zone. **Only when runs failed** skips quiet periods.
4. **Save report**.

It goes through the same scheduler as pipeline schedules and the same mail server as alerts. If the server is off at the send time the report goes out when the server is next running (up to 12 hours late for daily, 3 days for weekly, 7 days for monthly). On the report, **Sent history** shows every send and why any failed. A failed scheduled send also puts a notification in the bell of whoever made the report.

Making, changing and sending a report needs at least the Developer role.

## How do I see what failed today / recent failures?

**Two paths**:
- **Chat fast lane**: type `what failed today` in Flow Assistant — instant answer, no LLM round-trip.
- **UI**: Executions page → filter **Status = error** → sort by Started At desc.

Each failed row shows `error_message`, `peak_memory_mb`, `cpu_seconds`, and a **Resume from step** button if the failure was mid-pipeline.

## How do I resume a failed pipeline run?

1. Executions page → click the failed run row.
2. **Resume from step X** button appears alongside **Re-run from start**. The "step X" is the first step that didn't complete successfully.
3. Click **Resume from step X**. Revoluzen Flow loads each successful step's Parquet snapshot from `data/checkpoints/<run_id>/<step_id>.parquet` and re-executes from the failure point.

Checkpoints have a 7-day TTL by default — older runs can only be re-run from start.

## How do I back up Revoluzen Flow?

**Manual** (OSS Free):
1. **Settings → Backup**.
2. **+ New backup destination** → pick local filesystem / S3 / Azure / GCS, configure auth via the Credentials page.
3. Click **Create backup now**.

**Automated** (recommended for production):
- Set a host-level cron that tarballs the data volume daily. Example in `docs/product_facts/13_backup_recovery.md`.
- **Always back up `~/.revoluzen-flow/secret.key` separately** — without it, encrypted credentials are unrecoverable.

**Plus** adds scheduled backups + retention policy + Parquet archive in the UI.

## How do I install Revoluzen Flow?

1. Clone the repo: `git clone https://github.com/revoluzen-io/revoluzen-flow`
2. `cd revoluzen-flow`
3. Pick one:
   - **Docker (recommended)**: `docker compose up`
   - **From source — one command**: `pip install -e . && python -m revoluzen_flow open` (starts the backend on a free port + opens your default browser; falls back to a printed URL in WSL/Docker/SSH)
   - **From source — manual**: see `docs/quickstart.md` for the backend (uvicorn) + frontend (vite) startup
4. Docker mode: open `http://127.0.0.1:8001` in a browser. Source mode (`python -m revoluzen_flow open`): your browser opens automatically. On Windows, use `py -m revoluzen_flow open` to avoid depending on the generated `revoluzen.exe` shortcut being on `PATH`.
5. First-run wizard sets the admin password and creates the master encryption key at `~/.revoluzen-flow/secret.key`.

Backend binds to `127.0.0.1` (loopback) by default — the API is **invisible to your LAN**, so coworkers / hotel WiFi / conference networks cannot reach it. If you need to reach your own install from another machine (a home server or a VM), set `REVOLUZEN_FLOW_ALLOW_LAN=1` or pass `--host 0.0.0.0`. The free edition is one account per install; shared team installs are Revoluzen Flow Enterprise. See [`install/security-hardening.md`](../install/security-hardening.md).

## How do I upgrade Revoluzen Flow?

1. `git pull` to get the latest tag.
2. Read `changelog.md`, especially the **Tested with** matrix.
3. **Update the pinned image tag** in `docker-compose.yml` (or `.env`): `REVOLUZEN_FLOW_IMAGE_TAG=1.0.0`.
4. `docker compose pull revoluzen-flow && docker compose up -d flow`.
5. Diff `.env.example` for any new variables your config might need.

## How do I switch DEV → PROD?

**OSS Free**: only DEV exists per the legal contract. The env-stripe at the top of the app may show a PROD toggle, but the DEV→PROD promotion workflow is **Revoluzen Flow Enterprise only**.

**Revoluzen Flow Enterprise**:
1. Open the pipeline.
2. **Promote** button in the editor toolbar.
3. **Gate 1**: developer requests promotion. Reviewer is notified.
4. Revoluzen Flow runs the pipeline in **Sandbox** (scratch namespace, real upstream data, no production writes).
5. **Gate 2**: approver reviews the Sandbox output and approves.
6. PROD activation happens automatically after Gate 2.

## How do I change a published pipeline?

A published pipeline is locked. Schedules, endpoints and every other run nobody is watching use its published version, whatever is saved afterwards. Open it in the Editor, change it, and **Save**: that makes a draft beside the published version, and the Pipelines list marks it **Draft changes**. Click **Publish changes** to test the draft on a sample and put it live, or **Discard draft** to go back. Run in the Editor uses the draft; Run on the Pipelines page uses what is live. **Versions** marks which version is **Live**.

## How do I keep a copy of published pipelines in Git?

An admin opens **Settings → Security & Diagnostics → Keep a copy of published pipelines in Git**, enters the repository's https address, a branch and an access token that can write to it, and turns it on. Each publish then makes a commit there, with who published it as the author and the note from the Publish dialog as the reason. Each pipeline has a folder holding `pipeline.json`, `depends-on.json` and `README.md`. Passwords, keys and tokens are never written. If Git cannot be reached the publish still happens and Flow tries again; the pipeline's page shows how its copy went. To put a pipeline back, import its `pipeline.json` on the Pipelines page. The `git` program has to be installed on the server.

## Why can't I delete this connection, credential, table or file?

Something published is using it. Flow refuses to delete a connection, credential, managed table, uploaded file, saved connector or pipeline while the live version of a published pipeline uses it, and the message names the pipelines. Publish a version that no longer uses it, or unpublish those pipelines, then delete it.

## How do I delete a pipeline?

A published pipeline has to be unpublished first: row → **⋯** menu → **Unpublish**. That puts it back to draft and pauses its schedules.

Pipelines page → row → **⋯** menu → **Delete**. The pipeline moves to the **Bin** (a tab on the same page) with all of its saved versions; its schedules are removed and its cached step output is cleared; its past runs stay in Executions. It stays in the Bin for **30 days** (`REVOLUZEN_FLOW_BIN_RETENTION_DAYS`; `0` = never removed automatically), then a daily job removes it for good.

In the Bin, **Restore** brings it back as a **draft** (never published), with its schedules back but **paused**; **Delete forever** removes it at once and cannot be undone; admins also get **Empty Bin**. Restore and Delete forever need the Developer role or above. The API can skip the Bin with `DELETE /api/workflows/{id}?permanent=true`; the app cannot.

To take a pipeline out of use without deleting it, choose **Archive** in the same dialog instead: it moves to the **Archived** tab, where **Restore** brings it back as a draft, and it is never removed automatically.

## How do I create a project or a folder?

Pipelines page → the project panel on the left (on a narrow screen, the **Projects** button above the list opens it). **New** at the top of the panel creates a project; creating one takes an admin. A project's **⋯** menu → **New folder** adds a folder inside it; folders are one level deep. The same menu edits, exports, pins or archives the project, and archived projects are listed under **Archived projects** at the bottom of the panel, with **Restore**. To put a pipeline in a project or folder, use **Move** on its row. A pipeline started with **New Pipeline** while a project or folder is picked in the panel is saved there.

## How do I work on several pipelines at once?

To look at several, click them in the Pipelines list one after another: each opens in a tab of its own on that page, in full (preview, last run and actions), next to the **Home** tab that holds the list. To build several, open each in the Editor (**Edit** on its row, or **Edit in Editor**): the Editor has its own tabs, above the canvas and beside the Nodes panel, holding only the pipelines being built there. Each editor tab keeps its canvas, test results and unsaved edits; a run keeps going when you switch tabs, and its results land in its own tab; a dot marks unsaved changes, and closing such a tab asks whether to save or discard them. Up to ten tabs in each place. **Open**, at the right end of either set of tabs, picks another saved pipeline; at the right end of the editor tabs, **New Pipeline** opens an empty canvas in a tab of its own, without leaving the Editor. After a reload, the saved pipelines you had open come back as tabs (for the same user, in the same workspace); unsaved edits do not, and the browser asks before you leave with any.

## How do I delete a folder?

Pipelines page → the project panel on the left → the folder's **⋯** menu → **Delete folder**. The dialog says how many pipelines are inside. An empty folder is deleted at once. If it holds pipelines, they are moved to the **Bin** (see the answer above) and the folder is removed; restore them from the Bin and they come back in the project's top level, outside any folder. The folder itself cannot be restored. If a pipeline in the folder is **published**, the app names it and nothing is deleted: a published pipeline cannot be deleted, so revoke it first (Pipelines page → its row → **⋯** → **Revoke**) or move it out of the folder, then delete the folder. Deleting a folder takes the Developer role or above, like deleting a pipeline. Folders are one level deep in this edition: a folder cannot sit inside another.

## How do I share a pipeline with a teammate?

**OSS Free is single-user.** No sharing model exists.

**Revoluzen Flow Enterprise** adds workspace-scoped sharing — every workspace member sees every pipeline; permissions follow the workspace RBAC roles (Super Admin / Workspace Admin / Data Engineer / Analyst / Viewer).

## How do I see what the Flow Assistant can do?

Type `help` or `what can you do` in the chat — instant answer, no LLM round-trip. Lists the fast-lane intents and explains when the agent will use the LLM (analytical questions: "why did X fail", "compare A and B").

## How do I cancel a slow chat response?

Flow Assistant dock shows a **red Stop button** while a turn is in flight (replaces the Send button). Click it to abort. Any partial text already streamed in is preserved with a `_Stopped by user._` marker.

## How do I reindex the AI's product knowledge?

You only need this after editing `docs/product_facts/*.md`:
- **UI**: Settings → Security → **AI product knowledge** card → **Reindex now** button (admin only).
- **API**: `POST /api/ai/product-knowledge/reindex` with an admin token.
- **Or** restart the backend — the indexer runs at startup.

## How do I view audit logs?

**OSS Free**: there is no audit-log page. Changes to a pipeline are in its **Version history** (Pipelines → the pipeline's **⋯** menu → Version history). Deletions and other destructive actions are logged by the backend as `AUDIT:` lines at INFO level, which the default server setup does not print. Insights → **Activity** lists what the AI did (each AI request), not audit events; pipeline runs are on **Executions**.

**Revoluzen Flow Enterprise**: an audit-log explorer with retention policy and sigstore-signed export at `POST /api/plus/audit/export`.

## How do I set credentials encryption / which algorithm?

You don't configure it — it's always-on. **Fernet (AES-128-CBC + HMAC-SHA256)**, master key at `~/.revoluzen-flow/secret.key`.

The two platforms protect that file differently, and the difference is deliberate:

- **POSIX** — chmod 600, fail-closed. Revoluzen Flow **refuses to start** if the key is group- or world-readable. The app owns the file it created, so `chmod 600` essentially cannot fail; refusing is safe.
- **Windows** — the NTFS ACL is restricted to SYSTEM, Administrators and the owner, both at creation and when an existing key is loaded. It **repairs rather than refuses**: the app may legitimately lack the right to rewrite a DACL (a service account that is not the owner, a locked-down share), and refusing there would turn a hardening improvement into an outage for installs that work today. If the repair does not take, startup continues, an error is logged, and Settings → Security & Diagnostics shows **Master key permissions: Failed** with a **Fix this** button and the exact `icacls` command.

To rotate the master key, see `docs/product_facts/13_backup_recovery.md` — it requires re-saving every credential after rotation.

## How do I migrate from a pre-1.0 OSS install (plaintext credentials)?

```bash
python -m revoluzen_flow.security.migrate_existing
```

This walks every row in `credentials`, `connections`, `user_ai_config`, `workspace_ai_config` and re-encrypts. Idempotent. Takes a JSONL backup snapshot first under `data/migration_backups/`. Passwords and keys typed straight into a connection's settings, a pipeline step or a secret parameter's default are also encrypted automatically at server start, so the script is not needed for those.

`--dry-run` to report without writing. Read `backend/revoluzen_flow/security/migrate_existing.py` for the full safety contract.

## How do I write my own connector?

1. Create a manifest under `backend/revoluzen_flow/connectors/manifests/<your_connector>.v2.json` following the F0.1 schema.
2. Run the validator: `python -m revoluzen_flow.connectors.certify <your_connector>` to see your depth score (0-5). The goal is 5 for production-grade.
3. The agent picks up the new manifest at next backend restart (or after `POST /api/saas/manifests/reload`).

OSS connectors stay OSS — Revoluzen' commercial connectors are separately maintained and not affected by community contributions.

## How do I disable telemetry?

**It's already off by default in OSS.** No action needed.

To verify: `GET /api/trust/posture` — the `sovereignty.telemetry_currently_enabled` field shows the live state. Settings → Security → Privacy lets an operator opt in (informational only — the sender is not active).
