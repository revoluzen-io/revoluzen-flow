import { useId, useRef, useState, type ReactNode } from 'react';
import { api, type SchemaColumn } from '../../api/client';
import { OPS, needsValue, readCondition, writeCondition, type Condition } from '../../ai/planConditions';
import { FILE_SOURCES, kindOf, sortRules, totals, type PlanStep } from '../../ai/planSteps';

const BOX = 'min-w-0 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-800 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100';
const SMALL = 'rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50';
const FUNCTIONS: Array<[string, string]> = [['SUM', 'Total of'], ['AVG', 'Average of'], ['COUNT', 'Number of'], ['MIN', 'Lowest'], ['MAX', 'Highest']];
const TYPES = ['INTEGER', 'BIGINT', 'DOUBLE', 'VARCHAR', 'DATE', 'TIMESTAMP', 'BOOLEAN'];

export interface UploadedFile { name: string; path: string }

interface Props {
  step: PlanStep;
  columns: SchemaColumn[];
  files: UploadedFile[];
  onFiles: (files: UploadedFile[]) => void;
  onChange: (params: Record<string, any>, shownFile?: string) => void;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return <div className="space-y-1"><div className="text-xs font-semibold text-slate-700">{label}</div>{children}</div>;
}

function Remove({ what, onClick }: { what: string; onClick: () => void }) {
  return <button type="button" aria-label={`Remove ${what}`} onClick={onClick} className="px-1.5 text-sm text-slate-500 hover:text-red-600">×</button>;
}

/** Rows of a list being typed. Only finished rows reach the step, so a half
 *  filled one stays on screen without breaking the plan. */
function useRows<T>(from: T[], blank: T, send: (rows: T[]) => void) {
  const [rows, setRows] = useState<T[]>(() => (from.length ? from : [blank]));
  const put = (next: T[]) => { setRows(next); send(next); };
  return {
    rows,
    set: (i: number, part: Partial<T>) => put(rows.map((r, n) => (n === i ? { ...r, ...part } : r))),
    add: () => put([...rows, blank]),
    drop: (i: number) => put(rows.length > 1 ? rows.filter((_, n) => n !== i) : [blank]),
  };
}

export default function StepInputs({ step, columns, files, onFiles, onChange }: Props) {
  const p = step.params || {};
  const kind = kindOf(step);
  const listId = useId();
  const names = columns.map((c) => c.name);
  const set = (part: Record<string, any>) => onChange({ ...p, ...part });
  const column = (value: string, change: (v: string) => void, label = 'Column') => (
    <input className={`${BOX} flex-[1_1_6rem]`} list={listId} value={value} aria-label={label} placeholder={label} onChange={(e) => change(e.target.value)} />
  );
  const shared = { step, p, names, columns, set, column };

  let body: ReactNode;
  if (FILE_SOURCES.has(kind)) body = <FileInput p={p} files={files} onFiles={onFiles} onChange={onChange} />;
  else if (kind === 'filter') body = <FilterInput {...shared} />;
  else if (kind === 'deduplicate') {
    body = (
      <>
        <Field label="Columns that make a row a duplicate">
          <Columns names={names} picked={p.key ?? p.columns} onChange={(key) => { const { columns: _c, ...rest } = p; onChange({ ...rest, key }); }} />
        </Field>
        <Field label="Keep">
          <select className={BOX} aria-label="Which row to keep" value={p.strategy || 'keep_first'} onChange={(e) => set({ strategy: e.target.value })}>
            <option value="keep_first">The first row</option>
            <option value="keep_last">The last row</option>
          </select>
        </Field>
      </>
    );
  } else if (kind === 'sort') body = <SortInput {...shared} onChange={onChange} />;
  else if (kind === 'aggregate') body = <AggregateInput {...shared} />;
  else if (kind === 'rename') body = <PairsInput {...shared} onChange={onChange} kind="rename" />;
  else if (kind === 'typecast') body = <PairsInput {...shared} onChange={onChange} kind="typecast" />;
  else if (kind === 'derived_column') body = <DerivedInput {...shared} />;
  else if (kind === 'sample') {
    body = <Field label="Number of rows"><input type="number" min={1} aria-label="Number of rows" className={BOX} value={p.count ?? ''} onChange={(e) => set({ count: Number(e.target.value) || '' })} /></Field>;
  } else if (kind === 'transform') {
    body = (
      <Field label="SQL (the rows coming in are called source_table)">
        <textarea rows={4} aria-label="SQL" className={`${BOX} w-full font-mono`} value={p.expression || ''} placeholder="SELECT * FROM source_table" onChange={(e) => set({ expression: e.target.value })} />
      </Field>
    );
  } else if (kind === 'join') {
    body = (
      <>
        <Field label="Column both sides share"><div className="flex">{column(Array.isArray(p.join_key) ? p.join_key.join(', ') : p.join_key || '', (v) => set({ join_key: v }), 'Join column')}</div></Field>
        <Field label="Keep">
          <select className={BOX} aria-label="Join type" value={p.join_type || 'inner'} onChange={(e) => set({ join_type: e.target.value })}>
            <option value="inner">Only rows found on both sides</option>
            <option value="left">Every row of the first input</option>
            <option value="right">Every row of the second input</option>
            <option value="full">Every row of both</option>
          </select>
        </Field>
      </>
    );
  } else if (kind === 'file_sink' || kind === 'output') {
    body = <SinkInput p={p} hasFormat={kind === 'output'} set={set} />;
  } else body = <OtherInputs step={step} p={p} set={set} />;

  return (
    <div className="space-y-3">
      {body}
      <datalist id={listId}>{names.map((n) => <option key={n} value={n} />)}</datalist>
    </div>
  );
}

