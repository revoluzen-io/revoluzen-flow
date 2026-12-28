/**
 * The plan in the chat: what each step still needs, what it does in plain
 * words, and changes to its steps. Nothing here touches the canvas.
 */
import { validateWorkflow } from '../utils/validateWorkflow';
import { shouldQuote } from './planConditions';

export interface PlanStep { id: string; type: string; label: string; params: Record<string, any>; position?: { x: number; y: number }; [k: string]: any }
export interface PlanLine { from_step: string; to_step: string; [k: string]: any }
export interface Plan { name?: string; steps: PlanStep[]; connections: PlanLine[]; [k: string]: any }

export const FILE_SOURCES = new Set(['csv_source', 'json_source', 'excel_source', 'parquet_source', 'xml_source', 'file_source']);
const FILE_KINDS = new Set(['csv', 'json', 'excel', 'parquet', 'xml', 'file']);
const BY_EXTENSION: Record<string, string> = { csv: 'csv', tsv: 'csv', json: 'json', parquet: 'parquet', xlsx: 'excel', xls: 'excel', xml: 'xml' };

/** What a step really does. The server hands back the general Source and
 *  Destination steps, which name what they read or write in `connector_type`. */
export function kindOf(step: PlanStep): string {
  const by = String(step.params?.connector_type || '');
  if (step.type === 'source' && by) return by === 'database' ? 'db_source' : `${by}_source`;
  if (step.type === 'destination' && by) return FILE_KINDS.has(by) ? 'file_sink' : by === 'database' ? 'db_sink' : `${by}_sink`;
  return step.type;
}

/** A file of another format needs the step that reads that format. */
function matchFormat(step: PlanStep): PlanStep {
  const format = BY_EXTENSION[String(step.params.file_path || '').toLowerCase().split('.').pop() || ''];
  if (!format) return step;
  const { type, params } = step;
  if ((type === 'source' || type === 'destination') && FILE_KINDS.has(params.connector_type) && params.connector_type !== 'file') {
    return { ...step, params: { ...params, connector_type: format } };
  }
  return FILE_SOURCES.has(type) && type !== 'file_source' ? { ...step, type: `${format}_source` } : step;
}

export const isSink = (type: string) => /^(output|destination|pipeline_output)$|_sink$/.test(type);
export const isSource = (type: string) => type === 'source' || type.endsWith('_source');

const names = (v: unknown): string[] =>
  Array.isArray(v) ? v.map(String).filter(Boolean) : typeof v === 'string' ? v.split(',').map((s) => s.trim()).filter(Boolean) : [];
const entries = (v: unknown): Array<[string, any]> => (v && typeof v === 'object' && !Array.isArray(v) ? Object.entries(v) : []);

export function sortRules(params: Record<string, any>): Array<{ column: string; down: boolean }> {
  const raw = params.sort_rules || params.sort_by || [];
  if (typeof raw !== 'string' && !Array.isArray(raw)) return [];
  if (!raw.length && Array.isArray(params.columns)) {
    return params.columns.map((c: any, i: number) => ({ column: String(c), down: params.ascending?.[i] === false }));
  }
  return (typeof raw === 'string' ? raw.split(',') : raw).flatMap((r: any) => {
    if (r && typeof r === 'object') return r.column ? [{ column: String(r.column), down: /^desc/i.test(r.direction || params.direction || '') }] : [];
    const m = String(r).trim().match(/^"?(.+?)"?(?:\s+(asc|desc))?(?:\s+nulls\s+\w+)?$/i);
    return m ? [{ column: m[1], down: /^desc/i.test(m[2] || params.direction || '') }] : [];
  });
}

export interface Total { function: string; column: string; alias: string; [k: string]: any }
export function totals(params: Record<string, any>): Total[] {
  if (Array.isArray(params.functions)) return params.functions.filter((f: any) => f && typeof f === 'object');
  return entries(params.functions).map(([column, fn]) => ({ column, function: String(fn), alias: `${String(fn).toLowerCase()}_${column}` }));
}

