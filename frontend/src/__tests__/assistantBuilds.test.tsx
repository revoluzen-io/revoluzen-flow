// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('../api/agent', async (original) => ({
  ...(await original<typeof import('../api/agent')>()),
  getAgentStatus: vi.fn().mockResolvedValue({ available: false, provider: 'none', model: '', tool_count: 0 }),
  getAgentBudget: vi.fn().mockRejectedValue(new Error('none')),
  getAgentSuggestions: vi.fn().mockResolvedValue({ suggestions: [] }),
  listAgentTraces: vi.fn().mockResolvedValue({ traces: [] }),
  runAgentStream: vi.fn(),
}));
vi.mock('../api/ollama', async (original) => ({
  ...(await original<typeof import('../api/ollama')>()),
  getOllamaStatus: vi.fn().mockRejectedValue(new Error('none')),
}));

import { classifyIntent } from '../ai/pipelineBuilder';
import { guidedParams, wantsGuidedBuilder } from '../ai/guidedParams';
import { api } from '../api/client';
import { runAgentStream } from '../api/agent';
import AgentChatPanel from '../components/agent/AgentChatPanel';
import { clearTurns } from '../hooks/useAgentChatStore';
import { useWorkflowStore } from '../stores/workflowStore';

const draft = {
  name: 'Orders', connections: [{ from_step: 'a', to_step: 'b' }],
  steps: [
    { id: 'a', type: 'csv_source', label: 'Read orders.csv', params: { file_path: 'orders.csv' }, position: { x: 0, y: 0 } },
    { id: 'b', type: 'file_sink', label: 'Write', params: { file_path: 'output/r.csv' }, position: { x: 350, y: 0 } },
  ],
};
const changed = {
  ...draft,
  steps: [draft.steps[0], { id: 'f', type: 'filter', label: 'Paid', params: { condition: "status = 'paid'" }, position: { x: 350, y: 0 } }, draft.steps[1]],
  connections: [{ from_step: 'a', to_step: 'f' }, { from_step: 'f', to_step: 'b' }],
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.scrollTo = vi.fn() as any;
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.mocked(runAgentStream).mockReset(); clearTurns(); });

describe('what a typed message is', () => {
  it.each([
    ['Build a pipeline that reads orders.csv', 'create'],
    ['can you load orders.csv and save it as parquet?', 'create'],
    ['pls make a pipline from orders.csv to parquet', 'create'],
    ['Filter orders.csv where amount > 100 and save as parquet', 'create'],
    ['set up a pipeline from Postgres to Excel', 'create'],
    ['Copy customers from Postgres to Snowflake every night', 'create'],
    ['can you please add a filter where status = paid?', 'modify'],
    ['sort by amount desc', 'modify'],
    ['save to Excel instead', 'modify'],
    ['remove duplicates by id', 'modify'],
    ['change the pipeline to write csv', 'modify'],
    ['delete the orders pipeline', 'question'],
    ['change the schedule to hourly', 'question'],
    ['show pipelines that load csv files', 'question'],
    ['how do I load a csv file', 'question'],
    ['can I delete a run?', 'question'],
    ['list pipelines', 'question'],
    ['constructor', 'question'],
    ['hello', 'greeting'],
  ])('%s → %s', (text, intent) => expect(classifyIntent(text)).toBe(intent));
});

describe('Guided Builder', () => {
  it.each(['create a pipeline', 'Help me build a pipeline', 'new pipeline', 'guide me', 'I want to build a new data pipeline.'])(
    'opens for "%s"', (text) => expect(wantsGuidedBuilder(text)).toBe(true));
  it.each(['I want to build a pipeline that reads orders.csv', 'build me a pipeline from Postgres to Excel', 'create a new filter', 'new pipelines this week'])(
    'does not swallow "%s"', (text) => expect(wantsGuidedBuilder(text)).toBe(false));

  it('saves settings under the names the steps read', () => {
    expect(guidedParams('sort', { columns: 'date, amount', order: 'desc' })).toEqual({ sort_by: ['date DESC', 'amount DESC'] });
    expect(guidedParams('aggregate', { group_by: 'region', metrics: 'sum(amount), count(*), average price' })).toEqual({
      group_by: ['region'],
      functions: [
        { column: 'amount', function: 'SUM', alias: 'sum_amount' },
        { column: '*', function: 'COUNT', alias: 'count' },
        { column: 'price', function: 'AVG', alias: 'avg_price' },
      ],
    });
    expect(guidedParams('rename', { mappings: 'a=b, c = d' })).toEqual({ mappings: { a: 'b', c: 'd' }, keep_unmapped: true });
    expect(guidedParams('derived_column', { expression: 'total = round(price * qty, 2)' })).toEqual({
      columns: [{ name: 'total', expression: 'round(price * qty, 2)' }],
    });
    expect(guidedParams('transform', { sql: 'SELECT 1' })).toEqual({ expression: 'SELECT 1' });
    expect(guidedParams('validate', { rules: 'amount > 0, email IS NOT NULL' }).rules).toHaveLength(2);
    expect(guidedParams('db_source', { table_name: 'public.orders' })).toEqual({ schema: 'public', table: 'orders' });
    expect(guidedParams('deduplicate', { key: 'id, day' }).key).toEqual(['id', 'day']);
  });
});

