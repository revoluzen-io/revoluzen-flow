# Review of the steps and the canvas, May 2026

> **Working note.** This page is for people who build Flow, and parts of it can be out of
> date. To use Flow, start with the [documentation](../readme.md).

## Addendum — 2026-05-18 review hardening pass

Three external reviews of this doc landed concrete actionable items. Code changes that landed:

### Bucket A — confirmed bugs / gaps (now fixed)

- **A1 — Execute-Once-inside-loop validation guard.** [`validateWorkflow.ts`](../../frontend/src/utils/validateWorkflow.ts) now walks ancestors of any node with `_settings.execute_once = true` and warns if it sits downstream of a `foreach_loop` or `until_loop`. Without this, "Execute Once" inside a loop fires only on the first iteration and silently skips on later ones.
- **A2 — Self-loop rejection.** [`Canvas.tsx`](../../frontend/src/components/Canvas.tsx) `isValidConnection` blocks `source === target` drops at the source. Prevents trivial cycles before they reach the runtime.
- **A3 — Duplicate-edge rejection.** Same call site blocks identical `source→target` edges (two edges between the same pair carried no semantics; they rendered on top of each other).
- **A4 — SCD2 `delete_detection` param.** [`scd2.py`](../../backend/revoluzen_flow/nodes/scd2.py) gained a new `delete_detection` param with values `ignore` (default — preserves prior behavior) and `soft_close` (closes orphan current rows the same way a tracked-column change does: `is_current=false`, `valid_to=run_time`). Standard "Type 2 with deletes" semantics common in finance/regulatory dimensions.

### Bucket B — semantic refinements

- **B5 — Side-effect badge.** New `SIDE_EFFECT_NODES` set and `hasSideEffect(stepType)` helper in [`nodeArity.ts`](../../frontend/src/utils/nodeArity.ts). [`RevoluzenFlowNode.tsx`](../../frontend/src/components/nodes/RevoluzenFlowNode.tsx) renders a small amber ⚠ at the icon's bottom-right for every sink, HTTP/email/Slack call, file delete, `execute_sql_task`, and `execute_pipeline`. Tooltip explains that preview / retry / resume may have real-world consequences.
- **B6 — Formal input contracts.** [`nodeArity.ts`](../../frontend/src/utils/nodeArity.ts) now exposes `contractFor(stepType): {arity, required, optional, variadic}`. Replaces the implicit "1 or 2" check with explicit required/optional/variadic semantics:

  | Step type | Required | Optional | Variadic |
  |---|---|---|---|
  | `join`, `lookup` | 2 | 0 | false |
  | `union` | 2 | 0 | **true** |
  | `scd2` | 1 | 1 | false |
  | `append_variable`, `filter_array`, `validation`, `fail` | 0 | 1 | false |
  | `copy_data`, `file_system`, `execute_sql_task` | 0 | 1 | false |
  | sources (csv_source, db_source, …) | 0 | 0 | false |
  | everything else | 1 | 0 | false |

  [`validateWorkflow.ts`](../../frontend/src/utils/validateWorkflow.ts) consumes this for precise error messages ("X needs at least 2 inputs but only has 1" vs. "X accepts at most 1 input but has 3"). The previous coarse `MULTI_INPUT_NODES` check is dropped.
- **B7 — Wrangler step-dependency check.** [`DataWranglerConfig.tsx`](../../frontend/src/components/data-wrangler/DataWranglerConfig.tsx) gained `computeStepWarnings(steps)` that, for each enabled sub-step, scans the columns it references and flags any that are produced only by a disabled-or-later step. Renders an amber inline warning beneath the step in the list. Catches the "disable step 2, step 4 still uses its derived column" footgun.

### Bucket C — performance / correctness

- **C8 — Dependency-scoped schema invalidation.** [`workflowStore.ts`](../../frontend/src/stores/workflowStore.ts) no longer wipes the entire `stepSchemas` cache on every structural change. New helpers:
  - `invalidationScope(seedIds, edges)` — BFS from seeds through current edges, returns the seed + all reachable descendants
  - `pruneSchemas(schemas, drop)` — copy-on-write removal of dropped entries

  `onNodesChange` invalidates only the removed node + its descendants; `onEdgesChange` invalidates the changed edge's target + descendants. Untouched nodes keep their cached schemas — eliminates the full-cache-refetch cascade Review 3 flagged.
- **C10 — Local mock-eval for trivial transforms.** [`useUpstreamSchema.ts`](../../frontend/src/hooks/useUpstreamSchema.ts) gained `tryLocalMockEval(stepId, store)`. For a node whose single upstream is a "trivial" transform (`rename`, `select`, `typecast`, `derived_column`) and whose upstream has cached input schema, the output schema is derived purely client-side from the upstream's params — no backend round-trip. `derived_column` expressions are conservatively typed as `VARCHAR` (we don't parse SQL); callers can always force a backend re-fetch by clearing the cache. Saves 350ms × N latency on long chains of trivial nodes.

### Bucket C9 — two-dimensional edges (designed, not built)

