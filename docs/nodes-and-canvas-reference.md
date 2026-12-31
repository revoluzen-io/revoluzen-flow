# Steps and canvas in detail

This is a structural reference, not a tutorial. Each node entry covers:
- **StepType** — the canonical identifier used by the store/IR/registry
- **Category + Arity** — palette section + how many upstream inputs it accepts
- **What it does** — derived from the actual `execute()` method
- **Fields** — every parameter, sourced from `param_schema` / hardcoded ConfigPanel

The canvas section covers the editor architecture: ReactFlow integration, the workflow store, the four execution paths, validation, schema propagation.

---

## Quick reference — all node types

| Category | StepType | Display name | Arity | One-line |
|---|---|---|---|---|
| **Data Movement / Source** | `csv_source` | CSV Source | 0 | DuckDB `read_csv` of a local file |
| | `json_source` | JSON Source | 0 | DuckDB `read_json`; supports records/lines/auto |
| | `parquet_source` | Parquet Source | 0 | DuckDB `read_parquet`, glob-friendly |
| | `excel_source` | Excel Source | 0 | openpyxl with sheet/header/skip-row control |
| | `xml_source` | XML Source | 0 | Element-tag → rows with attributes as columns |
| | `db_source` | Database Source | 0 | SQL or table-pick against saved DB connection |
| | `api_source` | API Source | 0 | REST GET with pagination + retries |
| | `s3_source` | S3 / MinIO Source | 0 | boto3 download → format-aware read |
| | `kafka_source` | Kafka Source | 0 | Consume N messages from topic |
| | `ftp_source` | FTP Source | 0 | FTP/FTPS download → format-aware read |
| | `gsheet_source` | Google Sheets Source | 0 | CSV export URL of a public sheet |
| | `delta_source` | Delta Lake Source | 0 | Time-travel-capable Delta read |
| | `http_request` | HTTP Request | 1 | Outbound call with response capture |
| **Data Movement / Sink** | `csv_sink` | CSV Sink | 1 | DuckDB `COPY ... TO CSV` |
| | `json_sink` | JSON Sink | 1 | array or newline-delimited |
| | `excel_sink` | Excel Sink | 1 | openpyxl with header freeze + auto-width |
| | `parquet_sink` | Parquet Sink | 1 | DuckDB `COPY ... TO PARQUET` |
| | `db_sink` | Database Sink | 1 | INSERT / overwrite / upsert |
| | `s3_sink` | S3 / MinIO Sink | 1 | Stage local → upload via boto3 |
| | `kafka_sink` | Kafka Sink | 1 | One message per row, batched |
| | `api_sink` | API Sink | 1 | POST/PUT/PATCH bulk or per-row |
| | `email_sink` | Email Sink | 1 | SMTP with attached file |
| | `delta_sink` | Delta Lake Sink | 1 | Append/overwrite Delta table |
| | `warehouse_sink` | Warehouse Sink | 1 | Snowflake/BigQuery/Redshift |
| | `file_sink` | File Sink | 1 | Auto-detect from extension |
| **Transform** | `filter` | Filter | 1 | WHERE clause (rules or expression) |
| | `transform` | Transform | 1 | Arbitrary SELECT against `source_table` |
| | `aggregate` | Aggregate | 1 | GROUP BY + N aggregates |
| | `deduplicate` | Deduplicate | 1 | Drop duplicates by key |
| | `flatten_explode` | Flatten / Explode | 1 | Expand struct or unnest array |
| | `materialize` | Materialize | 1 | Cache intermediate to temp table |
| | `sort` | Sort | 1 | ORDER BY one or more columns |
| | `rename` | Rename Columns | 1 | Column-name remap |
| | `typecast` | Type Cast | 1 | Per-column CAST |
| | `derived_column` | Derived Column | 1 | SELECT *, expr AS name |
| | `pivot` | Pivot | 1 | DuckDB PIVOT |
| | `unpivot` | Unpivot | 1 | DuckDB UNPIVOT |
| | `window` | Window | 1 | PARTITION BY + window functions |
| | `sample` | Sample | 1 | LIMIT or USING SAMPLE |
| | `validate` | Validate | 1 | Adds `is_valid` boolean |
| | `conditional_split` | Conditional Split | 1 | Route rows via `_split_output` label |
| | `data_quality` | Data Quality | 1 | drop/fail/tag/split on rule violations |
| | `upsert` | Upsert | 1 | Idempotent merge by key |
| | `schema_mapper` | Schema Mapper | 1 | Map + cast for manifest-driven sinks |
| | `data_wrangler` | Data Wrangler | 1 | 6-op chain (filter/select/rename/cast/derive/group_by) in one tile |
| | `retry_handler` | Retry / Error | 1 | Wraps upstream with retry/backoff |
| **Combine** (multi-input) | `join` | Join | 2 | INNER/LEFT/RIGHT/FULL/SEMI/ANTI/CROSS |
| | `lookup` | Lookup | 2 | LEFT JOIN enrichment |
| | `union` | Union | N≥2 | UNION ALL or UNION DISTINCT |
| | `scd2` | Slowly-Changing Dimension Type 2 | 1–2 | Versioned history with effective/expiration dates |
| **Control Flow** | `if_condition` | If Condition | 1 | Pass through rows where condition TRUE |
| | `switch_case` | Switch Case | 1 | Route by column value matching cases |
| | `foreach_loop` | ForEach Loop | 1 | Batch input and process per batch |
| | `until_loop` | Until Loop | 1 | Repeat until condition true (max 1000 iters) |
| | `wait_delay` | Wait / Delay | 1 | Sleep N seconds, pass through |
| | `set_variable` | Set Variable | 1 | Add columns = pipeline vars |
| | `execute_pipeline` | Execute Pipeline | 1 | Call another saved workflow |
| | `append_variable` | Append Variable | 0–1 | Push to array variable on ctx.vars |
| | `filter_array` | Filter Array | 0–1 | Predicate filter on array variable |
| | `validation` | Wait for File | 0–1 | Poll path until exists / non-empty |
| | `fail` | Fail | 0–1 | Stop pipeline with custom error |
| **Action** | `code_script` | Code Script | 1 | Sandboxed Python on pandas DataFrame |
| | `send_email` | Send Email | 1 | SMTP with HTML / per-row / CC/BCC |
| | `slack_notify` | Slack Notify | 1 | Webhook message with `{column}` placeholders |
| | `copy_data` | Copy Data | 0–1 | DB→DB or upstream→DB with mapping + staging |
| | `delete_data` | Delete Data | 1 | Drop rows that match a condition (changes the data passing through only; use File System to delete files) |
| | `get_metadata` | Get Metadata | 1 | Per-column stats (null %, distinct, min/max) |
| | `file_system` | File System | 0–1 | Local copy/move/rename/delete |
| | `execute_sql_task` | Execute SQL | 0–1 | DDL/DML against a DB connection |
| **AI / Semantic** | `embedder` | Embedder | 1 | Text → vector (hash/openai/cohere/sentence_transformers) |
| | `llm_guardrail` | LLM Guardrail | 1 | PII / prompt-injection / profanity detection |
| | `semantic_router` | Semantic Router | 1 | Classify into N labels via cosine similarity |

Arity is enforced at edge-drop time by `frontend/src/utils/nodeArity.ts`. MULTI_INPUT_NODES = `{join, union, scd2}`; everything else is single-input by default; sources/triggers are zero-input.

---

# Part 1 — Canvas architecture

## 1.1 Tech stack

- **ReactFlow** (`@xyflow/react` v12+) — node/edge rendering, pan/zoom, selection, connection validation, smooth-step edges, minimap, viewport persistence
- **Zustand** — single store at `frontend/src/stores/workflowStore.ts`; canvas nodes, edges, execution state, schema cache all live here
- **React 18** — concurrent rendering; portals used for context menus, dialogs, and the ConfigPanel modal
- **DuckDB** (backend) — every transform's `execute()` returns a `DuckDBPyRelation`; the engine fuses subqueries across the DAG

ReactFlow config in `Canvas.tsx`:
- `fitViewOptions: { padding: 0.15, minZoom: 0.25, maxZoom: 1.5, duration: 300 }`
- `defaultEdgeOptions` — animated, indigo (`#6366f1`), `strokeWidth: 2`, arrow marker
- `snapToGrid: [20, 20]` (toggleable via Settings → General)
- `selectionMode: Partial` (drag-select captures any node the box touches)

## 1.2 Layout

```
┌──────────────────────────────────────────────────────────────────┐
│ Toolbar (78px)  Project | Pipeline Name | Save | Run | Publish   │
├────────┬──────────────────────────────────────────┬──────────────┤
│ Modules│  Canvas (flex-1)                          │ Flow Assistant      │
│ Palette│   ReactFlow + minimap + footer toolbar    │ (chat panel) │
│ (CSS   │                                           │              │
│ var    │                                           │ CSS var      │
│ width) │                                           │ width        │
├────────┴──────────────────────────────────────────┴──────────────┤
│ PreviewPanel (240px) — INPUT | OUTPUT | SCHEMA | JSON tabs       │
└──────────────────────────────────────────────────────────────────┘
```

Panel widths are published as CSS vars (`--revoluzen-flow-nodes-panel-width`, `--revoluzen-flow-chat-panel-width`) so overlays (ConfigPanel backdrop) reflow with them. A `ResizeObserver` on the canvas wrapper recomputes `rfInstance.fitView()` debounced via `requestAnimationFrame`.

## 1.3 Node model — one renderer for all node types

Every canvas node renders through `frontend/src/components/nodes/RevoluzenFlowNode.tsx`. The node receives `data` with:

- `stepType` — the logical kind (`filter`, `aggregate`, `data_wrangler`, ...)
- `label` — user-renamed name (defaults to display name)
- `params` — config object the node's `execute()` reads
- `color` — gradient fill from `NODE_COLORS` map (workflowStore)
- `category` — palette grouping only; not used for topology
- `status` — `pending` / `running` / `success` / `error` (driven by `useExecutionWS`)

Sub-components:
- `NodeIcon` resolves the SVG glyph + gradient per stepType (60+ mini-icons hardcoded; fallback is a generic rect with lines)
- Status badge: animated amber spinner while running; green check on success; red X on error
- Error pills: when `validationErrors[nodeId]` is populated, red truncated messages render beneath the header

Handles:
- Left target (`Position.Left`) — single input
- Right source (`Position.Right`) — single output, colored to match node gradient
- Top target (`id="input-2"`) — appears on multi-input nodes (join/union/scd2) for the second input

## 1.4 Edge model

Edges render via `CustomEdge.tsx` with ReactFlow's `SmoothStepPath` (borderRadius 16).

Each edge carries a `data.condition` cycling through:
- `success` (indigo, "On Success") — only if upstream succeeded. The default; saved without a condition
- `failure` (red, "On Failure") — only if upstream errored; the step gets one row about the error
- `always` (teal, "Always") — either way

The rules a run follows are in `backend/revoluzen_flow/engine/link_conditions.py`. Older files hold `completion`, which means `success`.