const FN: Record<string, string> = { SUM: 'total of', AVG: 'average of', MIN: 'lowest', MAX: 'highest', COUNT: 'number of' };
/** The name as uploaded: Storage adds the date and time to it. */
const fileName = (path: unknown) => (String(path || '').replace(/\\/g, '/').split('/').pop() || '').replace(/-\d{8}-\d{6}(?=\.\w+$)/, '');

/** What the step will do with its present settings, or '' when only the canvas can say. */
export function summary(step: PlanStep): string {
  const p = step.params || {};
  if (FILE_SOURCES.has(kindOf(step))) return p.file_path ? `Reads ${fileName(p.file_path)}` : '';
  switch (kindOf(step)) {
    case 'filter': return p.condition ? `Keeps rows where ${p.condition}` : '';
    case 'deduplicate': { const key = names(p.key ?? p.columns); return key.length ? `One row for each ${key.join(' + ')}` : ''; }
    case 'sort': return sortRules(p).map((r) => `${r.column}${r.down ? ', highest first' : ''}`).join('; ');
    case 'aggregate': {
      const what = totals(p).map((t) => (t.column === '*' ? 'number of rows' : `${FN[t.function] || t.function} ${t.column}`)).join(', ');
      const by = names(p.group_by).join(', ');
      return what ? `${what[0].toUpperCase()}${what.slice(1)}${by ? ` for each ${by}` : ' over all rows'}` : '';
    }
    case 'rename': return entries(p.mappings ?? p.rename_map).map(([a, b]) => `${a} → ${b}`).join(', ');
    case 'typecast': return entries(p.casts).map(([c, t]) => `${c} as ${t}`).join(', ');
    case 'derived_column': return (Array.isArray(p.columns) ? p.columns : []).map((c: any) => `${c.name} = ${c.expression}`).join(', ');
    case 'sample': return p.count ? `${p.count} rows` : '';
    case 'transform':
      if (/^\s*select\s+distinct\s+\*\s+from\s+source_table\s*$/i.test(p.expression || '')) return 'Keeps one of any rows that are exactly the same';
      return String(p.expression || '').replace(/\s+/g, ' ').slice(0, 80);
    case 'join': return p.join_key ? `${p.join_type || 'inner'} join on ${names(p.join_key).join(', ')}` : '';
    case 'file_sink': case 'output': return p.file_path ? `Writes ${p.file_path}` : '';
    default: {
      const target = p.table || p.table_name;
      return target ? `${isSource(step.type) ? 'Reads' : 'Writes'} ${p.schema ? `${p.schema}.` : ''}${target}` : String(p.query || '').slice(0, 80);
    }
  }
}

/** An empty line someone added and did not fill in counts as missing. */
function unfinished(step: PlanStep): string | null {
  const p = step.params || {};
  switch (kindOf(step)) {
    case 'filter': return p.condition || p.rules?.length || p.rule_groups?.length ? null : 'Which rows should stay?';
    case 'deduplicate': return names(p.key ?? p.columns).length ? null : 'Which columns make a row a duplicate?';
    case 'sort': return sortRules(p).length ? null : 'Which column should it sort by?';
    case 'aggregate': {
      const t = totals(p);
      return t.length && t.every((x) => x.function && x.column) ? null : 'What should it add up or count?';
    }
    case 'rename': { const m = entries(p.mappings ?? p.rename_map); return m.length && m.every(([a, b]) => a && b) ? null : 'Which column gets which new name?'; }
    case 'typecast': return entries(p.casts).length ? null : 'Which column gets which type?';
    case 'derived_column': return p.columns?.length && p.columns.every((c: any) => c?.name && c?.expression) ? null : 'What is the new column called, and how is it worked out?';
    case 'transform': return String(p.expression || '').trim() ? null : 'What should the SQL do?';
    case 'file_sink': case 'output': return p.file_path ? null : 'What should the file be called?';
    default:
      if (FILE_SOURCES.has(kindOf(step))) return p.file_path || p.url ? null : 'Which file should it read?';
      return null;
  }
}

