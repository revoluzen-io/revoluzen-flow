/**
 * Building and changing a pipeline from the chat, for the editor's chat and the
 * chat on every other page. The server drafts; nothing is saved until the
 * person applies the draft.
 */
import { api } from '../api/client';
import type { ClarificationPayload, ClarifyChoices } from '../components/agent/ClarifyCard';

export interface ChatDraft {
  workflow: any;
  status: 'pending' | 'applied' | 'discarded' | 'replaced';
  /** Set for a change to the pipeline on the canvas: what the canvas held when
   *  the change was asked for. Applying it later must not undo other work. */
  canvas?: string;
}

export interface PlannerTurn {
  role: 'user' | 'assistant';
  content: string;
  clarification?: ClarificationPayload;
  draft?: ChatDraft;
}

export interface PlannerReply {
  reply: string;
  clarification?: ClarificationPayload;
  workflow?: any;
  /** The reply is about changing the pipeline that was sent. */
  edit?: boolean;
  aiPowered: boolean;
}

/** An answer to a clarify card belongs to the planner whatever it reads like.
 *  A real question typed while a card is showing goes the normal way. */
export function answersClarifyCard(previous: PlannerTurn | undefined, text: string, choices?: ClarifyChoices): boolean {
  return !!choices || (!!previous?.clarification && !/^(what|how|why|when|where|who)\b|\?$/i.test(text.trim()));
}

/** The draft being discussed: still waiting for a decision, and recent. After a
 *  few more messages "add a filter" is about the open pipeline again. */
export function pendingDraftIndex(turns: Array<{ draft?: ChatDraft }>): number {
  for (let i = turns.length - 1; i >= Math.max(0, turns.length - 5); i--) {
    if (turns[i].draft) return turns[i].draft!.status === 'pending' ? i : -1;
  }
  return -1;
}

/** Ask the planner. `turns` ends with the person's message. */
export async function askPlanner(
  turns: PlannerTurn[],
  opts: { choices?: ClarifyChoices; pipeline?: { name?: string; steps: any[]; connections?: any[] } } = {},
): Promise<PlannerReply> {
  const payload: Array<Record<string, unknown> & { role: string; content: string }> = turns.map(
    ({ role, content }) => ({ role, content }),
  );
  const last = payload[payload.length - 1];
  if (opts.choices) last.choices = opts.choices;
  if (opts.pipeline?.steps.length) {
    const { name, steps, connections } = opts.pipeline;
    last.pipeline = { name: name || '', steps, connections: connections || [] };
  }
  const response = await api.chat(payload, { preview: true });
  return {
    reply: response.reply,
    ...(Array.isArray(response.clarification?.questions) ? { clarification: response.clarification } : {}),
    ...(response.workflow ? { workflow: response.workflow } : {}),
    edit: !!response.edit,
    aiPowered: !!response.ai_powered,
  };
}