describe('the editor chat changes the open pipeline', () => {
  const open = () => {
    useWorkflowStore.getState().loadWorkflow({ workflow: { id: 'w1', ...draft }, version: 1 });
    useWorkflowStore.setState({ chatMessages: [] });
  };
  const store = () => useWorkflowStore.getState();
  const ids = () => store().nodes.map((n) => n.id);

  it('sends the pipeline, changes it on apply, and undo takes it back', async () => {
    open();
    const chat = vi.spyOn(api, 'chat').mockResolvedValue({ reply: 'Here', workflow: changed, edit: true, ai_powered: false });
    const save = vi.spyOn(api, 'applyDraft');
    await store().sendChat("add a filter where status = 'paid'");
    const sent = chat.mock.calls[0][0].slice(-1)[0] as any;
    expect(sent.pipeline.steps.map((s: any) => s.id)).toEqual(['a', 'b']);
    expect(ids()).toEqual(['a', 'b']);
    await store().applyChatDraft(1);
    expect(ids()).toEqual(['a', 'f', 'b']);
    expect(store().workflowId).toBe('w1');
    expect(store().isDirty).toBe(true);
    expect(save).not.toHaveBeenCalled();
    store().undo();
    expect(ids()).toEqual(['a', 'b']);
  });

  it('does not apply over work done since', async () => {
    open();
    vi.spyOn(api, 'chat').mockResolvedValue({ reply: 'Here', workflow: changed, edit: true, ai_powered: false });
    await store().sendChat('sort by id');
    store().updateNodeParams('a', { file_path: 'other.csv' });
    await store().applyChatDraft(1);
    expect(ids()).toEqual(['a', 'b']);
    expect(store().chatMessages[1].draft?.status).toBe('pending');
  });

  it('a new pipeline request does not send the open one', async () => {
    open();
    const chat = vi.spyOn(api, 'chat').mockResolvedValue({ reply: 'Here', workflow: draft, ai_powered: false });
    await store().sendChat('Build a pipeline that loads other.csv and writes parquet');
    expect((chat.mock.calls[0][0].slice(-1)[0] as any).pipeline).toBeUndefined();
    expect(store().chatMessages[1].draft?.canvas).toBeUndefined();
  });

  it('puts an empty step on the canvas when the request names only a step', async () => {
    open();
    vi.spyOn(api, 'chat').mockResolvedValue({ reply: 'I did not change it', workflow: null, edit: true, ai_powered: false });
    await store().sendChat('add a join');
    expect(store().nodes).toHaveLength(3);
  });
});

describe('the chat on the other pages', () => {
  const say = (text: string) => {
    fireEvent.change(screen.getByLabelText('Message Flow Assistant'), { target: { value: text } });
    fireEvent.click(screen.getByLabelText('Send'));
  };

  it('drafts and then changes the draft, without an AI model', async () => {
    const chat = vi.spyOn(api, 'chat')
      .mockResolvedValueOnce({ reply: 'Drafted', workflow: draft, ai_powered: false })
      .mockResolvedValueOnce({ reply: 'Changed', workflow: changed, edit: true, ai_powered: false });
    render(<AgentChatPanel />);
    say('Load orders.csv and save to csv');
    expect(await screen.findByText('Orders · 2 steps')).toBeTruthy();
    say("add a filter where status = 'paid'");
    expect(await screen.findByText('Orders · 3 steps')).toBeTruthy();
    expect((chat.mock.calls[1][0].slice(-1)[0] as any).pipeline.steps).toHaveLength(2);
    expect(screen.getByText('Replaced by the draft below')).toBeTruthy();
    expect(screen.getAllByText('Apply to canvas')).toHaveLength(1);
    expect(runAgentStream).not.toHaveBeenCalled();
  });

  it('shows the questions as a card and sends the answer to the planner', async () => {
    const chat = vi.spyOn(api, 'chat').mockResolvedValue({
      reply: 'Which?', workflow: null,
      clarification: {
        source_type: null, sink_type: null, detected_intent: 'Load a file', question_count: 1,
        questions: [{ field: 'x', question: 'Which file?', chips: ['orders.csv'], required: true }],
      },
    });
    render(<AgentChatPanel />);
    say('build a pipeline that loads a csv file');
    expect(await screen.findByText(/Which file\?/)).toBeTruthy();
    say('orders.csv');
    await waitFor(() => expect(chat).toHaveBeenCalledTimes(2));
  });

  it('sends a question to the assistant even without a model', async () => {
    render(<AgentChatPanel />);
    say('list pipelines');
    await waitFor(() => expect(runAgentStream).toHaveBeenCalledTimes(1));
  });
});
