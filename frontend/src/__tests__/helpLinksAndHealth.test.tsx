/**
 * Every document the app links to must be one that Help can open, and the
 * health card in Settings > About must say what is wrong when something is.
 */
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import HealthCard, { healthRows } from '../components/settings/HealthCard';
import { renderMarkdown } from '../utils/markdown';

const SRC = resolve(__dirname, '..');
const ROOT = resolve(SRC, '../..');

const READY = {
  status: 'ok', version: '1.0.0', persistence: { status: 'ok' },
  scheduler: { status: 'ok', active_jobs: {} }, notifications: { smtp_configured: false },
};
const serve = (ready: unknown, status = 200) => vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => (
  String(input).includes('/health/ready')
    ? new Response(JSON.stringify(ready), { status })
    : new Response(JSON.stringify({ memory: { percent: 40 }, disk: { percent: 60, free_gb: 40 } }), { status: 200 }))));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Health card', () => {
  it('says that everything works', async () => {
    serve(READY);
    render(<HealthCard dark={false} />);
    expect(await screen.findByText('Working')).toBeTruthy();
    expect(screen.getByText('Works (SQLite)')).toBeTruthy();
    expect(screen.getByText('60%, 40 GB free')).toBeTruthy();
  });

  it('says what is wrong, also from a 503 answer', async () => {
    serve({ ...READY, status: 'degraded', persistence: { status: 'error' } }, 503);
    render(<HealthCard dark={false} />);
    expect(await screen.findByText('Needs attention')).toBeTruthy();
    expect(screen.getByText('Does not answer (SQLite)')).toBeTruthy();
  });

  it('does not say working when the schedules stopped or the disk is full', () => {
    const rows = healthRows({ ...READY, scheduler: { status: 'degraded' } }, { disk: { percent: 97, free_gb: 1 } });
    expect(rows.filter((r) => r.tone === 'bad').map((r) => r.label)).toEqual(['Schedules', 'Disk in use']);
  });
});

describe('Links to documents', () => {
  const files = (dir: string): string[] => readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) return n === '__tests__' ? [] : files(p);
    return /\.tsx?$/.test(n) ? [p] : [];
  });
  const sources = files(SRC).map((p) => [p, readFileSync(p, 'utf8')] as const);
  const catalog = readFileSync(join(ROOT, 'backend/revoluzen_flow/api/reports.py'), 'utf8');
  const listed = [...catalog.matchAll(/"path": "([^"]+\.md)"/g)].map((m) => m[1]);

  it('open a document that Help has', () => {
    const used = sources.flatMap(([, text]) => [...text.matchAll(/(?:openHelpDoc|openDoc)\('([^']+\.md)'\)/g)].map((m) => m[1]));
    expect(used.length).toBeGreaterThan(4);
    expect(used.filter((p) => !listed.includes(p))).toEqual([]);
    expect(listed.filter((p) => !existsSync(join(ROOT, 'docs', p)) && !existsSync(join(ROOT, p)))).toEqual([]);
  });

  it('list every user guide', () => {
    const guides = readdirSync(join(ROOT, 'docs/user-guides')).filter((n) => n.endsWith('.md')).map((n) => `user-guides/${n}`);
    expect(guides.filter((g) => !listed.includes(g))).toEqual([]);
  });

  it('never use an address that opens nothing', () => {
    const bad = sources.filter(([, text]) => /href="[^"]*(help[#/]docs|\/docs\/[a-z-]+\.md)/.test(text));
    expect(bad.map(([p]) => p)).toEqual([]);
  });
});

describe('Document text', () => {
  it('keeps a list item that runs over two lines in one piece', () => {
    const { container } = render(<div>{renderMarkdown('1. Create an account (your email\n   and a password).\n2. Open it.\n\n- One\n  thing\n- Two\n\nAfter.')}</div>);
    expect([...container.querySelectorAll('ol li, ul li')].map((li) => li.textContent))
      .toEqual(['Create an account (your email and a password).', 'Open it.', 'One thing', 'Two']);
    expect(container.querySelectorAll('ol')).toHaveLength(1);
    expect(container.querySelector('p')?.textContent).toBe('After.');
  });
});