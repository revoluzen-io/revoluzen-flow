import { create } from 'zustand';
import {
  type Node,
  type Edge,
  type OnNodesChange,
  type OnEdgesChange,
  type OnConnect,
  applyNodeChanges,
  applyEdgeChanges,
  addEdge,
  MarkerType,
} from '@xyflow/react';
import { api } from '../api/client';
import { answersClarifyCard, askPlanner, pendingDraftIndex, type ChatDraft } from '../ai/plannerChat';
import { toast } from '../components/Toast';
import { uiPrompt } from '../ui/dialog';
import { parsePipelineIntent, parseModification, classifyIntent } from '../ai/pipelineBuilder';
import { validateWorkflow, type ValidationIssue } from '../utils/validateWorkflow';
import { branchPortsFor, resolveSourceHandle } from '../utils/branchPorts';
import { LINK_STYLES, edgeToConnection, linkCondition, nextLinkCondition } from '../utils/linkCondition';
import { navigateTo } from '../router';
import { buildConversationPayload } from '../util/conversationSummary';
import { allowSafeWrites } from '../ai/safeWritesSetting';
import type { ClarificationPayload, ClarifyChoices } from '../components/agent/ClarifyCard';
import { NOTE_SIZE, areasOf, newAreaId, type CanvasArea } from '../utils/canvasAreas';

// 2026-05-19 (OSS-8 of PAGE_BY_PAGE_AUDIT.md): name-prompt loop folded
// into the store so the standalone `utils/requireNamedWorkflow.ts` shim
// can be deleted. Single source of truth for the locked 2026-05-09 "no
// silent pipeline create" rule. Returns the cleaned name, or null if the
// user cancelled. Side-effect: writes the cleaned name to the store on
// success so the immediately-following `api.createWorkflow(name, ...)`
// call uses the right value.
const PLACEHOLDER_NAME = 'untitled pipeline';
async function promptForWorkflowName(
  getState: () => { workflowName: string; setWorkflowName: (n: string) => void },
): Promise<string | null> {
  // Pull existing names once so the duplicate check is client-side and
  // immediate. Failure is non-fatal — backend will still reject if
  // anything slips through.
  let existing: string[] = [];
  try {
    const wfs = await api.listWorkflows();
    existing = (wfs || [])
      .map((w: any) => String(w?.name || '').trim().toLowerCase())
      .filter(Boolean);
  } catch {
    /* network glitch — fall through with empty set */
  }
  let attempt = 0;
  let cleaned = '';
  // eslint-disable-next-line no-constant-condition
  while (true) {
    const message = attempt === 0
      ? "Give this pipeline a name before we save it so it's easy to find later."
      : `"${cleaned}" is already used by another pipeline. Pick a different name.`;
    const proposed = await uiPrompt({
      title: 'Name your pipeline',
      message,
      placeholder: 'Customer sync',
      defaultValue: '',
      confirmLabel: 'Save',
    });
    if (!proposed) return null;
    cleaned = proposed.trim();
    if (!cleaned) return null;
    const lower = cleaned.toLowerCase();
    if (lower === PLACEHOLDER_NAME) { attempt += 1; continue; }
    if (existing.includes(lower)) { attempt += 1; continue; }
    break;
  }
  getState().setWorkflowName(cleaned);
  // Flush microtask so the immediate createWorkflow read sees the new value.
  await new Promise<void>((resolve) => setTimeout(resolve, 0));
  return cleaned;
}

// 2026-05-19 (P2 #13 of PAGE_BY_PAGE_AUDIT.md): undo/redo snapshot
// cloning. `structuredClone` is ~2× faster than JSON round-trips on a
// 50-node canvas and preserves Map / Set / Date / typed arrays — JSON
// silently dropped those (today no callsite stores them, but the IR is
// growing). Falls back to JSON for environments where structuredClone
// isn't available (older jsdom test runners). The function is exported
// from this module's top scope so both `pushUndoState` and the undo /
// redo handlers can share one implementation.
function cloneSnap<T>(value: T): T {
  if (typeof structuredClone === 'function') {
    try {
      return structuredClone(value);
    } catch {
      /* fall through to JSON for non-serialisable edge cases */
    }
  }
  return JSON.parse(JSON.stringify(value));
}

/**
 * Walks the DAG forward from each seed node, returning the union of the
 * seeds + all reachable descendants. Used by the schema-cache scoped
 * invalidation in onNodesChange / onEdgesChange so structural changes
 * only flush the cache entries that actually changed semantically.
 *
 * `edges` is the pre-change edge list — callers must compute the scope
 * BEFORE applying the change, since e.g. a removed edge's descendant
 * tree is only walkable from the old edges. Cycles are safe (visited
 * set). Returns an empty Set if no seeds.
 */
function invalidationScope(seedIds: string[], edges: Edge[]): Set<string> {
  const out = new Set<string>();
  if (seedIds.length === 0) return out;
  const stack = [...seedIds];
  while (stack.length > 0) {
    const cur = stack.pop()!;
    if (out.has(cur)) continue;
    out.add(cur);
    for (const e of edges) {
      if (e.source === cur && !out.has(e.target)) {
        stack.push(e.target);
      }
    }
  }
  return out;
}

// ── Dependency-ordered execution reveal ────────────────────────────────
//
// The backend runs the whole DAG in one blocking call and returns every
// step's result at once, so a naive UI marks all nodes "running" together
// and then "done" together — the user never sees the pipeline progress.
// Instead we replay the run in the order it actually happened: group nodes
// into topological levels (Kahn), and light each level up as "running" only
// after its upstream levels have resolved, then settle each node to its real
// step_results status. Nodes with no result (upstream failed → they never
// ran) settle straight to pending without ever flashing "running".
//
// A module-level token lets a new run (or a Stop) abort an in-flight reveal
// so stale timers can't stomp fresh statuses.
// One counter per editor tab, so a run started in one tab cannot cut short
// the reveal of a run that is still finishing in another.
const _revealTokens = new Map<string, number>();
function nextReveal(key: string | null): number {
  const k = key ?? '';
  const v = (_revealTokens.get(k) || 0) + 1;
  _revealTokens.set(k, v);
  return v;
}
function currentReveal(key: string | null): number {
  return _revealTokens.get(key ?? '') || 0;
}
const _sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function topoLevels(nodes: Node[], edges: Edge[]): string[][] {
  const ids = new Set(nodes.map((n) => n.id));
  const indeg = new Map<string, number>();
  const out = new Map<string, string[]>();
  nodes.forEach((n) => { indeg.set(n.id, 0); out.set(n.id, []); });
  edges.forEach((e) => {
    if (ids.has(e.source) && ids.has(e.target)) {
      out.get(e.source)!.push(e.target);
      indeg.set(e.target, (indeg.get(e.target) || 0) + 1);
    }
  });
  const levels: string[][] = [];
  const seen = new Set<string>();
  let frontier = nodes.filter((n) => (indeg.get(n.id) || 0) === 0).map((n) => n.id);
  while (frontier.length) {
    levels.push(frontier);
    frontier.forEach((id) => seen.add(id));
    const next: string[] = [];
    frontier.forEach((id) => {
      (out.get(id) || []).forEach((t) => {
        indeg.set(t, (indeg.get(t) || 0) - 1);
        if ((indeg.get(t) || 0) === 0 && !seen.has(t)) next.push(t);
      });
    });
    frontier = next;
  }
  // Any nodes left unseen sit in a cycle — reveal them last as one group so
  // the animation still terminates.
  const leftover = nodes.filter((n) => !seen.has(n.id)).map((n) => n.id);
  if (leftover.length) levels.push(leftover);
  return levels;
}

/** Returns a copy of `schemas` with the given step IDs removed. */
function pruneSchemas<T>(
  schemas: Record<string, T>,
  drop: Set<string>,
): Record<string, T> {
  if (drop.size === 0) return schemas;
  const out: Record<string, T> = {};
  for (const [k, v] of Object.entries(schemas)) {
    if (!drop.has(k)) out[k] = v;
  }
  return out;
}

/** The schema entries invalidated by editing `nodeId`'s params. */
function schemaEditScope(
  nodeId: string,
  schemas: Record<string, { is_source?: boolean }>,
  edges: Edge[],
): Set<string> {
  const scope = invalidationScope([nodeId], edges);
  if (!schemas[nodeId]?.is_source) scope.delete(nodeId);
  return scope;
}

export interface StepResult {
  step_id: string;
  status: string;
  row_count: number;
  columns: string[];
  sample_data: Record<string, any>[];
  schema_info: Array<{ name: string; type: string; nullable: boolean }>;
  error: string | null;
  duration_ms: number;
  /** Set to 'sample' when a Sample run short-circuited this step's side
   *  effect. The step still reports success with its passthrough rows,
   *  so this is the only way to tell a write that happened from one that
   *  was skipped. */
  skipped_reason?: string | null;
}

/** One sub-step's preview output inside a Data Wrangler node. */
export interface WranglerPreviewStep {
  index: number;
  op?: string;
  label: string;
  row_count: number;
  columns: Array<{ name: string; type: string }>;
  schema_delta: {
    added: Array<{ name: string; type: string }>;
    removed: string[];
    retyped: Array<{ name: string; from: string; to: string }>;
  };
  sample_data?: Array<Record<string, unknown>>;
}

/** Per-wrangler-node preview cache. selectedStepIndex defaults to the last step. */
export interface WranglerPreviewEntry {
  steps: WranglerPreviewStep[];
  selectedStepIndex: number;
  sample_rows: number;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  // A pipeline the chat drafted. Nothing is saved or put on the canvas until
  // the user applies it from the card under this message.
  draft?: ChatDraft;
  // Optional trace of which tools the agent invoked to produce this
  // reply. Rendered as a small footer beneath the assistant message
  // ("Inspecting pipeline · Validating · 2 steps") so the user can
  // see WHY the answer is grounded in real state vs. just guessed.
  // Only present on assistant turns that came from /api/ai/agent.
  tool_steps?: Array<{ tool_name: string; outcome: string; latency_ms?: number }>;
  // Phase 3.1 (May 18 2026) — when intent === 'clarify_first', the
  // backend returns a structured question set. The chat panel renders
  // <ClarifyCard /> instead of the markdown body so the user can
  // pick chips one-click. Submitted answers post back as a normal
  // chat message and the backend bridges via clarify_to_template.
  clarification?: ClarificationPayload;
}

/**
 * Pipeline parameter declaration. Mirrors backend `WorkflowParameter`:
 * a typed input variable that step params can reference via
 * `${param.<name>}`, overridable per-run via the API or scheduler.
 */
export interface WorkflowParameter {
  name: string;
  type: 'string' | 'int' | 'float' | 'bool' | 'json';
  default: string | number | boolean | null;
  description: string;
  required: boolean;
  /** Keep the default encrypted and show it as dots. A name that says it holds a secret is treated that way without this. */
  secret?: boolean;
}

interface WorkflowState {
  // Canvas
  nodes: Node[];
  edges: Edge[];
  onNodesChange: OnNodesChange;
  onEdgesChange: OnEdgesChange;
  onConnect: OnConnect;
  /** `onConnect` without the undo checkpoint — for callers that already
   *  took one (see `addNode`'s auto-wire). */
  _connectNoUndo: OnConnect;
  /** Set/clear the per-edge table alias (SQL Transform table name) for the
   *  edge between two steps. Empty alias clears it. */
  updateEdgeAlias: (fromStepId: string, toStepId: string, alias: string) => void;
  /** The next of On Success, On Failure and Always, for one link. */
  cycleEdgeCondition: (edgeId: string) => void;

  // Workflow
  workflowId: string | null;
  workflowName: string;
  // Product surface currently using the editor canvas.
  // - pipeline: normal workflow authoring.
  // - file_data_prep: one-time/manual file preparation that loads an
  //   uploaded file into a managed table.
  // - pipeline_data_prep: source-dataset preparation that remains part
  //   of a pipeline so the cleaning steps run on every execution.
  editorSurface: 'pipeline' | 'file_data_prep' | 'pipeline_data_prep';
  setEditorSurface: (surface: WorkflowState['editorSurface']) => void;
  // What a file's Data Prep was opened from: its first save records it, so
  // the pipeline reopens as Data Prep and its table knows its file.
  scaffoldMetadata: Record<string, unknown> | null;
  // Project this workflow lives in. null means "use the default
  // project" — only matters at create time (the toolbar's project
  // picker writes here, ensureWorkflow forwards it to the backend).
  projectId: string | null;
  setProjectId: (id: string | null) => void;
  // Folder under the chosen project. Picked via the EditorContextBar's
  // expandable project list. Persisted after createWorkflow by calling
  // moveWorkflowsToFolder so the new row lands in the right folder.
  folderId: string | null;
  setFolderId: (id: string | null) => void;
  version: number;
  // Lifecycle status — drives which actions are enabled in the
  // toolbar. 'draft' is the initial state; 'published' unlocks
  // scheduling (Free) and Deploy/PROD promotion (Plus). Backend
  // values: draft | testing | published | failed | archived.
  status: string;
  setStatus: (status: string) => void;
  // On a published pipeline: the version that is live, and whether the newest
  // saved version is a draft of changes beside it.
  publishedVersion: number | null;
  hasUnpublishedChanges: boolean;
  markPublished: (version?: number | null) => void;
  // Throw away the saved draft and show what is live again.
  discardDraft: () => Promise<void>;
  // Pipeline-level parameters. Empty = pipeline takes no inputs.
  parameters: WorkflowParameter[];
  setParameters: (params: WorkflowParameter[]) => void;

  // Sticky notes (utils/canvasAreas.ts). Saved with the pipeline, but kept
  // apart from `nodes`: every one of those is a step.
  areas: CanvasArea[];
  selectedAreaId: string | null;
  /** The note being written. */
  namingAreaId: string | null;
  addNote: (at: { x: number; y: number }) => void;
  updateArea: (id: string, change: Partial<CanvasArea>) => void;
  deleteArea: (id: string) => void;
  selectArea: (id: string | null) => void;
  setNamingArea: (id: string | null) => void;

  // Selection & Preview
  selectedNodeId: string | null;
  stepResults: Record<string, StepResult>;
  // N1 — Pinned data per node. When a node is pinned, its result here
  // overrides anything in stepResults so the user keeps the working
  // sample they tested with even after running again or tweaking
  // downstream. Backend integration (sending pinned overrides on the
  // next run so it doesn't re-execute the pinned node) is a follow-up;
  // round 1 just preserves the visible preview across upstream edits.
  pinnedResults: Record<string, StepResult>;
  pinNode: (nodeId: string) => void;
  unpinNode: (nodeId: string) => void;
  isPinned: (nodeId: string) => boolean;
  isRunning: boolean;

  // Schema Propagation Loop (PR 1) — cache of the column schema flowing
  // INTO each step, keyed by step id. Filled by `useUpstreamSchema`
  // (or by direct callers) and invalidated whenever the workflow IR
  // changes via `bumpSchemaVersion`. ConfigPanel + Data Wrangler dropdowns
  // read from this cache so column-name pickers always reflect the live
  // post-transformation column list.
  stepSchemas: Record<string, import('../api/client').StepSchemaResponse>;
  setStepSchema: (stepId: string, schema: import('../api/client').StepSchemaResponse) => void;
  clearStepSchemas: () => void;
  // Monotonic counter — useUpstreamSchema watches this to decide when to
  // refetch. Bumped by any state-setter that materially changes the IR.
  schemaVersion: number;
  bumpSchemaVersion: () => void;

  // Data Wrangler step-preview cache. Populated by DataWranglerConfig as
  // the user edits sub-steps; consumed by the bottom PreviewPanel so it
  // can render any wrangler sub-step's output (rather than only the
  // node's final output) via a Step ▾ selector. Keyed by wrangler node
  // id. selectedStepIndex tracks which sub-step the user is inspecting.
  wranglerPreview: Record<string, WranglerPreviewEntry>;
  setWranglerPreview: (nodeId: string, entry: WranglerPreviewEntry | null) => void;
  setWranglerSelectedStep: (nodeId: string, index: number) => void;

  // Chat
  chatMessages: ChatMessage[];
  chatOpen: boolean;

  // Nodes palette panel open/closed. Stored in the workflow store
  // (instead of as ModulesPanel local state) so other surfaces — most
  // notably ConfigPanel, which wants to collapse the rail while a node
  // is being edited — can read/write it.
  nodesPanelOpen: boolean;
  setNodesPanelOpen: (open: boolean) => void;

  // Validation
  validationErrors: Record<string, string[]>;  // nodeId -> error messages
  setValidationErrors: (errors: Record<string, string[]>) => void;
  clearValidationErrors: () => void;