/** The steps in the order they run: a step added by a change is last in the
 *  list it comes in, wherever its lines put it. */
export function inOrder(plan: Plan): Plan {
  const left = [...plan.steps];
  const steps: PlanStep[] = [];
  while (left.length) {
    const at = left.findIndex((s) => !plan.connections.some((c) => c.to_step === s.id && left.some((x) => x.id === c.from_step)));
    steps.push(...left.splice(Math.max(at, 0), 1)); // a loop has no first step: keep the given order
  }
  return { ...plan, steps };
}

/** Step id → what to ask for. Steps that are ready are not in it. */
export function openQuestions(plan: Plan): Map<string, string> {
  const out = new Map<string, string>();
  for (const s of plan.steps) {
    const q = unfinished(s);
    if (q) out.set(s.id, q);
  }
  try {
    // The canvas' own checks cover every other step type.
    const nodes = plan.steps.map((s) => ({ id: s.id, data: { stepType: s.type, label: s.label, params: s.params || {} } }));
    const edges = plan.connections.map((c, i) => ({ id: `p${i}`, source: c.from_step, target: c.to_step, sourceHandle: c.from_port, targetHandle: c.to_port, data: { condition: c.condition } }));
    for (const issue of validateWorkflow(nodes, edges)) {
      if (issue.level === 'error' && issue.nodeId && !out.has(issue.nodeId)) out.set(issue.nodeId, issue.message);
    }
  } catch { /* a check that fails must not hide the plan */ }
  return out;
}

const AUTO_LABEL = /^(Filter|Keep|Only|Exclude|Aggregate|Sort|Order|Deduplicate|Remove duplicates|Rename|First \d+ rows|Add |File Sink|Write |Read )/i;

function label(step: PlanStep): string {
  const p = step.params;
  switch (kindOf(step)) {
    case 'filter': return `Filter: ${p.condition}`.slice(0, 48);
    case 'deduplicate': return `Deduplicate by ${names(p.key).join(', ')}`;
    case 'sort': return `Sort by ${sortRules(p).map((r) => r.column).join(', ')}`;
    case 'aggregate': return names(p.group_by).length ? `Aggregate by ${names(p.group_by).join(', ')}` : 'Aggregate all rows';
    case 'rename': return `Rename ${entries(p.mappings).map(([a]) => a).join(', ')}`;
    case 'sample': return `First ${p.count} rows`;
    case 'derived_column': return `Add ${p.columns.map((c: any) => c.name).join(', ')}`;
    case 'file_sink': return `Write ${fileName(p.file_path)}`;
    default: return FILE_SOURCES.has(kindOf(step)) ? `Read ${fileName(p.file_name || p.file_path)}` : step.label;
  }
}

/** New settings for one step. A name Flow gave follows them; a person's or a model's stays. */
export function withParams(plan: Plan, id: string, params: Record<string, any>, shownFile?: string): Plan {
  return {
    ...plan,
    steps: plan.steps.map((s) => {
      if (s.id !== id) return s;
      const next = matchFormat({ ...s, params });
      if (!AUTO_LABEL.test(s.label || '') || unfinished(next)) return next;
      return { ...next, label: shownFile ? `Read ${shownFile}` : label(next) };
    }),
  };
}

/** Steps that can be added from the plan: [type, name, first settings]. */
export const ADDABLE: Array<[string, string, Record<string, any>]> = [
  ['filter', 'Filter rows', { condition: '' }],
  ['deduplicate', 'Remove duplicates', { key: [], strategy: 'keep_first' }],
  ['derived_column', 'Add a column', { columns: [] }],
  ['rename', 'Rename columns', { mappings: {}, keep_unmapped: true }],
  ['typecast', 'Change column types', { casts: {} }],
  ['aggregate', 'Aggregate', { group_by: [], functions: [] }],
  ['sort', 'Sort', { sort_by: [] }],
  ['sample', 'First 100 rows', { method: 'first', count: 100 }],
  ['transform', 'SQL', { expression: '' }],
];

