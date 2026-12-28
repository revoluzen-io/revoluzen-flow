/**
 * The condition on a link: what the canvas shows is what is saved, and a click
 * on the label is a change like any other (unsaved mark, undo).
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CustomEdge from '../components/nodes/CustomEdge';
import { diffVersions } from '../components/pipelines/versionDiff';
import { nodesToWorkflow, useWorkflowStore } from '../stores/workflowStore';
import { edgeToConnection, linkCondition, nextLinkCondition } from '../utils/linkCondition';

// The label goes through a portal that only a measured canvas has.
vi.mock('@xyflow/react', async (original) => ({
  ...(await original<typeof import('@xyflow/react')>()),
  EdgeLabelRenderer: ({ children }: any) => <div>{children}</div>,
  useReactFlow: () => ({ setEdges: () => {} }),
}));

const store = () => useWorkflowStore.getState();
const step = (id: string) => ({ id, type: 'filter', label: id, params: {}, position: { x: 0, y: 0 }, risk: 'low' });
const pipeline = (condition?: string) => ({
  id: 'wf', name: 'Orders', steps: [step('a'), step('b')],
  connections: [{ from_step: 'a', to_step: 'b', from_port: 'output', to_port: 'input', ...(condition ? { condition } : {}) }],
});
const open = (condition?: string) => store().openInEditor({ version: 1, workflow: pipeline(condition) });
const savedLink = () => nodesToWorkflow(store().nodes, store().edges, 'Orders', 'wf').connections[0];

beforeEach(() => {
  for (const t of [...store().openTabs]) store().closeTab(t.key);
  store().resetWorkflow();
  useWorkflowStore.setState({ openTabs: [], activeTabKey: null });
});
afterEach(cleanup);

describe('link conditions', () => {
  it('reads old and unknown words as the plain link', () => {
    for (const old of [undefined, null, '', 'completion', 'success', 'other']) expect(linkCondition(old)).toBe('success');
    expect(linkCondition('Failure')).toBe('failure');
  });

  it('goes On Success, On Failure, Always and round again', () => {
    expect(nextLinkCondition('completion')).toBe('failure');
    expect(nextLinkCondition('failure')).toBe('always');
    expect(nextLinkCondition('always')).toBe('success');
  });

  it('saves a condition only when someone chose one', () => {
    open('completion');
    expect(savedLink()).toEqual(pipeline().connections[0]);
    open('failure');
    expect(savedLink().condition).toBe('failure');
  });

  it('keeps the ports when a link is copied or exported', () => {
    expect(edgeToConnection({ source: 'a', target: 'b', sourceHandle: 'true', data: { condition: 'always' } }))
      .toEqual({ from_step: 'a', to_step: 'b', from_port: 'true', to_port: 'input', condition: 'always' });
  });

  it('marks the pipeline unsaved when a condition changes, and undo takes it back', () => {
    open();
    useWorkflowStore.setState({ isDirty: false });
    store().cycleEdgeCondition(store().edges[0].id);
    expect(store().isDirty).toBe(true);
    expect(savedLink().condition).toBe('failure');
    expect((store().edges[0].style as any).stroke).toBe('#ef4444');
    store().undo();
    expect(savedLink()).not.toHaveProperty('condition');
  });

  it('starts a new link as On Success, also after a branching step', () => {
    open();
    useWorkflowStore.setState({ edges: [] });
    store().onConnect({ source: 'a', target: 'b', sourceHandle: null, targetHandle: null });
    expect(savedLink()).not.toHaveProperty('condition');
  });

  it('shows the label on the canvas, and a click changes what is saved', () => {
    open('failure');
    const { id, data } = store().edges[0];
    const place: any = { sourceX: 0, sourceY: 0, targetX: 100, targetY: 0, sourcePosition: 'right', targetPosition: 'left' };
    render(<CustomEdge id={id} source="a" target="b" data={data} {...place} />);
    fireEvent.click(screen.getByText('On Failure'));
    expect(savedLink().condition).toBe('always');
  });

  it('shows no row count on an On Failure link when the step worked', () => {
    open('failure');
    const ran = { status: 'success', row_count: 7, columns: [], schema_info: [] } as any;
    useWorkflowStore.setState({ stepResults: { a: ran } });
    const place: any = { sourceX: 0, sourceY: 0, targetX: 100, targetY: 0, sourcePosition: 'right', targetPosition: 'left' };
    const { rerender } = render(<CustomEdge id="e" source="a" target="b" data={{ condition: 'success' }} {...place} />);
    expect(screen.getByText('7 rows')).toBeTruthy();
    rerender(<CustomEdge id="e" source="a" target="b" data={{ condition: 'failure' }} {...place} />);
    expect(screen.queryByText('7 rows')).toBeNull();
  });
  it('shows a changed condition when two versions are compared', () => {
    expect(diffVersions(pipeline('completion'), pipeline()).linksChanged).toBe(false);
    const diff = diffVersions(pipeline(), pipeline('failure'));
    expect(diff.linksChanged).toBe(true);
    expect(diff.links.map((l) => [l.kind, l.condition])).toEqual([['added', 'failure'], ['removed', 'success']]);
  });
});
