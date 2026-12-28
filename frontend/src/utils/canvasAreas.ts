/**
 * Sticky notes on the canvas: a text with a colour, a size and a place.
 *
 * A note is only a drawing. It is saved with the pipeline (`areas` in the
 * pipeline's JSON, backend ir/schema.py CanvasArea) and a run never reads it.
 * Notes are kept apart from the store's `nodes` for that reason: every one of
 * those is a step.
 *
 * Flow Enterprise keeps its named areas in the same list. They are kept here
 * too, so a pipeline can move between the editions, but only notes are drawn.
 */

import type { Node } from '@xyflow/react';

export interface CanvasArea {
  id: string;
  /** Left out for a named area. */
  kind?: 'note';
  name: string;
  /** What a note says. */
  text?: string;
  color: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

interface AreaTone {
  id: string;
  label: string;
  /** The colour as "r, g, b". */
  rgb: string;
}

/** The same colours as AREA_COLORS on the server. */
const AREA_COLORS: AreaTone[] = [
  { id: 'grey', label: 'Grey', rgb: '100, 116, 139' },
  { id: 'blue', label: 'Blue', rgb: '59, 130, 246' },
  { id: 'teal', label: 'Teal', rgb: '20, 184, 166' },
  { id: 'green', label: 'Green', rgb: '34, 197, 94' },
  { id: 'yellow', label: 'Yellow', rgb: '234, 179, 8' },
  { id: 'orange', label: 'Orange', rgb: '249, 115, 22' },
  { id: 'pink', label: 'Pink', rgb: '236, 72, 153' },
  { id: 'purple', label: 'Purple', rgb: '139, 92, 246' },
];

export const areaTone = (color: string): AreaTone => AREA_COLORS.find((c) => c.id === color) || AREA_COLORS[0];

export const AREA_MIN_WIDTH = 120;
export const AREA_MIN_HEIGHT = 80;
export const NOTE_TEXT_LENGTH = 5000;
export const NOTE_SIZE = { width: 180, height: 120 };
const DEFAULT_SIZE = { width: 480, height: 280 };
const STEP_SIZE = 96;

const finite = (value: unknown, otherwise: number): number => (
  typeof value === 'number' && Number.isFinite(value) ? value : otherwise
);

export const isNote = (area: CanvasArea): boolean => area.kind === 'note';

export const newAreaId = (): string => `a${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

/** The notes of a saved pipeline; none for one saved before notes were kept. */
export function areasOf(workflow: any): CanvasArea[] {
  const raw = Array.isArray(workflow?.areas) ? workflow.areas : [];
  const seen = new Set<string>();
  return raw.filter((a: any) => a && typeof a === 'object').map((a: any) => {
    const id = a.id && !seen.has(String(a.id)) ? String(a.id) : newAreaId();
    seen.add(id);
    return {
      id,
      ...(a.kind === 'note' ? { kind: 'note' as const, text: String(a.text ?? '') } : {}),
      name: String(a.name ?? ''),
      color: areaTone(a.color).id,
      x: finite(a.x, 0),
      y: finite(a.y, 0),
      width: Math.max(AREA_MIN_WIDTH, finite(a.width, DEFAULT_SIZE.width)),
      height: Math.max(AREA_MIN_HEIGHT, finite(a.height, DEFAULT_SIZE.height)),
    };
  });
}

type Placed = Pick<Node, 'id' | 'position' | 'measured'>;

/** The step a note stands closest to, from middle to middle. */
function nearestStep(note: CanvasArea, steps: Placed[]): Placed | undefined {
  const far = (n: Placed) => Math.hypot(
    n.position.x + (n.measured?.width ?? STEP_SIZE) / 2 - note.x - note.width / 2,
    n.position.y + (n.measured?.height ?? STEP_SIZE) / 2 - note.y - note.height / 2,
  );
  return steps.reduce<Placed | undefined>((best, n) => (!best || far(n) < far(best) ? n : best), undefined);
}

/** After Auto-Layout moved the steps: each note goes along with the step closest to it. */
export function refitNotes(areas: CanvasArea[], before: Placed[], after: Placed[]): CanvasArea[] {
  const now = new Map(after.map((n) => [n.id, n]));
  return areas.map((area) => {
    const was = isNote(area) ? nearestStep(area, before) : undefined;
    const is = was && now.get(was.id);
    if (!was || !is) return area;
    return { ...area, x: area.x + is.position.x - was.position.x, y: area.y + is.position.y - was.position.y };
  });
}

// ── Notes as React Flow nodes ─────────────────────────────────────────────

const PREFIX = 'area:';
export const isAreaNodeId = (id: string): boolean => id.startsWith(PREFIX);
export const areaIdOf = (nodeId: string): string => nodeId.slice(PREFIX.length);

export type AreaNodeData = {
  area: CanvasArea;
  /** Can only be looked at. */
  locked: boolean;
  selected: boolean;
  [key: string]: unknown;
};
export type AreaNodeType = Node<AreaNodeData, 'stickyNote'>;

/** Notes as nodes. React Flow must not select them itself: a lasso around
 *  steps would pick up the note too. */
export function areaNodes(areas: CanvasArea[], opts: { locked: boolean; selectedId?: string | null }): AreaNodeType[] {
  return areas.filter(isNote).map((area) => ({
    id: `${PREFIX}${area.id}`,
    type: 'stickyNote' as const,
    position: { x: area.x, y: area.y },
    width: area.width,
    height: area.height,
    measured: { width: area.width, height: area.height },
    data: { area, locked: opts.locked, selected: !opts.locked && opts.selectedId === area.id },
    draggable: !opts.locked,
    selectable: false,
    focusable: false,
    connectable: false,
    deletable: false,
    zIndex: 0,
  }));
}