/** The step a new one can follow: its one line out is where the new step goes. */
export function canFollow(plan: Plan, id: string): boolean {
  const step = plan.steps.find((s) => s.id === id);
  return !!step && !isSink(step.type) && plan.connections.filter((c) => c.from_step === id).length === 1;
}

export function addStep(plan: Plan, afterId: string, type: string, id = Math.random().toString(16).slice(2, 10)): Plan {
  const kind = ADDABLE.find(([t]) => t === type);
  const at = plan.steps.findIndex((s) => s.id === afterId);
  if (!kind || !canFollow(plan, afterId)) return plan;
  const x = (plan.steps[at].position?.x ?? 0) + 350;
  const steps = plan.steps.map((s) => ((s.position?.x ?? 0) >= x ? { ...s, position: { x: (s.position?.x ?? 0) + 350, y: s.position?.y ?? 100 } } : s));
  steps.splice(at + 1, 0, {
    id, type, label: kind[1], params: structuredClone(kind[2]), position: { x, y: plan.steps[at].position?.y ?? 100 },
  });
  const connections = plan.connections.flatMap((c) => {
    if (c.from_step !== afterId) return [c];
    const { to_port, ...into } = c;
    return [{ ...into, to_step: id }, { from_step: id, to_step: c.to_step, ...(to_port ? { to_port } : {}) }];
  });
  return { ...plan, steps, connections };
}

/** Only a step with one line in and one out: its neighbours are joined up again. */
export function canRemove(plan: Plan, id: string): boolean {
  return plan.connections.filter((c) => c.to_step === id).length === 1 && plan.connections.filter((c) => c.from_step === id).length === 1;
}

export function removeStep(plan: Plan, id: string): Plan {
  if (!canRemove(plan, id)) return plan;
  const into = plan.connections.find((c) => c.to_step === id)!;
  const out = plan.connections.find((c) => c.from_step === id)!;
  const { to_port: _gone, ...kept } = into;
  return {
    ...plan,
    steps: plan.steps.filter((s) => s.id !== id),
    connections: plan.connections.filter((c) => c !== out).map((c) =>
      (c === into ? { ...kept, to_step: out.to_step, ...(out.to_port ? { to_port: out.to_port } : {}) } : c)),
  };
}

/** Columns a step names that do not reach it. */
export function unknownColumns(step: PlanStep, columns: string[]): string[] {
  if (!columns.length) return [];
  const p = step.params || {};
  let used: string[] = [];
  if (step.type === 'deduplicate') used = names(p.key ?? p.columns);
  else if (step.type === 'sort') used = sortRules(p).map((r) => r.column);
  else if (step.type === 'aggregate') used = [...names(p.group_by), ...totals(p).map((t) => t.column).filter((c) => c && c !== '*')];
  else if (step.type === 'rename') used = entries(p.mappings).map(([a]) => a).filter(Boolean);
  else if (step.type === 'typecast') used = entries(p.casts).map(([c]) => c);
  else if (step.type === 'filter') used = shouldQuote.columnOf(p.condition);
  const have = new Set(columns.map((c) => c.toLowerCase()));
  return [...new Set(used)].filter((c) => !have.has(c.replace(/^"|"$/g, '').toLowerCase()));
}

/** Uploads are stored under a stamped name; a draft says "orders.csv". */
export function pointAtUploads(plan: Plan, files: Array<{ name: string; path: string }>): Plan {
  return {
    ...plan,
    steps: plan.steps.map((s) => {
      const file = files.find((f) => f.name === s.params?.file_path);
      return file && isSource(s.type) ? { ...s, params: { ...s.params, file_path: file.path } } : s;
    }),
  };
}