Click the condition label (rendered at edge midpoint via `EdgeLabelRenderer`) to cycle. Blocked edges (source deactivated or blocked by ancestor) drop to 55% opacity, animation disabled, label "Blocked".

When the source step has completed, the edge also shows a `"N rows"` badge above the condition label — live cardinality feedback.

A small delete button (X circle at midpoint) removes the edge.

## 1.5 Connection validation

`isValidConnection` fires on every pointer move during a drag and at drop. It calls `arityFor(targetStepType)` from `utils/nodeArity.ts`:

```ts
MULTI_INPUT_NODES = new Set(['join', 'union', 'scd2']);
NO_INPUT_NODES    = new Set(['source', 'csv_source', 'db_source', ...all sources]);
arityFor(t) => MULTI_INPUT_NODES.has(t) ? 'many'
             : NO_INPUT_NODES.has(t) ? 'none'
             : 'one';
```

- `'many'` — accept any number of inputs
- `'none'` — reject all inputs (source / trigger)
- `'one'` — reject if another edge already targets this node

When a drop is rejected, `onConnectEnd` reads `blockedReasonRef` and fires a toast explaining why.

`utils/validateWorkflow.ts` re-runs the same arity check at Save/Deploy/Run time for workflows loaded from JSON or scripted via the API.

## 1.6 Workflow store (Zustand)

Single source of truth at `stores/workflowStore.ts`. Key slices:

**Canvas**
- `nodes: Node[]`, `edges: Edge[]`, `onNodesChange`, `onEdgesChange`, `onConnect`

**Workflow metadata**
- `workflowId: string | null` (null = unsaved)
- `workflowName: string` ("Untitled Pipeline" placeholder)
- `projectId: string | null`, `status`, `version`, `parameters: WorkflowParameter[]`

**Execution + results**
- `stepResults: Record<string, StepResult>` — `{step_id, status, row_count, columns, sample_data, schema_info, error, duration_ms}` per step
- `isRunning`

**Schema cache**
- `stepSchemas: Record<string, StepSchemaResponse>` — column lists per step
- `schemaVersion: number` — monotonic; bumped on any IR change to invalidate the cache
- `bumpSchemaVersion()`, `setStepSchema()`, `clearStepSchemas()`

**Wrangler preview**
- `wranglerPreview: Record<string, WranglerPreviewEntry>` — per-wrangler-node live preview, populated by `DataWranglerConfig` and consumed by `PreviewPanel` for the Step ▾ selector
- `setWranglerPreview(nodeId, entry|null)`, `setWranglerSelectedStep(nodeId, index)`

**Validation + dirty**
- `validationErrors: Record<string, string[]>`
- `isDirty: boolean`

**Deactivation chain**
- `isNodeDeactivated(nodeId)` reads `node.data.params._settings.deactivated`
- `isNodeBlockedByUpstream(nodeId)` checks if any ancestor is deactivated

**Undo/redo**
- `undoStack`, `redoStack` — snapshots of `{nodes, edges}`
- `pushUndoState()` called before every mutation; `undo()`, `redo()`, `canUndo()`, `canRedo()`

## 1.7 "No silent pipeline create" rule

`ensureWorkflow(opts?: { allowCreate?: boolean })`:
- Default (`allowCreate: false`) — updates the existing row if `workflowId` is set; otherwise returns `null` (does NOT create)
- `allowCreate: true` — creates a new row only if `workflowName` is non-placeholder; defense-in-depth guard rejects "Untitled Pipeline" silently and returns null

Every caller that may create a workflow row goes through `requireNamedWorkflow()` first, which runs the name-prompt + dup-check loop. Four call sites today: Toolbar Save (`Ctrl+S`), SaveDialog, ConfigPanel Test Node, Canvas Sample button. Autosave never creates.

## 1.8 Execution paths

**Run All** (Toolbar) — full validation → POST `/api/workflows/{id}/run` → WebSocket streams `step_started` / `step_completed` / `step_error` / `workflow_completed` events into `stepStates`.

**Test Node** (ConfigPanel button) — `requireNamedWorkflow()` → `ensureWorkflow({allowCreate:true})` → `runStep(nodeId)` → POST `/api/workflows/{id}/steps/{stepId}/run`. Runs the node + the minimum upstream chain needed to feed it.

**Sample** (Canvas footer) — validation → `requireNamedWorkflow()` → `ensureWorkflow({allowCreate:true})` → `runWorkflow(false)` with `safety_mode='sample'`. The backend caps source rows AND skips every side-effect node, so no sink writes; see §A6.

**Resume from here** (right-click context menu) — cache-aware rerun; reuses upstream `stepResults` if their params are unchanged.

WebSocket lifecycle: `useExecutionWS(workflowId)` opens `/ws/execution/{wfId}?token=...&workspace_id=...` on the address the app was loaded from (the dev server proxies `/ws`), pings every 25 s, parses incoming events, applies `.revoluzen-flow-executing` CSS class to running nodes, animates edges from completed → running steps, and clears the step states 4 s after `workflow_completed`. The server refuses a socket for a pipeline outside the socket's workspace ("Workflow not found", close code 1008).

## 1.9 PreviewPanel (bottom 240px)

Four tabs:
- **INPUT** — selected node's upstream result. Multi-input nodes (join/union/scd2) get a dropdown to pick which ancestor to inspect.
- **OUTPUT** — selected node's `sample_data` as a scrollable table.
- **SCHEMA** — column list with types and nullability from `schema_info`.
- **JSON** — raw `StepResult` dump (timing, error details).

**Wrangler Step ▾ selector**: when the selected node is `data_wrangler` AND `wranglerPreview[nodeId]` is set, a `<select>` appears in the header listing all sub-steps. Selecting one calls `setWranglerSelectedStep(nodeId, index)`. The panel then synthesizes a `StepResult` from that sub-step via `wranglerStepToResult()` so the existing OUTPUT/SCHEMA/JSON paths render it unchanged.

## 1.10 ConfigPanel mount + full-bleed

Clicking a node calls `setSelectedNode(nodeId)`, which triggers the ConfigPanel modal. Behavior:

- Centered modal, top 145px / bottom 240px (stops above PreviewPanel + below Toolbar)
- Backdrop: `bg-slate-900/40 backdrop-blur-sm`; clicking it closes
- Left/right inset tracks `--revoluzen-flow-nodes-panel-width` / `--revoluzen-flow-chat-panel-width` so the modal doesn't overlap the side panels
- **Full-bleed mode** (`fullBleed = stepType === 'data_wrangler'`): the modal extends edge-to-edge, side panels are hidden, the wrangler workspace owns the whole pane

Every node has a `Parameters | Settings` tab bar:
- **Parameters** — type-specific config (renders via hardcoded component if listed in `HARDCODED_CONFIGS`, otherwise via `DynamicConfig` reading `param_schema` from the backend node-types registry)
- **Settings** — execution policy common to every node:
  - Execute Once
  - Retry On Fail (with max retries, retry delay, retry strategy: fixed/linear/exponential)
  - On Error (stop / continue / continue using error output)
  - Timeout (seconds; default 300)
  - Always Output Data
  - Notes (textarea)
  - Display Note in Flow (renders the note beneath the node on canvas)
  - Node version stamp

## 1.11 Validation

`validateWorkflow.ts` runs on Save, Deploy, Run, Test Node. Checks:

1. Empty pipeline — must have ≥ 1 activity node
2. Required-fields-per-stepType — sources need `file_path` / `url` / `query`; transforms need `condition` / `expression`; etc.
3. Missing upstream — if a node has incoming edges, sources must exist
4. Connection arity — same rules as `isValidConnection`
5. Cycle detection — DFS to detect loops (DAG enforcement)
6. Undefined parameter refs — `${param.foo}` requires `foo` in `parameters[]`
7. Deactivation shadow — nodes downstream of a deactivated ancestor are marked "will skip" and exempt from required-field checks

Errors land in `store.validationErrors[nodeId]`; RevoluzenFlowNode renders red error pills beneath the node header.

## 1.12 Schema propagation

`useUpstreamSchema(stepId)` is called by every ConfigPanel that needs to show column dropdowns (filter / aggregate / sort / rename / typecast / derived_column / window / etc.).

Flow:
1. Cache lookup: `workflowStore.stepSchemas[stepId]` — return immediately if present
2. Cache miss: build the unsaved IR from canvas state, POST to `/api/workflows/{wfId}/schema-for-step/{stepId}` with the IR in the body
3. Debounced 350ms — rapid edits don't spam the backend
4. Response: `{is_source, self_schema?, inputs?, error?}` — single-input nodes get a flat column list; multi-input get one entry per upstream

Result: column dropdowns reflect **live, post-transformation** column names without requiring Save or Run first. Renames, casts, and derivations propagate downstream as you edit upstream.

## 1.13 Auto-layout

Canvas footer "Auto-Layout" button applies a topological sort + layering pass:
1. Compute in-degrees
2. BFS layering (layer N = longest path from a source)
3. Position: `x = START_X + layer × H_SPACING (300px)`, `y = layer-index × V_SPACING (120px)`

Mimics a left-to-right Gantt-style flow. O(nodes + edges). Doesn't run unless explicitly invoked — manual positioning is preserved.

## 1.14 Keyboard shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+S` / `Cmd+S` | Quick Save (runs `requireNamedWorkflow` + `ensureWorkflow({allowCreate:true})`) |
| `Ctrl+W` / `Cmd+W` | Close editor (prompts if dirty) |
| `Ctrl+Z` / `Cmd+Z` | Undo |
| `Ctrl+Shift+Z` / `Cmd+Shift+Z` | Redo |
| `Ctrl+A` / `Cmd+A` | Select all activity nodes (excluded inside text inputs) |
| `Delete` / `Backspace` | Delete selected (optional confirmation dialog) |
| `F2` | Rename selected node (inline) |
| `Space` | Open ConfigPanel for selected node |
| `D` | Toggle deactivation for right-clicked node |
| `Ctrl+D` | Duplicate right-clicked node |
| `Esc` | Close modal / cancel dialog |

## 1.15 Auto-save

If Settings → General → "Auto-save pipelines" is on, a `useEffect` watches `nodes`, `edges`, `pipelineParameters`, `isDirty`. On change, a 2000ms debounce timer fires `ensureWorkflow()` (no `allowCreate`) — update-only, never create. Skipped while `isRunning` to avoid racing with the executor's pre-run save.

## 1.16 Ghost nodes (AI suggestions)

When a node is added, `useEmbeddedAI.suggestNextNode()` queries `/api/ai/suggest-next`. If a suggestion is returned, a 40%-opacity dashed-border ghost node renders to the right. Click it to accept; click X to dismiss.

Legacy per-format types (csv_source, json_sink, etc.) are remapped to generic equivalents via `hiddenNodeTypes.ts` so ghosts never suggest a hidden type.

---

# Part 2 — Data Movement (Sources)

## csv_source — CSV Source

**Arity:** 0 inputs · **Category:** source · **Description:** Read data from a CSV file.