  // Validation panel (2026-06-10) — lifted out of Canvas-local state so
  // every validation surface (Toolbar Run/Publish, Canvas Sample) opens
  // the SAME issue list. Before this, Run showed a count-only toast,
  // Publish painted node badges, and only Sample opened the panel —
  // three different UIs for one validateWorkflow() result.
  validationPanelIssues: ValidationIssue[] | null;
  openValidationPanel: (issues: ValidationIssue[]) => void;
  closeValidationPanel: () => void;

  // Dirty-state tracking — any unsaved change flips this true.
  // Consumed by the Close button in Toolbar to decide whether to
  // prompt Save/Discard before navigating away.
  isDirty: boolean;
  /** Run whose snapshot is on the canvas after Open in Editor; null otherwise. */
  pastRunId: string | null;
  /** An older version of the pipeline put back on the canvas by Restore,
   *  waiting for an explicit Save (auto-save leaves it); null otherwise.
   *  Saving it notes "Restored version N" in the version history. */
  restoredFrom: number | null;
  setDirty: (dirty: boolean) => void;
  // Reset the per-pipeline state so re-entering the editor (after Close
  // or after navigating away) starts from a blank canvas instead of
  // showing the last-opened pipeline's data. Keeps cross-pipeline UI
  // preferences like nodesPanelOpen intact.
  resetWorkflow: () => void;

  // Derived: is this node disabled, or downstream of a disabled node?
  // Used by RevoluzenFlowNode + CustomEdge to grey-out the blocked chain.
  isNodeDeactivated: (nodeId: string) => boolean;
  isNodeBlockedByUpstream: (nodeId: string) => boolean;

  // Code Editor
  codeEditorOpen: boolean;

  // Undo/Redo
  undoStack: Array<{ nodes: Node[]; edges: Edge[]; areas: CanvasArea[] }>;
  redoStack: Array<{ nodes: Node[]; edges: Edge[]; areas: CanvasArea[] }>;
  pushUndoState: () => void;
  undo: () => void;
  redo: () => void;
  canUndo: () => boolean;
  canRedo: () => boolean;

  // Actions
  setSelectedNode: (id: string | null) => void;
  setChatOpen: (open: boolean) => void;
  setCodeEditorOpen: (open: boolean) => void;
  setWorkflowName: (name: string) => void;
  loadWorkflow: (data: any) => void;
  loadExecutionIntoEditor: (execution: any) => void;
  runWorkflow: (fullRun?: boolean, parameterValues?: Record<string, unknown>) => Promise<void>;
  runStep: (stepId: string, opts?: { ephemeral?: boolean }) => Promise<void>;
  resumeFromStep: (stepId: string) => Promise<void>;
  sendChat: (message: string, opts?: { deep?: boolean; choices?: ClarifyChoices }) => Promise<void>;
  applyChatDraft: (messageIndex: number) => Promise<void>;
  discardChatDraft: (messageIndex: number) => void;
  /** The person filled in or changed a step on the plan itself. */
  editChatDraft: (messageIndex: number, workflow: any) => void;
  useTemplate: (key: string) => Promise<void>;
  createFromIntent: (intent: string) => Promise<void>;
  updateNodeParams: (nodeId: string, params: Record<string, any>) => void;
  updateNodeLabel: (nodeId: string, label: string) => void;
  /**
   * Add a node of `type`.
   *
   * `init` seeds the new node from an existing one — it is what makes
   * Duplicate a duplicate. Without it the copy was built from the
   * registry defaults, so duplicating a configured node produced an
   * EMPTY node of the same type: table, write mode, merge keys, SQL and
   * the custom name were all dropped silently.
   */
  addNode: (
    type: string,
    position?: { x: number; y: number },
    init?: { params?: Record<string, any>; label?: string },
  ) => void;
  deleteNode: (nodeId: string) => void;
  /**
   * Persist the canvas to the backend.
   *
   * Default behavior: **update only**. If no workflowId exists yet (fresh
   * canvas, user hasn't clicked Save), this is a no-op that returns null.
   * This enforces the "no silent pipeline create" rule (memory feedback
   * 2026-05-09): autosave / Test Node / Run must never create an
   * "Untitled Pipeline" row behind the user's back.
   *
   * Pass `{ allowCreate: true }` ONLY from the explicit Save button paths
   * (Toolbar Save, Save dialog, Save+Close modal) after the caller has
   * already validated the workflow name is non-placeholder AND unique.
   */
  ensureWorkflow: (opts?: { allowCreate?: boolean }) => Promise<string | null>;

  // ── Open pipelines, one tab each ──
  // The fields above hold the pipeline on screen. Every other open pipeline
  // keeps its own copy in `openTabs` until its tab is picked again.
  openTabs: EditorTab[];
  activeTabKey: string | null;
  /** Open a pipeline payload: its own tab if it is open already, else the
   *  empty tab on screen, else a new tab. False when ten are open. */
  openInEditor: (data: any) => boolean;
  /** Restore: put an older version of a saved pipeline on that pipeline's
   *  tab as unsaved changes, keeping the pipeline's current status and
   *  version number. Nothing is saved until an explicit Save. 'dirty' when
   *  the tab already holds edits nobody saved (they are never overwritten),
   *  'full' when ten tabs are open. */
  restoreVersionInEditor: (
    data: any,
    fromVersion: number,
    current: { version: number; status: string; publishedVersion?: number | null; hasUnpublishedChanges?: boolean },
  ) => 'ok' | 'dirty' | 'full';
  /** An empty canvas: the empty tab on screen, or a new tab. */
  newTab: (seed?: { projectId?: string | null; folderId?: string | null }) => boolean;
  /** Put a tab on screen; fetches its pipeline if it came back after a reload. */
  activateTab: (key: string) => Promise<boolean>;
  /** Close a tab without asking. The UI asks about unsaved changes first. */
  closeTab: (key: string) => void;
  /** Bring an open pipeline up to date after a change made outside the
   *  editor (a restored version). A tab with unsaved edits is left alone. */
  refreshOpenPipeline: (workflowId: string, data: any) => void;
  /** On entering the editor: the pipeline named in the address, else the tab
   *  last used, else an empty canvas. A pipeline that cannot be opened is
   *  said so, and the editor shows what it shows when none is named. */
  ensureEditorTab: (workflowId?: string | null) => Promise<void>;
  getUpstreamNodeIds: (nodeId: string) => string[];
  setReactFlowInstance: (instance: any) => void;
  reactFlowInstance: any;
}

const NODE_COLORS: Record<string, string> = {
  // Generic data movement nodes
  source: '#3b82f6', destination: '#6366f1', copy_data: '#0ea5e9',
  // Legacy specific sources/sinks — kept for backward compat
  file_source: '#3b82f6', file_sink: '#6366f1',
  csv_source: '#3b82f6', json_source: '#d97706', parquet_source: '#10b981',
  excel_source: '#16a34a', xml_source: '#e11d48', db_source: '#8b5cf6',
  api_source: '#0ea5e9', s3_source: '#f97316', kafka_source: '#334155',
  ftp_source: '#6366f1', gsheet_source: '#22c55e', delta_source: '#0891b2',
  // Row-level transforms
  filter: '#f59e0b', transform: '#10b981', deduplicate: '#ec4899',
  sort: '#8b5cf6', rename: '#14b8a6', typecast: '#a855f7', derived_column: '#059669',
  // Set-level transforms
  aggregate: '#06b6d4', join: '#f97316', lookup: '#ea580c', union: '#d946ef',
  pivot: '#0891b2', unpivot: '#0e7490', window: '#7c3aed',
  sample: '#84cc16', conditional_split: '#eab308',
  // Flow Control nodes
  if_condition: '#eab308', switch_case: '#f59e0b', foreach_loop: '#8b5cf6',
  until_loop: '#7c3aed', wait_delay: '#64748b', set_variable: '#14b8a6',
  execute_pipeline: '#6366f1', retry_handler: '#ef4444', fail: '#ef4444',
  // Actions
  http_request: '#0ea5e9', code_script: '#334155',
  send_email: '#db2777', slack_notify: '#e11d48',
  delete_data: '#ef4444', get_metadata: '#8b5cf6',
  // Legacy destinations
  output: '#6366f1', csv_sink: '#3b82f6', json_sink: '#d97706',
  excel_sink: '#16a34a', db_sink: '#4f46e5', s3_sink: '#ea580c',
  kafka_sink: '#334155', api_sink: '#0284c7', webhook_sink: '#9333ea',
  email_sink: '#db2777', delta_sink: '#0e7490', warehouse_sink: '#7c3aed',
};

const NODE_ICONS: Record<string, string> = {
  // Generic data movement
  source: '📥', destination: '📤', copy_data: '📋',
  // Legacy sources
  file_source: '📂', file_sink: '📂',
  csv_source: '📄', json_source: '{ }', parquet_source: '▦',
  excel_source: '📊', xml_source: '</>',  db_source: '🗄️',
  api_source: '🌐', s3_source: '☁️', kafka_source: '⚡',
  ftp_source: '📡', gsheet_source: '📋', delta_source: '△',
  // Row-level transforms
  filter: '🔍', transform: '⚡', deduplicate: '🧹',
  sort: '↕️', rename: '✏️', typecast: '🔄', derived_column: '➕',
  // Set-level transforms
  aggregate: '📊', join: '🔗', lookup: '🔎', union: '⊕',
  pivot: '↩️', unpivot: '↪️', window: '🪟',
  sample: '🎲', conditional_split: '🔀',
  // Flow Control
  if_condition: '❓', switch_case: '🔀', foreach_loop: '🔁',
  until_loop: '🔄', wait_delay: '⏳', set_variable: '📝',
  execute_pipeline: '▶️', retry_handler: '🔄', fail: '⛔',
  // Actions
  http_request: '🌐', code_script: '💻',
  send_email: '✉️', slack_notify: '💬',
  delete_data: '🗑️', get_metadata: '📑',
  // Legacy destinations
  output: '💾', csv_sink: '📄', json_sink: '{ }',
  excel_sink: '📊', db_sink: '🗃️', s3_sink: '☁️',
  kafka_sink: '⚡', api_sink: '🌐', webhook_sink: '🔔',
  email_sink: '✉️', delta_sink: '△', warehouse_sink: '🏛️',
};

const NODE_CATEGORY: Record<string, string> = {
  // Generic data movement
  source: 'source', destination: 'output', copy_data: 'action',
  // Legacy sources
  file_source: 'source', file_sink: 'output',
  csv_source: 'source', json_source: 'source', parquet_source: 'source',
  excel_source: 'source', xml_source: 'source', db_source: 'source',
  api_source: 'source', s3_source: 'source', kafka_source: 'source',
  ftp_source: 'source', gsheet_source: 'source', delta_source: 'source',
  filter: 'transform', transform: 'transform', deduplicate: 'transform',
  sort: 'transform', rename: 'transform', typecast: 'transform', derived_column: 'transform',
  aggregate: 'combine', join: 'combine', lookup: 'combine', union: 'combine',
  pivot: 'combine', unpivot: 'combine', window: 'combine',
  sample: 'transform', conditional_split: 'flow',
  // Flow Control
  if_condition: 'flow', switch_case: 'flow', foreach_loop: 'flow',
  until_loop: 'flow', wait_delay: 'flow', set_variable: 'flow',
  execute_pipeline: 'flow', retry_handler: 'flow', fail: 'flow',
  // Actions
  http_request: 'action', code_script: 'action',
  send_email: 'action', slack_notify: 'action',
  delete_data: 'action', get_metadata: 'action',
  // Legacy destinations
  output: 'output', csv_sink: 'output', json_sink: 'output',
  excel_sink: 'output', db_sink: 'output', s3_sink: 'output',
  kafka_sink: 'output', api_sink: 'output', webhook_sink: 'output',
  email_sink: 'output', delta_sink: 'output', warehouse_sink: 'output',
};

// Frontend node presets (2026-06-11): a palette tile that drops an existing
// node pre-configured for a named use case. Keeps the canvas to one real
// backend node while giving users the name they search for.
const NODE_PRESETS: Record<string, { base: string; label: string; params: Record<string, any> }> = {
  // "Split Out" = Flatten/Explode defaulted to explode an array → rows.
  split_out: { base: 'flatten_explode', label: 'Split Out', params: { mode: 'explode' } },
  // The palette tile relabels foreach_loop → "Batch Rows" (the chunker), but the
  // backend registry display_name is still "ForEach Loop". Pin the label here so
  // a dropped node matches its tile (preset label wins over the backend meta).
  foreach_loop: { base: 'foreach_loop', label: 'Batch Rows', params: {} },
};

function workflowToNodesEdges(workflow: any): { nodes: Node[]; edges: Edge[] } {
  // Seed nodes with dimensions matching `.revoluzen-flow-node` CSS (width: 150px,
  // typical rendered height ~46px). xyflow v12 won't render edges until
  // every endpoint node has known dimensions; without these fields it
  // waits on a ResizeObserver round-trip, and on first paint after
  // loadWorkflow the gate stays closed in the case where measurement
  // dispatches don't reach the store before the user sees the canvas.
  // The real measurement still flows through onNodesChange and
  // overrides these once it arrives.
  const nodes: Node[] = (workflow.steps || []).map((step: any) => ({
    id: step.id,
    type: 'revoluzenFlowNode',
    position: { x: step.position?.x ?? 300, y: step.position?.y ?? 0 },
    width: 150,
    height: 46,
    measured: { width: 150, height: 46 },
    data: {
      label: step.label || step.type,
      stepType: step.type,
      params: step.params || {},
      color: NODE_COLORS[step.type] || '#94a3b8',
      icon: NODE_ICONS[step.type] || '⬜',
      category: NODE_CATEGORY[step.type] || 'transform',
      risk: step.risk || 'low',
    },
  }));

  // 2026-06-11 (multi-output): per-source-step type+params so a saved branch
  // edge reattaches to the right output handle (and legacy `output` edges on
  // a branch node remap onto its first branch instead of dangling).
  const stepById: Record<string, any> = {};
  for (const s of (workflow.steps || [])) stepById[s.id] = s;

  const edges: Edge[] = (workflow.connections || []).map((conn: any, i: number) => {
    const condition = linkCondition(conn.condition);
    const color = LINK_STYLES[condition].color;
    const srcStep = stepById[conn.from_step];
    const sourceHandle = resolveSourceHandle(srcStep?.type, conn.from_port, srcStep?.params);
    const targetHandle = conn.to_port && conn.to_port !== 'input' ? conn.to_port : undefined;
    return {
      id: `e-${conn.from_step}-${conn.to_step}${sourceHandle ? `-${sourceHandle}` : ''}`,
      source: conn.from_step,
      target: conn.to_step,
      ...(sourceHandle ? { sourceHandle } : {}),
      ...(targetHandle ? { targetHandle } : {}),
      type: 'custom',
      animated: true,
      // `alias` — optional per-edge table name a multi-input node (SQL Transform)
      // registers its incoming relation under. Round-trips via StepConnection.alias.
      data: { condition, ...(conn.alias ? { alias: conn.alias } : {}) },
      style: { stroke: color, strokeWidth: 2 },
      markerEnd: {
        type: MarkerType.ArrowClosed,
        width: 16,
        height: 16,
        color,
      },
    };
  });

  return { nodes, edges };
}

// Exported so non-store callers (e.g. DataWranglerConfig's ephemeral
// preview) can build the inline workflow IR without duplicating this
// logic. Pure function — no store reads inside.
export function nodesToWorkflow(nodes: Node[], edges: Edge[], name: string, id: string, parameters?: WorkflowParameter[], areas?: CanvasArea[]): any {
  return {
    id,
    name,
    steps: nodes.map((n) => ({
      id: n.id,
      type: n.data.stepType,
      label: n.data.label,
      params: n.data.params || {},
      position: { x: n.position.x, y: n.position.y },
      risk: n.data.risk || 'low',
    })),
    connections: edges.map(edgeToConnection),
    parameters: parameters || [],
    // Left out, the server keeps the saved notes. An empty list removes them.
    ...(areas ? { areas } : {}),
  };
}

/** What the canvas holds, to see later whether it changed. Where a step is
 *  drawn does not count. */
export function canvasKey(s: { workflowId: string | null; nodes: Node[]; edges: Edge[] }): string {
  const { steps, connections } = nodesToWorkflow(s.nodes, s.edges, '', '');
  return JSON.stringify([s.workflowId, steps.map(({ position: _drawn, ...step }: any) => step), connections]);
}