type Shared = {
  step: PlanStep; p: Record<string, any>; names: string[]; columns: SchemaColumn[];
  set: (part: Record<string, any>) => void;
  column: (value: string, change: (v: string) => void, label?: string) => ReactNode;
};

function Columns({ names, picked, onChange }: { names: string[]; picked: unknown; onChange: (v: string[]) => void }) {
  const chosen = Array.isArray(picked) ? picked.map(String) : String(picked || '').split(',').map((s) => s.trim()).filter(Boolean);
  const [typed, setTyped] = useState(chosen.join(', '));
  if (!names.length) {
    return (
      <input
        className={`${BOX} w-full`} aria-label="Column names" placeholder="Column names, separated by commas" value={typed}
        onChange={(e) => { setTyped(e.target.value); onChange(e.target.value.split(',').map((s) => s.trim()).filter(Boolean)); }}
      />
    );
  }
  return (
    <div className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto">
      {[...names, ...chosen.filter((c) => !names.includes(c))].map((n) => {
        const on = chosen.includes(n);
        return (
          <button
            key={n} type="button" aria-pressed={on} onClick={() => onChange(on ? chosen.filter((c) => c !== n) : [...chosen, n])}
            className={`rounded-full border px-2.5 py-1 text-xs ${on ? 'border-indigo-600 bg-indigo-600 text-white' : 'border-slate-300 bg-white text-slate-700 hover:border-indigo-400'}`}
          >{n}</button>
        );
      })}
    </div>
  );
}

function FileInput({ p, files, onFiles, onChange }: { p: Record<string, any>; files: UploadedFile[]; onFiles: Props['onFiles']; onChange: Props['onChange'] }) {
  const picker = useRef<HTMLInputElement>(null);
  const [state, setState] = useState('');
  const known = files.some((f) => f.path === p.file_path || f.name === p.file_path);
  const upload = async (file: File) => {
    setState('Uploading…');
    try {
      const form = new FormData();
      form.append('file', file);
      const saved = await api.postRaw<UploadedFile>('/storage/upload', form);
      onFiles([saved, ...files]);
      onChange({ ...p, file_path: saved.path }, saved.name);
      setState('');
    } catch (err) {
      setState(err instanceof Error ? err.message : 'The upload failed.');
    }
  };
  return (
    <Field label="File to read">
      <div className="flex flex-wrap gap-2">
        <select
          className={`${BOX} flex-[1_1_6rem]`} aria-label="File to read"
          value={files.find((f) => f.path === p.file_path || f.name === p.file_path)?.path ?? p.file_path ?? ''}
          onChange={(e) => onChange({ ...p, file_path: e.target.value }, files.find((f) => f.path === e.target.value)?.name)}
        >
          {!p.file_path && <option value="">Choose a file</option>}
          {p.file_path && !known && <option value={p.file_path}>{p.file_path} (not in Storage)</option>}
          {files.map((f) => <option key={f.path} value={f.path}>{f.name}</option>)}
        </select>
        <button type="button" className={SMALL} onClick={() => picker.current?.click()}>Upload a file</button>
        <input ref={picker} type="file" hidden aria-label="Upload a file" accept=".csv,.tsv,.json,.parquet,.xlsx,.xls,.xml" onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = ''; }} />
      </div>
      {state && <p role="status" className="text-xs text-slate-600">{state}</p>}
    </Field>
  );
}