**Behavior:** DuckDB `read_csv()`. Respects the `full_run` context flag (sample vs full load). File size validated against `guardrails.check_file_size()`.

**Fields:**
- `file_path` (text, required) — path; resolved relative to `data_dir` if not absolute
- `delimiter` (select, default `,`) — `,` `;` `\t` `|`
- `header` (boolean, default true) — first row is column names
- Frontend bonus: file picker shows uploaded files with sizes; encoding select (utf-8 / utf-16 / latin-1 / ascii); skip-rows number

## json_source — JSON Source

**Arity:** 0 · **Category:** source · **Description:** Read data from a JSON file.

**Behavior:** DuckDB `read_json()`; auto-detects array vs newline-delimited. Falls back to manual parsing for deep nesting.

**Fields:**
- `file_path` (text, required)
- `format` (select, default `auto`) — `auto` / `records` (JSON array) / `lines` (NDJSON)
- `records_path` (text, optional) — dot path to the array (e.g., `data.items`)
- Frontend bonus: JSONPath helper, encoding select

## parquet_source — Parquet Source

**Arity:** 0 · **Category:** source · **Description:** Read data from a Parquet file.

**Behavior:** DuckDB `read_parquet()`; supports glob patterns (`data/*.parquet`). Optional column projection.

**Fields:**
- `file_path` (text, required) — supports glob
- `columns` (column_list, optional) — empty = all

## excel_source — Excel Source

**Arity:** 0 · **Category:** source · **Description:** Read data from an Excel spreadsheet.

**Behavior:** openpyxl (primary) with DuckDB spatial fallback. Skips fully-empty rows. Converts to relation via VALUES.

**Fields:**
- `file_path` (text, required) — .xlsx / .xls
- `sheet_name` (text, optional) — empty = first sheet
- `header_row` (number, default 1) — 1-based
- `skip_rows` (number, default 0)
- Frontend bonus: data-range text input (e.g., `A1:Z100`)

## xml_source — XML Source

**Arity:** 0 · **Category:** source · **Description:** Read data from an XML file.

**Behavior:** Parses XML, extracts elements matching `row_tag`. Element attributes become columns. Strips namespace prefixes.

**Fields:**
- `file_path` (text, required)
- `row_tag` (text, optional) — empty = root's children
- `encoding` (select, default `utf-8`)
- Frontend bonus: XPath text input

## db_source — Database Source

**Arity:** 0 · **Category:** source · **Description:** Read data from a database — pick a table or write your own SQL.

**Behavior:** Executes against saved connections (PostgreSQL, MySQL, MSSQL, SQLite) or in-memory DuckDB. Two modes: `query` (raw SQL) and `table` (auto-generated SELECT). Dialect-aware LIMIT/TOP for dev samples. Supports incremental loads via watermark column. Connection pooling for Postgres/MySQL/MSSQL.

**Fields:**
- `connection_id` (connection-picker, optional) — empty = DuckDB in-memory
- `source_mode` / `mode` (select, default `query`) — `query` / `table` (frontend also exposes `procedure`)
- `query` (sql) — shown when `mode=query`; required
- `schema` (text, optional) — shown when `mode=table`; catalog datalist
- `table` (text, required) — shown when `mode=table`; catalog datalist
- `columns` (text, optional) — shown when `mode=table`; empty = `*`
- `where` (text, optional) — shown when `mode=table`
- `order_by` (text, optional)
- `procedure` (text, required for procedure mode)
- `arguments_json` (textarea, optional) — JSON array of procedure args
- `watermark_column` (text, tab Incremental) — for incremental load
- `watermark_value` (text, tab Incremental) — last watermark
- `sample_rows` (number, default 1000, tab Settings) — dev cap (0 = no limit, ignored in Full Run)

## api_source — API Source

**Arity:** 0 · **Category:** source · **Description:** Read data from a REST API endpoint.

