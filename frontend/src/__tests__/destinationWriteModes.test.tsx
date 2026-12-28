import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GenericDestinationConfig } from '../components/ConfigPanel';

const connections = vi.hoisted(() => ['snowflake', 'bigquery', 'postgresql'].map((type) => ({ id: type, name: type, type })));

vi.mock('../api/client', () => ({
  api: new Proxy({}, { get: (_t, name) => async () => (name === 'listConnections' ? connections : []) }),
}));
afterEach(cleanup);

/** The write-mode dropdown: the one that offers Append. */
async function modes(params: Record<string, unknown>) {
  render(<GenericDestinationConfig nodeId="n1" onChange={vi.fn()} params={{ connector_type: 'database', table: 't', ...params }} />);
  await screen.findAllByRole('option', { name: /snowflake/i }).catch(() => []); // the connections have loaded
  const select = screen.getByRole('option', { name: 'Append' }).closest('select') as HTMLSelectElement;
  return { value: select.value, options: [...select.options].map((o) => o.value) };
}

describe('Destination write modes', () => {
  it('offers a warehouse only what it can do, and shows Append when no mode is saved', async () => {
    expect(await modes({ connection_id: 'snowflake', _connection_type: 'snowflake' }))
      .toEqual({ value: 'append', options: ['append', 'truncate'] });
    cleanup();
    expect(await modes({ connection_id: 'bigquery', _connection_type: 'bigquery' }))
      .toEqual({ value: 'append', options: ['append'] });
  });

  it('knows the warehouse of a step saved without its connection type', async () => {
    expect((await modes({ connection_id: 'snowflake' })).options).toEqual(['append', 'truncate']);
  });

  it('keeps showing a saved mode the warehouse does not have, and says the run will stop', async () => {
    expect((await modes({ connection_id: 'snowflake', _connection_type: 'snowflake', mode: 'create' })).value).toBe('create');
    expect(screen.getByRole('alert').textContent).toContain('the run stops before it writes');
  });

  it('still offers a database every mode', async () => {
    expect(await modes({ connection_id: 'postgresql', _connection_type: 'postgresql' }))
      .toEqual({ value: 'create', options: ['create', 'append', 'truncate', 'merge', 'apply_changes'] });
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it.each([['append', 'append'], ['truncate_load', 'truncate'], ['upsert', 'merge'], ['overwrite', 'create']])(
    'shows a mode saved as write_mode "%s" as the one that runs', async (saved, shown) => {
      expect((await modes({ connection_id: 'postgresql', _connection_type: 'postgresql', write_mode: saved })).value).toBe(shown);
    });
});

describe('Warehouse destination form', () => {
  const show = (params: Record<string, unknown>) => modes({ connector_type: 'warehouse', table: undefined, connection_id: 'snowflake', ...params });

  it('offers each warehouse only what it can do', async () => {
    expect(await show({ table_name: 't' })).toEqual({ value: 'append', options: ['append', 'truncate', 'merge'] });
    cleanup();
    expect((await show({ connection_id: 'bigquery', table_name: 't' })).options).toEqual(['append', 'merge']);
  });

  it('shows the table and mode a step saved with the current names runs with', async () => {
    expect((await show({ connection_id: '', table: 'daily', mode: 'create' })).value).toBe('create');
    expect(screen.getByDisplayValue('daily')).toBeTruthy();
    expect(screen.getByText(/temporary table that is gone/)).toBeTruthy();
  });

  it('saves the names the step reads, and clears the older ones', async () => {
    const onChange = vi.fn();
    render(<GenericDestinationConfig nodeId="n1" onChange={onChange}
      params={{ connector_type: 'warehouse', connection_id: 'snowflake', _connection_type: 'snowflake', table_name: 'orders', write_mode: 'overwrite' }} />);
    fireEvent.change(await screen.findByDisplayValue('orders'), { target: { value: 'orders2' } });
    expect(onChange).toHaveBeenCalledWith('n1', { table: 'orders2', mode: 'truncate', table_name: '', write_mode: '' });
  });
});