// ── Editor tabs ───────────────────────────────────────────────────────────
// Each open pipeline is a tab. The store's top-level fields always hold the
// pipeline on screen, so every component that reads them keeps working; a
// tab that is not on screen keeps a copy of exactly these fields.
export const DOC_FIELDS = [
  'nodes', 'edges', 'areas', 'selectedAreaId', 'namingAreaId', 'workflowId', 'workflowName', 'editorSurface', 'scaffoldMetadata', 'projectId', 'folderId',
  'version', 'status', 'publishedVersion', 'hasUnpublishedChanges', 'parameters', 'selectedNodeId', 'stepResults', 'pinnedResults',
  'isRunning', 'stepSchemas', 'schemaVersion', 'wranglerPreview', 'validationErrors',
  'validationPanelIssues', 'isDirty', 'pastRunId', 'restoredFrom', 'codeEditorOpen', 'undoStack', 'redoStack',
] as const;
type DocField = typeof DOC_FIELDS[number];
export type EditorDoc = Pick<WorkflowState, DocField>;

export interface EditorTab {
  key: string;
  /** The tab's pipeline id and name, kept for lookups and labels. */
  workflowId: string | null;
  name: string;
  /** Its editor state while another tab is on screen. Null while it is on
   *  screen, and for a tab that came back after a reload (`needsLoad`)
   *  until its pipeline is fetched again. */
  doc: EditorDoc | null;
  needsLoad?: boolean;
}

/** How many pipelines can be open at once. Each keeps its canvas in memory. */
export const MAX_EDITOR_TABS = 10;
const TABS_STORAGE_KEY = 'revoluzen_flow_editor_tabs_v1';

function pickDoc(s: WorkflowState): EditorDoc {
  const out: Record<string, unknown> = {};
  for (const f of DOC_FIELDS) out[f] = (s as any)[f];
  return out as unknown as EditorDoc;
}

function blankDoc(): EditorDoc {
  return {
    nodes: [], edges: [], areas: [], selectedAreaId: null, namingAreaId: null, workflowId: null, workflowName: 'Untitled Pipeline', editorSurface: 'pipeline', scaffoldMetadata: null,
    projectId: null, folderId: null, version: 0, status: 'draft', publishedVersion: null, hasUnpublishedChanges: false,
    parameters: [], selectedNodeId: null,
    stepResults: {}, pinnedResults: {}, isRunning: false, stepSchemas: {}, schemaVersion: 0,
    wranglerPreview: {}, validationErrors: {}, validationPanelIssues: null, isDirty: false,
    pastRunId: null, restoredFrom: null, codeEditorOpen: false, undoStack: [], redoStack: [],
  };
}

let _tabSeq = 0;
// Bumped on every tab pick, so a slow fetch for one tab cannot take the
// screen from a tab picked after it.
let _activateSeq = 0;
function newTabKey(): string {
  _tabSeq += 1;
  return `t${Date.now().toString(36)}${_tabSeq}`;
}

// Entering the editor (`ensureEditorTab`): each call takes a number, and a
// later call (the address moved on) decides what shows. A call for the same
// pipeline as the one still loading waits for it instead.
let _ensureSeq = 0;
let _ensuring: { workflowId: string | null; done: Promise<void> } | null = null;

// The saved tab list is written only once the saved one has been read back,
// so the empty list at start-up never wipes it.
let _tabsRestored = false;
// The tab that was on screen before the reload, picked on entering the editor.
let _restoredActiveKey: string | null = null;

/** Whose saved tabs these are: the signed-in user in this workspace. Pipeline
 *  names are not shown to anyone else who signs in on this browser. */
export function tabsOwner(): string | null {
  try {
    const u = JSON.parse(localStorage.getItem('revoluzen_flow_user') || 'null');
    const uid = u && (u.id || u.email);
    if (!uid) return null;
    return `${uid}::${localStorage.getItem('revoluzen_flow_workspace_id') || 'default'}`;
  } catch {
    return null;
  }
}

