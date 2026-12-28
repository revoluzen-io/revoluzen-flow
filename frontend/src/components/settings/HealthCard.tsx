/**
 * Whether Flow works, read live from its server. Shown in Settings > About.
 *
 * /api/health/ready answers 503 when something is wrong, and that answer still
 * says what, so it is read here without the client that turns it into an error.
 */
import { useCallback, useEffect, useState } from 'react';

interface Ready {
  status?: string;
  detail?: string;
  version?: string;
  persistence?: { status?: string; backend?: string };
  /** active_jobs: the runs its schedules started that go on now, by schedule. */
  scheduler?: { status?: string; active_jobs?: number | Record<string, unknown> };
  notifications?: { smtp_configured?: boolean };
}
interface Metrics {
  memory?: { percent?: number };
  disk?: { percent?: number; free_gb?: number };
}
type Tone = 'ok' | 'warn' | 'bad' | 'plain';

/** Runs waiting on a full disk or memory is the usual first sign of trouble. */
const loadTone = (percent: number): Tone => (percent >= 95 ? 'bad' : percent >= 85 ? 'warn' : 'ok');

async function readJson(path: string): Promise<any | null> {
  const workspace = localStorage.getItem('revoluzen_flow_workspace_id') || 'default';
  const token = localStorage.getItem('revoluzen_flow_token');
  const r = await fetch(path, {
    cache: 'no-store',
    headers: { 'X-Workspace-Id': workspace, ...(token ? { Authorization: `Bearer ${token}` } : {}) },
  });
  return r.ok || r.status === 503 ? r.json() : null;
}

export function healthRows(
  ready: Ready | null, metrics: Metrics | null,
): Array<{ label: string; value: string; tone: Tone }> {
  if (!ready) return [];
  const rows: Array<{ label: string; value: string; tone: Tone }> = [];
  const db = ready.persistence;
  if (db?.status) {
    const kind = db.backend === 'postgresql' ? 'PostgreSQL' : 'SQLite';
    rows.push({ label: 'Database', value: db.status === 'ok' ? `Works (${kind})` : `Does not answer (${kind})`, tone: db.status === 'ok' ? 'ok' : 'bad' });
  }
  if (ready.scheduler) {
    const on = ready.scheduler.status === 'ok';
    const active = ready.scheduler.active_jobs ?? 0;
    const jobs = typeof active === 'number' ? active : Object.keys(active).length;
    rows.push({ label: 'Schedules', value: on ? `On${jobs ? `, ${jobs} running now` : ''}` : 'Not running', tone: on ? 'ok' : 'bad' });
  }
  if (ready.notifications) {
    const mail = !!ready.notifications.smtp_configured;
    rows.push({ label: 'Email', value: mail ? 'Mail server set' : 'No mail server set', tone: mail ? 'ok' : 'plain' });
  }
  const mem = metrics?.memory?.percent;
  if (typeof mem === 'number') rows.push({ label: 'Memory in use', value: `${Math.round(mem)}%`, tone: loadTone(mem) });
  const disk = metrics?.disk?.percent;
  if (typeof disk === 'number') {
    const free = metrics?.disk?.free_gb;
    rows.push({ label: 'Disk in use', value: `${Math.round(disk)}%${typeof free === 'number' ? `, ${free} GB free` : ''}`, tone: loadTone(disk) });
  }
  return rows;
}

export default function HealthCard({ dark }: { dark: boolean }) {
  const [ready, setReady] = useState<Ready | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [state, setState] = useState<'loading' | 'ok' | 'problem' | 'unreachable'>('loading');
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);

  const check = useCallback(async () => {
    setState('loading');
    try {
      const [r, m] = await Promise.all([
        readJson('/api/health/ready'),
        readJson('/api/system/metrics').catch(() => null),
      ]);
      setReady(r);
      setMetrics(m);
      const bad = healthRows(r, m).some((row) => row.tone === 'bad');
      setState(!bad && r?.status === 'ok' ? 'ok' : 'problem');
    } catch {
      setReady(null);
      setMetrics(null);
      setState('unreachable');
    }
    setCheckedAt(new Date());
  }, []);
  useEffect(() => { void check(); }, [check]);

  const label = dark ? 'text-slate-400' : 'text-slate-500';
  const value = dark ? 'text-slate-200' : 'text-slate-800';
  const toneCls: Record<Tone, string> = {
    ok: dark ? 'text-emerald-400' : 'text-emerald-700',
    warn: dark ? 'text-amber-400' : 'text-amber-700',
    bad: dark ? 'text-red-400' : 'text-red-700',
    plain: value,
  };
  const headline = {
    loading: 'Checking…', ok: 'Working', problem: ready?.status === 'starting' ? 'Starting' : 'Needs attention', unreachable: 'Does not answer',
  }[state];
  const headTone: Tone = state === 'ok' ? 'ok' : state === 'loading' ? 'plain' : state === 'unreachable' ? 'bad' : 'warn';
  const rows: Array<{ label: string; value: string; tone: Tone }> = [
    { label: 'Address', value: window.location.host, tone: 'plain' },
    ...(ready?.version ? [{ label: 'Version', value: ready.version, tone: 'plain' as Tone }] : []),
    ...healthRows(ready, metrics),
  ];

  return (
    <section
      data-testid="flow-health"
      className={`rounded-lg border shadow-sm p-5 ${dark ? 'bg-[#111827] border-white/[0.08]' : 'bg-white border-slate-200'}`}
    >
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <h2 className={`text-base font-bold ${dark ? 'text-slate-100' : 'text-slate-800'}`}>
          Health: <span className={toneCls[headTone]} role="status">{headline}</span>
        </h2>
        <div className="flex items-center gap-3">
          {checkedAt && state !== 'loading' && <span className={`text-xs ${label}`}>Checked at {checkedAt.toLocaleTimeString()}</span>}
          <button
            type="button"
            onClick={() => void check()}
            disabled={state === 'loading'}
            className={`text-xs font-semibold px-3 py-1.5 rounded-lg border disabled:opacity-50 ${dark ? 'border-white/[0.12] text-slate-200 hover:bg-white/[0.05]' : 'border-slate-300 text-slate-700 hover:bg-slate-50'}`}
          >
            Check again
          </button>
        </div>
      </div>
      <dl className="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-x-10">
        {rows.map((r) => (
          <div key={r.label} className={`flex items-baseline justify-between gap-4 py-2 border-b ${dark ? 'border-white/[0.06]' : 'border-slate-100'}`}>
            <dt className={`text-xs font-medium ${label}`}>{r.label}</dt>
            <dd className={`text-xs font-semibold text-right break-all ${toneCls[r.tone]}`}>{r.value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