Review 2's strongest architectural critique: today's edge `data.condition` field overloads **two** concepts — data dependency (which upstream's output flows into this node) and execution dependency (whether this node runs only if upstream succeeded / failed / completed).

#### The split

Proposed model:
```ts
interface EdgeDataDep {
  kind: 'data';
  source: string;
  target: string;
  source_port?: string;   // for split nodes — which output
  target_port?: string;   // for join — left vs right
}

interface EdgeExecDep {
  kind: 'exec';
  source: string;
  target: string;
  fire_when: 'success' | 'failure' | 'completion' | 'skipped';
}
```

Two visual treatments:
- Data edges: solid line, arrow, animated, carries row-count badge
- Exec-only edges: dashed line, no arrow, condition pill at midpoint

A normal data flow has only a data edge between nodes. A control-flow chain (e.g., "run notify after the pipeline completes regardless of status") uses an exec-only edge. Mixed (most common today) = both edges between the same pair.

#### Why not now

This is an IR refactor touching:
- Edge type discriminator + ReactFlow custom edge renderers
- `validateWorkflow.ts` (different rules per edge kind)
- Backend executor (currently every edge is treated as a data + exec dep simultaneously)
- Workflow JSON schema + migration for existing saved workflows
- ConfigPanel "On Error" Settings — today this is per-NODE (continue/stop) and may want to migrate to per-EDGE for fine-grained downstream routing

Estimated 2–3 weeks including backend, migrations, UI, validation. Worth doing in a dedicated cycle after the OSS launch settles, not bolted on now.

### Bucket D11/12/13 — progressive disclosure (shipped)

[`modulesPanelData.ts`](../../frontend/src/components/modulesPanelData.ts) `ModuleItem` gained an optional `level: 'beginner' | 'intermediate' | 'advanced'` (default `intermediate`). [`ModulesPanel.tsx`](../../frontend/src/components/ModulesPanel.tsx) renders a compact `Basic | Standard | All` chip selector above the search; choice persists in `localStorage` (`revoluzen-flow.paletteLevel`). Default is `Standard`.

Per-tier visibility:

| Level | Visible items |
|---|---|
| **Basic** (beginner-only) | Source, Destination, Data Wrangler, SQL Transform, Join, Aggregate |
| **Standard** (beginner + intermediate) | + Filter, Derived Column, Sort, Deduplicate, Sample, Copy Data, Lookup, Union, If/Else, Switch, ForEach, Wait, HTTP Request, Send Email, Slack/Teams, Webhook, Embedder |
| **All** (everything) | + Schema Mapper, Data Quality, Flatten/Explode, Upsert, Pivot, Unpivot, Window, Set Variable, Exec Pipeline, Retry/Error, Fail, Code/Script, Get Metadata, LLM Guardrail, Semantic Router |

Reviewer 1's biggest call was to push toward stage-first UX (named stages like "Import → Clean → Validate → Aggregate → Publish"). The level filter is a step in that direction without rewriting the entire palette model — once Basic + Wrangler is the default first-time experience, the stage-first migration becomes additive (group beginner nodes by stage) rather than a forklift change.

### Bucket D14 — code_script sandbox hardening path

Review 3 correctly called out that the current `code_script` security model — regex scan for dangerous patterns + restricted namespace — is "notoriously thin." Real attackers can bypass regex with obfuscation, dynamic attribute access, or imports via `__builtins__` reachables.

#### Current state

[`code_script` node](../../backend/revoluzen_flow/nodes/) scans for `exec` / `eval` / `import os` / `__import__` / file-I/O patterns and rejects matches; runtime exec uses a stripped `__builtins__` with only pandas/numpy/math/json available. Hard timeout (max 300s). Operates on a pandas DataFrame named `df`; returns the modified `df`.

#### Hardening path (planned, not built)

1. **Short-term (1–2 days):** Add an AST-based scanner (`ast.walk`) to catch obfuscation the regex misses (`getattr(builtins, "ex"+"ec")`, dynamic imports, `__class__` chain access). Reject any `ast.Attribute` whose chain reaches `__class__`, `__bases__`, `__subclasses__`, `__globals__`. Still in-process but materially better than regex.
2. **Medium-term (1 week):** Move execution to a subprocess with `seccomp-bpf` (Linux) or [`subinterpreters`](https://peps.python.org/pep-0734/) (Python 3.12+) to enforce a CPU + memory cap and deny syscalls. Subprocess IPC is via JSON over stdin/stdout — slow for large frames but adequate for the sub-MB DataFrames typical of `code_script` use.
3. **Long-term (2–3 weeks):** Pyodide WASM in-browser execution for client-side use, gVisor microVM for server-side use. Pyodide gives the best UX (instant feedback, no server round-trip, true sandbox); gVisor is the heavyweight server fallback for self-hosted deployments running in untrusted contexts.

#### Self-hosting note

OSS users running on a personal laptop with their own pipelines are not the threat model — the current sandbox is "thin but not zero." The threat model is **multi-tenant deployments** where untrusted user code runs in a shared process. Plus tier already has its own isolated worker pool, so the regression risk is bounded.

### Bucket D15 — SKIPPED (conflicts with locked rule)

Review 3 suggested allowing autosave to provision an ephemeral hidden `is_draft: true` row regardless of name to prevent local-canvas-state divergence from backend.

This **directly conflicts with the locked 2026-05-09 rule** ("autosave never creates; only Save button creates after name-prompt loop"). That rule was set because the user explicitly caught 4+ "Untitled Pipeline" rows piling up in the workflow list — exactly the symptom an ephemeral-draft policy would re-introduce.

The reviewer's concern (catastrophic local/server divergence on network failure) is valid but addressable without breaking the lock:

- Local canvas state is already serialized into `localStorage` via the workflow store's persistence layer
- `beforeunload` handler warns the user about unsaved changes on tab close
- The "Save and close" modal path handles dirty-close cleanly

If the divergence remains a real-world problem, the right fix is **stronger client-side persistence** (IndexedDB snapshot of the canvas every N seconds), not silent backend rows. Both honor the lock; the IndexedDB path also survives a fully offline tab close.

### Skipped from reviewer triage

- **Reviewer 3's "undo stack memory leak during drag"** — REJECTED on inspection. `onNodesChange` in [`workflowStore.ts`](../../frontend/src/stores/workflowStore.ts) doesn't push undo snapshots on position changes; only discrete user actions (`onConnect`, `handleAutoLayout`, etc.) do. The existing code already does the right thing.

---

### File index updates

| Concern | File |
|---|---|
| Side-effect classification + formal contracts | `frontend/src/utils/nodeArity.ts` |
| Wrangler step-dependency warnings | `frontend/src/components/data-wrangler/DataWranglerConfig.tsx` (`computeStepWarnings`) |
| Dependency-scoped schema invalidation | `frontend/src/stores/workflowStore.ts` (`invalidationScope`, `pruneSchemas`) |
| Local mock-eval for trivial nodes | `frontend/src/hooks/useUpstreamSchema.ts` (`tryLocalMockEval`, `applyTrivialTransform`) |
| Palette level filter (Basic / Standard / All) | `frontend/src/components/ModulesPanel.tsx` (`PaletteLevel`, `levelAllows`) |
| Per-item level taxonomy | `frontend/src/components/modulesPanelData.ts` (`ModuleLevel`, `level` field on `ModuleItem`) |

---

## Addendum 2 — 2026-05-18 contract hardening (review-pass #2)

Three reviewers (product-UX, engineering-clarity, runtime-semantics) converged on the same direction: the relational runtime contract is strong, but the surface area around metadata, schema stability, and side-effect classification needs more explicit policy so the executor / validator / UI / docs can't drift. The following items landed:

### A1 — Reserved-metadata-column registry

Single canonical list of system-injected columns lives at `frontend/src/utils/nodeArity.ts` in `RESERVED_METADATA_COLUMNS`:

| Column | Injected by | Type | Meaning |
|---|---|---|---|
| `_batch_index` | `foreach_loop` | INT | 0-based index of current batch |
| `_batch_total` | `foreach_loop` | INT | Total batches |
| `_split_output` | `conditional_split` | VARCHAR | Branch label this row was routed to |
| `__dq_passed` | `data_quality` (tag/split) | BOOLEAN | Whether the row passed all rules |
| `__dq_score` | `data_quality` (with `include_score`) | DOUBLE | Per-row pass rate 0–100 |
| `__guardrail_flags` | `llm_guardrail` (tag mode) | VARCHAR | Comma-separated detection types |
| `is_valid` | `validate` | BOOLEAN | All rules passed |
| `_kafka_offset` | `kafka_source` | BIGINT | Source partition offset |
| `_kafka_partition` | `kafka_source` | INT | Source partition number |
| `_kafka_topic` | `kafka_source` | VARCHAR | Source topic name |

Helper functions `isReservedMetadataColumn(col)` and `reservedMetadataIn(cols)` available for any consumer that needs to detect or strip these. Underscore-prefix is reserved at the policy level for future expansion.

### A2 — 3-class side-effect classification

The binary `SIDE_EFFECT_NODES` flag is now layered with `SideEffectClass = 'passthrough' | 'transforming' | 'terminal'` (via `sideEffectClassFor(stepType)` in `nodeArity.ts`):

| Class | Behavior | Examples |
|---|---|---|
| `passthrough` | Input relation returned unchanged; side effect runs in parallel. Safe to chain downstream off the "output" because it IS the input. | All sinks: `csv_sink`, `db_sink`, `kafka_sink`, `email_sink`, … |
| `transforming` | Returns a NEW relation that reflects the side effect's result (response cols, written rows, per-file results, per-column stats). | `http_request`, `copy_data`, `delete_data`, `get_metadata`, `execute_sql_task`, `file_system`, `execute_pipeline` |
| `terminal` | Returns a small descriptive relation but the dataflow is effectively done — downstream can't meaningfully continue the original data chain. | `send_email`, `slack_notify`, `fail` |

This replaces R2's complaint that "all sinks return input unchanged" was loose: action nodes that emit enriched relations are no longer lumped with sinks.

### A3 — Schema-stability annotation

Three tiers via `schemaStabilityFor(stepType) → 'static' | 'inference' | 'dynamic'`:

- **`static`** — output schema is deterministic from params alone. Cache indefinitely. Most transforms (rename / select / typecast / derived_column / filter / sort / dedup / schema_mapper / aggregate / window / sample / validate / conditional_split / lookup / union / scd2 / data_quality / upsert / wrangler).
- **`inference`** — DuckDB-inferred from a sample at first read. Safe to cache after first run; may shift if upstream data shape changes (CSV column type drift across uploads). All file/network sources: csv_source / json_source / xml_source / excel_source / gsheet_source / ftp_source / s3_source / db_source / parquet_source / delta_source / kafka_source.
- **`dynamic`** — output schema is fully data-dependent and only known at runtime. Column dropdowns downstream MUST either rebuild after every run OR fall back to free-text input. Currently: `pivot`, `unpivot`, `transform`, `api_source`, `code_script`, `flatten_explode`.

### A4 — Dynamic-schema downstream UI banner

`useUpstreamSchema` now returns `{ dynamic: boolean, dynamicSources: string[] }`. `ConfigPanel` renders an amber banner above the config body when ANY ancestor is dynamic, listing the dynamic ancestors by label and explaining that column dropdowns are best-effort until the next run completes. Single point of integration — every config that uses upstream columns picks this up automatically.

### A5 — Loop / split metadata leaking into a sink (validator warning)

`validateWorkflow.ts` walks ancestors of every pass-through sink. `METADATA_PRODUCERS` maps each step type that can add internal columns (`foreach_loop`, `conditional_split`, `data_quality`, `validate`, `llm_guardrail`, `kafka_source`) to the columns it adds with its current settings, an empty list meaning none. If ANY ancestor adds some, the sink gets a warning that names those columns and tells the user to drop them via a `rename` or `select` step before the sink — otherwise engine-internal columns land in their output table. `data_quality` is the one that depends on its settings: tag mode adds `__dq_passed`, Add Quality Score Column adds `__dq_score`, and reject mode adds `_split_output` unless the rows leave by its Pass or Reject output (the edge's `sourceHandle`); drop, fail and split add nothing, so a Data Quality step in those modes does not trigger the warning.

### A6 — Sample is a preview, enforced in the engine

**Superseded 2026-10-26.** This section used to describe a confirmation
dialog: Sample scanned for `sideEffectClassFor(t) !== null` and, if it
found any, warned that the run would post to Slack / call an API / write
a file, offering Run-anyway or Cancel. That dialog is gone, because it
was the wrong fix. Sample really did write to sinks — the dialog only
asked the user to accept it, and told them to deactivate nodes by hand
if they wanted a real preview.

Sample now means what the word says, and the guarantee lives in the
engine rather than in a prompt the user can click through:

- the frontend sends `safety_mode='sample'` (`workflowStore.ts`);
- `_sample_kwargs()` in `api/execution.py` turns that into
  `preview_mode=True` + `sample_row_limit`, or, when a Plus sandbox
  extension is installed, into real sandbox isolation instead;
- `executor._run_node_once` short-circuits every node whose
  `SIDE_EFFECT_CLASS` is not `passthrough`, returning
  `skipped_reason='sample'`;
- the node renders a **skipped (sample)** badge
  (`RevoluzenFlowNode.tsx`), so the canvas shows which writes did not
  happen.

Sources are capped by `cap_rows(..., limit=sample_row_limit)`, which
honours an explicit cap regardless of the `IS_DEV` gate. Transforms run
normally — the point is to see real transformed data without writing it.

### A7 — `'skipped'` node status

`RevoluzenFlowNode` gained a third terminal status (`'skipped'`) rendered as a slate-grey ⏵⏵ chevron-pair badge, visually distinct from green ✓ (success) and red ✗ (error). Triggered when an upstream returned 0 rows and `always_output=false`, OR when the A6 guard elides a side-effect node in sample mode. Tooltip explains why.

### A8 — Humanized side-effect badge tooltips

`sideEffectLabel(stepType)` returns per-action text. The amber ⚠ badge tooltip in `RevoluzenFlowNode` no longer reads generic "side-effect node — preview/retry may have consequences"; it now says specifically what each node does:

- `csv_sink` → "Writes a CSV file"
- `db_sink` → "Writes rows to a database"
- `kafka_sink` → "Publishes messages to Kafka"
- `email_sink` / `send_email` → "Sends an email…"
- `slack_notify` → "Posts to a Slack channel"
- `http_request` → "Calls an external API"
- `delete_data` → "Drops matching rows"
- `execute_sql_task` → "Runs SQL on a database"
- `execute_pipeline` → "Runs another pipeline"
- (one per side-effect stepType — full map in `SIDE_EFFECT_LABEL`)

### B4 — `wait_delay` re-tagged advanced

Per R1's "hide pure runtime nodes from primary palette" — `wait_delay` moved from `intermediate` → `advanced` level. Now hidden from Basic + Standard palette; visible in All only.

### C1 — User-intent palette grouping (Basic + Standard)

The Basic + Standard palette levels now group nodes by user intent (Import / Prepare / Analyze / Automate / Publish) instead of engine semantics. All-mode keeps the original engine categories (Data Movement / Transform / Combine / Control Flow / Action / AI) for power users who think in primitives.

Intent classification (full map in `INTENT_FOR_STEP_TYPE` in `modulesPanelData.ts`):

| Intent | What | Stepst types |
|---|---|---|
| **Import** | Read data in | sources |
| **Prepare** | Clean / shape / validate | `data_wrangler`, `filter`, `derived_column`, `rename`, `typecast`, `schema_mapper`, `sort`, `deduplicate`, `sample`, `data_quality`, `flatten_explode`, `upsert`, `validate`, `llm_guardrail` |
| **Analyze** | Combine / aggregate / classify | `transform`, `join`, `lookup`, `union`, `aggregate`, `pivot`, `unpivot`, `window`, `embedder`, `semantic_router`, `conditional_split`, `scd2` |
| **Automate** | Calls / messages / control flow | `http_request`, `send_email`, `slack_notify`, `code_script`, `copy_data`, `execute_pipeline`, `execute_sql_task`, `file_system`, `delete_data`, `get_metadata`, control-flow nodes |
| **Publish** | Write data out | all sinks + `output` / `destination` |

`activeCategory` resets to "Import" when the user switches to Basic/Standard, "Data Movement" when they switch to All — so the first-render accordion always shows something open.

### C2 — Edge schema-delta storytelling

`CustomEdge` now annotates each edge with row-count delta + schema delta when BOTH endpoints have run:

```
1,234 rows · −245 · +1 col · ~1 type
```

- Row delta colored by direction (green for +, red for −)
- `+N col` (emerald) = columns added downstream
- `−N col` (red) = columns dropped
- `~N type` (amber) = type cast count
- Hover any chip for the exact column list

Reads from existing `stepResults` (no new state). Renders only when both source and target have completed a run.

### C3 — Per-node schema-delta chip (opt-in)

New `showSchemaDeltas` preference in `EditorPreferences` (default OFF — opt-in via Settings → General once the toggle is wired into SettingsPage). When enabled, each canvas node renders a small "+N/~N/−N" chip beneath the header showing how it changed its upstream's schema. Hidden for multi-input nodes (join/union/scd2) and for nodes that haven't run.

### SCD2 doc clarity

The `scd2.py` docstring gained an explicit IMPORTANT note that SCD2 is RELATION-PRODUCING, not write-performing. It does NOT issue UPDATE / DELETE against an external table. All change tracking is computed in-memory; the sink is solely responsible for committing the new state via truncate-and-replace OR merge keyed by `surrogate_key_column`. Reviewer 3's "deletion leak" concern was a misreading — the close-out rows are rendered into the emitted relation.

---

### File index updates (round 2)

| Concern | File |
|---|---|
| 3-class side-effect taxonomy | `frontend/src/utils/nodeArity.ts` (`SideEffectClass`, `sideEffectClassFor`) |
| Humanized side-effect labels | `frontend/src/utils/nodeArity.ts` (`sideEffectLabel`) |
| Schema-stability annotation | `frontend/src/utils/nodeArity.ts` (`SchemaStability`, `schemaStabilityFor`) |
| Reserved-metadata-column registry | `frontend/src/utils/nodeArity.ts` (`RESERVED_METADATA_COLUMNS`, `isReservedMetadataColumn`) |
| Dynamic-schema downstream signal | `frontend/src/hooks/useUpstreamSchema.ts` (`UpstreamSchemaResult.dynamic` / `dynamicSources`) |
| Dynamic-schema UI banner | `frontend/src/components/ConfigPanel.tsx` (banner above config body) |
| Loop-metadata leak warning | `frontend/src/utils/validateWorkflow.ts` |
| Sample preview enforcement | `backend/revoluzen_flow/api/execution.py` (`_sample_kwargs`) + `engine/executor.py` (`_preview_skip_reason`) |
| `'skipped'` status badge | `frontend/src/components/nodes/RevoluzenFlowNode.tsx` |
| User-intent regrouping | `frontend/src/components/modulesPanelData.ts` (`INTENT_FOR_STEP_TYPE`, `regroupByIntent`) |
| Edge schema-delta badges | `frontend/src/components/nodes/CustomEdge.tsx` |
| Per-node delta chip (opt-in pref) | `frontend/src/components/nodes/RevoluzenFlowNode.tsx` + `useEditorPreferences.ts` (`showSchemaDeltas`) |

---

## Part 12 — Frontend per-node field reference + UX audit

**Per-node field detail** — every field with type / default / placeholder / required / show-when conditions — is defined in the frontend config components themselves; read those when validating an individual node.

This Part 12 is the **summary + action list** — the cross-cutting findings that span multiple nodes and the prioritized fix-it backlog.

### 12.1 What's hardcoded vs. schema-driven

- **Hardcoded** components in `frontend/src/components/ConfigPanel.tsx` (~3000 lines, ~30 components) handle every user-visible step type in the palette. The dispatcher block (`{stepType === 'X' && <XConfig />}`) runs from line ~820 onward.
- **DynamicConfig** at `frontend/src/components/DynamicConfig.tsx` is the **graceful-degradation surface** for legacy / experimental / hidden node types whose backend `param_schema` exists but whose frontend component hasn't been added. No user-visible OSS palette item currently falls into this path.
- The **universal Settings tab** (every node, 11 fields) is defined inline in ConfigPanel.tsx (~line 633-776) — see Part 1.10 of this doc.
- The **Data Wrangler workspace** is the only full-bleed config (`frontend/src/components/data-wrangler/DataWranglerConfig.tsx`) and owns its own 3-pane layout instead of using the standard Parameters/Settings tab structure (Settings is still available as a tab — restored 2026-05-18).

### 12.2 22 UX flags consolidated

Pulled from the raw audit, ranked by user impact. Top 6 are concrete bugs; the rest are design polish.

#### Tier 1 — Real bugs (silent data loss, broken auth, leaked credentials)

| # | Where | Issue | Why it matters |
|---|---|---|---|
| **1** | `api_source`, `api_sink`, `s3_source/sink`, `kafka_source`, `ftp_source`, `email_sink`, `send_email` (no-connection branch), `http_request` | Password / Token / Secret / Key fields use plain `<input type="text">` — credentials visible on screen, captured in screenshots, copy-pasted into clipboard history. Only `SaaSConnectorConfig` honors a `secret` flag. | Security regression. Trivial fix: swap `type="text"` for `type="password"` and add an eye-toggle. |
| **2** | `api_sink` Auth Type dropdown | `oauth2` is selectable but renders **no follow-up fields** — user picks OAuth and ends up with broken auth silently. | Pipeline appears configured but 401s at runtime. |
| **3** | `webhook_trigger` Authentication dropdown | `basic_auth` selectable, **no Username/Password fields render** — same as #2. | Same as #2. |
| **4** | `validate` node (rule `in_range`, `regex`, `min_length`) | When the check requires a value, **no value field appears at all**. Rule schema is incomplete on the frontend. | User can't actually configure these checks. |
| **5** | `email_sink`, `send_email`, `slack_notify`, `ftp_source`, `kafka_source`, `warehouse_sink` | Both a **Connection picker** AND inline credential fields render. If both are filled, **no UI indicates which wins**. | Silent precedence bugs; hard to debug. |
| **6** | `code_script` sandbox | Static regex + restricted namespace only. (Already documented as Bucket D14 hardening path — 3 phases planned.) | Already triaged in [Addendum — Bucket D14](#bucket-d14--code_script-sandbox-hardening-path). |

#### Tier 2 — Required-marker drift (`*` mark inconsistency)

Several fields that **fail at runtime when blank** carry no `*` marker. From the raw audit:

- `transform` SQL Expression
- `filter` Condition (rules-mode only)
- `derived_column` Column Name + Expression (both required)
- `csv_source` Data File (mandatory, no `*`)
- `join` keys/clause when `key_mode` switches (the conditional required fields)
- `db_source` Schema/Table — no visual disabling when connection is empty

**Fix pattern:** every component that uses `<Field label="X">` should append ` *` to the label string when the field is functionally required. The existing components mix the two styles inconsistently.

#### Tier 3 — Three retry surfaces, no precedence

Retry handling is configured in **three places**:
- Universal **Settings tab** → Retry On Fail / Max Retries / Retry Delay / Retry Strategy
- **`retry_handler` node** → Max Retries / Initial Delay / Backoff Multiplier / On Exhausted
- **Per-node retry selects** on `api_source`, `api_sink`, `http_request`, `webhook_sink` (Retry Count / Max Retries)

All three default to **3**, but they have different field names, different backoff models, and no documented interaction. The runtime executor honors one of them per call site — no UI hint tells the user which.

#### Tier 4 — Duplicate / colliding concepts

- `validate` (column rule transform) and `validation` (Wait-for-File control node) — confusingly similar names; users picking one frequently mean the other.
- `output` (legacy node) is NOT in `HARDCODED_CONFIGS` but the `OutputConfig` function exists — orphaned fallback path; either retire or wire it.
- `copy_data` has both Source/Sink tabs AND a Mapping tab; the Mapping tab's `mapping_mode` is the **same param** as the SaaS sink's Field Mapping Mode — they silently overwrite each other.
- Per-node `On Error` (used by `api_sink`, `email_sink`, `slack_notify`, `foreach_loop`) is a **separate setting** from the universal Settings tab's `On Error`. Two selects can disagree.
- HTTP auth-token param is named `auth_token` in `http_request`, `bearer_token` in `api_source` / `api_sink` — same concept, three names.

#### Tier 5 — Missing affordances on transforms

- `sort` — no column-picker chips; user types `amount DESC, name ASC` as free-form text even when upstream columns are known. Inconsistent with other transforms.
- `typecast` — JSON-only editor; no structured column→type editor even though upstream columns are known. Compare with Schema Mapper or Data Wrangler Cast which both offer structured editors.
- `lookup` — no connection picker, no file picker; user types table/file name as free text.
- `data_wrangler.select` sub-step — comma-separated text input only; no column picker even though upstream columns are known to the workspace.
- `delta_source` — no connection picker; requires inline `storage_options` JSON instead of reusing saved S3/Azure connections.
- `flatten_explode.column` — no dropdown to pick the nested column from upstream schema.

#### Tier 6 — Conditional rendering quirks

- `ftp_source` SSH Private Key field shows even when Protocol is `ftp`/`ftps` (only used for `sftp`).
- `embedder` Hash Dimension shows always but is only meaningful when Provider is `hash`.
- `sample` — both Count and Fraction are optional; if both are blank, the node has no effect and no validation warning fires.
- `db_source` no-connection state shows an info banner but doesn't visually disable Schema / Table inputs.

#### Tier 7 — Empty states / discoverability

- `saas_connector` shows grey italic "No SaaS manifests loaded on the backend." with no link/help/CTA when zero manifests exist.
- `source` and `destination` (generic): picking a connection re-renders the panel with another node's full config stacked inline — two levels of "what node am I in?"
- `validate` rule editor — when picking a check, the value input doesn't auto-focus.

### 12.3 Recommended prioritized fixes (~14 hours total)

| Priority | Item | Effort |
|---|---|---|
| **P0** | Tier 1 #1: swap `type="text"` → `type="password"` on all credential fields (~8 components, one-line per field) | 1 hour |
| **P0** | Tier 1 #2, #3, #4: either render the missing auth/value fields, or remove the broken dropdown options | 2 hours |
| **P1** | Tier 1 #5: when both Connection picker AND inline credentials are filled, hide the inline ones (or show "Inline overrides connection") | 1 hour |
| **P1** | Tier 2: add `*` markers to every label whose backing field is required (`transform.expression`, `derived_column.name`/`expression`, `csv_source.file_path`, etc.) | 1 hour |
| **P1** | Tier 3: pick a single source-of-truth for retry config — recommend the universal Settings tab; remove the duplicate per-node retry selects on `api_*` / `http_request` / `webhook_sink`; keep `retry_handler` node for the override-this-step pattern, document precedence in its tooltip | 2 hours |
| **P2** | Tier 4: rename `validation` → `wait_for_file` to disambiguate from `validate`; retire orphaned `OutputConfig`; normalize auth-token param name across all HTTP-ish nodes | 2 hours |
| **P2** | Tier 5: wire column-picker chips into `sort`, `typecast`, `lookup`, `flatten_explode.column`, `data_wrangler.select` | 3 hours |
| **P2** | Tier 6: hide the conditional cruft (`ftp_source` SSH key under sftp only, `embedder` Hash Dimension under hash only) | 1 hour |
| **P3** | Tier 7: add empty-state CTAs to `saas_connector`, `validate` rule editor | 1 hour |

### 12.4 Per-node field reference — see companion

The full per-node field detail (every field, every default, every show-when condition) lives in the frontend config components. They cover:

```
Universal Settings Tab (every node)
Sources (csv_source, db_source, api_source, json_source, parquet_source,
         excel_source, xml_source, s3_source, kafka_source, ftp_source,
         gsheet_source, delta_source, adls_gen2_source, azure_blob_source,
         gcs_source, file_source, sharepoint_source, onedrive_source,
         gdrive_source, dropbox_source, box_source)
Sinks   (csv_sink, json_sink, excel_sink, s3_sink, kafka_sink, api_sink,
         webhook_sink, email_sink, delta_sink, warehouse_sink, db_sink,
         output, plus the *_sink variants of cloud-storage connectors)
Transforms (transform, filter, deduplicate, aggregate, sort, rename, typecast,
            derived_column, lookup, pivot, unpivot, validate, sample,
            conditional_split, flatten_explode, schema_mapper, data_quality,
            upsert, materialize)
Combine (join, union, window)
Control Flow (if_condition, switch_case, foreach_loop, until_loop, wait_delay,
              set_variable, execute_pipeline, retry_handler, fail,
              append_variable, filter_array, validation)
Action (http_request, code_script, copy_data, delete_data,
        get_metadata, send_email, slack_notify, file_system, execute_sql_task)
Generic Source / Destination
SaaS Connector
AI / Semantic (embedder, llm_guardrail, semantic_router)
Data Wrangler Workspace (filter / select / rename / cast / derive / group_by sub-steps)
Schema-driven (DynamicConfig) — graceful-degradation surface, no current OSS palette items
```

Each entry: tab layout, field count, full field table, optional UX flag at the bottom.

---

### File index updates (round 3)

| Concern | File |
|---|---|
| UX-flag triage + prioritized fix list | This doc, Part 12 |

---

## Addendum 3 — 2026-05-18 Tier-1 & Tier-2 UX fixes (review-pass #3)

Four external reviews of Part 12 converged on the same priorities. All Tier-1 (P0) and Tier-2 (P1) items shipped this session. Tier-2+ refactors documented as P2 deferred work.

### Shipped this round (8 items)

| # | Item | Effort | Surface |
|---|---|---|---|
| **P0-1** | `<SecretInput>` primitive + 18 credential sites swapped (passwords, tokens, secret keys, webhook URLs) | 30 min | ConfigPanel.tsx |
| **P0-2** | Removed `oauth2` from api_sink Auth Type + `basic_auth` from webhook_trigger Auth (both were selectable but rendered no follow-up fields → false-positive saved config) | 5 min | ConfigPanel.tsx |
| **P0-3** | Connection precedence — `email_sink` + `slack_notify` now hide inline credentials when a Connection is picked, with a banner explaining where to edit them | 20 min | ConfigPanel.tsx |
| **P0-4** | Removed 5 redundant per-node retry surfaces (`api_source`, `api_sink`, `webhook_sink`, `http_request`). Two retry tiers remain: Universal Settings tab (default) + `retry_handler` node (Advanced palette only — explicit override) | 20 min | ConfigPanel.tsx |
| **P0-5** | `*` markers added: `derived_column.{name,expression}`, `csv_source.file_path`, `filter.condition`, `transform.expression`, `join.{join_key,mapped_keys,custom_on}` per key_mode | 15 min | ConfigPanel.tsx |
| **P1-6** | `ValidateConfig` now renders a value input below the column/check row when the check requires one (`in_range`, `regex`, `min_length`, `max_length`, comparator ops). Added `max_length` to the check picker too. | 15 min | ConfigPanel.tsx |
| **P1-7** | `switchAuthType()` state-sanitation helper — when user changes `auth_type`, ALL auth keys (`bearer_token`, `username`, `password`, `api_key_*`, `auth_token`, `auth_user`, `auth_pass`) get `undefined`'d in the same set call. Prevents the dirty-payload bug Review 2 flagged. Wired into all 3 auth_type selects. | 15 min | ConfigPanel.tsx |
| **P1-8** | Removed both `Field Mapping Mode` selectors from `copy_data` Sink-tab SaaS branches. Mapping tab is now the single source of truth for `mapping_mode`; no more silent overwrites. | 10 min | ConfigPanel.tsx |

### Deferred to P2 (documented for next planning cycle)

| Item | Why deferred | Effort |
|---|---|---|
| **P2-A — Node Form SDK** (composable field primitives: `<AuthSection>`, `<MappingRepeater>`, `<KeyValueRepeater>`, `<SqlEditor>`, `<ColumnMultiSelect>`) | Multi-day refactor across 30 components; needs design alignment on API surface | ~1 week + 1-2 weeks migration |
| **P2-B — Move ad-hoc transforms INTO Data Wrangler** (`filter`, `sort`, `rename`, `typecast`, `derived_column`, `deduplicate`, `sample`, `flatten_explode` as sub-steps instead of canvas nodes) | Strategic product call; tightens palette by 8 items but breaks user muscle memory; migration story needed for existing pipelines | ~2 weeks |
| **P2-C — Schema-aware Data Wrangler sub-steps** (column-picker chips, propagate sub-step schema diffs forward, warn on broken refs to dropped columns) | Bounded but needs careful state management; B7 already handles the disabled-step case but not active-step propagation | ~3-5 days |
| **P2-D — Replace remaining raw JSON textareas** (`typecast` column→type, `headers` on API/HTTP nodes, `storage_options` on delta, `namespaces` on xml_source, fallback `rename` JSON) | Best bundled with P2-A so structured editors come from the Form SDK | ~2-3 days as part of P2-A |
| **P2-E — Canonical field vocabulary** (`auth.type` / `auth.bearer_token` / `auth.password` namespace instead of inconsistent `token`/`auth_token`/`bearer_token`) | Needs migration shim for existing saved workflows that use legacy names | ~1-2 days |

### Connection-precedence remainders

The P0-3 fix covered `email_sink` and `slack_notify` (the worst-flagged). Three more nodes still show both Connection picker + inline credentials simultaneously:

- `ftp_source` — Host/Port/Username/Password are always shown
- `kafka_source` — Bootstrap Servers + SASL credentials always shown
- `warehouse_sink` — Connection String + Credentials JSON always shown

These have more complex layouts (some inline fields are NOT credentials and should stay visible). Slated for the same pass as P2-A when the `<AuthSection>` primitive is extracted.

---

### File index updates (round 4)

| Concern | File |
|---|---|
| `<SecretInput>` primitive | `frontend/src/components/ConfigPanel.tsx` (function near top, after `TextInput`) |
| `switchAuthType()` state-sanitation helper | `frontend/src/components/ConfigPanel.tsx` (above `SecretInput`) |
| Per-fix code locations | Each marked with `/* P0-X (2026-05-18): ... */` comments in `ConfigPanel.tsx` |

---

## Addendum 4 — 2026-05-18 Continuation pass

Three follow-on items from Addendum 3's deferred backlog landed in this session.

### P0-3 finisher — connection precedence on the remaining 3 nodes

`ftp_source`, `kafka_source`, and `warehouse_sink` had the "Connection picker + inline credentials both visible" problem. Each had its own layout subtleties — non-credential inline fields that should stay visible — so they couldn't be batch-fixed in Addendum 3. Now gated:

| Node | When connection set, hidden | Always visible |
|---|---|---|
| `ftp_source` | Host, Port, Username, Password, SSH Private Key | Remote Path, Protocol, File Format |
| `kafka_source` | Bootstrap Servers, Security Protocol, SASL Mechanism, SASL Username, SASL Password | Topic, Operation, Consumer Group, Offset config, Max Messages, Value Deserializer |
| `warehouse_sink` | Warehouse Type, Connection String / DSN, Credentials JSON | Schema, Table, Write Mode, Primary Keys, Batch Size, Pre-SQL, Post-SQL, Column Mapping |

Each shows the same explanatory banner pattern as Addendum 3's `email_sink`:
> _"Using bootstrap servers + SASL credentials from this connection. Topic + consumer-side knobs below still apply per-pipeline."_

Also fixed the `ftp_source` SSH Private Key tier-6 issue at the same time — it's now only visible when **Protocol = `sftp`** (was always visible; ignored for ftp/ftps).

### P2-C — Schema-aware Data Wrangler sub-steps

Three of the six sub-step forms (`select`, `rename`, `cast`) now consume the workspace's `incomingColumns` array. The Data Wrangler workspace already passes it to `<IncomingColumnsStrip>` above each step's form — extending the same prop to the per-op forms turned out cheap.

| Sub-step | Before | After |
|---|---|---|
| `select` | Comma-separated text input ("customer_id, order_date, amount") | Column-chip multi-select with **Select all** / **Clear** buttons; falls back to text mode when no upstream columns are known yet (pre first-preview). Shows "N of M columns selected" footer. |
| `rename` | Two free-text inputs per row | Left input now has a `<datalist>` of upstream columns for autocomplete; right stays free-text (it's a new name) |
| `cast` | Free-text "column" input | `<select>` populated from upstream columns with type hint (`amount (DOUBLE)`); falls back to text input when no columns are known |
| `filter` | SQL textarea | unchanged — the `IncomingColumnsStrip` above already lets users click-to-copy column names |
| `derive` | Two free-text inputs (name + expression) | unchanged — name is a NEW column so no picker applies; expression stays free-form SQL |
| `group_by` | Comma-separated keys + aggregations repeater | unchanged for v1 — keys are comma-separated text, aggregations have function + alias inputs only |

`derive` and `group_by` are intentionally left for the next pass — they're more complex (expressions need column chips below the textarea like Transform; group_by aggregations need a column dropdown per row). Tracked as residual P2-C work.

### P2-E — Canonical auth-field vocabulary (foundation)

New file: [`frontend/src/utils/authVocabulary.ts`](../../frontend/src/utils/authVocabulary.ts).

Single canonical name per auth concept:

| Canonical (nested) | Legacy names absorbed |
|---|---|
| `auth.type` | `auth_type` |
| `auth.bearer_token` | `bearer_token`, `auth_token`, `token` |
| `auth.username` | `username`, `auth_user`, `smtp_user` |
| `auth.password` | `password`, `auth_pass`, `smtp_pass`, `sasl_password` |
| `auth.api_key_header` | `api_key_header` |
| `auth.api_key_value` | `api_key_value`, `api_key` |

Two idempotent migration shims:
- `normalizeOnLoad(params)` — flat legacy → nested canonical. Strips the absorbed legacy keys so the IR stays clean. Infers `auth.type` from which credential field is populated when missing.
- `denormalizeForBackend(params)` — nested canonical → flat legacy. Called at save time so the backend executor (which still reads the old names) keeps working unchanged. Zero-impact wire-format migration.

Plus `isCanonical(params)` and `summarizeAuth(auth)` helpers for dev tools.

**Status: foundation-only.** No call sites consume it yet. The value lands when the P2-A `<AuthSection />` primitive ships and switches to the canonical shape, OR when a future migration pass normalizes the existing nodes one at a time. Both `normalizeOnLoad` and `denormalizeForBackend` are idempotent, so they can be inserted into `loadWorkflow` / save paths without breaking anything currently working.

### Still deferred

| Item | Why | Effort |
|---|---|---|
| **P2-A — Form SDK** (`<AuthSection>`, `<MappingRepeater>`, `<KeyValueRepeater>`, `<SqlEditor>`, `<ColumnMultiSelect>` extracted as reusable primitives) | Genuine 1–3 week refactor across 30 components; needs design alignment on the API surface | ~1 week + 1–2 weeks migration |
| **P2-B — Move ad-hoc transforms INTO Data Wrangler** (`sort`, `dedupe`, `sample`, `flatten` as new sub-step types; retire from canvas palette) | 2-week UX direction shift; affects user muscle memory; needs migration for existing pipelines that chain these as canvas nodes | ~2 weeks |
| **P2-C residual** — Data Wrangler `derive` expression column chips + `group_by` aggregation column dropdowns | Bounded but better done together with a small Form-SDK extraction | ~1 day |
| **P2-D — Raw JSON textareas replaced with structured editors** (typecast standalone node, headers, storage_options, namespaces) | Best bundled with P2-A so the structured editors come from the Form SDK | ~2–3 days as part of P2-A |

---

### File index updates (round 5)

| Concern | File |
|---|---|
| Canonical auth-field vocabulary + migration shims | `frontend/src/utils/authVocabulary.ts` |
| Sub-step column awareness | `frontend/src/components/data-wrangler/DataWranglerConfig.tsx` (`SelectForm`, `RenameForm`, `CastForm` now accept `incomingColumns`) |
| Connection precedence (ftp/kafka/warehouse) | `frontend/src/components/ConfigPanel.tsx` (each marked with `/* P0-3 finisher */`) |

---

## Addendum 5 — 2026-05-18 Form-SDK starter + Wrangler expansion

The previously-deferred P2 items shipped this pass.

### P2-C residual — Wrangler `derive` + `group_by` now schema-aware

- **`DeriveForm`** — beneath each expression input, renders clickable upstream column chips (truncated to 12 + "+N more"). Clicking a chip inserts the column name at the current cursor position (preserves selection). Big DX upgrade — `split_part(email, '@', 2)` builds without retyping.
- **`GroupByForm`** — keys are now a column-chip multi-select when upstream columns are known (falls back to comma-separated text). Aggregation rows have a column `<select>` (with `*` for COUNT) instead of free text.

All six Wrangler sub-step forms (`filter`, `select`, `rename`, `cast`, `derive`, `group_by`) are now schema-aware.

### P2-D — Raw JSON textareas replaced with structured editors

New shared primitive `<KeyValueRepeater>` (drop-in replacement for "edit this JSON object as text" textareas). Renders Key | Value rows with add/remove buttons; round-trips to `Record<string, string>`. Pass `secretValues={true}` to mask values via `<SecretInput>` (used for storage_options).

Applied:

| Site | Before | After |
|---|---|---|
| `api_source` Headers | JSON textarea with `{"Accept": "application/json"}` placeholder | `<KeyValueRepeater>` |
| `api_sink` Headers | JSON textarea | `<KeyValueRepeater>` |
| `webhook_sink` Headers | JSON textarea | `<KeyValueRepeater>` |
| `xml_source` Namespaces | JSON textarea with `{"ns": "http://example.com/ns"}` | `<KeyValueRepeater>` (prefix/URI pairs) |
| `delta_source` Storage Options | JSON textarea with credentials in plain text | `<KeyValueRepeater secretValues={true}>` |
| `delta_sink` Storage Options | same | same |
| `typecast` (standalone node) | JSON textarea `{"amount": "DOUBLE", "id": "INTEGER"}` | structured column→type table with column dropdown + type select per row (matches Data Wrangler's `cast` sub-step) |

Webhook_sink's `secret` field also swapped TextInput → SecretInput (was missed in the P0-1 sweep).

### P2-A — `<AuthSection>` primitive + migration

New primitive `<AuthSection params onChange excludeTypes?>`:

- Renders Auth Type select + matching credential fields (Bearer / Username+Password / API Key Header+Value)
- Uses `switchAuthType()` for state sanitation (stale credential keys nulled on switch)
- Uses `<SecretInput>` for all credential masking
- Single source of truth — replaces ~25 lines of conditional inline-auth rendering per consumer

Migrated:

- **`api_source`** — inline auth block (lines 3947-3966 → 1 line)
- **`api_sink`** — inline auth block (lines 5705-5728 → 1 line)

Not yet migrated:

- **`http_request`** — uses non-canonical param names (`auth_token` / `auth_user` / `auth_pass` instead of `bearer_token` / `username` / `password`). Needs a key-translation wrapper. Tracked as residual.

### P2-B — `sort` / `dedupe` / `sample` / `flatten` as Wrangler sub-step types

The Wrangler now hosts 10 sub-step types (up from 6). Four new ops:

| Op | Backend SQL | Frontend form |
|---|---|---|
| `sort` | `SELECT * FROM (…) ORDER BY col1 ASC, col2 ASC` | Column-chip multi-select + Direction picker (ASC/DESC, applies to all) |
| `dedupe` | `SELECT * EXCLUDE (__dedup_rn) FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY key ORDER BY 1 {ASC\|DESC}) AS __dedup_rn FROM …) WHERE __dedup_rn = 1` | Column-chip key multi-select + Strategy (keep_first / keep_last) |
| `sample` | `LIMIT N` (first) or `USING SAMPLE N ROWS` (random) | Method select (first/random) + count number input |
| `flatten` | `SELECT * EXCLUDE (col), (col).* FROM …` (with optional `keep_original` to keep both) | Column dropdown with STRUCT/MAP highlighted as optgroup, optional prefix, keep-original checkbox |

Both frontend forms + backend compilers wired. `compile_wrangle` registers all 10 ops in `_COMPILERS`.

Standalone canvas nodes for `sort` / `deduplicate` / `sample` / `flatten_explode` remain in the palette for backwards compatibility — they're not retired. Going forward, users building a typical "wash my CSV" flow should reach for the Wrangler.

### Net change

| File | Lines added | Lines removed |
|---|---|---|
| `frontend/src/components/ConfigPanel.tsx` | ~190 | ~95 (auth blocks collapsed via AuthSection; headers JSON textareas removed) |
| `frontend/src/components/data-wrangler/DataWranglerConfig.tsx` | ~340 | ~10 |
| `backend/revoluzen_flow/nodes/data_wrangler.py` | ~80 | 0 |

### Verification

- ✓ Zero console errors after HMR of all 3 changed files
- ✓ All 4 new Wrangler form components defined (`SortForm`, `DedupeForm`, `SampleForm`, `FlattenForm`)
- ✓ All 4 backend compilers defined (`_compile_sort`, `_compile_dedupe`, `_compile_sample`, `_compile_flatten`) and registered in `_COMPILERS`
- ✓ `AuthSection` + `KeyValueRepeater` primitives defined in ConfigPanel.tsx
- ✓ api_source + api_sink no longer contain inline auth blocks (verified by grep)

### Still residual

- `http_request` AuthSection migration (needs key-translation wrapper) — ~30 min
- Form-SDK extraction to a dedicated `components/forms/` module — current primitives live inline in ConfigPanel.tsx. The migration to a real module is mechanical (cut-paste + add imports) but adds churn across 30+ consumers. Slated for a focused refactor pass.
- `flatten` runtime prefix handling — the compiler currently ignores the `prefix` field because field names aren't statically known at compile time. The executor wrapper should apply the prefix at runtime when it sees the resolved struct's actual field set.

---

### File index updates (round 6)

| Concern | File |
|---|---|
| `<AuthSection>` primitive | `frontend/src/components/ConfigPanel.tsx` (above `KeyValueRepeater`) |
| `<KeyValueRepeater>` primitive | `frontend/src/components/ConfigPanel.tsx` (above `SecretInput`) |
| 4 new Wrangler sub-step forms | `frontend/src/components/data-wrangler/DataWranglerConfig.tsx` (`SortForm`, `DedupeForm`, `SampleForm`, `FlattenForm`) |
| 4 new Wrangler backend compilers | `backend/revoluzen_flow/nodes/data_wrangler.py` (`_compile_sort`, `_compile_dedupe`, `_compile_sample`, `_compile_flatten`) |

---

## Addendum 6 — 2026-05-19 P2 residual closeout

Three residuals from Addendum 5 closed. **Form-SDK extraction** explicitly deferred to **Plus v2.0** per memory note (NOT Plus v1.0 GA) — keep the primitives inline in OSS forever.

### #1 — `http_request` migrated to `<AuthSection>` (with key-translation wrapper)

http_request's backend reads non-canonical names (`auth_token` / `auth_user` / `auth_pass`) instead of the AuthSection vocabulary (`bearer_token` / `username` / `password`). Rather than fork the primitive, the consumer adapts:

```ts
// View layer: surface legacy values to AuthSection under canonical names
const adaptedParams = {
  ...params,
  bearer_token: params.bearer_token ?? params.auth_token,
  username: params.username ?? params.auth_user,
  password: params.password ?? params.auth_pass,
};

// Write layer: rewrite canonical writes back to http_request's legacy keys
const HTTP_AUTH_KEY_MAP = {
  bearer_token: 'auth_token',
  username: 'auth_user',
  password: 'auth_pass',
};
const adaptedOnChange = (patch) => {
  const out = {};
  for (const [k, v] of Object.entries(patch)) {
    const legacy = HTTP_AUTH_KEY_MAP[k];
    if (legacy) { out[legacy] = v; out[k] = undefined; }
    else out[k] = v;
  }
  onChange(nodeId, out);
};

return <AuthSection params={adaptedParams} onChange={adaptedOnChange} />;
```

Same UX as api_source / api_sink — single dropdown + matching credential fields, masked secrets, switchAuthType state sanitation. Backend wire format unchanged: http_request still emits `auth_token`, the executor reads `auth_token`. Zero migration needed on existing pipelines.

All three HTTP-ish nodes (api_source, api_sink, http_request) now share one auth UI implementation.

### #3 — `flatten` runtime prefix resolved

`_compile_flatten` previously ignored the `prefix` field because struct field names aren't statically known at SQL compile time. Now resolves via DuckDB introspection:

```python
def _compile_flatten(prev_sql, config, alias, *, conn=None):
    ...
    if prefix and conn is not None:
        probe = conn.sql(f"SELECT {expansion} FROM ({prev_sql}) LIMIT 0")
        field_names = list(probe.columns)
        if field_names:
            aliased = ", ".join(f"{_q(column)}.{_q(f)} AS {_q(prefix + f)}" for f in field_names)
            return f"SELECT * EXCLUDE ({_q(column)}), {aliased} FROM ({prev_sql}) AS {alias}"
    # Fallback: un-prefixed expansion if no conn or struct introspection fails
    ...
```

`compile_wrangle` signature extended with `conn` kwarg (default `None` for graceful degradation in dry-run / test contexts). Both call sites in `DataWranglerNode.execute()` and `preview_steps()` now pass `ctx.conn` / `conn` respectively.

Zero-row probe is cheap (DuckDB short-circuits LIMIT 0) so prod runs don't take a perf hit. If introspection fails (column isn't actually a STRUCT, conn unavailable), falls back to the un-prefixed `(col).*` path — flatten still works, prefix just gets ignored. Production wrangler runs always carry a conn so the prefix is honored.

### #4 — Tier-7 empty-state CTAs

#### `saas_connector` empty state

Was: grey one-liner "No SaaS manifests loaded on the backend." with no help.

Now: structured empty card with:
- Explanation that manifests live in `backend/connectors/manifests/` and OSS doesn't bundle pre-built ones (every connector is open source)
- Link to `/help#docs/connectors.md` ("Read the connector manifest guide")
- Link to the GitHub manifest directory ("Browse community manifests")
- Fallback hint pointing users to the HTTP Request node for one-off API calls that don't need a manifest

#### `validate` rule value field auto-focus

When the user picks a value-requiring check (`in_range` / `regex` / `min_length` / `max_length` / comparator ops), the just-rendered value input auto-focuses (only when value is empty — doesn't steal focus from existing values during re-render). Saves a tab keypress per rule.

### Plus v2.0 deferral (form-SDK extraction)

The reusable primitives (`<AuthSection>`, `<KeyValueRepeater>`, `<SecretInput>`, the four new Wrangler sub-step forms, `authVocabulary`, etc.) stay **inline in OSS** indefinitely. Extraction to a dedicated `frontend/src/components/forms/` module is **slated for Plus v2.0** — NOT shipped with Plus v1.0 GA (Nov 2026).

Why: Plus v1.0 ships paid value (governance / RBAC / CDC / SCD2 backfill / checkpointing / OIDC / vault / sandbox / drift). Plus v2.0 is where custom-node-form authoring + white-label theming + an `@revoluzen_flow/forms` npm package become real customer-facing features that justify the refactor.

Until then: don't touch primitive file locations. The Plus v2.0 form-SDK extraction decision is tracked in the internal Plus roadmap.

---

### File index updates (round 7)

| Concern | File |
|---|---|
| http_request AuthSection wrapper (legacy key translation) | `frontend/src/components/ConfigPanel.tsx` (inside `HttpRequestConfig`) |
| `_compile_flatten` runtime prefix resolution + `compile_wrangle` `conn` kwarg | `backend/revoluzen_flow/nodes/data_wrangler.py` |
| `saas_connector` empty-state CTAs | `frontend/src/components/ConfigPanel.tsx` (inside `SaaSConnectorConfig`) |
| `validate` rule value auto-focus | `frontend/src/components/ConfigPanel.tsx` (inside `ValidateConfig`) |
