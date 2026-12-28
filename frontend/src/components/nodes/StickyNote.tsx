import { memo, useEffect, useRef } from 'react';
import { NodeResizer, NodeToolbar, Position, type NodeProps } from '@xyflow/react';
import { useWorkflowStore } from '../../stores/workflowStore';
import { AREA_MIN_HEIGHT, AREA_MIN_WIDTH, NOTE_TEXT_LENGTH, type AreaNodeType } from '../../utils/canvasAreas';

/**
 * A sticky note on the canvas: a text with a colour. It is kept apart from the
 * steps (utils/canvasAreas.ts), so a run does not read it. Drag it to move it,
 * click it to select it, double-click it to write.
 */

const COLORS = [
  { id: 'yellow', label: 'Yellow', bg: 'bg-amber-100', border: 'border-amber-300', text: 'text-amber-900', hex: '#fef3c7' },
  { id: 'blue', label: 'Blue', bg: 'bg-blue-100', border: 'border-blue-300', text: 'text-blue-900', hex: '#dbeafe' },
  { id: 'green', label: 'Green', bg: 'bg-emerald-100', border: 'border-emerald-300', text: 'text-emerald-900', hex: '#d1fae5' },
  { id: 'pink', label: 'Pink', bg: 'bg-pink-100', border: 'border-pink-300', text: 'text-pink-900', hex: '#fce7f3' },
  { id: 'purple', label: 'Purple', bg: 'bg-violet-100', border: 'border-violet-300', text: 'text-violet-900', hex: '#ede9fe' },
];

function StickyNote({ data }: NodeProps<AreaNodeType>) {
  const { area: note, locked, selected } = data;
  const editing = useWorkflowStore((s) => !locked && s.namingAreaId === note.id);
  const setNamingArea = useWorkflowStore((s) => s.setNamingArea);
  const updateArea = useWorkflowStore((s) => s.updateArea);
  const deleteArea = useWorkflowStore((s) => s.deleteArea);
  const pushUndoState = useWorkflowStore((s) => s.pushUndoState);
  const color = COLORS.find((c) => c.id === note.color) || COLORS[0];
  const text = note.text || '';

  const input = useRef<HTMLTextAreaElement>(null);
  // One Undo step for everything typed in one go. The first text of a new note
  // belongs to adding it.
  const undoSaved = useRef(false);
  useEffect(() => {
    if (!editing) return;
    undoSaved.current = !text;
    // After the click that opened it has put the focus elsewhere.
    const t = setTimeout(() => { input.current?.focus({ preventScroll: true }); input.current?.select(); }, 0);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing]);

  return (
    <div
      className={`w-full h-full rounded-lg border-2 shadow-md ${color.bg} ${color.border} ${selected ? 'shadow-lg ring-2 ring-amber-300/50' : ''}`}
      data-testid="sticky-note"
    >
      {selected && (
        <NodeResizer
          minWidth={AREA_MIN_WIDTH}
          minHeight={AREA_MIN_HEIGHT}
          onResizeStart={pushUndoState}
          lineClassName="!border-amber-400"
          handleClassName="!w-2.5 !h-2.5 !bg-amber-400 !border-amber-500"
        />
      )}
      {editing ? (
        <textarea
          ref={input}
          value={text}
          maxLength={NOTE_TEXT_LENGTH}
          aria-label="Note"
          placeholder="Type your note..."
          // Kept as it is typed, so a save in the middle has the text too.
          onChange={(e) => {
            if (!undoSaved.current) { pushUndoState(); undoSaved.current = true; }
            updateArea(note.id, { text: e.target.value });
          }}
          onBlur={() => { if (useWorkflowStore.getState().namingAreaId === note.id) setNamingArea(null); }}
          onKeyDown={(e) => {
            if (e.key !== 'Escape') return;
            e.stopPropagation();
            setNamingArea(null);
          }}
          // The note's own frame shows that it is being written.
          style={{ outline: 'none' }}
          className={`sticky-note-text nodrag nowheel block w-full h-full bg-transparent resize-none p-3 text-xs leading-relaxed font-medium ${color.text}`}
        />
      ) : (
        <div
          className={`sticky-note-text w-full h-full p-3 text-xs leading-relaxed font-medium whitespace-pre-wrap break-words overflow-auto ${color.text} ${locked ? '' : 'cursor-move'}`}
          title={locked ? undefined : 'Drag to move. Click to change its size or colour. Double-click to write.'}
        >
          {text || <span className="opacity-60 italic">{locked ? 'Empty note' : 'Double-click to write...'}</span>}
        </div>
      )}
      {selected && !editing && (
        <NodeToolbar
          isVisible
          position={Position.Top}
          align="start"
          offset={8}
          className="nodrag nopan flex items-center gap-1 bg-white rounded-lg shadow-sm border border-slate-200 px-1.5 py-1"
          onClick={(e) => e.stopPropagation()}
          onDoubleClick={(e) => e.stopPropagation()}
        >
          {COLORS.map((c) => (
            <button
              key={c.id}
              type="button"
              title={c.label}
              aria-label={`${c.label} note`}
              aria-pressed={c.id === color.id}
              onClick={() => {
                if (c.id === note.color) return;
                pushUndoState();
                updateArea(note.id, { color: c.id });
              }}
              className={`w-4 h-4 rounded-full border-2 ${c.id === color.id ? 'border-slate-600' : 'border-slate-300 hover:border-slate-400'}`}
              style={{ background: c.hex }}
            />
          ))}
          <span className="w-px h-4 bg-slate-200 mx-0.5" />
          <button
            type="button"
            title="Remove this note"
            aria-label="Remove note"
            onClick={() => deleteArea(note.id)}
            className="w-5 h-5 rounded flex items-center justify-center text-slate-500 hover:text-red-600 hover:bg-red-50"
          >
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="3 6 5 6 21 6" />
              <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
              <path d="M10 11v6M14 11v6M9 6V4h6v2" />
            </svg>
          </button>
        </NodeToolbar>
      )}
    </div>
  );
}

export default memo(StickyNote);
