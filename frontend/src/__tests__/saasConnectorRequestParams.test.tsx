import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SaaSConnectorConfig } from '../components/ConfigPanel';
import { api } from '../api/client';

vi.mock('../api/client', () => ({ api: { get: vi.fn(), listCredentials: vi.fn() } }));

// A connector generated from an OpenAPI spec: every stream has sign-in rules,
// and the API's query parameters are connector params marked `in: 'query'`.
const manifest = {
  id: 'partner', name: 'Partner API', tier: 'beta',
  params: [
    { name: 'limit', label: 'limit (page size; every page is read)', in: 'query', streams: ['deliveries'], default: '100' },
    { name: 'status', label: 'status', in: 'query', streams: ['deliveries'], options: ['open', 'closed'] },
    { name: 'depot_id', label: 'depot-id (in the path)', in: 'path', streams: ['depot'], required: true },
  ],
  streams: [
    { name: 'deliveries', label: 'List deliveries', auth: { type: 'openapi', alternatives: [{ schemes: [], supported: true }] } },
    { name: 'depot', label: 'Depot deliveries', auth: { type: 'openapi', alternatives: [{ schemes: [], supported: true }] } },
  ],
};

beforeEach(() => {
  vi.mocked(api.get).mockResolvedValue([manifest]);
  vi.mocked((api as any).listCredentials).mockResolvedValue([]);
});
afterEach(cleanup);

describe('SaaS Connector request parameters', () => {
  it('shows the selected stream\'s query parameters even though the stream has sign-in rules', async () => {
    const onChange = vi.fn();
    render(<SaaSConnectorConfig params={{ connector_id: 'partner', stream: 'deliveries' }} nodeId="n1" onChange={onChange} />);
    expect(await screen.findByText('Request Parameters')).toBeTruthy();
    const limit = screen.getByLabelText('limit (page size; every page is read)') as HTMLInputElement;
    expect(limit.placeholder).toBe('100');
    fireEvent.change(limit, { target: { value: '50' } });
    expect(onChange).toHaveBeenCalledWith('n1', { limit: '50' });
    expect(screen.getByLabelText('status').tagName).toBe('SELECT');
    // Another stream's path parameter is not shown here.
    expect(screen.queryByLabelText('depot-id (in the path)')).toBeNull();
  });

  it('shows a path parameter for its own stream', async () => {
    render(<SaaSConnectorConfig params={{ connector_id: 'partner', stream: 'depot' }} nodeId="n1" onChange={vi.fn()} />);
    expect(await screen.findByLabelText('depot-id (in the path)')).toBeTruthy();
    expect(screen.queryByLabelText('status')).toBeNull();
  });
});
