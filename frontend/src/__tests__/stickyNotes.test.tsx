/**
 * Sticky notes: kept with the pipeline, undone and redone with it, and never
 * a step. A note sent as a step made the server refuse the whole pipeline.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '../api/client';
import SaveAsTemplateDialog from '../components/SaveAsTemplateDialog';
import SaveDialog from '../components/SaveDialog';
import { diffVersions } from '../components/pipelines/versionDiff';
import { useWorkflowStore } from '../stores/workflowStore';
import { areaNodes, areasOf, refitNotes } from '../utils/canvasAreas';

const store = () => useWorkflowStore.getState();
const NOTE = { id: 'n1', kind: 'note' as const, name: '', text: 'Runs after 6 am', color: 'yellow', x: 60, y: 400, width: 180, height: 120 };
/** A named area made in Flow Enterprise. */
const AREA = { id: 'a1', name: 'Bronze', color: 'orange', x: 60, y: 36, width: 400, height: 260 };
const STEP = { id: 'read', type: 'source', label: 'Read', params: {}, position: { x: 100, y: 100 } };

function pipeline(extra: Record<string, unknown> = {}) {
  return {
    version: 3,
    workflow: { id: 'p1', name: 'Orders', description: 'Daily orders', status: 'draft', project_id: 'default', metadata: {}, connections: [], steps: [STEP], ...extra },
  };
}

let put: any;
beforeEach(() => {
  vi.restoreAllMocks();
  put = vi.spyOn(api, 'updateWorkflow').mockResolvedValue(pipeline() as never);
  vi.spyOn(api, 'listProjects').mockResolvedValue([] as never);
  vi.spyOn(api, 'getWorkflow').mockResolvedValue(pipeline() as never);
  for (const t of [...store().openTabs]) store().closeTab(t.key);
  store().resetWorkflow();
  useWorkflowStore.setState({ openTabs: [], activeTabKey: null });
});
afterEach(cleanup);

const sent = (call = 0) => put.mock.calls[call][1];

describe('a sticky note', () => {
  it('is saved with the pipeline and never as a step', async () => {
    store().loadWorkflow(pipeline());
    store().addNote({ x: 10, y: 20 });
    const [note] = store().areas;
    expect(store().namingAreaId).toBe(note.id);
    store().updateArea(note.id, { text: 'Hello' });
    expect(store().isDirty).toBe(true);
    await store().ensureWorkflow();
    expect(sent().steps.map((s: any) => s.type)).toEqual(['source']);
    expect(sent().areas).toMatchObject([{ kind: 'note', text: 'Hello', x: 10, y: 20 }]);
  });

  it('comes back as it was saved, with nothing to save', () => {
    store().loadWorkflow(pipeline({ areas: [{ ...NOTE, name: undefined }, AREA] }));
    expect(store().areas).toEqual([NOTE, AREA]);
    expect(store().nodes).toHaveLength(1);
    expect(store().isDirty).toBe(false);
    store().loadWorkflow(pipeline({ id: 'p2' }));
    expect(store().areas).toEqual([]);
  });

  it('is undone and redone', () => {
    store().loadWorkflow(pipeline({ areas: [NOTE] }));
    store().deleteArea('n1');
    expect(store().areas).toEqual([]);
    store().undo();
    expect(store().areas).toEqual([NOTE]);
    store().redo();
    expect(store().areas).toEqual([]);
    expect(store().nodes).toHaveLength(1);
  });

  it('is saved again when Undo or Redo changes what an auto-save stored', () => {
    store().loadWorkflow(pipeline({ areas: [NOTE] }));
    store().deleteArea('n1');
    useWorkflowStore.setState({ isDirty: false });
    store().undo();
    expect(store().isDirty).toBe(true);
    useWorkflowStore.setState({ isDirty: false });
    store().redo();
    expect(store().isDirty).toBe(true);
  });

  it('can be changed on a published pipeline, as its steps can', async () => {
    store().loadWorkflow(pipeline({ status: 'published', areas: [NOTE] }));
    store().updateArea('n1', { text: 'Changed' });
    await store().ensureWorkflow({ allowCreate: true });
    expect(sent().areas).toMatchObject([{ text: 'Changed' }]);
  });

  it('is never selected together with a step, so Delete takes one thing', () => {
    store().loadWorkflow(pipeline({ areas: [NOTE] }));
    useWorkflowStore.setState((s) => ({ selectedNodeId: 'read', nodes: s.nodes.map((n) => ({ ...n, selected: true })) }));
    store().selectArea('n1');
    expect(store().selectedNodeId).toBeNull();
    expect(store().nodes.some((n) => n.selected)).toBe(false);
  });

  it('stays in its own tab, and an opened pipeline does not replace it', () => {
    store().openInEditor({ version: 1, workflow: { ...pipeline().workflow, id: null, steps: [] } });
    store().addNote({ x: 0, y: 0 });
    store().openInEditor(pipeline({ areas: [NOTE] }));
    expect(store().openTabs).toHaveLength(2);
    expect(store().areas).toEqual([NOTE]);
    store().activateTab(store().openTabs[0].key);
    expect(store().areas).toMatchObject([{ kind: 'note', text: '' }]);
  });
});

