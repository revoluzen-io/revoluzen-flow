/**
 * When a link lets the next step run. The rules a run follows are in
 * backend/revoluzen_flow/engine/link_conditions.py.
 *
 * Every link is "On Success" until someone changes it. Older pipelines, files
 * and templates hold the word "completion" on every link: nobody chose it and
 * runs never read it, so it means the plain link too.
 */
export type LinkCondition = 'success' | 'failure' | 'always';

interface LinkStyle {
  label: string;
  /** What a run does, for tooltips. */
  hint: string;
  color: string;
  bg: string;
  text: string;
  border: string;
}

export const LINK_CONDITIONS: LinkCondition[] = ['success', 'failure', 'always'];

export const LINK_STYLES: Record<LinkCondition, LinkStyle> = {
  success: {
    label: 'On Success', hint: 'The next step runs when this step works.',
    color: '#6366f1', bg: 'bg-indigo-50', text: 'text-indigo-600', border: 'border-indigo-200',
  },
  failure: {
    label: 'On Failure', hint: 'The next step runs only when this step fails. It gets one row with the error.',
    color: '#ef4444', bg: 'bg-red-50', text: 'text-red-600', border: 'border-red-200',
  },
  always: {
    label: 'Always', hint: 'The next step runs either way. It gets the rows, or one row with the error.',
    color: '#0d9488', bg: 'bg-teal-50', text: 'text-teal-700', border: 'border-teal-200',
  },
};

export function linkCondition(value: unknown): LinkCondition {
  const text = String(value ?? '').trim().toLowerCase();
  return text === 'failure' || text === 'always' ? text : 'success';
}

export function nextLinkCondition(value: unknown): LinkCondition {
  return LINK_CONDITIONS[(LINK_CONDITIONS.indexOf(linkCondition(value)) + 1) % LINK_CONDITIONS.length];
}

/** The part of a saved link that holds the condition. Nothing for the plain
 *  link, so a pipeline without conditions is saved exactly as before. */
export function conditionField(value: unknown): { condition?: LinkCondition } {
  const condition = linkCondition(value);
  return condition === 'success' ? {} : { condition };
}

/** A link on the canvas, as it is saved, copied and exported. */
export function edgeToConnection(edge: {
  source: string; target: string; sourceHandle?: string | null; targetHandle?: string | null; data?: any;
}) {
  return {
    from_step: edge.source,
    to_step: edge.target,
    // Preserve branch/multi-output handles (true/false, reject, duplicate,
    // named router outputs) so they survive save -> IR -> run. Without this,
    // a branch edge collapses to the default port and the downstream node
    // receives the unfiltered relation. (Backend StepConnection defaults
    // these to output/input.)
    from_port: edge.sourceHandle || 'output',
    to_port: edge.targetHandle || 'input',
    ...conditionField(edge.data?.condition),
    // The table name a SQL step reads this input under. Left out when unset.
    ...(edge.data?.alias ? { alias: edge.data.alias as string } : {}),
  };
}