export const useWorkflowStore = create<WorkflowState>((set, get) => ({
  nodes: [],
  edges: [],
  areas: [],
  selectedAreaId: null,
  namingAreaId: null,
  addNote: (at) => {
    get().pushUndoState();
    const note: CanvasArea = { id: newAreaId(), kind: 'note', name: '', text: '', color: 'yellow', ...NOTE_SIZE, ...at };
    get().selectArea(note.id);
    set((s) => ({ areas: [...s.areas, note], namingAreaId: note.id }));
  },
  updateArea: (id, change) =>
    set((s) => ({ areas: s.areas.map((a) => (a.id === id ? { ...a, ...change } : a)), isDirty: true })),
  deleteArea: (id) => {
    get().pushUndoState();
    set((s) => ({ areas: s.areas.filter((a) => a.id !== id), selectedAreaId: null, namingAreaId: null }));
  },
  selectArea: (id) => set((s) => (id === null
    ? { selectedAreaId: null, namingAreaId: null }
    : {
        // One thing at a time: Delete must never take a step and a note.
        selectedAreaId: id,
        selectedNodeId: null,
        nodes: s.nodes.map((n) => (n.selected ? { ...n, selected: false } : n)),
        edges: s.edges.map((e) => (e.selected ? { ...e, selected: false } : e)),
      })),
  setNamingArea: (id) => set({ namingAreaId: id }),
  workflowId: null,
  workflowName: 'Untitled Pipeline',
  editorSurface: 'pipeline',
  setEditorSurface: (surface) => set({ editorSurface: surface }),
  scaffoldMetadata: null,
  projectId: null,
  setProjectId: (id) => set({ projectId: id }),
  folderId: null,
  setFolderId: (id) => set({ folderId: id }),
  version: 0,
  status: 'draft',
  setStatus: (status) => set({ status }),
  publishedVersion: null,
  hasUnpublishedChanges: false,
  markPublished: (version) => set((s) => ({
    status: 'published',
    publishedVersion: version ?? s.version ?? null,
    hasUnpublishedChanges: false,
  })),
  discardDraft: async () => {
    const { workflowId } = get();
    if (!workflowId) return;
    get().loadWorkflow(await api.discardDraft(workflowId));
  },
  parameters: [],
  setParameters: (params) => set({ parameters: params, isDirty: true }),
  selectedNodeId: null,
  stepResults: {},
  // N1 — pin map initialised empty. Pins don't survive reload in
  // round 1; localStorage persistence is a follow-up.
  pinnedResults: {},
  pinNode: (nodeId) => set((s) => {
    const current = s.stepResults[nodeId];
    if (!current) return {};  // Can't pin a node with no result yet.
    return { pinnedResults: { ...s.pinnedResults, [nodeId]: current } };
  }),
  unpinNode: (nodeId) => set((s) => {
    const next = { ...s.pinnedResults };
    delete next[nodeId];
    return { pinnedResults: next };
  }),
  isPinned: (nodeId) => Boolean(get().pinnedResults?.[nodeId]),
  isRunning: false,
  stepSchemas: {},
  setStepSchema: (stepId, schema) =>
    set((s) => ({ stepSchemas: { ...s.stepSchemas, [stepId]: schema } })),
  clearStepSchemas: () => set({ stepSchemas: {} }),
  schemaVersion: 0,
  bumpSchemaVersion: () => set((s) => ({ schemaVersion: s.schemaVersion + 1, stepSchemas: {} })),
  wranglerPreview: {},
  setWranglerPreview: (nodeId, entry) =>
    set((s) => {
      const next = { ...s.wranglerPreview };
      if (entry === null) delete next[nodeId];
      else next[nodeId] = entry;
      return { wranglerPreview: next };
    }),
  setWranglerSelectedStep: (nodeId, index) =>
    set((s) => {
      const cur = s.wranglerPreview[nodeId];
      if (!cur) return s;
      return {
        wranglerPreview: {
          ...s.wranglerPreview,
          [nodeId]: { ...cur, selectedStepIndex: index },
        },
      };
    }),
  // Empty by default — ChatPanel renders a structured empty-state with
  // 3 clickable prompts when chatMessages is empty. A seeded welcome
  // message would suppress that empty-state and dump the user back to a
  // single passive paragraph (the old behaviour).
  chatMessages: [],
  chatOpen: true,
  nodesPanelOpen: true,
  validationErrors: {},
  setValidationErrors: (errors) => set({ validationErrors: errors }),
  clearValidationErrors: () => set({ validationErrors: {} }),
  validationPanelIssues: null,
  openValidationPanel: (issues) => set({ validationPanelIssues: issues }),
  closeValidationPanel: () => set({ validationPanelIssues: null }),
  codeEditorOpen: false,

  isDirty: false,
  pastRunId: null,
  restoredFrom: null,
  setDirty: (dirty) => set({ isDirty: dirty }),
  resetWorkflow: () =>
    set({
      restoredFrom: null,
      nodes: [],
      edges: [],
      areas: [],
      selectedAreaId: null,
      namingAreaId: null,
      workflowId: null,
      workflowName: 'Untitled Pipeline',
      editorSurface: 'pipeline',
      scaffoldMetadata: null,
      projectId: null,
      folderId: null,
      version: 0,
      status: 'draft',
      publishedVersion: null,
      hasUnpublishedChanges: false,
      parameters: [],
      selectedNodeId: null,
      stepResults: {},
      stepSchemas: {},
      wranglerPreview: {},
      isDirty: false,
      pastRunId: null,
    }),

  // Flat disabled check — reads the same flag the executor uses
  isNodeDeactivated: (nodeId) => {
    const n = get().nodes.find((x) => x.id === nodeId);
    return !!(n?.data as any)?.params?._settings?.deactivated;
  },

  // Walks upstream edges. A node is "blocked" if any transitive
  // ancestor is deactivated — the executor will skip it at run
  // time, so the canvas should show it as a shadow too.
  isNodeBlockedByUpstream: (nodeId) => {
    const { nodes, edges } = get();
    const nodeMap = new Map(nodes.map((n) => [n.id, n]));
    const incoming = new Map<string, string[]>();
    for (const e of edges) {
      if (!incoming.has(e.target)) incoming.set(e.target, []);
      incoming.get(e.target)!.push(e.source);
    }
    const seen = new Set<string>();
    const stack = [...(incoming.get(nodeId) || [])];
    while (stack.length) {
      const id = stack.pop()!;
      if (seen.has(id)) continue;
      seen.add(id);
      const n = nodeMap.get(id);
      if ((n?.data as any)?.params?._settings?.deactivated) return true;
      stack.push(...(incoming.get(id) || []));
    }
    return false;
  },

  // Undo/Redo stacks (max 30 states).
  // 2026-05-19 (P2 #13 of PAGE_BY_PAGE_AUDIT.md): snapshot cloning moved
  // from `JSON.parse(JSON.stringify(...))` to `structuredClone()` — modern
  // browsers ship a native implementation that's ~2× faster on a 50-node
  // canvas and isn't constrained by JSON-serialisability (so a future
  // node param holding `Date` / `Map` / `Set` survives the round-trip
  // instead of being silently lost). The fallback `cloneSnap` keeps the
  // JSON path for any environment where `structuredClone` is missing
  // (older test runners, jsdom <22).
  undoStack: [],
  redoStack: [],
  pushUndoState: () => {
    const { nodes, edges, areas, undoStack } = get();
    const snapshot = { nodes: cloneSnap(nodes), edges: cloneSnap(edges), areas };
    // Any mutation that snapshots for undo is, by definition, a change
    // the user will want to save. Mark the workflow dirty here so every
    // write path (addNode / deleteNode / onConnect / drag-drop) flows
    // through a single source of truth — no chance of forgetting one.
    set({ undoStack: [...undoStack.slice(-29), snapshot], redoStack: [], isDirty: true });
  },
  undo: () => {
    const { undoStack, nodes, edges, areas } = get();
    if (undoStack.length === 0) return;
    const prev = undoStack[undoStack.length - 1];
    set((s) => ({
      undoStack: s.undoStack.slice(0, -1),
      redoStack: [...s.redoStack, { nodes: cloneSnap(nodes), edges: cloneSnap(edges), areas }],
      nodes: prev.nodes,
      edges: prev.edges,
      areas: prev.areas,
      namingAreaId: null,
      // The change being undone may be saved already.
      isDirty: true,
      // The whole graph may have changed, so no schema entry can be trusted.
      stepSchemas: {},
      schemaVersion: s.schemaVersion + 1,
    }));
  },
  redo: () => {
    const { redoStack, nodes, edges, areas } = get();
    if (redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    set((s) => ({
      redoStack: s.redoStack.slice(0, -1),
      undoStack: [...s.undoStack, { nodes: cloneSnap(nodes), edges: cloneSnap(edges), areas }],
      nodes: next.nodes,
      edges: next.edges,
      areas: next.areas,
      namingAreaId: null,
      isDirty: true,
      stepSchemas: {},
      schemaVersion: s.schemaVersion + 1,
    }));
  },
  canUndo: () => get().undoStack.length > 0,
  canRedo: () => get().redoStack.length > 0,

  onNodesChange: (changes) =>
    set((s) => {
      // Node drag end / resize / position changes all flow through here.
      // A "select" or "dimensions" change is NOT a user edit worth
      // prompting about, but a position change IS — they moved a node
      // and would expect the save prompt on close. We only flip dirty
      // for the edits that actually change persisted state.
      const persistedChange = changes.some(
        (c: any) => c.type === 'position' || c.type === 'remove' || c.type === 'add',
      );
      // Structural changes (add/remove) invalidate the schema cache —
      // but ONLY for the affected node and its descendants. Pre-2026-05-18
      // we wiped the whole cache on every structural change, forcing a
      // re-fetch per dropdown for every node on the canvas. Dependency-
      // scoped invalidation keeps the cache hot for untouched nodes.
      const removedIds: string[] = changes
        .filter((c: any) => c.type === 'remove' && typeof c.id === 'string')
        .map((c: any) => c.id);
      const structuralChange = changes.some(
        (c: any) => c.type === 'remove' || c.type === 'add',
      );
      const scopedSchemas = structuralChange
        ? pruneSchemas(s.stepSchemas, invalidationScope(removedIds, s.edges))
        : s.stepSchemas;
      return {
        nodes: applyNodeChanges(changes, s.nodes),
        ...(persistedChange ? { isDirty: true } : {}),
        ...(structuralChange
          ? { stepSchemas: scopedSchemas, schemaVersion: s.schemaVersion + 1 }
          : {}),
      };
    }),

  onEdgesChange: (changes) =>
    set((s) => {
      const persistedChange = changes.some(
        (c: any) => c.type === 'remove' || c.type === 'add',
      );
      // Edge add/remove changes input_map for the target + its
      // descendants only — not the whole graph.
      const removedEdgeTargets: string[] = changes
        .filter((c: any) => c.type === 'remove' && typeof c.id === 'string')
        .map((c: any) => s.edges.find((e) => e.id === c.id)?.target)
        .filter((t: any): t is string => !!t);
      const addedEdgeTargets: string[] = changes
        .filter((c: any) => c.type === 'add' && c.item?.target)
        .map((c: any) => c.item.target as string);
      const scopedSchemas = persistedChange
        ? pruneSchemas(
            s.stepSchemas,
            invalidationScope(
              [...removedEdgeTargets, ...addedEdgeTargets],
              s.edges,
            ),
          )
        : s.stepSchemas;
      return {
        edges: applyEdgeChanges(changes, s.edges),
        ...(persistedChange
          ? {
              isDirty: true,
              stepSchemas: scopedSchemas,
              schemaVersion: s.schemaVersion + 1,
            }
          : {}),
      };
    }),

  onConnect: (connection) => {
    get().pushUndoState();
    get()._connectNoUndo(connection);
  },

  /** Edge creation without an undo checkpoint.
   *
   *  Split out of `onConnect` 2026-10-23 so `addNode`'s auto-wire can
   *  reuse the exact edge shape without pushing a SECOND undo state —
   *  otherwise adding a connected node took two Ctrl+Z presses to undo and
   *  the first one left a dangling node on the canvas. `onConnect` keeps
   *  its checkpoint; callers that already took one call this.
   */
  _connectNoUndo: (connection) => {
    set((s) => ({
      // A new edge changes what flows into its target and everything after it.
      // addEdge bypasses onEdgesChange, so its invalidation has to happen here.
      stepSchemas: connection.target
        ? pruneSchemas(s.stepSchemas, invalidationScope([connection.target], s.edges))
        : s.stepSchemas,
      schemaVersion: s.schemaVersion + 1,
      edges: addEdge(
        {
          ...connection,
          type: 'custom',
          animated: true,
          data: { condition: 'success' },
          style: { stroke: '#6366f1', strokeWidth: 2 },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            width: 16,
            height: 16,
            color: '#6366f1',
          },
        },
        s.edges,
      ),
    }));
  },

  cycleEdgeCondition: (edgeId) => {
    const edge = get().edges.find((e) => e.id === edgeId);
    if (!edge) return;
    get().pushUndoState(); // also marks the pipeline unsaved
    const condition = nextLinkCondition((edge.data as any)?.condition);
    const color = LINK_STYLES[condition].color;
    set((s) => ({
      edges: s.edges.map((e) => (e.id === edgeId
        ? {
            ...e,
            data: { ...e.data, condition },
            style: { ...e.style, stroke: color },
            markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16, color },
          }
        : e)),
      // The next step now reads other columns: rows, or the error.
      stepSchemas: pruneSchemas(s.stepSchemas, invalidationScope([edge.target], s.edges)),
      schemaVersion: s.schemaVersion + 1,
    }));
  },

  updateEdgeAlias: (fromStepId, toStepId, alias) => {
    get().pushUndoState();
    const clean = (alias || '').trim();
    set((s) => ({
      isDirty: true,
      // useUpstreamSchema refetches what this removes — the registered table name changed.
      stepSchemas: pruneSchemas(s.stepSchemas, invalidationScope([toStepId], s.edges)),
      schemaVersion: s.schemaVersion + 1,
      edges: s.edges.map((e) =>
        e.source === fromStepId && e.target === toStepId
          ? { ...e, data: { ...((e.data as any) || {}), alias: clean || undefined } }
          : e,
      ),
    }));
  },

  setSelectedNode: (id) => set({ selectedNodeId: id }),
  setChatOpen: (open) => set({ chatOpen: open }),
  setNodesPanelOpen: (open) => set({ nodesPanelOpen: open }),
  setCodeEditorOpen: (open) => set({ codeEditorOpen: open }),
  setWorkflowName: (name) => set({ workflowName: name, isDirty: true }),

  loadWorkflow: (data) => {
    const wf = data.workflow || data;
    const { nodes, edges } = workflowToNodesEdges(wf);
    const scaffoldedFrom = wf?.metadata?.scaffolded_from;
    const editorSurface =
      scaffoldedFrom === 'storage_file'
        ? 'file_data_prep'
        : scaffoldedFrom === 'connection_stream'
          ? 'pipeline_data_prep'
          : 'pipeline';
    set({
      nodes,
      edges,
      areas: areasOf(wf),
      selectedAreaId: null,
      namingAreaId: null,
      // null, not undefined, for a pipeline not saved yet (a template, a
      // draft): the tabs tell saved pipelines from unsaved ones by it.
      workflowId: wf.id || null,
      workflowName: wf.name,
      // A saved pipeline says where it lives, so the editor's project ribbon
      // and Save agree with it. An unsaved one (a template, a draft) keeps the
      // project and folder it was started in.
      ...(wf.id
        ? { projectId: wf.project_id && wf.project_id !== 'default' ? wf.project_id : null, folderId: wf.folder_id || null }
        : {}),
      editorSurface,
      scaffoldMetadata: scaffoldedFrom === 'storage_file' ? wf.metadata : null,
      version: data.version || 1,
      // Lifecycle status — defaults to 'draft' if the backend didn't
      // send one (older saves, fresh creations). Toolbar buttons
      // (Plus Deploy, schedule UI) gate on this value.
      status: typeof wf.status === 'string' && wf.status ? wf.status : 'draft',
      publishedVersion: typeof (data.published_version ?? wf.published_version) === 'number'
        ? (data.published_version ?? wf.published_version)
        // Published before the live version was recorded: the newest one is live.
        : wf.status === 'published' && typeof data.version === 'number' ? data.version : null,
      hasUnpublishedChanges: !!(data.has_unpublished_changes ?? wf.has_unpublished_changes),
      // Pipeline parameters — empty array if the saved workflow
      // didn't have any (older versions). Defaults are coerced server-side.
      parameters: Array.isArray(wf.parameters) ? wf.parameters : [],
      stepResults: {},
      stepSchemas: {},
      schemaVersion: get().schemaVersion + 1,
      wranglerPreview: {},
      // A freshly loaded workflow matches the server — nothing to save.
      // Also reset undo/redo history so the user doesn't accidentally
      // undo INTO the previous pipeline's state.
      isDirty: false,
      pastRunId: null,
      restoredFrom: null,
      undoStack: [],
      redoStack: [],
    });
  },

  loadExecutionIntoEditor: (execution) => {
    // Replay a past run in the editor:
    //  1. Hydrate the canvas from the workflow_snapshot stored at run
    //     time (falls back to the current workflow if the snapshot
    //     wasn't captured — pre-feature history).
    //  2. Rebuild stepResults from the step_logs so every node paints
    //     with the exact status it ended in (success / error / skipped).
    //  3. Navigate to the editor hash so the canvas becomes visible.
    const snapshot = execution?.workflow_snapshot;
    if (!snapshot) {
      toast.error(
        'No snapshot',
        'This execution predates snapshot storage — open the workflow directly.',
      );
      return;
    }
    // A past run opens in a tab of its own, so it never replaces a pipeline
    // being edited. The empty tab on screen is used when there is one.
    if (!makeRoomForNewDoc()) return;
    const { nodes, edges } = workflowToNodesEdges(snapshot);
    const stepResults: Record<string, StepResult> = {};
    for (const log of (execution.step_logs || [])) {
      stepResults[log.step_id] = {
        step_id: log.step_id,
        status: log.status,
        row_count: log.rows_processed || 0,
        columns: [],
        sample_data: log.output_preview || [],
        schema_info: [],
        error: log.error_message || null,
        duration_ms: log.duration_ms || 0,
      };
    }
    // Mirror step statuses onto the node data so the canvas colors match
    // what actually happened (green/red/amber).
    const paintedNodes = nodes.map((n) => {
      const sr = stepResults[n.id];
      return sr
        ? { ...n, data: { ...n.data, status: sr.status } }
        : n;
    });
    set({
      nodes: paintedNodes,
      edges,
      areas: areasOf(snapshot),
      selectedAreaId: null,
      namingAreaId: null,
      workflowId: snapshot.id || execution.workflow_id,
      // The pipeline's real name: this field is what Save writes back.
      // EditorContextBar shows that a past run is open.
      workflowName: snapshot.name || execution.workflow_name || 'Pipeline',
      // Where the pipeline lives, so the ribbon names its project: it kept the
      // empty tab's ("Sandbox") for a pipeline in Supply Chain.
      projectId: (snapshot.project_id && snapshot.project_id !== 'default' ? snapshot.project_id : null)
        ?? (execution.project_id && execution.project_id !== 'default' ? execution.project_id : null),
      folderId: snapshot.folder_id || null,
      pastRunId: execution.id,
      parameters: Array.isArray(snapshot.parameters) ? snapshot.parameters : [],
      version: execution.workflow_version ?? 0,
      stepResults,
      stepSchemas: {},
      schemaVersion: get().schemaVersion + 1,
      // The canvas may differ from the saved pipeline, so Run must send this
      // canvas, not the saved version.
      isDirty: true,
      undoStack: [],
      redoStack: [],
    });
    toast.success(
      'Loaded past run',
      `Canvas shows the workflow as it ran on ${
        execution.started_at ? new Date(execution.started_at).toLocaleString() : 'that run'
      }`,
    );
    try { navigateTo('editor'); } catch { /* noop */ }
  },

  runWorkflow: async (fullRun = false, parameterValues?: Record<string, unknown>) => {
    // Run/Sample work against the live canvas — no save required (2026-05-22).
    // Save remains the only path that creates a row in the Pipelines list,
    // preserving the no-silent-create rule (2026-05-09). When the canvas
    // is saved AND clean we still prefer the stored-workflow endpoint (it's
    // cheaper — no IR round-trip). When the canvas is dirty OR unsaved we
    // use the ephemeral endpoint which accepts the in-memory IR.
    adoptLooseDoc();
    // The run belongs to the tab it was started in, even if another tab is on
    // screen by the time it finishes.
    const runKey = get().activeTabKey;
    const { workflowId, isDirty, nodes, edges, workflowName, parameters } = get();
    const named = (title: string) => (offScreen(runKey) ? `${workflowName}: ${title}` : title);

    if (!nodes || nodes.length === 0) {
      toast.error(
        'Canvas is empty',
        'Add at least one node before running.',
      );
      return;
    }

    // Clear previous run/test badges immediately. Otherwise the canvas shows
    // old row counts and durations on downstream nodes while a fresh run has
    // only started at the entry node, which reads as "these nodes already ran".
    set({ isRunning: true, stepResults: {} });

    // Abort any in-flight reveal from a previous run.
    const revealToken = nextReveal(runKey);

    // Mark only the ENTRY nodes (no upstream) as running; everything else
    // pending. The full node-by-node progression is replayed from the real
    // step_results once the run returns (see the reveal below). This is what
    // stops the "all nodes light up at once" behaviour.
    {
      const hasIncoming = new Set(edges.map((e) => e.target));
      set({
        nodes: nodes.map((n) => ({
          ...n,
          data: { ...n.data, status: hasIncoming.has(n.id) ? 'pending' : 'running' },
        })),
      });
    }

    try {
      // Build the IR from the current canvas — used for ephemeral runs and
      // also as the source of truth even when we route through the stored
      // endpoint (the stored version equals the canvas when !isDirty).
      const wf = nodesToWorkflow(nodes, edges, workflowName, workflowId || '', parameters, get().areas);

      const useEphemeral = !workflowId || isDirty;
      let result: any;
      try {
        result = useEphemeral
          // safety_mode follows fullRun: a Sample run (fullRun=false) asks
          // for 'sample', which caps the sources AND stops every
          // side-effect node from firing. It used to send 'live' here, so
          // the only thing separating Sample from Run was a row cap that
          // did not apply to file sources either — Sample wrote to real
          // sinks, sent real email and made real HTTP calls.
          ? await api.runWorkflowEphemeral(wf, fullRun, 'dev', fullRun ? 'live' : 'sample', parameterValues)
          // What is on the canvas, which on a published pipeline can be a draft.
          : await api.runWorkflow(workflowId, fullRun, 'dev', fullRun ? 'live' : 'sample', parameterValues, true);
      } catch (err: any) {
        // 2026-05-22 — fallback for the "saved but actually unsaved"
        // edge case. An imported pipeline can land in the store with
        // a workflowId set (from the file's `id`) but no matching row
        // in the local backend. The saved-path POST then 404s
        // "Workflow not found" even though the canvas itself is fine.
        // Retry the run via the ephemeral path so the user isn't
        // stuck staring at a 404.
        const msg = String(err?.message || err || '').toLowerCase();
        const looksLikeMissing =
          msg.includes('workflow not found') ||
          msg.includes('404') ||
          msg.includes('not found');
        if (!useEphemeral && looksLikeMissing) {
          // Mark dirty so subsequent runs use ephemeral directly
          // without the 404 round-trip.
          patchDoc(runKey, { isDirty: true });
          toast.warning(
            'Pipeline not saved yet — running a temporary copy',
            'This pipeline isn\'t saved yet, so it ran without a Pipelines list entry. Click Save to add it.',
          );
          // Same safety_mode as the primary path above — a fallback must
          // not quietly upgrade a Sample into a live run.
          result = await api.runWorkflowEphemeral(wf, fullRun, 'dev', fullRun ? 'live' : 'sample', parameterValues);
        } else {
          throw err;
        }
      }

      // Handle overlap detection responses
      if (result.overlap_detected) {
        patchDoc(runKey, (d) => ({ isRunning: false, nodes: d.nodes.map((n) => ({ ...n, data: { ...n.data, status: 'pending' } })) }));
        if (result.status === 'skipped') {
          toast.warning('Execution Skipped', 'Previous execution is still running. Pipeline overlap policy is set to Skip.');
        } else if (result.status === 'queued') {
          toast.info('Execution Queued', 'Previous execution is still running. Your run has been queued.');
        }
        return;
      }

      const stepResults: Record<string, StepResult> = result.step_results || {};
      const errorCount = Object.values(stepResults).filter((r) => r.status === 'error').length;

      // Reveal results progressively with the status animation. The backend
      // returns all step_results at once, but publishing them immediately made
      // downstream nodes show row counts/durations while the canvas still said
      // "Running 4/10". Keep them local until each level completes.
      patchDoc(runKey, { stepResults: {} });

      const applyStatuses = (statuses: Map<string, string>) => {
        patchDoc(runKey, (d) => ({
          nodes: d.nodes.map((n) => ({
            ...n,
            data: { ...n.data, status: statuses.get(n.id) ?? n.data.status },
          })),
        }));
      };

      const runDoc = readDoc(runKey);
      if (!runDoc) return; // its tab was closed while the run was going
      const revealNodes = runDoc.nodes;
      const revealEdges = runDoc.edges;
      const levels = topoLevels(revealNodes, revealEdges);
      // Pace the reveal so a small pipeline feels deliberate and a large one
      // still finishes fast: total running-phase budget ~2.4s, clamped to a
      // comfortable per-level range.
      const levelCount = Math.max(levels.length, 1);
      const perLevel = Math.max(120, Math.min(450, Math.round(2400 / levelCount)));
      const applied = new Map<string, string>();
      const visibleResults: Record<string, StepResult> = {};
      revealNodes.forEach((n) => applied.set(n.id, 'pending'));

      let aborted = false;
      for (const level of levels) {
        if (revealToken !== currentReveal(runKey)) { aborted = true; break; }
        // Only flash "running" on nodes that actually ran (have a result).
        // Nodes with no result never executed (upstream failed) → straight
        // to their settled state, no misleading "running".
        const ran = level.filter((id) => stepResults[id] !== undefined);
        ran.forEach((id) => applied.set(id, 'running'));
        applyStatuses(applied);
        if (ran.length) await _sleep(perLevel);
        if (revealToken !== currentReveal(runKey)) { aborted = true; break; }
        level.forEach((id) => {
          applied.set(id, stepResults[id]?.status || 'pending');
          if (stepResults[id]) visibleResults[id] = stepResults[id];
        });
        patchDoc(runKey, { stepResults: { ...visibleResults } });
        applyStatuses(applied);
        await _sleep(Math.round(perLevel * 0.4));
      }

      // If a newer run/Stop took over mid-reveal, leave its statuses alone.
      if (!aborted && revealToken === currentReveal(runKey)) {
        patchDoc(runKey, (d) => ({
          isRunning: false,
          stepResults,
          nodes: d.nodes.map((n) => ({
            ...n,
            data: { ...n.data, status: stepResults[n.id]?.status || 'pending' },
          })),
        }));
      }

      // A stopped run is not a failure; say who stopped it. A run that hit
      // its time limit is a failure, and says so in the same words the run
      // record uses.
      if (result.status === 'cancelled') {
        toast.info(named('Run stopped'), result.stop_message || 'Stopped before it finished.');
      } else if (result.timeout_exceeded) {
        toast.error(
          named('Stopped at its time limit'),
          result.stop_message
            || `Took ${result.actual_runtime_minutes} min (limit: ${result.max_runtime_minutes} min)`
        );
      } else if (errorCount > 0) {
        toast.warning(named('Pipeline completed with errors'), `${errorCount} step(s) failed`);
      } else {
        toast.success(named('Pipeline executed successfully'), `${Object.keys(stepResults).length} steps completed`);
      }
    } catch (err: any) {
      patchDoc(runKey, (d) => ({
        isRunning: false,
        nodes: d.nodes.map((n) => ({
          ...n,
          data: { ...n.data, status: 'error' },
        })),
      }));
      toast.error(named('Pipeline execution failed'), err.message);
    }
  },

  runStep: async (stepId, opts) => {
    adoptLooseDoc();
    const runKey = get().activeTabKey;
    const { workflowId, nodes, edges, workflowName } = get();

    try {
      // Z10 / Z12 (2026-05-23) — Two paths:
      //   1. Ephemeral (no workflowId OR opts.ephemeral): build the IR
      //      inline from the canvas state and run it via the no-
      //      persistence endpoint. Used by Test Node before the
      //      pipeline has been named/saved — honors the no-silent-
      //      create rule (2026-05-09).
      //   2. Persisted: PUT the canvas into the existing row, then POST
      //      the step run. Required for replay/lineage to see the
      //      exact IR used.
      //
      // Z12 fallback: if the store carries a stale workflowId pointing
      // to a row that was deleted (e.g. user deleted the pipeline from
      // the Pipelines list but never reloaded the editor), the
      // persisted path returns 404 "Workflow not found". Clear the id
      // and silently retry via the ephemeral path so Test still works.
      // A past run open on the canvas tests without saving over the pipeline.
      // So does a published pipeline: schedules run what's saved, so testing
      // an edit must not put it live. It waits for an explicit Save. So does
      // an older version put back by Restore, which waits for Save too.
      const useEphemeral = opts?.ephemeral || !workflowId || !!get().pastRunId
        || get().status === 'published' || get().restoredFrom != null;
      const wf = nodesToWorkflow(
        nodes,
        edges,
        workflowName,
        workflowId || 'ephemeral',
        get().parameters,
        get().areas,
      );

      let result;
      if (useEphemeral) {
        result = await api.runStepEphemeral(wf, stepId);
      } else {
        try {
          await api.updateWorkflow(workflowId!, wf, 'Pre-step save', 'auto');
          result = await api.runStep(workflowId!, stepId);
        } catch (persistedErr: any) {
          // 404 (workflow row gone) → fall back to ephemeral run so the
          // user's test still completes. Reset the stale id in the
          // store so subsequent Save shows the name prompt again.
          const msg = String(persistedErr?.message || persistedErr || '');
          const isMissing = /not found|404/i.test(msg);
          if (!isMissing) throw persistedErr;
          // eslint-disable-next-line no-console
          console.warn('[runStep] Persisted path 404 — falling back to ephemeral.', msg);
          patchDoc(runKey, { workflowId: null });
          result = await api.runStepEphemeral(wf, stepId);
        }
      }
      const returnedStepResults = result?.step_results && typeof result.step_results === 'object'
        ? result.step_results as Record<string, StepResult>
        : { [stepId]: result as StepResult };
      patchDoc(runKey, (s) => ({
        stepResults: { ...s.stepResults, ...returnedStepResults },
        nodes: s.nodes.map((n) => {
          const stepResult = returnedStepResults[n.id];
          return stepResult
            ? { ...n, data: { ...n.data, status: stepResult.status } }
            : n;
        }),
      }));
    } catch (err: any) {
      patchDoc(runKey, (s) => ({
        stepResults: {
          ...s.stepResults,
          [stepId]: { step_id: stepId, status: 'error', error: err.message, row_count: 0, columns: [], sample_data: [], schema_info: [], duration_ms: 0 },
        },
      }));
    }
  },

  resumeFromStep: async (stepId) => {
    adoptLooseDoc();
    const runKey = get().activeTabKey;
    const { workflowId, nodes, edges, workflowName, status, isDirty } = get();
    if (!workflowId) return;

    // A rerun reads the saved pipeline, and a published one only saves when
    // someone says so. Unsaved edits are tested as they are instead, and so
    // is an older version put back by Restore.
    const published = status === 'published';
    if ((published || get().restoredFrom != null) && isDirty) {
      await get().runStep(stepId);
      return;
    }

    try {
      if (!published) {
        const wf = nodesToWorkflow(nodes, edges, workflowName, workflowId, get().parameters, get().areas);
        await api.updateWorkflow(workflowId, wf, 'Pre-resume save', 'auto');
      }

      const result = await api.resumeFromStep(workflowId, stepId);
      patchDoc(runKey, (s) => ({
        stepResults: { ...s.stepResults, [stepId]: result },
        nodes: s.nodes.map((n) =>
          n.id === stepId
            ? { ...n, data: { ...n.data, status: result.status } }
            : n,
        ),
      }));
      if (result.status === 'success') {
        toast.success('Rerun complete', 'Used cached upstream where unchanged');
      } else if (result.status === 'error') {
        toast.error('Rerun failed', result.error || 'Unknown error');
      }
    } catch (err: any) {
      patchDoc(runKey, (s) => ({
        stepResults: {
          ...s.stepResults,
          [stepId]: { step_id: stepId, status: 'error', error: err.message, row_count: 0, columns: [], sample_data: [], schema_info: [], duration_ms: 0 },
        },
      }));
      toast.error('Rerun failed', err.message);
    }
  },

  applyChatDraft: async (messageIndex) => {
    const draft = get().chatMessages[messageIndex]?.draft;
    if (!draft || draft.status !== 'pending') return;
    if (draft.canvas) {
      if (canvasKey(get()) !== draft.canvas) {
        toast.error('The pipeline changed after this draft', 'Open that pipeline, or ask for the change again.');
        return;
      }
      get().pushUndoState();
      const { nodes, edges } = workflowToNodesEdges(draft.workflow);
      set((s) => ({
        nodes,
        edges,
        selectedNodeId: null,
        stepSchemas: {},
        schemaVersion: s.schemaVersion + 1,
        chatMessages: [
          ...s.chatMessages.map((m, i) =>
            i === messageIndex ? { ...m, draft: { ...draft, status: 'applied' as const } } : m,
          ),
          { role: 'assistant' as const, content: 'Done. The change is on your canvas. **Undo** takes it back.' },
        ],
      }));
      toast.success('Change applied');
      return;
    }
    try {
      const { workflow } = await api.applyDraft(draft.workflow);
      if (!get().openInEditor({ workflow, version: 1 })) return;
      set((s) => ({
        chatMessages: [
          ...s.chatMessages.map((m, i) =>
            i === messageIndex ? { ...m, draft: { ...draft, status: 'applied' as const } } : m,
          ),
          {
            role: 'assistant' as const,
            content: `Applied. I've created a pipeline on your canvas: **${workflow.name}**. Click any node to configure it, or click **Run All** to execute.`,
          },
        ],
      }));
      toast.success('Draft applied');
    } catch (err: any) {
      toast.error(err?.message || 'Could not apply the draft');
    }
  },

  editChatDraft: (messageIndex, workflow) => {
    set((s) => ({
      chatMessages: s.chatMessages.map((m, i) =>
        i === messageIndex && m.draft?.status === 'pending' ? { ...m, draft: { ...m.draft, workflow } } : m,
      ),
    }));
  },

  discardChatDraft: (messageIndex) => {
    set((s) => ({
      chatMessages: s.chatMessages.map((m, i) =>
        i === messageIndex && m.draft ? { ...m, draft: { ...m.draft, status: 'discarded' as const } } : m,
      ),
    }));
  },

  sendChat: async (message, opts) => {
    const previous = get().chatMessages[get().chatMessages.length - 1];
    const msgs = [...get().chatMessages, { role: 'user' as const, content: message }];
    set({ chatMessages: msgs });

    const intent = classifyIntent(message);
    const deepRequested = !!opts?.deep;

    const answersCard = answersClarifyCard(previous, message, opts?.choices);
    let addOnCanvas = false;

    // CREATE / MODIFY intents go to the deterministic rule-planner FIRST.
    // User-reported 2026-05-17: "Build a pipeline that reads sales.csv,
    // filters rows where status='active', writes Parquet" was returning
    // a list of recent executions instead of a draft. Root cause: the
    // agent loop's tool-selection on small models (qwen2.5:1.5b) picks
    // list_executions when the prompt contains both 'pipeline' and
    // 'status' tokens. The rule-planner has no such ambiguity — it
    // recognises "build/create a pipeline that..." as a construction
    // intent and produces an IR directly.
    //
    // Falls through to the agent loop on backend failure or unrecognised
    // input — so "explain this step" / "why did X fail" still reach the
    // tool-using agent.
    if (answersCard || intent === 'create' || intent === 'modify') {
      try {
        // A change is made to the draft being discussed, else to the canvas.
        const changing = intent === 'modify' && !answersCard;
        const draftAt = changing ? pendingDraftIndex(msgs) : -1;
        const openDraft = draftAt >= 0 ? msgs[draftAt].draft : undefined;
        const { nodes, edges, workflowName, workflowId } = get();
        const pipeline = openDraft
          ? openDraft.workflow
          : changing && nodes.length > 0 ? nodesToWorkflow(nodes, edges, workflowName, workflowId || '') : undefined;
        const canvas = openDraft ? openDraft.canvas : pipeline ? canvasKey(get()) : undefined;
        const answer = await askPlanner(msgs, { choices: opts?.choices, pipeline });
        // "add a join" says too little to draft. The step still goes on the
        // canvas, empty, for the person to fill in.
        addOnCanvas = !!answer.edit && !answer.workflow && !answer.aiPowered && !openDraft
          && parseModification(message, nodes as any).action === 'add';
        if (!addOnCanvas) {
          set((s) => ({
            chatMessages: [
              ...s.chatMessages.map((m, i) =>
                answer.workflow && openDraft && i === draftAt ? { ...m, draft: { ...openDraft, status: 'replaced' as const } } : m,
              ),
              {
                role: 'assistant',
                content: answer.reply,
                ...(answer.clarification ? { clarification: answer.clarification } : {}),
                ...(answer.workflow
                  ? { draft: { workflow: answer.workflow, status: 'pending' as const, ...(answer.edit && canvas ? { canvas } : {}) } }
                  : {}),
              },
            ],
          }));
          return;
        }
      } catch {
        // Rule planner unavailable / errored — fall through to agent loop.
      }
    }

    // Tool-using agent — same endpoint the FloatingAgentWidget uses.
    // Right for "explain X" / "why did Y fail" / "validate this pipeline"
    // and anything that benefits from live workspace introspection via
    // the 24-tool registry.
    //
    // Fall through to the deterministic client-side handlers when:
    //  - no AI provider is configured (no_provider=true), OR
    //  - the call exceeds 60s — local models below the 2026-05-19 tool-use
    //    floor (e.g. Ollama qwen2.5:1.5b / :3b) can stall the multi-iteration
    //    tool loop entirely. Even at the floor (qwen2.5:7b), a single turn
    //    runs 30–60 s on CPU. Without this timeout the user sees nothing for
    //    the full backend wall-clock (120s cloud / 300s ollama). The
    //    deterministic handlers are canvas-aware and answer most questions
    //    usefully.
    if (!addOnCanvas) try {
      const wfId = get().workflowId;
      const wfName = get().workflowName;
      const allNodes = get().nodes;
      const allEdges = get().edges;
      const selectedNodeId = get().selectedNodeId;
      const stepResults = get().stepResults || {};
      const visibleNodeItems = allNodes.slice(0, 50).map((n: any) => ({
        id: n.id,
        name: (n.data as any)?.label || n.id,
        kind: (n.data as any)?.stepType || n.type || 'node',
        meta: { type: (n.data as any)?.stepType || n.type || '' },
      }));

      // Build extra_context (2026-05-22) — the editor's richer payload.
      // The backend sanitizes + budget-caps this; we send a SUMMARY of
      // the pipeline, not the full IR, so the prompt stays manageable
      // for local 7B models.
      const selectedNode = selectedNodeId
        ? allNodes.find((n) => n.id === selectedNodeId)
        : null;
      const selectedResult = selectedNodeId ? stepResults[selectedNodeId] : null;
      const stepIssues = Object.entries(stepResults)
        .filter(([, r]: any) => r?.error || r?.status === 'error')
        .map(([id, r]: any) => ({
          step_id: id,
          error: (r?.error || '').toString().slice(0, 200),
        }));
      const extra_context: Record<string, unknown> = {
        workflow: wfId ? {
          id: wfId,
          name: wfName,
          step_count: allNodes.length,
          edge_count: allEdges.length,
          // Sent as objects, never stringified, so the backend's sanitizer can
          // still strip credential keys before the LLM sees them.
          steps: allNodes.slice(0, 30).map((n: any) => ({
            // The agent needs the id to edit a step other than the selected one.
            id: n.id,
            label: (n.data as any)?.label,
            type: (n.data as any)?.stepType,
            params: Object.fromEntries(
              Object.entries((n.data as any)?.params || {})
                .filter(([k, v]) => !k.startsWith('_') && v !== '' && v !== null && v !== undefined)
                .map(([k, v]) => [k, typeof v === 'string' ? v.slice(0, 200) : v]),
            ),
          })),
          connections: allEdges.slice(0, 60).map((e: any) => {
            const labelOf = (id: string) => (allNodes.find((n: any) => n.id === id)?.data as any)?.label || id;
            return `${labelOf(e.source)} -> ${labelOf(e.target)}`;
          }),
        } : null,
        ...(selectedNode ? {
          selected_node: {
            id: selectedNode.id,
            label: (selectedNode.data as any)?.label,
            type: (selectedNode.data as any)?.stepType,
            // Params can carry secrets; the backend's sanitize layer
            // strips known credential keys before the LLM sees them.
            params: (selectedNode.data as any)?.params || {},
            last_result: selectedResult ? {
              status: selectedResult.status,
              row_count: selectedResult.row_count,
              error: selectedResult.error,
            } : null,
          },
        } : {}),
        ...(stepIssues.length > 0 ? { step_issues: stepIssues.slice(0, 10) } : {}),
      };

      // Build conversation memory from the in-store chat (2026-05-22).
      // Send the last 10 turns verbatim PLUS a deterministic bullet
      // summary of older history that fell out of the window. The
      // summarizer is client-side only (no LLM round-trip) so the
      // assistant has continuity without the latency cost of a
      // separate summarize call. Backend caps the summary at 1200 chars.
      const allMsgs = get().chatMessages || [];
      const { recent_turns, summary } = buildConversationPayload(
        allMsgs as any,
        10,
      );

      const AGENT_TIMEOUT_MS = 60_000;
      const agentPromise = api.runAgent({
        user_intent: message,
        page_context: {
          // 2026-05-22: use the dotted form so the tool_selector's
          // page-bucket lookup ("editor" → editor tool pack) resolves.
          page: 'editor.canvas',
          // Pass the open pipeline as both visible + selected so tools
          // like validate_pipeline / summarize_pipeline / explain_step
          // can default-resolve to it without the LLM threading IDs.
          visible_ids: wfId ? [wfId] : [],
          selected_ids: wfId ? [wfId] : [],
          filters: {},
          environment: 'dev',
          visible_items: visibleNodeItems,
          extra_context,
        },
        conversation: { recent_turns, summary },
        mode: deepRequested ? 'deep' : 'standard',
        // The editor chat is the surface with the full canvas context, so
        // it is the one that should be able to draft a fix rather than
        // only describe one. Same switch the global panel shows, read from
        // the shared setting; off until the person turns it on, and a
        // safe write is still only a draft someone has to apply.
        allow_safe_writes: allowSafeWrites(),
        max_tokens: 4000,
        dialogue_state: {},
      });
      const timeoutPromise = new Promise<null>((resolve) => {
        setTimeout(() => resolve(null), AGENT_TIMEOUT_MS);
      });
      const agent = await Promise.race([agentPromise, timeoutPromise]);
      if (agent === null) {
        // Agent timed out (small local LLM stuck in tool loop). Fall
        // through to deterministic handlers — the agentPromise is left
        // dangling on purpose; if it eventually returns, its result is
        // discarded since the user has already received an answer.
      } else if (agent?.no_provider) {
        // No AI configured — let the deterministic handlers below run.
      } else if (agent?.final_text) {
        set((s) => ({
          chatMessages: [...s.chatMessages, {
            role: 'assistant',
            content: agent.final_text,
            tool_steps: (agent.steps || [])
              .filter((st) => st.tool_name && st.tool_name !== '(no tools)')
              .map((st) => ({ tool_name: st.tool_name, outcome: st.outcome, latency_ms: st.latency_ms })),
          }],
        }));
        return;
      }
    } catch {
      // Network error / endpoint missing — fall through to deterministic handlers.
    }

    // Client-side handlers for greeting / question intents, and as
    // fallback for create/modify when both rule-planner AND agent loop
    // are unreachable. (The rule-planner is now tried FIRST at the top
    // of this function for create/modify intents — no second backend
    // attempt needed here.)

    if (intent === 'greeting') {
      set((s) => ({
        chatMessages: [...s.chatMessages, {
          role: 'assistant',
          content: 'Hello! I\'m your **Pipeline Builder AI**. Tell me what data pipeline you need and I\'ll create it instantly.\n\nTry: *"Load orders.csv, filter amount > 100, deduplicate by order_id, output to parquet"*',
        }],
      }));
      return;
    }

    if (intent === 'question') {
      const nodes = get().nodes;
      const edges = get().edges;
      const params = get().parameters || [];
      const wfName = get().workflowName || '(unsaved)';
      const wfId = get().workflowId;
      const status = get().status || 'draft';
      const version = get().version || 0;
      const stepResults = get().stepResults || {};
      const lower = message.toLowerCase();

      // Canvas-aware reply helper. Every question gets a reply that
      // STARTS from the actual editor state — nodes, edges, params,
      // validation, last-run results — so the user never sees a
      // generic "could not determine data source" again on a question
      // about the canvas they're looking at.
      const canvasSummary = (): string => {
        if (nodes.length === 0) return '**Canvas:** empty — drag a node from the left panel, or describe what you want me to build.';
        const lines: string[] = [];
        lines.push(`**Pipeline:** ${wfName} ${wfId ? `(\`${wfId.slice(0, 8)}\`)` : '(unsaved)'} · status \`${status}\`${version ? ` · v${version}` : ''}`);
        lines.push(`**Canvas:** ${nodes.length} step${nodes.length === 1 ? '' : 's'}, ${edges.length} connection${edges.length === 1 ? '' : 's'}.`);
        return lines.join('\n');
      };

      const nodesList = (): string =>
        nodes.map((n) => {
          const t = (n.data as any)?.stepType || n.type || '?';
          const lbl = (n.data as any)?.label || t;
          const ran = stepResults[n.id];
          const tag = ran?.status === 'success' ? ' ✓' : ran?.status === 'error' ? ' ✗' : '';
          return `• **${lbl}** — \`${t}\`${tag}`;
        }).join('\n');

      // Run the validator so questions like "issues" / "errors" /
      // "valid" / "wrong" / "broken" report ACTUAL findings instead
      // of a canned welcome.
      const issues = (() => {
        try { return validateWorkflow(nodes, edges, params, wfId); } catch { return [] as any[]; }
      })();
      const errors = issues.filter((i: any) => i.level === 'error');
      const warnings = issues.filter((i: any) => i.level === 'warning');

      // 1) "issues" / "errors" / "wrong" / "broken" / "valid"
      if (/\b(issue|issues|error|errors|wrong|broken|problem|problems|invalid|valid|validate|validation|fail|failing)\b/.test(lower)) {
        if (nodes.length === 0) {
          set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: 'The canvas is empty — there\'s nothing to validate yet. Drag a Source from the left panel to start.' }] }));
          return;
        }
        if (errors.length === 0 && warnings.length === 0) {
          const reply = `${canvasSummary()}\n\n✓ **No validation issues.** All ${nodes.length} step${nodes.length === 1 ? ' is' : 's are'} configured correctly.`;
          set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
          return;
        }
        const list = [
          ...errors.slice(0, 8).map((i: any) => `• **error** ${i.step_id ? `(${i.step_id.slice(0,8)})` : ''}: ${i.message}`),
          ...warnings.slice(0, 4).map((i: any) => `• **warning** ${i.step_id ? `(${i.step_id.slice(0,8)})` : ''}: ${i.message}`),
        ].join('\n');
        const reply = `${canvasSummary()}\n\n**${errors.length} error${errors.length === 1 ? '' : 's'}, ${warnings.length} warning${warnings.length === 1 ? '' : 's'}:**\n\n${list}\n\n${errors.length > 0 ? 'Fix the errors before publishing.' : 'You can publish now — warnings won\'t block it.'}`;
        set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
        return;
      }

      // 2) "what does this do" / "explain" / "describe" → step-by-step
      if (nodes.length > 0 && /\b(what does|explain|describe|tell me about|walk me through)\b/.test(lower)) {
        const reply = `${canvasSummary()}\n\n**Steps:**\n${nodesList()}\n\nData flows top-to-bottom through the connections. Click any node on the canvas to see/edit its parameters.`;
        set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
        return;
      }

      // 3) "nodes" / "steps" / "list"
      if (nodes.length > 0 && /\b(nodes|steps|list)\b/.test(lower)) {
        const reply = `${canvasSummary()}\n\n${nodesList()}`;
        set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
        return;
      }

      // 4) "connections" / "edges" / "flow"
      if (nodes.length > 0 && /\b(connection|connections|edge|edges|flow|wired|wiring|connected)\b/.test(lower)) {
        if (edges.length === 0) {
          const reply = `${canvasSummary()}\n\nNo connections yet — nodes are disconnected. Drag from a node's right handle to another node's left handle to wire them up.`;
          set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
          return;
        }
        const labelOf = (id: string) => (nodes.find((n) => n.id === id)?.data as any)?.label || id;
        const list = edges.map((e) => `• ${labelOf(e.source)} → ${labelOf(e.target)}${(e as any).label ? ` (${(e as any).label})` : ''}`).join('\n');
        const reply = `${canvasSummary()}\n\n**Connections:**\n${list}`;
        set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
        return;
      }

      // 5) "parameters" / "params" / "variables"
      if (/\b(parameter|parameters|params|variable|variables)\b/.test(lower)) {
        if (params.length === 0) {
          const reply = `${canvasSummary()}\n\nThis pipeline has **no parameters defined**. Click **Parameters** in the toolbar to declare runtime inputs.`;
          set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
          return;
        }
        const list = params.map((p: any) => `• \`${p.name}\` (${p.type})${p.default !== undefined ? ` — default: \`${JSON.stringify(p.default)}\`` : ''}${p.required ? ' · required' : ''}`).join('\n');
        const reply = `${canvasSummary()}\n\n**Parameters (${params.length}):**\n${list}`;
        set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
        return;
      }

      // 6) "last run" / "history" / "status" / "executed"
      if (/\b(last run|history|executed|run result|results)\b/.test(lower)) {
        const ran = Object.values(stepResults).filter((r: any) => r);
        if (ran.length === 0) {
          const reply = `${canvasSummary()}\n\nNo step results in memory for this session. Click **Run** to execute, or visit **Workflows → Executions** for past runs.`;
          set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
          return;
        }
        const list = nodes.map((n) => {
          const r = stepResults[n.id] as any;
          if (!r) return null;
          const lbl = (n.data as any)?.label || n.id;
          const tag = r.status === 'success' ? '✓' : r.status === 'error' ? '✗' : '•';
          const dur = r.duration_ms ? ` · ${r.duration_ms}ms` : '';
          const rows = r.row_count ? ` · ${r.row_count.toLocaleString()} rows` : '';
          const err = r.error ? ` — \`${String(r.error).slice(0, 80)}\`` : '';
          return `${tag} **${lbl}**${dur}${rows}${err}`;
        }).filter(Boolean).join('\n');
        const reply = `${canvasSummary()}\n\n**Last-run results (this session):**\n${list}`;
        set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: reply }] }));
        return;
      }

      // 7) "sql" / "query" / "code" — pseudo-SQL representation
      if (nodes.length > 0 && /\b(sql|query)\b/.test(lower)) {
        const sources = nodes.filter((n) => /source|webhook/.test((n.data as any)?.stepType || ''));
        const sinks = nodes.filter((n) => /sink|destination/.test((n.data as any)?.stepType || ''));
        const middle = nodes.filter((n) => !sources.includes(n) && !sinks.includes(n));
        const fmt = (xs: any[]) => xs.map((x) => `\`${(x.data as any)?.label || (x.data as any)?.stepType}\``).join(', ');
        const lines = [
          `${canvasSummary()}`,
          '',
          'Approximate flow:',
          '```',
          `FROM   ${fmt(sources) || '(no source)'}`,
          ...middle.map((n) => `       → ${(n.data as any)?.label} [${(n.data as any)?.stepType}]`),
          `WRITE  ${fmt(sinks) || '(no destination)'}`,
          '```',
          'The engine executes each step; this isn\'t literal SQL.',
        ];
        set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: lines.join('\n') }] }));
        return;
      }

      // 8) Context-aware fallback. Anything that didn't hit a specific
      // branch — instead of dropping the user into a generic welcome
      // screen, give them the canvas summary + a hint at what they
      // can ask. This is the user's "context-aware" expectation:
      // every question reply STARTS from the editor's current state.
      const hints = [
        '• "What does this pipeline do?" — step-by-step explanation',
        '• "What are the issues?" — run validation and report errors / warnings',
        '• "List the nodes" / "Show the connections"',
        '• "What parameters does it take?"',
        '• "Show last run results"',
        '• "Show the SQL"',
      ].join('\n');
      const fallback = nodes.length === 0
        ? 'The canvas is empty. Describe a pipeline (e.g. *"Load orders.csv, deduplicate by order_id, write to Parquet"*) and I\'ll build it.'
        : `${canvasSummary()}\n\nI can answer questions about this pipeline. Try:\n\n${hints}`;
      set((s) => ({ chatMessages: [...s.chatMessages, { role: 'assistant', content: fallback }] }));
      return;
    }

    if (intent === 'modify') {
      const nodes = get().nodes;
      const edges = get().edges;
      const result = parseModification(message, nodes);
      if (result.action === 'add' && result.nodeType) {
        // Add node and optionally connect it after the specified node
        get().addNode(result.nodeType);
        if (result.afterNodeId) {
          // Find the newly added node (the last one) and connect + position it
          setTimeout(() => {
            const currentNodes = get().nodes;
            const newNode = currentNodes[currentNodes.length - 1];
            if (newNode && result.afterNodeId) {
              const afterNode = currentNodes.find(n => n.id === result.afterNodeId);
              if (afterNode) {
                // Move the new node near the after node
                set((s) => ({
                  nodes: s.nodes.map(n =>
                    n.id === newNode.id
                      ? { ...n, position: { x: afterNode.position.x + 250, y: afterNode.position.y + 100 } }
                      : n
                  ),
                }));
              }
              // Connect it
              const edgeId = `e-${result.afterNodeId}-${newNode.id}`;
              set((s) => ({
                edges: addEdge(
                  { id: edgeId, source: result.afterNodeId!, target: newNode.id, sourceHandle: 'output', targetHandle: 'input', type: 'custom', data: { condition: 'success' } },
                  s.edges,
                ),
              }));
            }
            get().reactFlowInstance?.fitView({ padding: 0.3, duration: 300 });
          }, 50);
        } else {
          setTimeout(() => get().reactFlowInstance?.fitView({ padding: 0.3, duration: 300 }), 100);
        }
        set((s) => ({
          chatMessages: [...s.chatMessages, { role: 'assistant', content: result.reply }],
        }));
        toast.success('Node added');
        return;
      }
      if (result.action === 'remove' && result.nodeId) {
        get().deleteNode(result.nodeId);
        set((s) => ({
          chatMessages: [...s.chatMessages, { role: 'assistant', content: result.reply }],
        }));
        toast.info('Node removed');
        return;
      }
      if (result.action === 'modify' && result.nodeId && result.params) {
        get().updateNodeParams(result.nodeId, result.params);
        set((s) => ({
          chatMessages: [...s.chatMessages, { role: 'assistant', content: result.reply }],
        }));
        toast.success('Node updated');
        return;
      }
      // Action is 'none' but has a reply (suggestions/prompts)
      if (result.action === 'none' && result.reply) {
        set((s) => ({
          chatMessages: [...s.chatMessages, { role: 'assistant', content: result.reply }],
        }));
        return;
      }
    }

    // Create pipeline
    const pipeline = parsePipelineIntent(message);
    if (pipeline) {
      // A pipeline built from a sentence goes in a tab of its own, unless the
      // canvas on screen is empty.
      if (!makeRoomForNewDoc()) return;
      get().loadWorkflow({
        workflow: {
          id: null,
          name: pipeline.name,
          steps: pipeline.steps,
          connections: pipeline.connections,
        },
        version: 1,
      });
      set((s) => ({
        chatMessages: [...s.chatMessages, { role: 'assistant', content: pipeline.reply }],
        workflowName: pipeline.name,
      }));
      toast.success('Pipeline created!', `${pipeline.steps.length} steps generated`);
      // Auto-fit view
      setTimeout(() => get().reactFlowInstance?.fitView({ padding: 0.3, duration: 300 }), 200);
    } else {
      set((s) => ({
        chatMessages: [...s.chatMessages, {
          role: 'assistant',
          content: 'I wasn\'t able to understand that pipeline description. Try something like:\n\n• *"Load orders.csv, filter by status = active, output to parquet"*\n• *"Read sales.csv, join with products.csv on product_id, aggregate by category, save to database"*\n• *"Import data from API, deduplicate by id, validate, export to S3"*',
        }],
      }));
    }
  },

  useTemplate: async (key) => {
    // A template goes on an empty canvas: the one on screen, or a new tab, so
    // a pipeline being edited is never overwritten by one.
    if (!makeRoomForNewDoc()) return;
    // User templates — IDs prefixed with `ut_` come from user_templates
    // and are fetched from the backend, then loaded just like a built-in.
    if (key.startsWith('ut_')) {
      try {
        const list = await api.listUserTemplates();
        const found = (list?.templates || []).find((t: any) => t.id === key);
        if (found) {
          // Preserve the current pipeline name — see naming rule on
          // the built-in branch below.
          const preservedName = get().workflowName;
          get().loadWorkflow({
            name: preservedName,
            steps: found.steps || [],
            connections: found.connections || [],
            areas: found.areas || [],
          } as any);
          set((s) => ({
            chatMessages: [
              ...s.chatMessages,
              { role: 'assistant', content: `Loaded **${found.name}** (your template, ${(found.steps || []).length} nodes). Rename the pipeline if you'd like, then click **Save**.` },
            ],
          }));
          return;
        }
      } catch (err) {
        console.error('Failed to load user template:', err);
      }
    }

    // Templates catalog — single source of truth for the gallery + the
    // legacy in-canvas "Use template" buttons. New templates land in
    // src/templates/catalog.ts; this method just resolves them.
    //
    // Naming rule: a template loads its NODES and CONNECTIONS but NEVER
    // overwrites the pipeline name. The user picks the name themselves
    // (or keeps the existing one). Without this, picking "CSV → Postgres"
    // would silently rename the user's "Q3 Sales Load" pipeline to
    // "CSV → Postgres", which feels like data loss.
    try {
      const { getTemplate } = await import('../templates/catalog');
      // Backwards-compat alias: HeroPromptCard still calls
      // useTemplate('simple_etl'); the new catalog uses 'csv_to_postgres'
      // for the same shape, so map it.
      const aliased = key === 'simple_etl' ? 'csv_to_postgres' : key;
      const fromCatalog = getTemplate(aliased);
      if (fromCatalog) {
        const preservedName = get().workflowName;
        get().loadWorkflow({
          name: preservedName,
          steps: fromCatalog.steps,
          connections: fromCatalog.connections,
          // A webhook template declares the parameters its endpoint passes in.
          parameters: fromCatalog.parameters,
        } as any);
        set((s) => ({
          chatMessages: [
            ...s.chatMessages,
            { role: 'assistant', content: `Loaded **${fromCatalog.name}** template (${fromCatalog.steps.length} nodes). Rename the pipeline if you'd like, then click **Save**.` },
          ],
        }));
        return;
      }
    } catch {
      // Fall through to legacy templates if the dynamic import fails.
    }

    // Legacy hand-written templates — kept as a fallback so anything
    // referencing keys outside the new catalog still resolves.
    const CLIENT_TEMPLATES: Record<string, any> = {
      simple_etl: {
        name: 'Simple ETL Pipeline',
        steps: [
          { id: 't1', type: 'source', label: 'Source', params: { connector_type: 'csv', file_path: 'orders.csv' }, position: { x: 0, y: 100 } },
          { id: 't2', type: 'transform', label: 'Transform', params: { expression: "SELECT *, CURRENT_TIMESTAMP AS loaded_at FROM source_table" }, position: { x: 350, y: 100 } },
          { id: 't3', type: 'destination', label: 'Destination', params: { connector_type: 'parquet', file_path: 'output/etl_result.parquet' }, position: { x: 700, y: 100 } },
        ],
        connections: [
          { from_step: 't1', to_step: 't2' },
          { from_step: 't2', to_step: 't3' },
        ],
      },
      dedup_pipeline: {
        name: 'Deduplication Pipeline',
        steps: [
          { id: 't1', type: 'source', label: 'Source', params: { connector_type: 'csv', file_path: 'orders.csv' }, position: { x: 0, y: 100 } },
          { id: 't2', type: 'deduplicate', label: 'Deduplicate', params: { key: ['order_id'], strategy: 'keep_first' }, position: { x: 350, y: 100 } },
          { id: 't3', type: 'destination', label: 'Destination', params: { connector_type: 'parquet', file_path: 'output/dedup_result.parquet' }, position: { x: 700, y: 100 } },
        ],
        connections: [
          { from_step: 't1', to_step: 't2' },
          { from_step: 't2', to_step: 't3' },
        ],
      },
      aggregation: {
        name: 'Aggregation Report',
        steps: [
          { id: 't1', type: 'source', label: 'Source', params: { connector_type: 'csv', file_path: 'orders.csv' }, position: { x: 0, y: 100 } },
          { id: 't2', type: 'filter', label: 'Filter Valid Rows', params: { condition: 'amount IS NOT NULL AND amount > 0' }, position: { x: 350, y: 100 } },
          { id: 't3', type: 'aggregate', label: 'Aggregate', params: { group_by: ['category'], functions: [{ column: 'amount', function: 'SUM', alias: 'total_amount' }, { column: '*', function: 'COUNT', alias: 'count' }] }, position: { x: 700, y: 100 } },
          { id: 't4', type: 'destination', label: 'Destination', params: { connector_type: 'csv', file_path: 'output/aggregation_report.csv' }, position: { x: 1050, y: 100 } },
        ],
        connections: [
          { from_step: 't1', to_step: 't2' },
          { from_step: 't2', to_step: 't3' },
          { from_step: 't3', to_step: 't4' },
        ],
      },
      data_quality: {
        name: 'Data Quality Pipeline',
        steps: [
          { id: 't1', type: 'source', label: 'Source', params: { connector_type: 'csv', file_path: 'orders.csv' }, position: { x: 0, y: 100 } },
          { id: 't2', type: 'filter', label: 'Remove Nulls', params: { condition: 'order_id IS NOT NULL' }, position: { x: 350, y: 100 } },
          { id: 't3', type: 'deduplicate', label: 'Deduplicate', params: { key: ['order_id'], strategy: 'keep_first' }, position: { x: 700, y: 100 } },
          { id: 't4', type: 'transform', label: 'Validate & Tag', params: { expression: "SELECT *, CASE WHEN order_id IS NOT NULL THEN 'valid' ELSE 'invalid' END AS quality_flag FROM source_table" }, position: { x: 1050, y: 100 } },
          { id: 't5', type: 'destination', label: 'Destination', params: { connector_type: 'parquet', file_path: 'output/quality_result.parquet' }, position: { x: 1400, y: 100 } },
        ],
        connections: [
          { from_step: 't1', to_step: 't2' },
          { from_step: 't2', to_step: 't3' },
          { from_step: 't3', to_step: 't4' },
          { from_step: 't4', to_step: 't5' },
        ],
      },
    };

    // Use client-side templates (always current) — no backend dependency
    const tpl = CLIENT_TEMPLATES[key];
    if (tpl) {
      get().loadWorkflow(tpl);
      set((s) => ({
        chatMessages: [
          ...s.chatMessages,
          { role: 'assistant', content: `Created pipeline from **${key}** template. Edit any node on the canvas or click **Run All**.` },
        ],
      }));
      return;
    }

    // Fallback to backend for custom/unknown templates
    try {
      const result = await api.useTemplate(key);
      get().loadWorkflow(result);
      set((s) => ({
        chatMessages: [
          ...s.chatMessages,
          { role: 'assistant', content: `Created pipeline from **${key}** template. Edit any node on the canvas or click **Run All**.` },
        ],
      }));
    } catch (err: any) {
      console.error('Template error:', err);
    }
  },

  createFromIntent: async (intent) => {
    try {
      const result = await api.generatePlan(intent);
      if (result.workflow) {
        get().openInEditor({ workflow: result.workflow, version: result.version || 1 });
      }
      return result;
    } catch (err: any) {
      console.error('Plan error:', err);
    }
  },

  updateNodeParams: (nodeId, params) => {
    set((s) => {
      // Clear validation errors for this node when params change
      const { [nodeId]: _, ...remainingErrors } = s.validationErrors;
      return {
        nodes: s.nodes.map((n) => {
          if (n.id !== nodeId) return n;
          // xyflow Node.data is Record<string, unknown> at the library level;
          // narrow to our shape so the spread of `data.params` typechecks.
          const data = n.data as { params?: Record<string, any> } & Record<string, unknown>;
          return {
            ...n,
            data: { ...data, params: { ...(data.params || {}), ...params } },
          };
        }),
        validationErrors: remainingErrors,
        isDirty: true,
        // PR 1: param changes alter what a node outputs (Rename renames
        // columns, Typecast changes types, Derived adds columns), so the
        // schema entry of every step downstream is invalid until refetched.
        //
        // The node's own entry stays. It describes what flows INTO the node,
        // which its own params can't change, and wiping it emptied the open
        // config panel on every keystroke: Data In said "Not connected" and
        // the column pickers fell back to text boxes until the refetch
        // returned. A source is the exception, because its entry is its own
        // output.
        stepSchemas: pruneSchemas(s.stepSchemas, schemaEditScope(nodeId, s.stepSchemas, s.edges)),
        schemaVersion: s.schemaVersion + 1,
      };
    });
  },

  updateNodeLabel: (nodeId, label) => {
    set((s) => ({
      nodes: s.nodes.map((n) =>
        n.id === nodeId ? { ...n, data: { ...n.data, label } } : n,
      ),
      isDirty: true,
    }));
  },

  addNode: (type, position, init) => {
    get().pushUndoState();
    const id = Math.random().toString(36).slice(2, 10);

    // Resolve virtual connector types (e.g. "rest:salesforce") to their backing
    // StepType + default params from the cached /api/node-types registry.
    const preset = NODE_PRESETS[type];
    const lookupType = preset?.base ?? type;
    let stepType = lookupType;
    let initialParams: Record<string, any> = {};
    let label = preset?.label
      ?? type.replace(/_/g, ' ').replace(/\b\w/g, (c: string) => c.toUpperCase());
    let category = NODE_CATEGORY[lookupType] || 'transform';
    try {
      const backendTypes: any[] = (window as any).__revoluzen_flow_node_types || [];
      const meta = backendTypes.find((t) => t.type === lookupType);
      if (meta) {
        if (meta.base_type) stepType = meta.base_type;
        if (meta.default_params) initialParams = { ...meta.default_params };
        if (meta.label && !preset) label = meta.label;
        if (meta.category) category = meta.category;
      }
    } catch {}
    // Preset params win over backend defaults (e.g. mode='explode').
    if (preset) initialParams = { ...initialParams, ...preset.params };

    // A seeded add (Duplicate) wins over both: the caller already has the
    // node it is copying. Cloned deeply enough that editing the copy does
    // not mutate the original's nested param objects (_settings, column
    // maps, merge keys are all objects/arrays).
    if (init?.params) {
      try {
        initialParams = structuredClone(init.params);
      } catch {
        initialParams = JSON.parse(JSON.stringify(init.params));
      }
    }
    if (init?.label) label = init.label;

    // Smart positioning: place near the last node or in a reasonable grid.
    //
    // 2026-10-23 — when the user clicks a palette entry with a node
    // selected, place the new node one layer pitch to the RIGHT of that
    // node rather than past the right-most node on the canvas, and wire
    // the two together below. Previously every click-to-add landed at
    // `maxX + 280` unconnected, so building a six-step pipeline meant six
    // manual edge drags. This is the single biggest reason n8n's canvas
    // feels faster than ours.
    //
    // Drag-and-drop passes an explicit `position` — there the user has
    // already said where it goes, so neither the placement nor the
    // auto-wire applies.
    const selectedId = get().selectedNodeId;
    const selected = selectedId
      ? get().nodes.find((n) => n.id === selectedId)
      : undefined;

    let pos = position;
    let autoConnectFrom: string | null = null;
    if (!pos) {
      const existing = get().nodes;
      if (selected) {
        // 220px matches Canvas.tsx autoLayout H_SPACING, so a chain built
        // by clicking is already laid out the way Auto-Layout would.
        pos = { x: selected.position.x + 220, y: selected.position.y };
        autoConnectFrom = selected.id;
      } else if (existing.length > 0) {
        const maxX = Math.max(...existing.map((n) => n.position.x));
        const avgY = existing.reduce((s, n) => s + n.position.y, 0) / existing.length;
        pos = { x: maxX + 220, y: avgY };
      } else {
        pos = { x: 100, y: 100 };
      }
    }
    const node: Node = {
      id,
      type: 'revoluzenFlowNode',
      position: pos,
      data: {
        label,
        stepType,
        params: initialParams,
        color: NODE_COLORS[stepType] || '#94a3b8',
        icon: NODE_ICONS[stepType] || '⬜',
        category,
        risk: 'low',
      },
    };
    set((s) => ({ nodes: [...s.nodes, node] }));

    // Wire the selected node to the one just added. Routed through the
    // existing `onConnect` so the edge carries exactly the same shape as a
    // hand-drawn one — type, marker, animation and the success/completion
    // condition that flow-control sources need. Select the new node too,
    // so clicking three palette entries in a row builds a chain.
    if (autoConnectFrom) {
      // Name the port explicitly. React Flow falls back to a node's first
      // source handle when `sourceHandle` is null, which happens to be
      // right for ordinary nodes, but on a branch node (If Condition,
      // Conditional Split, Semantic Router) "the first one" is an accident
      // rather than a decision. Wiring to ports[0] by id says what it
      // means and matches what a hand-drawn edge from that handle carries.
      const fromPorts = branchPortsFor(
        String((selected?.data as any)?.stepType ?? ''),
        (selected?.data as any)?.params,
      );
      get()._connectNoUndo({
        source: autoConnectFrom,
        target: id,
        sourceHandle: fromPorts[0]?.id ?? null,
        targetHandle: null,
      } as any);
    }
    // Select whatever we just click-added, so the NEXT palette click
    // chains onto it. Without this only the first add could auto-wire,
    // because nothing on the canvas was ever selected — clicking a
    // palette entry adds a node but does not select it.
    //
    // Safe with respect to the config modal: that opens on the
    // `revoluzen-flow-node-opened` event (see ConfigPanel), not on
    // selection, so this does not pop a dialog on every add.
    if (!position) set({ selectedNodeId: id });
  },

  deleteNode: (nodeId) => {
    get().pushUndoState();
    set((s) => ({
      nodes: s.nodes.filter((n) => n.id !== nodeId),
      edges: s.edges.filter((e) => e.source !== nodeId && e.target !== nodeId),
      selectedNodeId: s.selectedNodeId === nodeId ? null : s.selectedNodeId,
    }));
  },

  // Persist canvas. UPDATE-ONLY by default. Creates only when the caller
  // explicitly opts in via `{ allowCreate: true }` — see the type-level
  // docstring above. Enforces the 2026-05-09 "no silent pipeline create"
  // rule: only the Save button creates rows.
  //
  // 2026-05-19 (P2 #18 of PAGE_BY_PAGE_AUDIT.md): the name-prompt loop is
  // now embedded in this action via a dynamic import of
  // `requireNamedWorkflow`. Previously the prompt lived as a policy on
  // callers — three sites called it correctly, but any new direct caller
  // of `ensureWorkflow({ allowCreate: true })` (a future feature, an
  // import path, an AI agent action) could slip an "Untitled Pipeline"
  // row past the rule. Now the rule is in the store; callers may still
  // call `requireNamedWorkflow()` ahead of time for a one-shot prompt
  // gate, but they no longer have to.
  ensureWorkflow: async (opts) => {
    adoptLooseDoc();
    // The save belongs to the tab it started in, even if another tab is on
    // screen when the server answers.
    const saveKey = get().activeTabKey;
    const { workflowId, nodes, edges, workflowName } = get();
    // A past run on the canvas replaces the current pipeline if saved, so only
    // an explicit Save may do that, never autosave or a pre-run save.
    if (workflowId && get().pastRunId && !opts?.allowCreate) {
      return null;
    }
    if (workflowId) {
      // On a published pipeline only an explicit Save (allowCreate) writes, and
      // what it writes is a draft: the published version keeps running. So a
      // stray edit never turns into a draft by itself, and the editor's banner
      // tells the user where they stand.
      const published = get().status === 'published';
      if (published && !opts?.allowCreate) return workflowId;
      // An older version put back by Restore waits for an explicit Save, as
      // the Restore dialog promises: auto-save and the save before a run
      // leave it unsaved, and Test and Run use the canvas as it is.
      const restoredFrom = get().restoredFrom;
      if (restoredFrom != null && !opts?.allowCreate) return workflowId;
      // Update existing — always safe, never creates. The version history
      // tells a Save from an auto-save and a restore by the kind sent here.
      const wf = nodesToWorkflow(nodes, edges, workflowName, workflowId, get().parameters, get().areas);
      let saved: any;
      if (restoredFrom != null) {
        saved = await api.updateWorkflow(workflowId, wf, `Restored version ${restoredFrom}`, 'restored');
      } else if (opts?.allowCreate) {
        saved = await api.updateWorkflow(workflowId, wf, 'Saved', 'saved');
      } else {
        saved = await api.updateWorkflow(workflowId, wf, 'Auto-save', 'auto');
      }
      // Server now matches local state → clear dirty flag so the Close
      // button stops prompting for unsaved-changes. Saving doesn't change a
      // published pipeline's status on the server, so it stays published
      // here too. Going back to draft turned auto-save on for a live pipeline.
      patchDoc(saveKey, {
        isDirty: false,
        status: published ? 'published' : 'draft',
        pastRunId: null,
        restoredFrom: null,
        ...(typeof saved?.version === 'number' ? {
          version: saved.version,
          publishedVersion: saved.published_version ?? null,
          hasUnpublishedChanges: !!saved.has_unpublished_changes,
        } : {}),
      });
      return workflowId;
    }
    // No workflowId — and caller didn't opt in to create. Silently no-op
    // and return null so callers (autosave, Test Node, Run) fail-fast
    // with a clear UX message instead of producing an "Untitled Pipeline"
    // row the user never asked for.
    if (!opts?.allowCreate) {
      return null;
    }
    // Explicit-create path. The store owns the name-prompt loop so every
    // callsite enforces the 2026-05-09 "no silent pipeline create" rule
    // without relying on the caller to pre-prompt. OSS-8 (2026-05-19):
    // replaces the previous dynamic import of utils/requireNamedWorkflow
    // with the inline `promptForWorkflowName` helper (defined at the top
    // of this module) — the helper file is now deleted.
    let trimmedName = (workflowName || '').trim();
    if (!trimmedName || trimmedName.toLowerCase() === PLACEHOLDER_NAME) {
      const proposed = await promptForWorkflowName(() => get());
      if (!proposed) return null;
      trimmedName = proposed;
    }
    // Pass the active project so the row lands in the right project on
    // first save. Pull the freshly-prompted name from the store so the
    // create row reflects whatever the user just typed (the captured
    // `workflowName` destructure at the top of this action predates the
    // prompt loop).
    const { projectId, folderId } = get();
    const nameForCreate = (get().workflowName || '').trim();
    // A file's Data Prep is saved as the preparation of the table it loads:
    // the server links it to its table and file, and adds a version if that
    // table already has a preparation.
    if (get().editorSurface === 'file_data_prep') {
      const wf = nodesToWorkflow(nodes, edges, nameForCreate, '', get().parameters, get().areas);
      wf.metadata = get().scaffoldMetadata || {};
      const saved = await api.saveFilePreparation(wf, projectId, folderId);
      patchDoc(saveKey, {
        workflowId: saved.workflow_id,
        workflowName: saved.workflow_name,
        version: saved.version,
        status: saved.status,
        isDirty: false,
      });
      if (!saved.created) {
        // That preparation may be open in another tab, now out of date. Each
        // pipeline has one tab, so that one goes; unsaved edits keep theirs.
        set((st) => ({
          openTabs: st.openTabs.filter((t) => {
            if (t.key === saveKey || t.key === st.activeTabKey) return true;
            const other = describeTab(t, st);
            return other.workflowId !== saved.workflow_id || other.isDirty;
          }),
        }));
      }
      return saved.workflow_id;
    }
    const result = await api.createWorkflow(nameForCreate, projectId || undefined);
    const newId = result.id || result.workflow?.id;
    if (newId) {
      const wf = nodesToWorkflow(nodes, edges, nameForCreate, newId, get().parameters, get().areas);
      // The IR carries project_id too — keep it in sync with the
      // create call so a subsequent updateWorkflow doesn't overwrite
      // the project back to "default".
      if (projectId) (wf as any).project_id = projectId;
      await api.updateWorkflow(newId, wf, 'Initial save');
      // Sub-folder placement — the createWorkflow API only takes a
      // project_id, so any folder choice has to be a follow-up call.
      // Skipped when folderId is null (project root).
      if (folderId) {
        try {
          await api.moveWorkflowsToFolder({ workflow_ids: [newId], folder_id: folderId });
        } catch (err) {
          // Folder move is best-effort — the workflow is already saved
          // at the project root, so a folder-move failure shouldn't
          // block the save.
          console.warn('Initial folder placement failed:', err);
        }
      }
      patchDoc(saveKey, { workflowId: newId, isDirty: false, status: 'draft' });
      return newId;
    }
    return null;
  },

  // Get upstream node IDs for a given node
  getUpstreamNodeIds: (nodeId: string) => {
    const { edges } = get();
    return edges.filter((e) => e.target === nodeId).map((e) => e.source);
  },

  reactFlowInstance: null,
  setReactFlowInstance: (instance) => set({ reactFlowInstance: instance }),

  // ── Open pipelines, one tab each ──
  openTabs: [],
  activeTabKey: null,

  openInEditor: (data) => {
    adoptLooseDoc();
    const wf = data?.workflow || data;
    const id: string | null = wf && typeof wf.id === 'string' && wf.id ? wf.id : null;
    const s = get();
    if (id) {
      const existing = findPipelineTab(s, id);
      if (existing) {
        if (existing.key === s.activeTabKey) {
          // Already on screen. Refresh it, unless it holds unsaved edits.
          if (!s.isDirty) get().loadWorkflow(data);
          return true;
        }
        if (existing.needsLoad || !existing.doc) {
          set({
            openTabs: stashed(s).map((t) => (t.key === existing.key ? { ...t, doc: null, needsLoad: false } : t)),
            activeTabKey: existing.key,
            ...blankDoc(),
            schemaVersion: s.schemaVersion + 1,
          });
          get().loadWorkflow(data);
          return true;
        }
        const dirty = !!existing.doc.isDirty;
        showTab(existing.key);
        // A tab with edits nobody saved keeps them: it comes forward as it is.
        if (!dirty) get().loadWorkflow(data);
        return true;
      }
    }
    if (!makeRoomForNewDoc()) return false;
    get().loadWorkflow(data);
    return true;
  },

  restoreVersionInEditor: (data, fromVersion, current) => {
    adoptLooseDoc();
    const wf = data?.workflow || data;
    const id: string | null = wf && typeof wf.id === 'string' && wf.id ? wf.id : null;
    if (!id) return 'full';
    const s = get();
    const tab = findPipelineTab(s, id);
    if (tab) {
      const dirty = tab.key === s.activeTabKey ? s.isDirty : !!tab.doc?.isDirty;
      if (dirty) return 'dirty';
    }
    if (!get().openInEditor(data)) return 'full';
    // openInEditor put the older version on the pipeline's tab, on screen.
    // It is a change nobody has saved, on the pipeline as it is now.
    set({
      isDirty: true,
      restoredFrom: fromVersion,
      version: current.version,
      status: current.status || 'draft',
      publishedVersion: current.publishedVersion ?? (current.status === 'published' ? current.version : null),
      hasUnpublishedChanges: !!current.hasUnpublishedChanges,
    });
    return 'ok';
  },

  newTab: (seed) => {
    if (!makeRoomForNewDoc()) return false;
    set({
      ...blankDoc(),
      schemaVersion: get().schemaVersion + 1,
      ...(seed ? { projectId: seed.projectId ?? null, folderId: seed.folderId ?? null } : {}),
    });
    return true;
  },

  activateTab: async (key) => {
    adoptLooseDoc();
    const seq = ++_activateSeq;
    const s = get();
    if (s.activeTabKey === key) return true;
    const target = s.openTabs.find((t) => t.key === key);
    if (!target) return false;
    if (target.needsLoad || !target.doc) {
      if (!target.workflowId) {
        showTab(key);
        return true;
      }
      let data: any;
      try {
        data = await api.getWorkflow(target.workflowId);
      } catch (err: any) {
        set((st) => ({ openTabs: st.openTabs.filter((t) => t.key !== key) }));
        toast.error(`Could not open "${target.name}"`, cannotOpenReason(err));
        return false;
      }
      const now = get();
      if (!now.openTabs.some((t) => t.key === key)) return false; // closed while loading
      // Something else came on screen while it loaded (another tab, a
      // pipeline opened from the list): that stands, and this tab loads
      // again when it is picked.
      if (seq !== _activateSeq || now.activeTabKey !== s.activeTabKey) return false;
      if (now.activeTabKey !== key) {
        set({
          openTabs: stashed(now).map((t) => (t.key === key ? { ...t, doc: null, needsLoad: false } : t)),
          activeTabKey: key,
          ...blankDoc(),
          schemaVersion: now.schemaVersion + 1,
        });
      }
      get().loadWorkflow(data);
      return true;
    }
    showTab(key);
    return true;
  },

  closeTab: (key) => {
    const s = get();
    const idx = s.openTabs.findIndex((t) => t.key === key);
    if (idx < 0) return;
    nextReveal(key); // a reveal still going for it stops
    if (_restoredActiveKey === key) _restoredActiveKey = null;
    const rest = s.openTabs.filter((t) => t.key !== key);
    if (s.activeTabKey !== key) {
      set({ openTabs: rest });
      return;
    }
    const next = rest[idx] || rest[idx - 1] || null;
    set({ ...blankDoc(), schemaVersion: s.schemaVersion + 1, openTabs: rest, activeTabKey: null });
    if (next) void get().activateTab(next.key);
  },

  refreshOpenPipeline: (workflowId, data) => {
    const s = get();
    const tab = findPipelineTab(s, workflowId);
    if (!tab) {
      // No tab holds it: the editor's lone canvas, as before tabs existed.
      if (!s.activeTabKey && s.workflowId === workflowId && !s.isDirty && !s.pastRunId && !s.isRunning) get().loadWorkflow(data);
      return;
    }
    // A tab with unsaved edits, a past run or a run going is left as it is.
    if (tab.key === s.activeTabKey) {
      if (!s.isDirty && !s.pastRunId && !s.isRunning) get().loadWorkflow(data);
      return;
    }
    if (tab.doc && !tab.doc.isDirty && !tab.doc.pastRunId && !tab.doc.isRunning) {
      set((st) => ({ openTabs: st.openTabs.map((t) => (t.key === tab.key ? { ...t, doc: null, needsLoad: true } : t)) }));
    }
  },

  ensureEditorTab: (workflowId) => {
    // One open at a time for the same pipeline (or for none): React mounts the
    // editor twice in development, and the address can be followed again
    // while the first open is still loading. The second call waits for the
    // first, so the pipeline is fetched once and a failure is said once.
    const id = workflowId || null;
    if (_ensuring && _ensuring.workflowId === id) return _ensuring.done;
    const done = openForAddress(id, ++_ensureSeq).finally(() => {
      if (_ensuring?.done === done) _ensuring = null;
    });
    _ensuring = { workflowId: id, done };
    return done;
  },
}));