describe('the other ways to save', () => {
  it('"Save with details" keeps the notes', async () => {
    store().openInEditor(pipeline({ areas: [NOTE] }));
    render(<SaveDialog open onClose={() => {}} />);
    await screen.findByDisplayValue('Daily orders');
    fireEvent.click(screen.getByRole('button', { name: /Save Pipeline/ }));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(sent(1).areas).toEqual([NOTE]);
  });

  it('a template keeps the notes', async () => {
    const create = vi.spyOn(api, 'createUserTemplate').mockResolvedValue({} as never);
    render(<SaveAsTemplateDialog open pipelineName="Orders" steps={[STEP]} connections={[]} areas={[NOTE]} existingNames={[]} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: /Save/ }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][0].areas).toEqual([NOTE]);
  });
});

describe('drawing notes', () => {
  it('draws notes only, and keeps an area made in Flow Enterprise', () => {
    const drawn = areaNodes([AREA, NOTE], { locked: false, selectedId: 'n1' });
    expect(drawn.map((n) => n.type)).toEqual(['stickyNote']);
    expect([drawn[0].draggable, drawn[0].data.selected]).toEqual([true, true]);
    expect(areaNodes([NOTE], { locked: true })[0].draggable).toBe(false);
  });

  it('reads a damaged or missing list as usable notes', () => {
    expect(areasOf(undefined)).toEqual([]);
    expect(areasOf({ areas: 'x' })).toEqual([]);
    const [one, two] = areasOf({ areas: [{ ...NOTE, color: 'octarine', width: 1, x: 'far' }, NOTE] });
    expect([one.color, one.width, one.x]).toEqual(['grey', 120, 0]);
    expect(two.id).not.toBe(one.id);
  });

  it('goes along with the closest step in Auto-Layout', () => {
    const before = [{ id: 'a', position: { x: 60, y: 260 } }, { id: 'b', position: { x: 900, y: 0 } }];
    const after = [{ id: 'a', position: { x: 160, y: 200 } }, { id: 'b', position: { x: 0, y: 0 } }];
    expect(refitNotes([NOTE], before, after)).toEqual([{ ...NOTE, x: 160, y: 340 }]);
    expect(refitNotes([NOTE], [], [])).toEqual([NOTE]);
  });
});

describe('comparing versions', () => {
  const v = (areas?: unknown[]) => pipeline({ areas }).workflow;

  it('shows a note that was added or rewritten', () => {
    expect(diffVersions(v(), v([NOTE])).pipeline).toMatchObject([{ label: 'Note “Runs after 6 am”', before: '—', after: 'Runs after 6 am, yellow' }]);
    expect(diffVersions(v([NOTE]), v([{ ...NOTE, text: 'Changed' }])).identical).toBe(false);
  });

  it('reads a moved note as a change of place only', () => {
    const diff = diffVersions(v([NOTE]), v([{ ...NOTE, x: 500 }]));
    expect([diff.layoutOnly, diff.identical, diff.areasMoved]).toEqual([true, false, true]);
  });

  it('finds no difference between versions with the same notes, or none', () => {
    expect(diffVersions(v([NOTE]), v([NOTE])).identical).toBe(true);
    expect(diffVersions(v(), v([])).identical).toBe(true);
  });
});
