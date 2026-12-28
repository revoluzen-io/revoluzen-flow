import { useEffect, useMemo, useRef, useState } from 'react';
import { api, type SchemaColumn } from '../../api/client';
import type { ChatDraft } from '../../ai/plannerChat';
import {
  ADDABLE, addStep, canFollow, canRemove, inOrder, isSource, openQuestions, pointAtUploads, removeStep, summary, unknownColumns, withParams, type Plan,
} from '../../ai/planSteps';
import { useBackendNodeTypes } from '../modulesPanelData';
import StepInputs, { type UploadedFile } from './StepInputs';

const DONE: Record<Exclude<ChatDraft['status'], 'pending'>, string> = {
  applied: 'Applied to canvas',
  discarded: 'Discarded',
  replaced: 'Replaced by the draft below',
};

interface Props {
  draft: ChatDraft;
  onChange: (workflow: any) => void;
  onApply: () => void;
  onDiscard: () => void;
  className?: string;
}

/** A pipeline the chat drafted: the person fills in what each step still needs,
 *  changes, adds or removes steps, and then applies it. Nothing is saved before
 *  that. The editor's chat and the chat on the other pages both show this one. */
export default function DraftCard({ draft, onChange, onApply, onDiscard, className = '' }: Props) {
  const plan = useMemo<Plan>(
    () => inOrder({ ...draft.workflow, steps: draft.workflow.steps || [], connections: draft.workflow.connections || [] }),
    [draft.workflow],
  );
  return (
    <div data-testid="chat-draft-card" className={`rounded-xl border border-slate-200 bg-white p-3 shadow-sm ${className}`}>
      <div className="text-xs font-semibold text-slate-700">
        {plan.name || 'Pipeline'} · {plan.steps.length} step{plan.steps.length === 1 ? '' : 's'}
      </div>
      {draft.status === 'pending' ? (
        <PlanEditor plan={plan} isChange={!!draft.canvas} onChange={onChange} onApply={onApply} onDiscard={onDiscard} />
      ) : (
        <>
          <ol className="mt-2 space-y-1">
            {plan.steps.map((step, n) => (
              <li key={step.id} className="flex items-baseline gap-2 text-xs text-slate-600">
                <span className="w-4 shrink-0 text-right text-slate-500">{n + 1}</span>
                <span className="min-w-0 flex-1 truncate" title={step.label}>{step.label}</span>
              </li>
            ))}
          </ol>
          <div className="mt-2 text-xs font-medium text-slate-500">{DONE[draft.status]}</div>
        </>
      )}
    </div>
  );
}