// ── Tab helpers. Outside the store so the run and save paths can use them;
// function declarations, so they exist before the store above calls them. ──

/** One `ensureEditorTab` call; `call` is its number. */
async function openForAddress(workflowId: string | null, call: number): Promise<void> {
  // A later call means the address moved on: that call decides what shows.
  const overtaken = () => call !== _ensureSeq;
  restoreSavedTabs();
  adoptLooseDoc();
  const s = useWorkflowStore.getState();
  if (workflowId) {
    if (s.activeTabKey && s.workflowId === workflowId && !s.pastRunId) return;
    const tab = findPipelineTab(s, workflowId);
    if (tab) {
      if (await showOrGiveWay(tab.key)) return;
    } else {
      try {
        const data = await api.getWorkflow(workflowId);
        if (overtaken()) return;
        if (useWorkflowStore.getState().openInEditor(data)) return;
      } catch (err: any) {
        toast.error('Could not open the pipeline', cannotOpenReason(err));
      }
    }
    if (overtaken()) return;
    // It could not be opened, and that was said. The editor goes on with what
    // it shows when no pipeline is named, never an empty canvas standing in
    // for the one in the address.
  }
  const now = useWorkflowStore.getState();
  if (now.activeTabKey) return;
  const key = _restoredActiveKey && now.openTabs.some((t) => t.key === _restoredActiveKey)
    ? _restoredActiveKey
    : now.openTabs[now.openTabs.length - 1]?.key;
  _restoredActiveKey = null;
  if (key && (await showOrGiveWay(key))) return;
  if (overtaken()) return;
  // First visit, or the tab used last could not be opened either (that was
  // said): an empty canvas in a tab of its own.
  makeRoomForNewDoc();
}