function FilterInput({ p, columns, set, column }: Shared) {
  const [parts, setParts] = useState<Condition | null>(() => readCondition(p.condition || ''));
  const change = (next: Condition) => {
    setParts(next);
    set({ condition: writeCondition(next, columns.find((c) => c.name === next.column)?.type) });
  };
  if (!parts) {
    return (
      <Field label="Keep rows where">
        <textarea rows={2} aria-label="Condition" className={`${BOX} w-full font-mono`} value={p.condition || ''} placeholder="status = 'paid' AND amount > 100" onChange={(e) => set({ condition: e.target.value })} />
        <p className="text-xs text-slate-500">Written as SQL. Join conditions with AND or OR.</p>
      </Field>
    );
  }
  return (
    <Field label="Keep rows where">
      <div className="flex flex-wrap gap-1.5">
        {column(parts.column, (v) => change({ ...parts, column: v }))}
        <select className={BOX} aria-label="Comparison" value={parts.op} onChange={(e) => change({ ...parts, op: e.target.value })}>
          {OPS.map(([op, words]) => <option key={op} value={op}>{words}</option>)}
        </select>
        {needsValue(parts.op) && <input className={`${BOX} flex-[1_1_6rem]`} aria-label="Value" placeholder="Value" value={parts.value} onChange={(e) => change({ ...parts, value: e.target.value })} />}
      </div>
      <button type="button" className="text-xs font-semibold text-indigo-700 hover:underline" onClick={() => setParts(null)}>Use more than one condition</button>
    </Field>
  );
}

function SortInput({ p, column, onChange }: Shared & { onChange: Props['onChange'] }) {
  const list = useRows(sortRules(p), { column: '', down: false }, (rows) => {
    const { sort_rules: _r, columns: _c, ascending: _a, direction: _d, ...rest } = p;
    onChange({ ...rest, sort_by: rows.filter((r) => r.column.trim()).map((r) => r.column.trim() + (r.down ? ' DESC' : '')) });
  });
  return (
    <Field label="Sort by">
      {list.rows.map((r, i) => (
        <div key={i} className="flex flex-wrap gap-1.5">
          {column(r.column, (v) => list.set(i, { column: v }))}
          <select className={BOX} aria-label="Direction" value={r.down ? 'down' : 'up'} onChange={(e) => list.set(i, { down: e.target.value === 'down' })}>
            <option value="up">Lowest first</option>
            <option value="down">Highest first</option>
          </select>
          {list.rows.length > 1 && <Remove what="this column" onClick={() => list.drop(i)} />}
        </div>
      ))}
      <button type="button" className={SMALL} onClick={list.add}>Then by another column</button>
    </Field>
  );
}

