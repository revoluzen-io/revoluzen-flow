// @vitest-environment jsdom
/** The plan in the chat asks for what each step needs, and can be changed. */
import { useState } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import DraftCard from '../components/agent/DraftCard';
import { readCondition, writeCondition } from '../ai/planConditions';
import { addStep, inOrder, kindOf, openQuestions, removeStep, summary, withParams, type Plan } from '../ai/planSteps';

const plan = (condition = ''): Plan => ({
  name: 'Orders',
  steps: [
    { id: 'a', type: 'csv_source', label: 'Read orders.csv', params: { file_path: 'orders.csv' }, position: { x: 0, y: 100 } },
    { id: 'f', type: 'filter', label: 'Filter rows', params: { condition }, position: { x: 350, y: 100 } },
    { id: 'o', type: 'file_sink', label: 'Write result.csv', params: { file_path: 'output/result.csv' }, position: { x: 700, y: 100 } },
  ],
  connections: [{ from_step: 'a', to_step: 'f' }, { from_step: 'f', to_step: 'o' }],
});

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, json: async () => null })));
  vi.spyOn(api, 'listStorageFiles').mockResolvedValue({ objects: [{ name: 'orders.csv', path: 'uploads/orders-1.csv' }], count: 1 } as any);
  vi.spyOn(api, 'getStepSchema').mockResolvedValue({
    step_id: 'f', is_source: false,
    inputs: [{ upstream_step_id: 'a', upstream_label: '', schema: { columns: [{ name: 'region', type: 'VARCHAR' }, { name: 'amount', type: 'BIGINT' }] } }],
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

let last: Plan;
const onApply = vi.fn();
function Card({ from }: { from: Plan }) {
  const [workflow, setWorkflow] = useState(from);
  last = workflow;
  return <DraftCard draft={{ workflow, status: 'pending' }} onChange={setWorkflow} onApply={onApply} onDiscard={() => {}} />;
}

describe('the plan card', () => {
  it('opens the step that lacks an input, takes it, and only then applies', async () => {
    render(<Card from={plan()} />);
    expect(screen.getByRole('status').textContent).toBe('1 step needs your input.');
    expect((screen.getByText('Apply to canvas') as HTMLButtonElement).disabled).toBe(true);
    await waitFor(() => expect(api.getStepSchema).toHaveBeenCalled());
    // The columns are read from the stored file, which has another name.
    expect((vi.mocked(api.getStepSchema).mock.calls[0][2] as Plan).steps[0].params.file_path).toBe('uploads/orders-1.csv');
    await waitFor(() => expect(document.querySelectorAll('datalist option')).toHaveLength(2));

    fireEvent.change(screen.getByLabelText('Column'), { target: { value: 'amount' } });
    fireEvent.change(screen.getByLabelText('Comparison'), { target: { value: '>' } });
    fireEvent.change(screen.getByLabelText('Value'), { target: { value: '100' } });
    expect(last.steps[1].params.condition).toBe('amount > 100');
    expect(last.steps[1].label).toBe('Filter: amount > 100');
    fireEvent.click(screen.getByText('Apply to canvas'));
    expect(onApply).toHaveBeenCalledTimes(1);
  });

  it('says when a column does not reach the step', async () => {
    render(<Card from={plan('price > 5')} />);
    fireEvent.click(screen.getByText('Filter rows'));
    expect(await screen.findByText(/No column called price reaches this step/)).toBeTruthy();
  });

  it('adds a step where the person points, and asks for its inputs', () => {
    render(<Card from={plan('amount > 1')} />);
    fireEvent.click(screen.getByLabelText('Add a step after Filter rows'));
    fireEvent.click(screen.getByText('Remove duplicates'));
    expect(last.steps.map((s) => s.type)).toEqual(['csv_source', 'filter', 'deduplicate', 'file_sink']);
    expect(screen.getByText('Which columns make a row a duplicate?')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('Remove Remove duplicates'));
    expect(last.connections).toEqual(plan().connections);
  });
});

describe('plan steps', () => {
  it('keeps the lines joined when a step is added and removed', () => {
    const more = addStep(plan('a = 1'), 'a', 'sort', 'n');
    expect(more.connections).toEqual([{ from_step: 'a', to_step: 'n' }, { from_step: 'n', to_step: 'f' }, { from_step: 'f', to_step: 'o' }]);
    expect(openQuestions(more).get('n')).toBe('Which column should it sort by?');
    expect(removeStep(more, 'n').connections).toEqual(plan().connections);
  });

  it('lists the steps in the order they run', () => {
    const p = plan('a = 1');
    p.steps = [p.steps[0], p.steps[2], p.steps[1]];
    expect(inOrder(p).steps.map((s) => s.id)).toEqual(['a', 'f', 'o']);
    p.connections.push({ from_step: 'o', to_step: 'a' });
    expect(inOrder(p).steps).toHaveLength(3);
  });

  it('knows the general Source step the server sends, and follows the file format', () => {
    const p = plan('a = 1');
    p.steps[0] = { ...p.steps[0], type: 'source', params: { connector_type: 'csv', file_path: '' } };
    expect(kindOf(p.steps[0])).toBe('csv_source');
    expect(openQuestions(p).get('a')).toBe('Which file should it read?');
    const next = withParams(p, 'a', { connector_type: 'csv', file_path: 'uploads/x-1.json' }, 'x.json').steps[0];
    expect(next.params.connector_type).toBe('json');
    expect(next.label).toBe('Read x.json');
  });

  it('keeps a name a person or a model gave', () => {
    const p = plan('amount > 1');
    p.steps[1].label = 'Big orders';
    expect(withParams(p, 'f', { condition: 'amount > 9' }).steps[1].label).toBe('Big orders');
    expect(summary({ ...p.steps[1], params: { condition: 'amount > 9' } })).toBe('Keeps rows where amount > 9');
  });

  it('reads back every condition it writes', () => {
    for (const [c, type, sql] of [
      [{ column: 'amount', op: '>=', value: '5' }, 'BIGINT', 'amount >= 5'],
      [{ column: 'code', op: '=', value: '007' }, 'VARCHAR', "code = '007'"],
      [{ column: 'Order Name', op: 'contains', value: "O'Neil" }, 'VARCHAR', `"Order Name" ILIKE '%O''Neil%'`],
      [{ column: 'city', op: 'IS NULL', value: '' }, '', 'city IS NULL'],
    ] as const) {
      expect(writeCondition(c, type)).toBe(sql);
      expect(readCondition(sql)).toEqual(c);
    }
    expect(readCondition('a = 1 AND b = 2')).toBeNull();
    expect(writeCondition({ column: 'a', op: '=', value: '' })).toBe('');
  });
});