/** Put a tab on screen. True when it came on screen, and also when something
 *  else took the screen meanwhile or is taking it (another tab picked, a
 *  pipeline opened): that stands. False when nothing did, because the tab's
 *  pipeline could not be opened (activateTab said why and dropped the tab)
 *  or the tab was closed while it loaded. */
async function showOrGiveWay(key: string): Promise<boolean> {
  const pick = _activateSeq + 1; // the number activateTab takes as it starts
  if (await useWorkflowStore.getState().activateTab(key)) return true;
  const s = useWorkflowStore.getState();
  return !!s.activeTabKey || _activateSeq !== pick || s.openTabs.some((t) => t.key === key);
}

/** The pipeline id a tab holds, whether it is on screen or not. */
export function tabWorkflowId(t: EditorTab, s: Pick<WorkflowState, 'activeTabKey' | 'workflowId'>): string | null {
  if (t.key === s.activeTabKey) return s.workflowId;
  return t.doc ? t.doc.workflowId : t.workflowId;
}

export interface TabView {
  key: string;
  active: boolean;
  workflowId: string | null;
  name: string;
  isDirty: boolean;
  isRunning: boolean;
  pastRunId: string | null;
}

/** The tab holding a pipeline for editing. A past run of it is not that tab. */
export function findPipelineTab(s: WorkflowState, workflowId: string): EditorTab | undefined {
  return s.openTabs.find((t) => {
    const v = describeTab(t, s);
    return v.workflowId === workflowId && !v.pastRunId;
  });
}