function PlanEditor({ plan, isChange, onChange, onApply, onDiscard }: { plan: Plan; isChange: boolean } & Omit<Props, 'draft' | 'className'>) {
  const types = useBackendNodeTypes();
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the checks read the step definitions that `types` says have arrived
  const questions = useMemo(() => openQuestions(plan), [plan.steps, plan.connections, types]);
  const [openId, setOpenId] = useState<string | null>(() => plan.steps.find((s) => questions.has(s.id))?.id ?? null);
  const [files, setFiles] = useState<UploadedFile[]>([]);
  const [filesRead, setFilesRead] = useState(false);
  const [adding, setAdding] = useState<string | null>(null);
  const [columns, setColumns] = useState<{ id: string; list: SchemaColumn[]; error: string } | null>(null);

  useEffect(() => {
    let live = true;
    api.listStorageFiles()
      .then((r) => { if (live) setFiles(r.objects || []); })
      .catch(() => { /* the file box still takes a name */ })
      .finally(() => { if (live) setFilesRead(true); });
    return () => { live = false; };
  }, []);

  // The columns that reach the open step. Its own settings do not change them.
  const pointed = useMemo(() => pointAtUploads(plan, files), [plan.steps, files]); // eslint-disable-line react-hooks/exhaustive-deps
  const open = plan.steps.find((s) => s.id === openId);
  const before = useMemo(() => {
    if (!open) return '';
    const need = new Set<string>();
    const walk = (id: string) => pointed.connections.forEach((c) => { if (c.to_step === id && !need.has(c.from_step)) { need.add(c.from_step); walk(c.from_step); } });
    walk(open.id);
    if (isSource(open.type)) need.add(open.id);
    return JSON.stringify(pointed.steps.filter((s) => need.has(s.id)).map((s) => [s.id, s.type, s.params]));
  }, [pointed, open?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const latest = useRef(0);
  useEffect(() => {
    if (!openId || !filesRead) return;
    const mine = ++latest.current;
    const wait = setTimeout(async () => {
      const done = (list: SchemaColumn[], error: string) => { if (mine === latest.current) setColumns({ id: openId, list, error }); };
      try {
        const { id: _id, ...unsaved } = pointed as any;
        const got = await api.getStepSchema('unsaved', openId, { ...unsaved, id: 'unsaved', name: pointed.name || 'Draft' });
        const all = got.is_source ? got.self_schema?.columns || [] : got.inputs.flatMap((i) => i.schema.columns);
        done(all.filter((c, i) => all.findIndex((x) => x.name === c.name) === i), got.error || '');
      } catch (err) {
        done([], err instanceof Error ? err.message : 'failed');
      }
    }, 350);
    return () => clearTimeout(wait);
  }, [openId, before, filesRead]); // eslint-disable-line react-hooks/exhaustive-deps

  const known = columns && columns.id === openId ? columns : null;
  const waiting = questions.size;
  const nextOpen = plan.steps.find((s) => questions.has(s.id) && s.id !== openId);

  return (
    <>
      <p className={`mt-1 text-xs ${waiting ? 'font-semibold text-amber-800' : 'text-slate-600'}`} role="status">
        {waiting
          ? `${waiting === 1 ? '1 step needs' : `${waiting} steps need`} your input.`
          : 'Every step has its inputs. Open a step to check or change it.'}
      </p>
      <ol className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-200">
        {plan.steps.map((step, n) => {
          const question = questions.get(step.id);
          const isOpen = step.id === openId;
          const wrong = isOpen && known ? unknownColumns(step, isSource(step.type) ? [] : known.list.map((c) => c.name)) : [];
          return (
            <li key={step.id} className="px-2.5 py-2">
              <div className="flex items-start gap-2">
                <button type="button" aria-expanded={isOpen} onClick={() => setOpenId(isOpen ? null : step.id)} className="flex min-w-0 flex-1 items-start gap-2 text-left">
                  <span className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] font-bold ${question ? 'bg-amber-500 text-white' : 'bg-slate-200 text-slate-700'}`}>{n + 1}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-xs font-semibold text-slate-800">{step.label}</span>
                    <span className={`block break-words text-xs ${question ? 'text-amber-800' : 'text-slate-600'}`}>{question || summary(step)}</span>
                  </span>
                  <span className="shrink-0 text-xs font-semibold text-indigo-700">{isOpen ? 'Close' : question ? 'Fill in' : 'Edit'}</span>
                </button>
                {canRemove(plan, step.id) && (
                  <button type="button" aria-label={`Remove ${step.label}`} title="Remove this step" onClick={() => { onChange(removeStep(plan, step.id)); if (isOpen) setOpenId(null); }} className="shrink-0 text-sm leading-4 text-slate-500 hover:text-red-600">×</button>
                )}
              </div>
              {isOpen && (
                <div className="mt-2 space-y-2 rounded-lg bg-slate-50 p-2.5">
                  <StepInputs
                    key={`${step.id}-${known ? 'known' : 'wait'}`}
                    step={step}
                    columns={known?.list || []}
                    files={files}
                    onFiles={setFiles}
                    onChange={(params, shownFile) => onChange(withParams(plan, step.id, params, shownFile))}
                  />
                  {wrong.length > 0 && <p className="text-xs text-red-700">No column called {wrong.join(', ')} reaches this step. Choose one of: {known!.list.map((c) => c.name).slice(0, 12).join(', ')}.</p>}
                  {isSource(step.type) && known && !question && (
                    known.list.length
                      ? <p className="text-xs text-slate-600">Columns: {known.list.map((c) => c.name).slice(0, 12).join(', ')}{known.list.length > 12 ? ' and more' : ''}</p>
                      : <div className="text-xs text-amber-800">
                          <p>Flow cannot read this source. Choose another file, or check the name or the connection.</p>
                          {known.error && <details className="mt-1"><summary className="cursor-pointer">Show the error</summary><p className="mt-1 max-h-32 overflow-y-auto whitespace-pre-wrap break-words">{known.error}</p></details>}
                        </div>
                  )}
                  {!isSource(step.type) && known && !known.list.length && <p className="text-xs text-slate-600">{known.error ? 'Flow could not read the data that reaches this step. Open the first step and check its file or connection, or type the column names.' : 'The columns are not known yet, so type their names.'}</p>}
                  {!question && nextOpen && <button type="button" onClick={() => setOpenId(nextOpen.id)} className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-900">Next step that needs input</button>}
                </div>
              )}
              {adding === step.id && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {ADDABLE.map(([type, name]) => (
                    <button key={type} type="button" className="rounded-full border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-700 hover:border-indigo-400"
                      onClick={() => { const id = Math.random().toString(16).slice(2, 10); onChange(addStep(plan, step.id, type, id)); setOpenId(id); setAdding(null); }}>{name}</button>
                  ))}
                </div>
              )}
              {canFollow(plan, step.id) && (
                <button type="button" aria-label={`Add a step after ${step.label}`} onClick={() => setAdding(adding === step.id ? null : step.id)} className="ml-6 mt-1 text-xs text-slate-500 hover:text-indigo-700">
                  {adding === step.id ? 'Cancel' : '+ Add a step here'}
                </button>
              )}
            </li>
          );
        })}
      </ol>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button type="button" onClick={onApply} disabled={waiting > 0}
          className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-700"
        >{isChange ? 'Apply the change' : 'Apply to canvas'}</button>
        <button type="button" onClick={onDiscard} className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50">Discard</button>
        {waiting > 0 && <button type="button" onClick={onApply} className="text-xs font-semibold text-indigo-700 hover:underline">Finish it on the canvas</button>}
      </div>
    </>
  );
}
