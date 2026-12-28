/**
 * "Save with details…" and the canvas draft export keep every link as drawn:
 * which output it leaves from, which input it enters, its table name (alias)
 * and its condition.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import SaveDialog from '../components/SaveDialog';
import Toolbar from '../components/Toolbar';
import { api } from '../api/client';
import { useWorkflowStore } from '../stores/workflowStore';

const store = () => useWorkflowStore.getState();

const step = (id: string, type: string, params = {}) =>
  ({ id, type, label: id, params, position: { x: 1, y: 2 }, risk: 'low' });
const link = (from_step: string, to_step: string, from_port = 'output', condition = 'success', to_port = 'input') =>
  // The plain On Success link is saved without a condition, as it always was.
  ({ from_step, to_step, from_port, to_port, ...(condition === 'success' ? {} : { condition }) });

const STEPS = [
  step('read', 'source'),
  step('check', 'if_condition', { condition: 'amount > 0' }),
  step('quality', 'data_quality', { mode: 'reject' }),
  step('route', 'conditional_split', { conditions: [{ name: 'EMEA' }], default_output: 'rest' }),
  step('good', 'filter'), step('bad', 'filter'), step('emea', 'filter'), step('rest', 'filter'),
];
const LINKS = [
  { ...link('read', 'check'), alias: 'orders' },
  link('check', 'quality', 'true'),
  link('check', 'bad', 'false', 'failure'),
  link('quality', 'route', 'pass', 'always'),
  link('quality', 'good', 'reject'),
  link('route', 'emea', 'EMEA'),
  link('route', 'rest', 'rest', 'success', 'right'),
];
const saved = (version = 3) => ({
  version,
  workflow: {
    id: 'wf-branch', name: 'Branch orders', description: 'Splits orders', status: 'draft',
    project_id: 'default', metadata: {}, steps: STEPS, connections: LINKS,
  },
});

let put: any;

beforeEach(() => {
  vi.restoreAllMocks();
  put = vi.spyOn(api, 'updateWorkflow').mockResolvedValue(saved(4) as never);
  vi.spyOn(api, 'listProjects').mockResolvedValue([] as never);
  vi.spyOn(api, 'getWorkflow').mockResolvedValue(saved() as never);
  for (const t of [...store().openTabs]) store().closeTab(t.key);
  store().resetWorkflow();
  useWorkflowStore.setState({ openTabs: [], activeTabKey: null });
});
afterEach(cleanup);

async function saveWithDetails() {
  render(<SaveDialog open onClose={() => {}} />);
  await screen.findByDisplayValue('Splits orders');
  fireEvent.click(screen.getByRole('button', { name: /Save Pipeline/ }));
  // The canvas is saved first, then the details go on top of it.
  await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
  return put.mock.calls[1];
}

describe('Save with details', () => {
  it('keeps the ports and conditions of every link', async () => {
    store().openInEditor(saved());
    const [id, sent, summary] = await saveWithDetails();
    expect(id).toBe('wf-branch');
    expect(summary).toBe('Save with metadata');
    expect(sent.connections).toEqual(LINKS);
    expect(sent.steps).toEqual(STEPS);
  });
});

describe('Canvas draft export', () => {
  it('writes the ports and conditions of every link', async () => {
    store().openInEditor({ version: 1, workflow: { ...saved().workflow, id: null } });
    const files: Blob[] = [];
    const { createObjectURL, revokeObjectURL } = URL;
    URL.createObjectURL = ((b: Blob) => { files.push(b); return 'blob:x'; }) as any;
    URL.revokeObjectURL = () => {};
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    try {
      render(<Toolbar />);
      if (!screen.queryByText('Export as JSON')) fireEvent.click(screen.getByTitle('Pipeline actions'));
      fireEvent.click(await screen.findByText('Export as JSON'));
      await waitFor(() => expect(click).toHaveBeenCalled());
      const text = await new Promise<string>((done) => {
        const reader = new FileReader();
        reader.onload = () => done(String(reader.result));
        reader.readAsText(files[0]);
      });
      const file = JSON.parse(text);
      expect(file.scope).toBe('canvas_draft');
      expect(file.pipeline.connections).toEqual(LINKS);
      expect(file.pipeline.steps.map((s: any) => s.id)).toEqual(STEPS.map((s) => s.id));
    } finally {
      URL.createObjectURL = createObjectURL;
      URL.revokeObjectURL = revokeObjectURL;
    }
  });
});