function AggregateInput({ p, names, set, column }: Shared) {
  const list = useRows(totals(p), { function: 'SUM', column: '', alias: '' }, (rows) => {
    set({
      functions: rows.filter((r) => r.column.trim() || r.function === 'COUNT').map((r) => {
        const col = r.column.trim() || '*';
        return { ...r, column: col, alias: r.alias || (col === '*' ? 'count' : `${r.function.toLowerCase()}_${col}`) };
      }),
    });
  });
  return (
    <>
      <Field label="Work out">
        {list.rows.map((r, i) => (
          <div key={i} className="flex flex-wrap gap-1.5">
            <select className={BOX} aria-label="Calculation" value={r.function} onChange={(e) => list.set(i, { function: e.target.value, alias: '' })}>
              {(FUNCTIONS.some(([f]) => f === r.function) ? FUNCTIONS : [...FUNCTIONS, [r.function, r.function] as [string, string]]).map(([f, words]) => <option key={f} value={f}>{words}</option>)}
            </select>
            {column(r.column === '*' ? '' : r.column, (v) => list.set(i, { column: v, alias: '' }), r.function === 'COUNT' ? 'rows, or a column' : 'Column')}
            {list.rows.length > 1 && <Remove what="this calculation" onClick={() => list.drop(i)} />}
          </div>
        ))}
        <button type="button" className={SMALL} onClick={list.add}>Add another</button>
      </Field>
      <Field label="For each (leave empty for one result over all rows)">
        <Columns names={names} picked={p.group_by} onChange={(group_by) => set({ group_by })} />
      </Field>
    </>
  );
}

function PairsInput({ p, column, onChange, kind }: Shared & { onChange: Props['onChange']; kind: 'rename' | 'typecast' }) {
  const rename = kind === 'rename';
  const from = Object.entries((rename ? p.mappings ?? p.rename_map : p.casts) || {}).map(([a, b]) => ({ a, b: String(b) }));
  const list = useRows(from, { a: '', b: rename ? '' : 'DOUBLE' }, (rows) => {
    const made = Object.fromEntries(rows.filter((r) => r.a.trim() && r.b.trim()).map((r) => [r.a.trim(), r.b.trim()]));
    const { rename_map: _m, ...rest } = p;
    onChange(rename ? { ...rest, mappings: made } : { ...p, casts: made });
  });
  return (
    <>
      <Field label={rename ? 'New names' : 'New types'}>
        {list.rows.map((r, i) => (
          <div key={i} className="flex flex-wrap items-center gap-1.5">
            {column(r.a, (v) => list.set(i, { a: v }))}
            <span className="text-xs text-slate-500">{rename ? 'to' : 'as'}</span>
            {rename
              ? <input className={`${BOX} flex-[1_1_6rem]`} aria-label="New name" placeholder="New name" value={r.b} onChange={(e) => list.set(i, { b: e.target.value })} />
              : <select className={BOX} aria-label="Type" value={r.b} onChange={(e) => list.set(i, { b: e.target.value })}>{[...new Set([...TYPES, r.b])].map((t) => <option key={t}>{t}</option>)}</select>}
            {list.rows.length > 1 && <Remove what="this column" onClick={() => list.drop(i)} />}
          </div>
        ))}
        <button type="button" className={SMALL} onClick={list.add}>Add another</button>
      </Field>
      {rename && (
        <label className="flex items-center gap-2 text-xs text-slate-700">
          <input type="checkbox" checked={!!p.keep_unmapped} onChange={(e) => onChange({ ...p, keep_unmapped: e.target.checked })} />
          Keep the other columns
        </label>
      )}
    </>
  );
}

function DerivedInput({ p, set }: Shared) {
  const from = (Array.isArray(p.columns) ? p.columns : []).map((c: any) => ({ name: String(c?.name || ''), expression: String(c?.expression || '') }));
  const list = useRows(from, { name: '', expression: '' }, (rows) => set({ columns: rows.filter((r) => r.name.trim() || r.expression.trim()) }));
  return (
    <Field label="New columns">
      {list.rows.map((r, i) => (
        <div key={i} className="flex flex-wrap items-center gap-1.5">
          <input className={`${BOX} w-28`} aria-label="Column name" placeholder="Name" value={r.name} onChange={(e) => list.set(i, { name: e.target.value })} />
          <span className="text-xs text-slate-500">=</span>
          <input className={`${BOX} flex-[1_1_6rem] font-mono`} aria-label="Calculation" placeholder="price * quantity" value={r.expression} onChange={(e) => list.set(i, { expression: e.target.value })} />
          {list.rows.length > 1 && <Remove what="this column" onClick={() => list.drop(i)} />}
        </div>
      ))}
      <button type="button" className={SMALL} onClick={list.add}>Add another</button>
    </Field>
  );
}