/** What a tab shows in the strip. */
export function describeTab(t: EditorTab, s: WorkflowState): TabView {
  const live = t.key === s.activeTabKey;
  const d: EditorDoc | null = live ? s : t.doc;
  return {
    key: t.key,
    active: live,
    workflowId: d ? d.workflowId : t.workflowId,
    name: (d ? d.workflowName : t.name) || 'Untitled Pipeline',
    isDirty: !!d?.isDirty,
    isRunning: !!d?.isRunning,
    pastRunId: d ? d.pastRunId : null,
  };
}

function isBlankOnScreen(s: WorkflowState): boolean {
  const tab = s.openTabs.find((t) => t.key === s.activeTabKey);
  if (!tab || tab.needsLoad) return false;
  // A name typed into an empty canvas still counts as empty: a template
  // dropped on it keeps that name, as it always has.
  return s.nodes.length === 0 && s.areas.length === 0 && !s.workflowId && !s.pastRunId;
}

/** The tab list with the on-screen pipeline's state copied into its tab. */
function stashed(s: WorkflowState): EditorTab[] {
  return s.openTabs.map((t) => {
    if (t.key !== s.activeTabKey || t.needsLoad) return t;
    return { ...t, workflowId: s.workflowId, name: s.workflowName, doc: pickDoc(s) };
  });
}