**Behavior:** GET against HTTP endpoints. Pagination strategies: none / offset / page / cursor / link (the form's `page_number`, `offset_limit` and `link_header` mean the same; `link` also reads a `Link: <…>; rel="next"` header and never follows a next page to another site). Auto-detects JSON response shape (looks for `data` / `results` / `items` keys); an XML reply becomes rows at `row_path`. A web page, a file or plain text is an error that says what came back. Signs in the way the saved connection says, with all seven sign-in types of the REST connection form (`connections/http_auth.py`) and its Verify SSL setting. Retries on 429/5xx with exponential backoff.

**Fields:**
- `connection_id` (connection-picker, optional)
- `url` (text, optional) — direct URL alternative
- `path` (text, optional) — appended to connection's base_url
- `headers` (key-value list, optional)
- `data_key` (text, optional) — JSON key containing the array
- `row_path` (text, optional) — XML only: the element that is one row, e.g. `//order`; empty finds the repeating one
- `file_path` (text, optional) — local JSON for testing
- `pagination` (select, default `none`) — `none` / `offset` / `page` / `cursor` / `link`
- `max_pages` (number, default 100)
- `page_size` (number, default 100, shown for offset/page)
- `offset_param` / `page_param` / `cursor_field` / `cursor_param` (text, conditional)
- `max_retries` (number, default 3, tab Reliability)
- `retry_delay` (number, default 1, tab Reliability)
- `timeout` (number, default 30, tab Reliability)
- Frontend bonus: auth type (none/bearer/basic/api_key) with conditional credential fields

## s3_source — S3 / MinIO Source

**Arity:** 0 · **Category:** source · **Description:** Read data from S3 or MinIO object storage.

**Behavior:** boto3 download to temp → format handler. Falls back to unsigned HTTP for public buckets (one file only). Format detected from key extension. With `operation` = `read_folder`, every matching file directly in the folder becomes one table, columns matched by name; a sample run stops after enough rows.

**Fields:**
- `connection_id` (connection-picker, optional)
- `operation` (select, default `read_file`) — `read_file` / `read_folder`
- `bucket` (text, required) — a saved connection's bucket wins over this one
- `key` (text, required) — with `read_folder`, the folder; `/` for the top of the bucket
- `file_pattern` (text, default `*`) — with `read_folder`, which file names to read
- `endpoint` (text, optional) — required for MinIO; empty for AWS. The form saves `endpoint_url`
- `access_key` (text, optional) — the form saves `access_key_id`
- `secret_key` (password, optional) — the form saves `secret_access_key`
- `region` (text, default `us-east-1`)
- `format` (select, default `auto`) — `auto` / `csv` / `tsv` / `json` / `jsonl` / `parquet` / `avro` / `orc` / `excel` / `xml`. The form saves `file_format`

Without a saved connection, both names of the endpoint and keys are read. With one, the form's names are ignored.

## kafka_source — Kafka Source

**Arity:** 0 · **Category:** source · **Description:** Read messages from a Kafka topic.

**Behavior:** Reads up to `max_messages` within `timeout_seconds`. Tries `confluent_kafka` then falls back to `kafka-python`. With confluent-kafka a run stops as soon as every partition is caught up; with kafka-python, after `timeout_seconds` with no new message. A message that is a JSON object becomes a row with its fields as columns; any other message goes into a `value` column as text. Adds `_kafka_offset` / `_kafka_partition` / `_kafka_topic` columns. A message with no value (a delete marker) gives no row.

**Connection and sign-in:** a Kafka step uses a saved Kafka connection, which the validators require: its `brokers` (older connections: `bootstrap_servers`) and its sign-in. With `SASL_PLAINTEXT` or `SASL_SSL`, the connection's SASL mechanism (`PLAIN`, `SCRAM-SHA-256` or `SCRAM-SHA-512`), username and password reach the Kafka client; with `PLAINTEXT` or `SSL` no username or password is sent. `SSL` and `SASL_SSL` also use the connection's certificates (next paragraph). One helper, `connections/kafka_settings.py`, turns the connection into each client library's settings for the Kafka Source, the Kafka Sink, Test connection and topic browsing. A sign-in that cannot work (SASL with no mechanism, no username or no password) stops the run before Kafka is contacted. The password never appears in a message or a log line. A step created through the API with no connection still uses its own `bootstrap_servers`, `security_protocol`, `sasl_mechanism`, `sasl_username` and `sasl_password`; the form no longer offers them.

**Certificates:** with `SSL` or `SASL_SSL`, a Kafka connection can hold certificates, pasted as PEM text, so there is no file to copy to the Flow server.
- **CA Certificate** (`ssl_ca_pem`): the certificate of the authority that signed the brokers' certificates, for a cluster whose certificates the company signs itself. The brokers' certificates are then checked against it. Left blank, they are checked against the certificates the computer trusts, as before.
- **Client Certificate** (`ssl_certificate_pem`), **Client Private Key** (`ssl_key_pem`) and **Private Key Password** (`ssl_key_password`): for brokers that ask each client for a certificate (mutual TLS). The key may be locked with a password, in PKCS#8 or the older OpenSSL format. A file that holds the certificate and its key together can be pasted whole into Client Certificate.

They reach confluent-kafka as `ssl.ca.pem`, `ssl.certificate.pem`, `ssl.key.pem` and `ssl.key.password`, and kafka-python as an `ssl_context`. kafka-python reads a client key only from a file, so the certificate and key go through a temporary file in which the key is locked with a one-time password; the file is deleted as soon as it is read. Every certificate is read before Kafka is contacted: one that cannot be read, a client certificate with no key, a locked key with no password or a wrong one, or a key that does not belong to its certificate stops the run, and Test connection, with a plain message. The private key and its password are stored encrypted and never sent back to the browser, nor is any setting whose value holds a private key, such as a certificate pasted with its key. Certificates are used only on `SSL` and `SASL_SSL` connections and only from a saved connection; a step with no connection checks the brokers against the computer's certificates.

**Where a run starts:** each run carries on after the last message the previous successful run read. Flow keeps that read position itself, for each pipeline step: for every partition, the offset of the next message to read, stored in `sync_state` next to the incremental-load cursors (`nodes/_kafka_positions.py`). The step joins no consumer group and commits nothing to Kafka. It takes every partition of the topic and starts each at its saved offset, or at the oldest message kept when it has none. So two pipelines reading one topic each get every message, whatever group name they use. Kafka's own tools do not show these positions.

**Where the first run starts:** "First run starts at" (`start_from`). `oldest`, the default, is the oldest message the topic still keeps. `newest` means only messages that arrive after the first run: that run starts where each partition ends at that moment, usually reads nothing, and keeps that place once it succeeds, so the next run carries on from it. The setting matters only for a step's first run and the first run after a Reset; a partition added to the topic later starts at its oldest message. A step saved before this setting existed with Operation = `consume_from_latest`, or Auto Offset Reset = `latest`, starts at the newest message; any other old choice starts at the oldest.

**When the position moves:** only after the whole run succeeds, destinations included. A run that fails or is stopped leaves it where it was, so the next run reads those messages again: after a failure a message can arrive twice, but none is skipped. This matches the incremental Database Source. Sample runs, sandbox runs and Test Node never move it; nor does a run resumed from a failed one, which does not read the topic again. Changing the topic starts again as a first run does, and so does Reset under "Read position" in the step's form, which deletes the step's saved state (`DELETE /api/sync-state/{pipeline}/{step}`; the developer role or above). The form shows the saved offset for each partition. When the broker has deleted the message at a saved offset, the run carries on at the oldest message still kept. Two runs of one pipeline at the same time would both start at the same position and read the same messages; Overlap Detection (Save dialog, Execution tab), on with Skip by default, prevents that.

**Errors:** a topic Kafka does not know, a broker that cannot be reached, a refused sign-in, a broker certificate the connection does not trust, or brokers that ask for a client certificate the connection does not have stops the run with a plain message. With confluent-kafka the message adds what Kafka reported, such as "SASL authentication error" or "certificate verify failed". A topic that is not there and a broker out of reach used to give an empty result and a successful run.

**Fields:**
- `connection_id` (connection-picker, required). The connection's brokers, sign-in, certificates and default consumer group.
- `topic` (text, required)
- `start_from` (select `oldest` / `newest`, default `oldest`). Where the step's first run starts.
- `max_messages` (number, default 100)
- `timeout_seconds` (number, default 10)
- `group_id` (text, optional). The name the step gives Kafka; empty uses the connection's, then `revoluzen_flow-consumer`. It does not decide which messages a run reads.
- Removed from the form on 2026-11-11 because runs never read them: Operation and Auto Offset Reset (an old choice of "latest" now sets where the first run starts, see above), Partition, Starting Offset, Value Deserializer, and the step's own broker and sign-in fields.

## ftp_source — FTP Source

**Arity:** 0 · **Category:** source · **Description:** Read data from an FTP server.

**Behavior:** FTP/FTPS download to temp, then delegates to `S3SourceNode._read_file()` for format-aware parsing.

**Fields:**
- `connection_id` (connection-picker, optional)
- `host` (text, required)
- `port` (number, default 21)
- `username` (text, default `anonymous`)
- `password` (password, optional)
- `remote_path` (text, required)
- `format` (select, default `auto`)
- `use_tls` (boolean, default false) — FTPS explicit TLS

## gsheet_source — Google Sheets Source

**Arity:** 0 · **Category:** source · **Description:** Read data from a public Google Sheet.

**Behavior:** Constructs the CSV export URL from sheet ID + tab GID, downloads, reads with DuckDB. Requires "Anyone with the link" sharing.

**Fields:**
- `sheet_url` (text, optional) — full URL; ID extracted automatically
- `sheet_id` (text, optional) — just the ID
- `gid` (text, default `0`) — tab GID

## delta_source — Delta Lake Source

**Arity:** 0 · **Category:** source · **Description:** Read a Delta Lake table.

**Behavior:** reads through the `deltalake` Python library, so only the table's live rows come back. If that package is not installed, the step stops and reads nothing; it no longer reads every Parquet file in the folder. Time travel uses `version`, or `timestamp` (ISO 8601) when no version is set. `predicate` keeps the rows matching a SQL condition. `storage_options` signs in to a cloud address.

**Fields:**
- `table_path` (text, required) — directory path
- `version` (number, optional) — empty = latest
- `columns` (column_list, optional)

---

# Part 3 — Data Movement (Sinks)

All sinks return the input relation unchanged so downstream preview keeps working.

## csv_sink — CSV Sink

`COPY ... TO CSV` via DuckDB.

**Fields:** `file_path` (text, default `output.csv`), `delimiter` (`,`/`;`/`\t`/`|`, default `,`), `header` (bool, default true), `quote_all` (bool, default false), `encoding`, write mode (`overwrite`/`append`).

## json_sink — JSON Sink

`COPY ... TO JSON` via DuckDB.

**Fields:** `file_path`, `format` (`array` / `lines`, default `array`), `indent` (`0`/`2`/`4`, default 2).

## excel_sink — Excel Sink

openpyxl with bolded header row, auto-sized columns (sampled to 100 rows), optional header freeze.

**Fields:** `file_path`, `sheet_name` (default `Sheet1`), `start_cell` (default `A1`), `freeze_header` (bool, default true), `header` (bool, default true).

## parquet_sink — Parquet Sink

`COPY ... TO PARQUET` via DuckDB. **Fields:** `file_path` (default `output.parquet`).

## db_sink — Database Sink

INSERT into a relational DB via saved connection. Modes: `create` (drop and recreate), `append`, `truncate` (empty the table, then insert), `merge`, `apply_changes`.

**Fields:** `connection_id` (empty = in-memory DuckDB), `schema` (optional), `table` (required), `mode` (default `create`), `merge_on` (key columns, for `merge` and `apply_changes`), `batch_size` (default 5000), `pre_sql` / `post_sql` (optional).

**Pre-SQL and Post-SQL** take one statement each and run around the write, in its transaction: if any part fails, all of it is undone. A statement the database commits by itself, such as `TRUNCATE` or `CREATE TABLE` on MySQL, Snowflake or Oracle, is not undone; use `DELETE` to clear rows. BigQuery, Databricks and ClickHouse commit each statement, so nothing is undone there.

**Warehouse connections** (through the Destination step): Snowflake, Redshift and Oracle offer `append` and `truncate`, which replaces the rows in one transaction. BigQuery, Databricks and ClickHouse offer `append`. Any other mode stops the run before it writes. With no mode saved, the step appends. `schema` picks the schema, or the dataset on BigQuery. Column Mapping applies.

**Older names:** `table_name` is read when `table` is empty, and `write_mode` when `mode` is: `overwrite` and `replace` mean `create`, `upsert` means `merge`, `truncate_load` means `truncate`.

## s3_sink — S3 / MinIO Sink

Stages a temp file, uploads via boto3. Each run replaces the file at `key`; there is no append.

**Fields:** `connection_id`, `bucket` (required), `key` (required), `endpoint`, `access_key`, `secret_key` (the form's names are read too, as in `s3_source`), `region` (default `us-east-1`), `format` (default `parquet`; `csv`, `json`, `jsonl`, `excel` and `xml` too).

## kafka_sink — Kafka Sink

One JSON message per row, sent in batches. Uses the saved Kafka connection's brokers, sign-in and certificates, as the Kafka Source does. With confluent-kafka it first asks Kafka about the topic, so a broker out of reach or a refused sign-in stops the run at once; then it checks each message's delivery report. kafka-python connects when the step starts and checks each message the same way. A message Kafka did not take stops the run with a plain message saying how many were not written; the step used to finish as if every message had gone. With no rows to send, it does not contact Kafka.

**Fields:** `connection_id` (required), `topic` (required), `key_column` (optional — message partitioning key), `compression` (`none` / `gzip` / `snappy` / `lz4` / `zstd`, default `none`; with kafka-python, `snappy`, `lz4` and `zstd` need the python-snappy, lz4 and zstandard packages, and the run names the one missing), `batch_size` (default 500: messages sent before the step waits for Kafka to confirm them). Removed from the form on 2026-11-11 because runs never read them: Value Serializer (messages are always JSON) and the step's own broker and sign-in fields.

## api_sink — API Sink

POST/PUT/PATCH to an endpoint. Lists of rows, or one request per row. Retries on 429/5xx. The step's own sign-in wins over the connection's, and a typed header wins over both.

**Fields:** `connection_id`, `url`, `path`, `method` (default `POST`), `headers`, `auth_type` (`none`/`bearer`/`basic`/`api_key`, default `none`) with `bearer_token`, `username` and `password`, or `api_key_header` (default `X-API-Key`) and `api_key_value`, `batch_mode` (`bulk`/`per_record`), `batch_size` (rows in each request, for `bulk`; default 0 = all rows in one request), `max_retries` (default 3), `retry_delay` (default 1), `timeout` (default 30).

A saved connection signs in as it was set up (Bearer, API key in a header or in the address, Basic, OAuth 2.0 client credentials, custom header), with its Custom Headers and Verify SSL. A step's own sign-in replaces the connection's.

**As a Webhook destination** (`connector_type` `webhook`) the step also reads `content_type` (`application/json`, `application/x-www-form-urlencoded` or `text/plain`), `payload_template` (`{row_count}` and `{data}`, the rows as JSON, are filled in; empty sends the rows) and `secret` (signs each request in the Standard Webhooks format, with `webhook-id`, `webhook-timestamp` and `webhook-signature` headers). It does not read `batch_size` or `auth_type`. With no `url` it uses the connection's address.

## email_sink — Email Sink

Writes the relation to a temp file and emails it via SMTP. Auto-generates body with row count + column list if `body` is empty. `{row_count}` and `{date}` are filled in in the subject and the body.

**Fields:** `connection_id` (required in a pipeline), `smtp_host`, `smtp_port` (default 587; 465 uses TLS from the start), `username`, `password`, `use_tls` (default true), `from_address`, `to_addresses` (list, required), `subject` (default "Revoluzen Flow Pipeline Output"), `body`, `attachment_format` (`csv`/`json`/`xlsx`/`parquet`/`none`, default `csv`). The older names `smtp_user`, `smtp_password`, `body_text` and `attach_format` are still read. A saved SMTP or SendGrid connection gives the mail server, sign-in, STARTTLS and sender, in place of the step's own.

## delta_sink — Delta Lake Sink

Writes a Delta Lake table (Parquet files plus a `_delta_log`) through the `deltalake` package. If that package is not installed, the step stops and writes nothing.

**Fields:**
- `table_path` (required): a folder inside the data folder, or a cloud address such as `s3://bucket/customers`.
- `write_mode`: `overwrite` (default), `append`, or `merge`. `mode` is the older name and is still read.
- `merge_keys`: comma-separated columns that identify a row. `merge_predicate` is an optional condition such as `source.id = target.id`, and wins over `merge_keys`. A merge updates matching rows and adds the rest. On the first run it creates the table.
- `partition_by`: a list or comma-separated text.
- `storage_options`: key and value pairs for a cloud address, stored encrypted.
- `schema_mode`: `overwrite` (default; an overwrite may change the columns) or `merge` (an append or merge may add new columns).

## warehouse_sink — Warehouse Sink

Cloud DW writes (Snowflake / BigQuery / Redshift) via saved connection.

**Fields:** `connection_id`, `table` (required), `schema`, `mode`, `primary_keys` (the key columns for `merge`; `merge_key` is an older name), `pre_sql` / `post_sql` (not with `merge`). `table_name` and `write_mode` in older steps are still read.

| Connection | Modes |
|---|---|
| Snowflake, Redshift | `append`, `truncate`, `merge` |
| BigQuery | `append`, `merge` |
| Oracle | `append`, `truncate` |
| Databricks, ClickHouse | `append` |

Any other mode stops the run before it writes. `append` and `truncate` use the same writer as the Database destination. `merge` needs the warehouse's driver, and on Redshift an S3 staging bucket and an IAM role on the connection ([how to set them](install/database-drivers.md#amazon-redshift-the-staging-bucket)). For `merge` on Snowflake, write the table and schema exactly as stored, usually in capitals. With no connection the rows go to a temporary table that is gone when the run ends.

## file_sink — File Sink

Auto-detects format from file extension; delegates to format-specific handler.

**Fields:** `file_path` (required), `format` (`auto`/`csv`/`json`/`parquet`, default `auto`).

## Cloud-storage sinks (sharepoint / onedrive / gdrive / dropbox / box / adls_gen2 / azure_blob / gcs)

All follow the same pattern: pick a saved connection or fill in inline auth, name the bucket/container/library, give a path/key/file name, pick a format. ADLS Gen2 + Azure Blob + GCS use DuckDB's native extensions (`SECRET` registration); Office-365-flavored sinks (SharePoint/OneDrive/Box/Dropbox) upload via vendor APIs.

---

# Part 4 — Transform

## filter — Filter

**Arity:** 1 · **Behavior:** WHERE clause. Two modes:
- `expression` — raw SQL WHERE (e.g., `amount > 100 AND status = 'active'`)
- `rules` — visual builder with AND/OR combinator; ops: `=` `!=` `>` `<` `>=` `<=` `LIKE` `NOT LIKE` `IN` `NOT IN` `IS NULL` `IS NOT NULL` `BETWEEN` `contains` `not_contains` `starts_with` `ends_with`

**Fields:** `mode` (default `expression`), `condition` (textarea, required for expression), `rules` (rule list), `combinator` (`AND`/`OR`), `rule_groups` + `group_combinator` (advanced).

## transform — Transform

**Arity:** 1 · **Behavior:** Arbitrary SELECT. Upstream registered as `source_table` and `input`. All ancestors also registered by step ID (hyphens → underscores) and by sanitized display label, so the user can join across the DAG.

**Fields:** `expression` (sql, required). The TransformHelper widget renders inline above the SQL textarea showing upstream columns as chips you can click to insert.

## aggregate — Aggregate

**Arity:** 1 · **Behavior:** GROUP BY + N aggregates. Empty group_by = global aggregation. HAVING for post-aggregation filter; ORDER BY for result ordering.

**Fields:**
- `group_by` (column_list) — empty = global
- `functions` / `aggregations` (aggregate_list, required) — each row: `{column, function, alias, [percentile]}`. Functions: `COUNT` `SUM` `AVG` `MIN` `MAX` `COUNT_DISTINCT` `MEDIAN` `STDDEV` `VARIANCE` `PERCENTILE_CONT` `PERCENTILE_DISC` `STRING_AGG` `ARRAY_AGG` `FIRST` `LAST` `CUSTOM`
- `having` (expression, tab Filter) — e.g., `COUNT(*) > 10`
- `order_by` (text, tab Filter)

## deduplicate — Deduplicate

**Arity:** 1 · **Behavior:** Drops duplicates by key columns. `keep_first` = `ROW_NUMBER()` window; `keep_last` = `DISTINCT ON`. Optional ORDER BY for ordering within duplicates.

**Fields:** `key` (column_list, required), `strategy` (`keep_first`/`keep_last`, default `keep_first`), `order_by` (text, optional).

## flatten_explode — Flatten / Explode

**Arity:** 1 · **Behavior:** Two modes:
- `flatten` — expand STRUCT or JSON fields into top-level columns (`struct.*` first, json_extract fallback)
- `explode` — UNNEST array column so each element becomes a row

**Fields:** `mode` (default `flatten`), `column` (text, required), `prefix` (text, optional — column-name prefix for expansions), `keep_original` (bool, default false).

## materialize — Materialize

**Arity:** 1 · **Behavior:** Checkpoint node — caches upstream relation to a DuckDB temp table. Downstream reads from the snapshot instead of re-executing the upstream chain. Critical for diamond DAGs and iterative development.

**Fields:** `table_name` (text, optional — auto-generated if empty).

## sort — Sort

**Arity:** 1 · **Behavior:** `ORDER BY` via SQL. Unified direction across all sort columns.

**Fields:** `sort_by` (column_list, required), `direction` (`ASC`/`DESC`, default `ASC`). Frontend's "Sort By" text input accepts free-form comma-separated `col ASC, col DESC`.

## rename — Rename Columns

**Arity:** 1 · **Behavior:** `SELECT ... AS ...` renames via a `{old → new}` map.

**Fields:** `mappings` (key-value list, required) or `rename_map` (JSON `{"old": "new"}`), `keep_unmapped` (boolean, "Keep the other columns"; off by default). When it is off, only the renamed columns continue, and the form lists the ones the step drops.

## typecast — Type Cast

**Arity:** 1 · **Behavior:** Per-column `CAST` using DuckDB type names.

**Fields:** `casts` (key-value list, required) — `{column → type}`. Types: `INTEGER` `BIGINT` `DOUBLE` `DECIMAL(p,s)` `VARCHAR` `BOOLEAN` `DATE` `TIMESTAMP`.

## derived_column — Derived Column

**Arity:** 1 · **Behavior:** `SELECT *, <expr> AS <name>` — adds computed columns.

**Fields:** `columns` / `derived` (list, required) — each row: `{name, expression}`.

## pivot — Pivot

**Arity:** 1 · **Behavior:** DuckDB `PIVOT`. Pivots distinct values of `pivot_column` into separate columns, aggregating `value_column`.

**Fields:** `pivot_column` (text, required), `value_column` (text, required), `agg_function` (default `SUM`; options `SUM` `COUNT` `AVG` `MIN` `MAX`), `group_by` (column_list, optional).

## unpivot — Unpivot

**Arity:** 1 · **Behavior:** DuckDB `UNPIVOT`. Converts columns into name/value rows.

**Fields:** `columns` (column_list, required), `name_column` (text, default `attribute`/`variable`), `value_column` (text, default `value`).

## window — Window

**Arity:** 1 · **Behavior:** Window functions with PARTITION BY / ORDER BY / frame. Multiple functions per node.

**Fields:**
- `partition_by` (column_list, optional, tab Window)
- `order_by` (column_list, optional, tab Window)
- `order_direction` (`ASC`/`DESC`, default `ASC`, tab Window)
- `frame` (text, optional, tab Window) — e.g., `ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING`
- `window_functions` (list, required, tab Functions) — each row: `{function, column?, alias, [offset], [n]}`. Functions: `ROW_NUMBER` `RANK` `DENSE_RANK` `NTILE` `LAG` `LEAD` `FIRST_VALUE` `LAST_VALUE` `NTH_VALUE` `SUM` `AVG` `MIN` `MAX` `COUNT` `PERCENT_RANK` `CUME_DIST`. Column hidden for ROW_NUMBER/RANK/DENSE_RANK/PERCENT_RANK/CUME_DIST. NTILE requires `n`; LAG/LEAD accept `offset`.

## sample — Sample

**Arity:** 1 · **Behavior:** `LIMIT N` (first) or `USING SAMPLE N` (random).

**Fields:** `count` (number, default 100), `method` (`first`/`random`, default `first`). Frontend also exposes `fraction` (0–1) for percentage sampling.

## validate — Validate

**Arity:** 1 · **Behavior:** Adds `is_valid` boolean column. All rules must pass for `is_valid = true`.

**Fields:** `rules` (rule_list, required) — each rule: `{name, condition}` where condition is a SQL boolean expression. Frontend's rule builder offers check types: `not_null`, `unique`, `positive`, `in_range`, `regex`, `min_length`.

## conditional_split — Conditional Split

**Arity:** 1 · **Behavior:** Routes rows by adding a `_split_output` label column. Modes:
- `first_match` — first matching condition wins (one output per row)
- `all_match` — row appears in every matching output
- `filter` — return only rows matching `active_output`

**Fields:** `conditions` (rule_list, required, tab Conditions) — `{name, condition}`. `default_output` (text, default `default`). `mode` (default `first_match`). `active_output` (text, tab Behavior) — used when mode=filter.

## data_quality — Data Quality

**Arity:** 1 · **Behavior:** Validates rows against declarative rules. Modes:
- `drop` — silently remove failed rows
- `fail` — abort if any row fails
- `tag` — add `__dq_passed` boolean
- `split` — separate passing/failing into two outputs

**Fields:**
- `rules` (rule_list, required, tab Rules) — operators: `not_null` `is_null` `eq` `ne` `gt` `lt` `gte` `lte` `in` `not_in` `regex` `between` `min_length` `max_length`
- `mode` (default `drop`)
- `quality_threshold` (number, default 0, tab Quality) — minimum pass rate %; 0 = disabled
- `include_score` (bool, default false, tab Quality) — adds `__dq_score` 0–100
- `include_profile` (bool, default false, tab Quality) — logs per-column null % + distinct counts

## upsert — Upsert

**Arity:** 1 · **Behavior:** Idempotent merge by key columns. Rows with the same key collapse to the latest (per ORDER BY). Prevents duplicates on re-run.

**Fields:** `key_columns` (column_list, required), `order_by` (text, optional — e.g., `updated_at DESC`).

## schema_mapper — Schema Mapper

**Arity:** 1 · **Behavior:** Field-level mapping + type coercion. Used to bridge manifest-driven SaaS connectors to generic sinks.

**Fields:** `mappings` (mapping_list, required) — each row: `{source_column, target_column, target_type}`.

## data_wrangler — Data Wrangler

**Arity:** 1 · **Behavior:** Multi-step transform on one canvas node. Six sub-op types: `filter` `select` `rename` `cast` `derive` `group_by`. Each step can be enabled/disabled, reordered, duplicated. Steps compile to a single SQL statement at runtime (subselects fused by DuckDB).

**Fields:** `steps` (step_list) — each step: `{id, op, enabled, label, config}`. The config shape depends on `op`:
- `filter`: `{mode: 'expression'|'rules', expression?, rules?, combinator?}`
- `select`: `{columns: string[]}`
- `rename`: `{rename_map: {old: new}}`
- `cast`: `{casts: [{column, to_type}]}`  — types: `INTEGER` `BIGINT` `DOUBLE` `VARCHAR` `BOOLEAN` `DATE` `TIMESTAMP` `DECIMAL(18,2)`
- `derive`: `{derived: [{name, expression}]}`
- `group_by`: `{keys: string[], aggregations: [{func, column, alias}]}` — funcs: `SUM` `COUNT` `AVG` `MIN` `MAX` `COUNT_DISTINCT`

**UI:** 3-pane full-bleed workspace (Steps list 260px / Step config form 380px / Step profile pane flex-1). Per-step delta strip (row count + schema delta). Live preview debounced 800ms after edits via `POST /api/workflows/{wid}/nodes/{nid}/data-wrangler/preview`. Generated SQL panel collapsible at the bottom. Per-step inspection mirrored into the bottom OUTPUT panel via `wranglerPreview` + Step ▾ selector.

## retry_handler — Retry / Error

**Arity:** 1 · **Behavior:** Pass-through node that configures retry behavior for the upstream node. The executor scans for `retry_handler` and wraps the upstream `execute()` with retry + backoff.

**Fields:** `max_retries` (number, default 3), `delay_seconds` (number, default 2), `backoff_multiplier` (number, default 2.0 — exponential), `on_exhausted` (`fail`/`skip`, default `fail`).

---

# Part 5 — Combine (multi-input)

## join — Join

**Arity:** 2 · **Behavior:** SQL join — INNER / LEFT / RIGHT / FULL OUTER / SEMI / ANTI / CROSS. SEMI returns left rows with a match in right; ANTI returns left rows without a match. Three key modes:
- `same_key` — shared column names
- `mapped_keys` — `{left, right, operator}` pairs; operators: `=` `>` `<` `>=` `<=` `!=`
- `custom` — raw SQL ON clause; tables aliased as `__join_left` / `__join_right`

**Fields:**
- `join_type` (select, default `INNER`)
- `key_mode` (select, default `same_key`, hidden when join_type=CROSS)
- `join_key` (column_list, shown for same_key) — comma-separated `id, customer_id`
- `key_pairs` (key_pair_list, shown for mapped_keys)
- `custom_on` (expression, shown for custom)
- `select_left` (text, tab Columns) — empty = all
- `select_right` (text, tab Columns) — empty = all

## lookup — Lookup

**Arity:** 2 · **Behavior:** LEFT JOIN enrichment. Rows from main pass through; missing-match lookup columns are NULL.

**Fields:** `lookup_key` (text, required).

## union — Union

**Arity:** N≥2 · **Behavior:** `UNION ALL` (with duplicates) or `UNION` (distinct) across all inputs.

**Fields:** `mode` (`all`/`distinct` (backend) or `all`/`by_name` (frontend variant), default `all`).

## scd2 — Slowly-Changing Dimension Type 2

**Arity:** 1–2 (incoming required, current_target optional) · **Behavior:** Type-2 SCD. For new business keys, inserts as current. For existing keys with unchanged tracked columns, keeps current. For changed tracked columns, closes the old version (`is_current=false`, `valid_to=run_time`) and opens a new current version. Deterministic SHA-256 surrogate keys (`sha256(business_key||valid_from)`) for idempotency.

**Fields:**
- `business_key` (list[str], required)
- `tracked_columns` (list[str], required) — changes trigger new version
- `effective_from_column` (str, default `valid_from`)
- `effective_to_column` (str, default `valid_to`)
- `current_flag_column` (str, default `is_current`)
- `surrogate_key_column` (str, default `scd_id`)
- `null_high_water` (str, default `9999-12-31`) — sentinel valid_to for active version
- `passthrough_columns` (list[str], default `[]`) — carried through but NOT used for change detection

---

# Part 6 — Control Flow

## if_condition — If Condition

**Arity:** 1 · **Behavior:** Boolean gate — rows where condition is TRUE pass; others dropped. Single output (no branching — use `conditional_split` or `switch_case` for that).

**Fields:** `condition` (expression, required, default `1=1`).

## switch_case — Switch Case

**Arity:** 1 · **Behavior:** Routes rows by column value matching predefined cases. `active_case` selects the active branch; falls back to `default_case` if no match.

**Fields:** `column` (text, required), `cases` (rule_list — `{value, label}`), `active_case` (text), `default_case` (expression).

## foreach_loop — ForEach Loop

**Arity:** 1 · **Behavior:** Splits input into equal-sized batches (or processes all as one if `batch_size=0`). Tags each batch with `_batch_index` / `_batch_total`. Sequential or parallel.

**Fields:** `batch_size` (number, default 0), `mode` (`sequential`/`parallel`, default `sequential`), `on_error` (`fail`/`continue`, default `fail`).

## until_loop — Until Loop

**Arity:** 1 · **Behavior:** Iteratively applies a SQL condition, removing rows that satisfy stop condition. Repeats until all rows satisfy OR `max_iterations` reached. Useful for polling.

**Fields:** `condition` (expression, required), `max_iterations` (number, default 10, hard cap 1000).

## wait_delay — Wait / Delay

**Arity:** 1 · **Behavior:** Sleeps N seconds, passes input through unchanged. Hard cap 300 seconds.

**Fields:** `seconds` (number, default 1).

## set_variable — Set Variable

**Arity:** 1 · **Behavior:** Adds computed columns to the data, each representing a pipeline variable. Variables persist across steps via `ctx.vars`.

**Fields:** `variables` (derived_list, required) — `{name, expression}`.

## execute_pipeline — Execute Pipeline

**Arity:** 1 · **Behavior:** Invokes a sub-workflow by ID. Optionally passes parameters into the sub-pipeline's variable scope. Returns final result if available, otherwise passes input through.

**Fields:** `pipeline_id` (workflow-picker, required), `wait_for_completion` (bool, default true), `on_failure` (`fail`/`skip`/`continue`, default `fail`), `parameters` (key-value map, default `{}`).

## append_variable — Append Variable

**Arity:** 0–1 · **Behavior:** Pushes a value onto an array variable on `ctx.vars`. Creates the array if missing.

**Fields:** `variable_name` (text, required), `value` (text — literal or @-expression).

## filter_array — Filter Array

**Arity:** 0–1 · **Behavior:** Filters an array variable using a safe Python boolean expression where each element is `item`. Stores the result back into `output_variable`.

**Fields:** `input_variable` (text, required), `output_variable` (text, defaults to input), `condition` (expression, required — e.g., `item > 100`).

## validation — Wait for File

**Arity:** 0–1 · **Behavior:** Polls a path until it exists, meets minimum size, or contains items. Raises TimeoutError on deadline. Passes input through.

**Fields:** `path` (text, required), `timeout` (number, default 60), `sleep` (number, default 5, min 1), `minimum_size` (number, default 0 — bytes; 0 = skip), `child_items` (bool, default false — wait for non-empty dir).

## fail — Fail

**Arity:** 0–1 · **Behavior:** Explicitly fails the pipeline with a custom message + error code. Optional `condition` to gate failure. Supports `{column}` placeholders rendered from the first upstream row.

**Fields:** `message` (text, required), `error_code` (text, default `USER_FAIL`), `condition` (expression, optional).

---

# Part 7 — Action

## code_script — Code Script

**Arity:** 1 · **Behavior:** Executes user Python on a pandas DataFrame named `df`. Code is statically scanned for dangerous patterns (file I/O, exec, eval, system calls) and runs in a restricted namespace with only safe builtins + pandas/numpy/math/json imports. Configurable timeout (max 300 s).

**Fields:** `code` (code, language `python`, required) — receives `df`, must return `df`.

## send_email — Send Email

**Arity:** 1 · **Behavior:** SMTP send (inline or from a connection). Optional HTML body, CC/BCC, `{column}` placeholders. Batch (one email) or per-row.

**Fields (Message tab):** `to` (text, required), `cc`, `bcc`, `subject` (default "Revoluzen Flow Notification"), `body_type` (`plain`/`html`, default `plain`), `body` (code).
**Behavior tab:** `per_row` (bool, default false), `on_error` (`fail`/`continue`, default `fail`).
**SMTP (inline) tab:** `security` (`tls`/`ssl`/`none`, default `tls`), `smtp_host`, `smtp_port`, `smtp_user`, `smtp_pass`, `from`.
**Connection tab:** `connection_id` (connection-picker).

## slack_notify — Slack Notify

**Arity:** 1 · **Behavior:** Posts to a Slack channel via Incoming Webhook. Supports `{column}` placeholders rendered from the first input row.

**Fields:** `webhook_url` (text, required), `message` (code — supports `{column}`), `channel` (text — override, e.g., `#general`).

## copy_data — Copy Data

**Arity:** 0–1 · **Behavior:** Three execution shapes:
1. `source_connection` set → read from source DB, write to sink DB (DB→DB)
2. Only `sink_connection` set → take upstream input, write to sink (in→DB)
3. Neither → pass-through

Supports column mapping (auto/explicit), table actions (none/create/truncate/recreate), bulk loading, pre/post-copy scripts, staging.

**Fields:**
**Source tab:** `source_connection_id`, `source_kind` (`table`/`query`, default `table`), `source_table`, `source_query`, `source_filter` (expression).
**Sink tab:** `sink_connection_id`, `sink_table` (required), `table_action` (`none`/`create`/`truncate`/`recreate`), `write_behavior` (`append`/`overwrite`/`upsert`/`merge`), `key_columns` (column_list for upsert/merge).
**Mapping tab:** `mapping_mode` (`auto`/`explicit`), `mappings` (list of `{source, target, type}` for explicit).
**Settings tab:** `max_rows` (default 0 = unlimited), `batch_size` (0 = auto), `enable_staging` (bool, default false), `pre_copy_script`, `post_copy_script`. A failed write always fails the run; `skip_on_error` in older pipelines is ignored.

## delete_data — Delete Data

**Arity:** 1 · **Behavior:** Removes the rows that match a SQL condition from the data passing through (inverse of filter). It deletes nothing in a database or in storage: to delete files use `file_system`, and to run a `DELETE` statement in a database use `execute_sql_task`. There used to be a `files` target (`target_kind`, `target_path`, `wildcard`, `recursive`); it was never implemented, so it is no longer offered. A step saved with `target_kind=files` fails when run, and the config panel offers "Switch to deleting rows".

**Fields (Source tab):** `condition` (expression).
**Settings tab:** `max_concurrent` (number, default 1; not used).
**Logging tab:** `enable_logging` (bool, default false; not used), `log_path` (text; not used).

## get_metadata — Get Metadata

**Arity:** 1 · **Behavior:** Returns one row per column with `name`, `type`, `nullable`, `null_count`, `distinct_count`, `min_value`, `max_value`, plus total `row_count`. Can also stat files/directories.

**Fields (Dataset tab):** `dataset_kind` (`upstream`/`file`/`directory`, default `upstream`), `dataset_path` (text — for file/directory mode).
**Field-list tab:** `fields` (multi-select — which metadata fields to compute), `include_row_count` (bool, default true), `include_size` (bool, default false).

## file_system — File System

**Arity:** 0–1 · **Behavior:** Local filesystem ops. A relative path means inside the data folder, and missing destination folders are created. Returns a relation with `operation` / `source` / `destination` / `status` / `error` columns.

**Fields:** `operation` (select, required) — `copy_file` / `move_file` / `rename_file` / `delete_file` / `copy_directory` / `move_directory` / `delete_directory` / `create_directory`; `source` (text, required); `destination` (text — required for copy/move/rename); `overwrite` (bool, default false); `recursive` (bool, default true); `continue_on_error` (bool, default false).

## execute_sql_task — Execute SQL

**Arity:** 0–1 · **Behavior:** Arbitrary SQL (DDL / DML / anonymous blocks) against a real database connection — unlike Transform, which is SELECT on in-memory data. Returns row count or full result set per `return_mode`. Supports `{column}` placeholders rendered from the first upstream row.

**Fields:** `connection_id` (connection-picker — empty = in-memory DuckDB), `sql` (code, required), `return_mode` (`rowcount`/`full`, default `rowcount`), `timeout` (number, default 60).

## http_request — HTTP Request

**Arity:** 1 · **Behavior:** Makes HTTP calls (GET / POST / PUT / PATCH / DELETE) and captures JSON or XML responses as rows. Batch (single call) or per-row (one call per input row with `{column}` placeholders rendered per row). Merges response with input columns.

**Fields:** `connection_id` (connection-picker, optional — a saved REST API connection gives the address and sign-in; `url` is then a path such as `/orders`, `/` for the connection's own address, and a full address must be on the connection's site), `url` (text, required — supports `{column}` per-row), `method` (default `GET`), `headers` (key-value list), `body_type` (`json`/`xml`/`form`/`text`, default `json`), `body` (code — supports `{column}` per-row, escaped for the body type), `auth_type` with its credential fields, `response_format` (`auto`/`json`/`xml`/`text`, default `auto`), `row_path` (text — the XML element that is one row, e.g. `//order`), `per_row` (bool, default false), `timeout` (number, default 0 — 0 means use 30 s or `REVOLUZEN_FLOW_HTTP_DEFAULT_TIMEOUT` env).

---

# Part 8 — AI / Semantic

## embedder — Embedder

**Arity:** 1 · **Behavior:** Text column → numeric vector via a configurable provider. Providers:
- `hash` — deterministic, free, offline (default fallback)
- `openai` — `text-embedding-3-small` default
- `cohere` — `embed-english-v3.0` default
- `sentence_transformers` — `all-MiniLM-L6-v2` default

Batches embeddings; appends a vector column.

**Fields:** `text_column` (column, required), `provider` (default `hash`), `model` (text — overrides provider default), `dim` (number, default 384 — for hash), `output_column` (text, default `embedding`), `batch_size` (number, default 64).

## llm_guardrail — LLM Guardrail

**Arity:** 1 · **Behavior:** Scans a text column for PII (email, phone, SSN, credit card, IP), prompt-injection patterns, and profanity via regex. Three actions: tag (add `__guardrail_flags` column), block (drop offending rows), mask (replace detected content).

**Fields:** `text_column` (column, required), `checks` (multi-select — `pii` / `prompt_injection` / `profanity`), `mode` (`tag`/`block`/`mask`, default `tag`), `extra_patterns` (string_list — custom regexes).

## semantic_router — Semantic Router

**Arity:** 1 · **Behavior:** Classifies rows into one of N labels by computing per-row embeddings and comparing (cosine similarity) against prototype embeddings built from label examples. Threshold gating routes low-confidence rows to a default label.

**Fields:** `text_column` (column, required), `labels` (label_list, required — `{name, examples[]}`), `provider` (default `hash`), `model` (text, optional), `dim` (number, default 384), `threshold` (number, default 0.0), `default_label` (text, default `other`).

---

# Part 9 — Per-node Settings tab (every node)

When you switch to the **Settings** tab in any node's ConfigPanel:

| Field | Type | Default | Effect |
|---|---|---|---|
| Execute Once | Toggle | off | Run once regardless of input rows |
| Retry On Fail | Toggle | off | Enables the retry block below |
| Max Retries | Number | 3 | (Shown when Retry On Fail) |
| Retry Delay (ms) | Number | 1000 | (Shown when Retry On Fail) |
| Retry Strategy | Select | exponential | fixed / linear / exponential |
| On Error | Select | stop | Stop Workflow / Continue (ignore) / Continue using error output |
| Timeout (seconds) | Number | 300 | Per-node execution timeout |
| Always Output Data | Toggle | off | Output even on empty result |
| Notes | Textarea | — | Free-text notes about this node |
| Display Note in Flow | Toggle | off | Render note text below node on canvas |
| Node version | Read-only | v1.0 (Latest) | Stamp at the bottom |

These settings are stored on `params._settings.*` and read by the executor. Deactivation is also stored here (`_settings.deactivated`).

---

# Appendix — File index

| Concern | File |
|---|---|
| Node registry (backend) | `backend/revoluzen_flow/nodes/*.py` + `backend/revoluzen_flow/ir/schema.py` |
| Node IR types | `backend/revoluzen_flow/ir/schema.py` (the `StepType` enum and step models) |
| Canvas | `frontend/src/components/Canvas.tsx` |
| Node renderer | `frontend/src/components/nodes/RevoluzenFlowNode.tsx` |
| Edge renderer | `frontend/src/components/nodes/CustomEdge.tsx` |
| Modules palette | `frontend/src/components/ModulesPanel.tsx` |
| ConfigPanel modal | `frontend/src/components/ConfigPanel.tsx` |
| Data Wrangler workspace | `frontend/src/components/data-wrangler/DataWranglerConfig.tsx` |
| Bottom PreviewPanel | `frontend/src/components/PreviewPanel.tsx` |
| Editor toolbar | `frontend/src/components/Toolbar.tsx` |
| Workflow store | `frontend/src/stores/workflowStore.ts` |
| Connection-arity rules | `frontend/src/utils/nodeArity.ts` |
| Workflow validation | `frontend/src/utils/validateWorkflow.ts` |
| Upstream-schema cache | `frontend/src/hooks/useUpstreamSchema.ts` |
| Name-prompt guard | `frontend/src/utils/requireNamedWorkflow.ts` |
| Execution WebSocket | `frontend/src/hooks/useExecutionWS.ts` |
| Dynamic config (schema-driven) | `frontend/src/components/DynamicConfig.tsx` |
| Dialog primitives (uiAlert/uiConfirm/uiPrompt) | `frontend/src/ui/dialog.tsx` |

---

# Part 10 — Per-node inputs & outputs

Every node in Revoluzen Flow speaks the same wire type: a **DuckDB relation** (`DuckDBPyRelation`) — a typed row stream with named columns. There is no JSON / protobuf / event-vs-row dichotomy. Even side-effecting nodes (sinks, HTTP, email) consume a relation and produce one (typically the input passed through unchanged so downstream preview keeps working).

Conventions used in the tables:

- **Inputs** column lists `n` (cardinality from §B6 input contract), required upstream columns, and any constraints on those columns' types.
- **Output columns** describes the column-level shape of the returned relation: `passthrough` = same columns and types as the input; `+col` = adds a new column; `~col` = retypes a column; `−col` = drops a column.
- **Side effect** lists anything the node does outside the dataflow (write a file, send a message, mutate a DB, etc.). Pure transforms have no side effect.

All sinks return the input relation unchanged so downstream nodes can chain off them for debugging / preview — the side effect is a parallel concern.

## 10.1 Sources (0 inputs)

| Node | Inputs | Output columns | Side effect |
|---|---|---|---|
| `csv_source` | none | DuckDB-inferred from CSV header + sample. Empty `header=false` produces `column0..N`. | none (read-only) |
| `json_source` | none | Top-level JSON object keys → columns. With `records_path`, columns are keys of array elements. Types DuckDB-inferred. | none |
| `parquet_source` | none | Native Parquet schema (columns + types preserved). With `columns=[...]`, output is a column-projection of that. | none |
| `excel_source` | none | Columns named per `header_row`. Types DuckDB-inferred from sample (typically `VARCHAR` for mixed cells). | none |
| `xml_source` | none | One column per attribute + one per child element of `row_tag`. All `VARCHAR`. | none |
| `db_source` | none | `query` mode: columns of the SELECT result; `table` mode: columns of the named table (optionally filtered by `columns` param). Types from the DB's catalog. | none (issues a SELECT) |
| `api_source` | none | Keys of the JSON array elements at `data_key`. Types DuckDB-inferred. With cursor/page pagination, rows are concatenated across pages. | none (issues N GETs) |
| `s3_source` | none | Format-dependent — delegates to the format handler matching `format` (csv/json/parquet). | none (downloads + reads) |
| `kafka_source` | none | Keys of the JSON-parsed message body + 3 metadata cols: `_kafka_offset` (BIGINT), `_kafka_partition` (INT), `_kafka_topic` (VARCHAR). | none (consumer reads only) |
| `ftp_source` | none | Format-handler dependent (same as s3_source). | none |
| `gsheet_source` | none | Sheet's first row as headers; types inferred from CSV export. | none |
| `delta_source` | none | Delta table schema (Parquet types preserved). With `version`, time-travel reads. | none |
| `source` (generic) | none | Driven by the picked connector — file path / dataset / table. Same shape as the corresponding typed source. | none |

## 10.2 Sinks (1 input each)

| Node | Inputs | Output columns | Side effect |
|---|---|---|---|
| `csv_sink` | 1 (any cols, any types) | passthrough | Writes CSV to `file_path` (`COPY ... TO`) |
| `json_sink` | 1 | passthrough | Writes `array` or `lines` JSON |
| `excel_sink` | 1 | passthrough | Writes `.xlsx`; bolds header, auto-widths cols, optional header freeze |
| `parquet_sink` | 1 | passthrough | Writes Parquet to `file_path` |
| `db_sink` | 1 (column names must align with target table when `mode=append`/`upsert`) | passthrough | INSERT / TRUNCATE+INSERT / UPSERT to the named table |
| `s3_sink` | 1 | passthrough | Uploads format-encoded file to `bucket/key` |
| `kafka_sink` | 1 (`key_column` if set must exist) | passthrough | Publishes one JSON message per row |
| `api_sink` | 1 | passthrough | POSTs all rows (bulk) or one HTTP call per row (per_record) |
| `email_sink` | 1 | passthrough | Sends SMTP email with the relation attached as csv/json/parquet |
| `delta_sink` | 1 (schema compatible with existing Delta table for `mode=append`) | passthrough | Overwrite, append or merge a Delta table at `table_path` |
| `warehouse_sink` | 1 (cols align with target) | passthrough | Writes to Snowflake / BigQuery / Redshift; `merge` mode uses `merge_key` |
| `file_sink` | 1 | passthrough | Format detected from file extension; delegates to csv/json/parquet sink |
| Cloud-storage sinks (`sharepoint_sink`, `onedrive_sink`, `gdrive_sink`, `dropbox_sink`, `box_sink`, `adls_gen2_sink`, `azure_blob_sink`, `gcs_sink`) | 1 | passthrough | Format-encode the relation locally; upload to the vendor API |

## 10.3 Transforms (1 input each)

| Node | Inputs | Output columns | Notes |
|---|---|---|---|
| `filter` | 1 (cols referenced by `condition` or `rules` must exist) | passthrough, fewer rows | Rules-mode operators must match column types (`LIKE` only on text; `BETWEEN` only on ordered types) |
| `transform` | 1 (registered as `source_table` + `input`; all ancestors also registered by stepId + sanitized label) | Whatever the SELECT produces | Free-form SQL — output is whatever the SELECT projection is |
| `aggregate` | 1 (cols referenced in `group_by` + `functions` must exist) | `group_by` cols + one col per `functions` row (named by `alias` or auto). If `group_by` is empty, output is one row of global aggregates. | `HAVING` operates on aliases or aggregate exprs |
| `deduplicate` | 1 (`key` cols must exist) | passthrough, fewer rows | `order_by` ties-break which duplicate is kept (`keep_first` vs `keep_last`) |
| `flatten_explode` | 1 (`column` must exist; must be a STRUCT/MAP for `flatten` or a LIST for `explode`) | `flatten`: drops the source column, adds one col per nested field (prefixed if `prefix` set); `keep_original=true` retains the source col alongside. `explode`: cols other than `column` pass through + a single new col `{prefix}{column}` carrying the unnested element type, one row per array element (the original `column` is replaced by the unnested version) | `keep_original` applies to `flatten` mode only |
| `materialize` | 1 | passthrough | Persists upstream to a temp DuckDB table; downstream reads from the snapshot |
| `sort` | 1 (cols in `sort_by` must exist) | passthrough, reordered rows | `direction` applies to all sort cols uniformly |
| `rename` | 1 (cols in `mappings` keys must exist) | Renames per `mappings`; other cols continue only when `keep_unmapped` is on | Conflict (renaming A→B where B already exists) is a runtime error |
| `typecast` | 1 (cols in `casts` keys must exist; cast value must be coercible) | passthrough col-set, types swapped per `casts` | DuckDB type names — `INTEGER` / `BIGINT` / `DOUBLE` / `DECIMAL(p,s)` / `VARCHAR` / `BOOLEAN` / `DATE` / `TIMESTAMP` |
| `derived_column` | 1 (cols referenced by `expression` must exist) | passthrough + one col per entry in `columns` (`name`, type inferred from expression) | Expression evaluated against the source row |
| `pivot` | 1 (`pivot_column`, `value_column`, `group_by` must exist) | `group_by` cols + one col per distinct value in `pivot_column` (aggregated by `agg_function`) | Distinct values are read at runtime — schema depends on data |
| `unpivot` | 1 (`columns` to unpivot must exist) | Cols NOT in `columns` pass through + `name_column` (VARCHAR) + `value_column` (type of unioned source cols) | Source cols' types must be compatible |
| `window` | 1 (cols in `partition_by`/`order_by`/`window_functions[].column` must exist) | passthrough + one col per `window_functions` row (named by `alias`) | Window funcs see the optional `frame` spec |
| `sample` | 1 | passthrough, fewer rows | `count` rows (first or random) |
| `validate` | 1 (cols referenced in `rules` must exist) | passthrough + `is_valid` (BOOLEAN) | All rules must pass for `is_valid=true` |
| `conditional_split` | 1 (cols referenced in `conditions` must exist) | passthrough + `_split_output` (VARCHAR) marking the destination branch | `mode=filter` returns only rows where `_split_output == active_output` |
| `data_quality` | 1 (cols in rules must exist) | Depends on `mode`: `drop` = passing rows only, no new col; `fail` = raises before returning if any row fails; `tag` = passthrough + `__dq_passed` (BOOLEAN); `split` = passing rows only as the main output, **failing rows stashed in `ctx._dq_failures_<step_id>`** for a downstream sink to read | Optional `__dq_score` (DOUBLE 0–100) per row with `include_score=true` |
| `upsert` | 1 (`key_columns` must exist) | passthrough col-set, fewer rows (one row per unique key) | `order_by` determines which row's values win per key |
| `schema_mapper` | 1 (cols in `mappings[].source_column` must exist) | One col per `mappings` row (`target_column`, type from `target_type`) — input cols not in `mappings` are DROPPED | Explicit-only — no auto pass-through |
| `data_wrangler` | 1 | Result of fused sub-step SQL compiled from `steps` (filter / select / rename / cast / derive / group_by). Output schema = last sub-step's projection. | Steps marked `enabled: false` are skipped during compilation |
| `retry_handler` | 1 | passthrough | Pure metadata node; wraps upstream `execute()` with retry/backoff |

## 10.4 Combine (multi-input)

| Node | Inputs | Output columns | Notes |
|---|---|---|---|
| `join` | 2 (left + right; `join_key`/`key_pairs`/`custom_on` cols must exist on both) | INNER/LEFT/RIGHT/FULL: union of `select_left` ∪ `select_right` cols (empty = both sides' cols). SEMI: left cols only. ANTI: left cols only. CROSS: left + right cols. | Column-name collisions resolved by user via `select_left`/`select_right` aliases |
| `lookup` | 2 (main + reference; `lookup_key` must exist on both) | main cols + reference cols whose names don't collide. Missing-match rows have NULL for reference cols. | Equivalent to LEFT JOIN |
| `union` | 2..N | Column set must be identical across inputs (same names + compatible types). Output schema = first input's. `all` keeps duplicates; `distinct` drops them. | `by_name` mode (frontend variant) aligns columns by name across inputs |
| `scd2` | 1 (`incoming` required) + 1 optional (`current_target` snapshot) | `surrogate_key_column` (VARCHAR) + business_key cols + tracked cols + passthrough cols + `effective_from_column` + `effective_to_column` + `current_flag_column` (BOOLEAN) | `delete_detection=soft_close` closes orphan rows that disappeared from incoming |

## 10.5 Control Flow

| Node | Inputs | Output columns | Side effect |
|---|---|---|---|
| `if_condition` | 1 | passthrough, fewer rows (rows where `condition` is FALSE are dropped) | none |
| `switch_case` | 1 (`column` must exist) | passthrough, fewer rows — filtered to `active_case` value or `default_case` predicate | none |
| `foreach_loop` | 1 | passthrough + `_batch_index` (INT) + `_batch_total` (INT). When `batch_size=0`, single batch with index=0 total=1. | none — but downstream is invoked per batch |
| `until_loop` | 1 (`condition` must reference existing cols) | passthrough, rows where `condition` is satisfied are filtered out; loop terminates when empty or `max_iterations` reached | none |
| `wait_delay` | 1 | passthrough | Blocks for `seconds` |
| `set_variable` | 1 | passthrough + one col per `variables` entry (`name`, value from `expression`). Also writes to `ctx.vars[name]` for downstream access. | Mutates `ctx.vars` |
| `execute_pipeline` | 1 | Final relation of the sub-pipeline if available, else passthrough | Invokes sub-workflow with optional params (full arbitrary side effects) |
| `append_variable` | 0 or 1 | passthrough (if input present) | Mutates `ctx.vars[variable_name]` (array push) |
| `filter_array` | 0 or 1 | passthrough | Mutates `ctx.vars[output_variable]` (filtered array) |
| `validation` (Wait for File) | 0 or 1 | passthrough | Blocks until `path` exists / meets size / has children (or TimeoutError) |
| `fail` | 0 or 1 | (raises before returning) | Raises a pipeline failure with `message` + `error_code` |

## 10.6 Action

| Node | Inputs | Output columns | Side effect |
|---|---|---|---|
| `http_request` | 1 | `bulk` mode: response JSON keys merged into a single result row appended to input. `per_row` mode: input cols + response JSON keys per row. | External HTTP call(s) |
| `code_script` | 1 (`df` is the pandas DataFrame view) | Whatever the user's Python returns (must be a DataFrame). | Sandboxed Python execution |
| `send_email` | 1 (`{column}` placeholders in subject/body resolve against first row in bulk mode, per-row in per-row mode) | passthrough | Sends SMTP email |
| `slack_notify` | 1 (`{column}` placeholders resolve against first row) | passthrough | POSTs to Slack webhook |
| `copy_data` | 0 or 1 (depends on configuration shape — see §7 Copy Data) | Returns the written relation so downstream can chain off the copied data | Writes to `sink_connection` table (with optional staging + pre/post SQL) |
| `delete_data` | 1 (the `condition` columns must exist) | Passthrough minus the matching rows. | None: a pure transform (a saved `target_kind=files` fails when run) |
| `get_metadata` | 1 (`upstream` mode) or 0 (`file`/`directory` modes) | One row per column with `name`, `type`, `nullable`, `null_count`, `distinct_count`, `min_value`, `max_value`, `row_count` (cols controlled by `fields` + `include_*` flags) | none (`upstream`); file stat (`file`/`directory`) |
| `file_system` | 0 or 1 | One row per operation with `operation`, `source`, `destination`, `status`, `error` cols | Performs the filesystem op (copy/move/delete) |
| `execute_sql_task` | 0 or 1 (`{column}` placeholders resolve against first row) | `return_mode=rowcount`: single row `{rows_affected: INT}`. `return_mode=full`: the actual result set. | Executes arbitrary SQL on the chosen connection |

## 10.7 AI / Semantic

| Node | Inputs | Output columns | Side effect |
|---|---|---|---|
| `embedder` | 1 (`text_column` must exist; cast to VARCHAR if not) | passthrough + `output_column` (DOUBLE[]) of length `dim` (hash provider) or provider-default | External API call when provider ≠ `hash` |
| `llm_guardrail` | 1 (`text_column` must exist) | `tag` mode: passthrough + `__guardrail_flags` (VARCHAR — comma-separated detection types). `block` mode: passthrough, fewer rows. `mask` mode: passthrough but `text_column` content is replaced where matches found. | none (regex-only by default) |
| `semantic_router` | 1 (`text_column` must exist) | passthrough + `route` (VARCHAR — picked label or `default_label`) + `score` (DOUBLE — cosine similarity) | External API call when provider ≠ `hash` |

---

## 10.8 Cross-cutting I/O notes

- **Pass-through vs. mutation.** Every sink and most actions return their input unchanged so downstream nodes (and the PreviewPanel) keep showing data. The side-effect column tells you what runs outside that pure-data path.
- **Empty input behavior.** Single-input transforms with `_settings.always_output=true` emit a 0-row relation matching the expected output schema; with `always_output=false` (default) the node returns `None` and the run skips that subtree.
- **Type inference.** Sources read from typed backends (Parquet, DB, Delta) preserve native types. Untyped sources (CSV, JSON, XML) hand types to DuckDB's inference; downstream nodes can use `typecast` to coerce.
- **Metadata columns.** Three nodes intentionally inject metadata columns into the output:
  - `foreach_loop` → `_batch_index`, `_batch_total`
  - `conditional_split` → `_split_output`
  - `data_quality` → `__dq_passed` (tag mode), `__dq_score` (when Add Quality Score Column is on, in any mode) and `_split_output` (reject mode; the executor strips it from the rows that leave by the Pass and Reject outputs). drop, fail and split add no column.
  - `llm_guardrail` (tag mode) → `__guardrail_flags`
  - `validate` → `is_valid`
  - Kafka source → `_kafka_offset`, `_kafka_partition`, `_kafka_topic`

  Underscore-prefixed columns are reserved — downstream SELECTs that `*`-pick will carry them through unless explicitly stripped.
- **Multi-input semantics.** `join`/`lookup` use input order to assign left vs right; `union` accepts unbounded inputs (variadic); `scd2` uses `inputs[0]` as incoming and `inputs[1]` as current snapshot if present. The order is captured in `_input_step_ids` (params), which is populated from the edge order at execution time.
- **Side-effect badge.** The amber ⚠ on a canvas node (from B5) means the node has an external side effect — preview / retry / resume may have real-world consequences. Side-effect classification lives in `SIDE_EFFECT_NODES` in `frontend/src/utils/nodeArity.ts`.
