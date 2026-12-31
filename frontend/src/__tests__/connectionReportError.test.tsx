/**
 * Run Report on a connection: the reason a report failed is shown under that
 * report. Before 2026-12-30 the page kept the reason and showed nothing.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import { api } from '../api/client';
import ConnectionsPage from '../components/pages/ConnectionsPage';

const connection = {
  id: 'c1', name: 'Shop', type: 'postgresql', description: '', tags: [], project_id: null, environment: 'dev',
  capabilities: ['read', 'write'], config: { host: 'db.example.test', database: 'shop' },
  created_at: '2026-12-30T10:00:00Z', updated_at: '2026-12-30T10:00:00Z',
};
const report = {
  id: 'r1', connection_id: 'c1', name: 'Open orders', description: '', query_template: 'SELECT 1', parameters: [],
  created_at: '2026-12-30T10:00:00Z',
};

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(api, 'get').mockResolvedValue({} as never);
  vi.spyOn(api, 'listConnections').mockResolvedValue([connection] as never);
  vi.spyOn(api, 'listProjects').mockResolvedValue([] as never);
  vi.spyOn(api, 'listCredentials').mockResolvedValue([] as never);
  vi.spyOn(api, 'listConnectionReports').mockResolvedValue([report, { ...report, id: 'r2', name: 'Late orders' }] as never);
});

async function runFirstReport() {
  render(<ConnectionsPage />);
  fireEvent.click((await screen.findAllByRole('button', { name: 'Edit Connection' }))[0]);
  fireEvent.click((await screen.findAllByRole('button', { name: 'Run Report' }))[0]);
}

it('shows why a report failed, once, and no result', async () => {
  const reason = 'Flow could not connect to the database. Test the connection to see the reason.';
  vi.spyOn(api, 'runConnectionReport').mockRejectedValue(new Error(reason));
  await runFirstReport();
  expect(await screen.findAllByText(reason)).toHaveLength(1);
  expect(screen.queryByText('Result')).toBeNull();
});

it('shows the rows of a report that worked', async () => {
  vi.spyOn(api, 'runConnectionReport').mockResolvedValue({
    report_id: 'r1', status: 'success', error: null, row_count: 1, duration_ms: 3, columns: ['customer'],
    sample_data: [{ customer: "O'Brien" }],
  } as never);
  await runFirstReport();
  await waitFor(() => expect(screen.getByText("O'Brien")).toBeInTheDocument());
});