/** A canvas with content but no tab (state set before any tab existed, or by a
 *  test) becomes a tab first, so opening another pipeline never discards it. */
function adoptLooseDoc() {
  const s = useWorkflowStore.getState();
  if (s.activeTabKey) return;
  if (s.nodes.length === 0 && !s.workflowId && !s.pastRunId && !s.isDirty) return;
  const key = newTabKey();
  useWorkflowStore.setState({
    openTabs: [...s.openTabs, { key, workflowId: s.workflowId, name: s.workflowName, doc: null }],
    activeTabKey: key,
  });
}

/** Room for a new canvas: the empty tab on screen, or a new tab. */
function makeRoomForNewDoc(): boolean {
  adoptLooseDoc();
  const s = useWorkflowStore.getState();
  if (s.activeTabKey && isBlankOnScreen(s)) return true;
  if (s.openTabs.length >= MAX_EDITOR_TABS) {
    toast.warning('Ten pipelines are open', 'Close one of the open tabs to open another.');
    return false;
  }
  const key = newTabKey();
  useWorkflowStore.setState({
    openTabs: [...stashed(s), { key, workflowId: null, name: 'Untitled Pipeline', doc: null }],
    activeTabKey: key,
    ...blankDoc(),
    schemaVersion: s.schemaVersion + 1,
  });
  return true;
}

/** Swap a loaded tab onto the screen. */
function showTab(key: string) {
  const s = useWorkflowStore.getState();
  if (s.activeTabKey === key) return;
  const tabs = stashed(s);
  const target = tabs.find((t) => t.key === key);
  if (!target) return;
  const doc = target.doc ?? blankDoc();
  useWorkflowStore.setState({
    ...doc,
    // A fresh schema version makes the column pickers check this canvas again.
    schemaVersion: Math.max(s.schemaVersion, doc.schemaVersion) + 1,
    openTabs: tabs.map((t) => (t.key === key ? { ...t, doc: null, needsLoad: false } : t)),
    activeTabKey: key,
  });
}

/** Write to one tab's state, on screen or not. A tab closed meanwhile is
 *  ignored. `key` null means whatever is on screen (no tabs at all). */
function patchDoc(key: string | null, patch: Partial<EditorDoc> | ((doc: EditorDoc) => Partial<EditorDoc>)) {
  const s = useWorkflowStore.getState();
  if (key === null || s.activeTabKey === key) {
    useWorkflowStore.setState(typeof patch === 'function' ? patch(pickDoc(s)) : patch);
    return;
  }
  useWorkflowStore.setState((st) => ({
    openTabs: st.openTabs.map((t) => {
      if (t.key !== key || !t.doc) return t;
      const doc = { ...t.doc, ...(typeof patch === 'function' ? patch(t.doc) : patch) };
      return { ...t, doc, workflowId: doc.workflowId, name: doc.workflowName };
    }),
  }));
}

/** One tab's state, on screen or not; null once the tab is closed. */
function readDoc(key: string | null): EditorDoc | null {
  const s = useWorkflowStore.getState();
  if (key === null || s.activeTabKey === key) return pickDoc(s);
  return s.openTabs.find((t) => t.key === key)?.doc ?? null;
}

/** Is the tab off screen now (another tab picked, or it was closed)? A run
 *  that finishes there names its pipeline in its message. */
function offScreen(key: string | null): boolean {
  if (key === null) return false;
  return useWorkflowStore.getState().activeTabKey !== key;
}

/** Why a pipeline could not be fetched, in words for the person reading. The
 *  server answers "not found" alike for a deleted pipeline and for one in a
 *  workspace the person is not in, so nothing is told about other workspaces. */
function cannotOpenReason(err: any): string {
  if (err?.status === 404) return 'It is not in the workspace you are in. It may have been deleted, or it belongs to another workspace.';
  if (err?.status === 403) return 'You do not have access to it.';
  return err?.message || 'It may have been deleted, or it is outside your access.';
}

/** Bring back the pipelines that were open before a reload, ahead of any
 *  opened since: ids and names only, each fetched again when its tab is
 *  picked. Runs once a user is signed in; later calls do nothing. */
export function restoreSavedTabs() {
  if (_tabsRestored) return;
  const owner = tabsOwner();
  if (!owner) return;
  _tabsRestored = true;
  let raw: any = null;
  try {
    raw = JSON.parse(localStorage.getItem(TABS_STORAGE_KEY) || 'null');
  } catch {
    raw = null;
  }
  if (!raw || raw.owner !== owner || !Array.isArray(raw.tabs)) return;
  const s = useWorkflowStore.getState();
  const room = MAX_EDITOR_TABS - s.openTabs.length;
  const seen = new Set<string>();
  const saved: EditorTab[] = [];
  for (const t of raw.tabs) {
    if (saved.length >= room) break;
    if (!t || typeof t.workflowId !== 'string' || !t.workflowId || seen.has(t.workflowId)) continue;
    seen.add(t.workflowId);
    if (findPipelineTab(s, t.workflowId)) continue;
    saved.push({ key: newTabKey(), workflowId: t.workflowId, name: String(t.name || 'Pipeline'), doc: null, needsLoad: true });
  }
  if (!saved.length) return;
  if (!s.activeTabKey) _restoredActiveKey = saved.find((t) => t.workflowId === raw.active)?.key ?? null;
  useWorkflowStore.setState({ openTabs: [...saved, ...s.openTabs] });
}

/** Sign-out: forget the saved tabs, so the next person to sign in on this
 *  browser does not see them. */
export function forgetSavedTabs() {
  _tabsRestored = false;
  _lastSavedTabs = '';
  try { localStorage.removeItem(TABS_STORAGE_KEY); } catch { /* storage unavailable */ }
}

// Remember the open pipelines across a reload: saved pipelines only, since an
// unsaved canvas has nothing to fetch again. Unsaved edits are not kept; the
// leave-page warning covers them.
let _lastSavedTabs = '';
useWorkflowStore.subscribe((s) => {
  if (!_tabsRestored) return;
  const owner = tabsOwner();
  if (!owner) return;
  const tabs = s.openTabs
    .map((t) => describeTab(t, s))
    .filter((t) => t.workflowId && !t.pastRunId)
    .map((t) => ({ workflowId: t.workflowId, name: t.name }));
  const active = s.activeTabKey && s.workflowId && !s.pastRunId ? s.workflowId : null;
  const json = JSON.stringify({ owner, tabs, active });
  if (json === _lastSavedTabs) return;
  _lastSavedTabs = json;
  try {
    if (tabs.length) localStorage.setItem(TABS_STORAGE_KEY, json);
    else localStorage.removeItem(TABS_STORAGE_KEY);
  } catch { /* storage unavailable */ }
});
