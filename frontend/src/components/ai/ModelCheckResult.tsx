/**
 * ModelCheckResult: what the short check found when a model was connected.
 *
 * Says which AI features the model is not a good fit for, why, and what to
 * choose instead. It blocks nothing.
 */
import type { AiModelCheck } from '../../api/client';

interface Props {
  check: AiModelCheck | null;
  checking: boolean;
  error: string;
  /** Runs on this computer, so it is slower. */
  local?: boolean;
  onCheck: () => void;
}

const MARK: Record<string, { text: string; cls: string }> = {
  ok: { text: 'No problem found', cls: 'text-emerald-700' },
  not_fit: { text: 'Not a good fit', cls: 'text-red-700' },
  unknown: { text: 'Not fully checked', cls: 'text-amber-700' },
};

export default function ModelCheckResult({ check, checking, error, local, onCheck }: Props) {
  if (checking) {
    return (
      <p role="status" className="text-xs text-slate-600">
        Checking what this model can do. This can take {local ? 'a few minutes for a model on this computer' : 'up to a minute'}…
      </p>
    );
  }
  const button = (
    <button
      type="button"
      onClick={onCheck}
      className="rounded-lg border border-slate-300 px-3 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
    >
      {check || error ? 'Check again' : 'Check this model'}
    </button>
  );
  if (error) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <p role="alert" className="text-xs text-red-700">The model check did not run: {error}</p>
        {button}
      </div>
    );
  }
  if (!check) {
    return (
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
        {button}
        <span>Asks the model a few short questions to see which Flow Assistant features it suits.</span>
      </div>
    );
  }

  const unfit = check.features.filter((f) => f.state === 'not_fit').length;
  const heading = unfit > 0
    ? `This model is not a good fit for ${unfit} of ${check.features.length} Flow Assistant features`
    : check.status === 'unknown'
      ? 'This model could not be fully checked'
      : 'The short check found no problem with this model';
  const reasons = Array.from(new Set(
    check.abilities.filter((a) => a.state === 'unknown' && a.detail).map((a) => a.detail),
  ));

  return (
    <section
      data-testid="model-check"
      aria-label="Model check"
      className={`rounded-lg border p-3 text-xs text-slate-700 bg-white ${unfit > 0 ? 'border-red-300' : 'border-slate-200'}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-bold text-slate-900">{heading}</h4>
        {button}
      </div>
      <ul className="mt-2 divide-y divide-slate-100">
        {check.features.map((f) => (
          <li key={f.feature} className="py-1.5">
            <div className="flex flex-wrap justify-between gap-2">
              <span className="font-semibold">{f.label}</span>
              <span className={`font-semibold ${MARK[f.state].cls}`}>{MARK[f.state].text}</span>
            </div>
            {f.message && <p className="mt-0.5 text-slate-600">{f.message}</p>}
          </li>
        ))}
      </ul>
      {reasons.map((r) => <p key={r} className="mt-1 text-amber-800">{r}</p>)}
      <p className="mt-2 text-slate-500">
        {check.kept ? `Checked ${new Date(check.checked_at).toLocaleString()}. ` : ''}
        This is a short check with a few questions, so review what the model drafts. You can use the model either way.
      </p>
    </section>
  );
}