const EXT: Record<string, string> = { parquet: 'parquet', csv: 'csv', json: 'json', excel: 'xlsx' };

function SinkInput({ p, hasFormat, set }: { p: Record<string, any>; hasFormat: boolean; set: Shared['set'] }) {
  const path = String(p.file_path || '');
  const ext = path.match(/\.(\w+)$/)?.[1]?.toLowerCase() || '';
  const format = Object.keys(EXT).find((f) => EXT[f] === ext) || (hasFormat && p.format) || '';
  return (
    <Field label="File to write">
      <div className="flex flex-wrap gap-1.5">
        <input className={`${BOX} flex-[1_1_6rem]`} aria-label="File name" placeholder="output/result.csv" value={path}
          onChange={(e) => {
            const f = Object.keys(EXT).find((k) => e.target.value.toLowerCase().endsWith(`.${EXT[k]}`));
            set({ file_path: e.target.value, ...(hasFormat && f ? { format: f } : {}) });
          }} />
        <select className={BOX} aria-label="Format" value={format} onChange={(e) => set({ file_path: `${path.replace(/\.\w+$/, '') || 'output/result'}.${EXT[e.target.value]}`, ...(hasFormat ? { format: e.target.value } : {}) })}>
          {!format && <option value="">Format</option>}
          {Object.keys(EXT).map((f) => <option key={f} value={f}>{f === 'csv' || f === 'json' ? f.toUpperCase() : f[0].toUpperCase() + f.slice(1)}</option>)}
        </select>
      </div>
    </Field>
  );
}

/** Any other step: its own required inputs, and those already set, as the
 *  server describes them. Lists and pickers stay on the canvas. */
function OtherInputs({ step, p, set }: { step: PlanStep; p: Record<string, any>; set: Shared['set'] }) {
  const all = (window as any).__revoluzen_flow_node_types;
  const def = Array.isArray(all) ? all.find((n: any) => (n.step_type ?? n.type) === step.type) : null;
  const fields: any[] = (def?.param_schema || []).filter((f: any) => {
    if (!/^(text|string|number|integer|boolean|select|sql|code|expression|textarea|path)$/.test(f.type) || /password|secret|token|api_key/i.test(f.name)) return false;
    const shown = !f.show_when || Object.entries(f.show_when).every(([k, v]) => (Array.isArray(v) ? v.includes(p[k]) : p[k] === v));
    return shown && (f.required || (p[f.name] !== undefined && p[f.name] !== ''));
  });
  return (
    <>
      {fields.map((f) => {
        const label = f.label || f.name.replace(/_/g, ' ');
        const value = p[f.name] ?? f.default ?? '';
        if (f.type === 'boolean') {
          return <label key={f.name} className="flex items-center gap-2 text-xs text-slate-700"><input type="checkbox" checked={!!value} onChange={(e) => set({ [f.name]: e.target.checked })} />{label}</label>;
        }
        return (
          <Field key={f.name} label={label}>
            {f.type === 'select'
              ? <select className={`${BOX} w-full`} aria-label={label} value={value} onChange={(e) => set({ [f.name]: e.target.value })}>
                  {value === '' && <option value="">Choose</option>}
                  {(f.options || []).map((o: any) => { const v = typeof o === 'string' ? o : o.value; return <option key={v} value={v}>{typeof o === 'string' ? o : o.label || o.value}</option>; })}
                </select>
              : <input className={`${BOX} w-full`} aria-label={label} placeholder={f.placeholder} type={/number|integer/.test(f.type) ? 'number' : 'text'} value={value}
                  onChange={(e) => set({ [f.name]: /number|integer/.test(f.type) && e.target.value !== '' ? Number(e.target.value) : e.target.value })} />}
          </Field>
        );
      })}
      <p className="text-xs text-slate-500">This step&apos;s other settings are on the canvas.</p>
    </>
  );
}
