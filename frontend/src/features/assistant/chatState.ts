// The chat as a reducer: easy to test without a stream or a component.
import type { SelectedRegion } from "../../shared/types";
import type { ChatTurn, FinalAnswer } from "./api";

/** The region a question was sent with (diagram mode); the box itself is not kept. */
export type TurnRegion = { documentId: string; page: number; label?: string };

export type Turn = {
  id: number;
  question: string;
  /** Set when the question was sent in diagram mode with a selected region. */
  region: TurnRegion | null;
  steps: string[];
  /** Tokens received so far; replaced by `final.text` when the final answer arrives. */
  draft: string;
  final: FinalAnswer | null;
  error: { message: string; appTid?: string } | null;
};

export type ChatState = { turns: Turn[]; streaming: boolean; nextId: number };

export type Action =
  | { type: "ask"; question: string; region?: SelectedRegion | null }
  | { type: "step"; step: string }
  | { type: "token"; text: string }
  | { type: "final"; answer: FinalAnswer }
  | { type: "fail"; message: string; appTid?: string }
  | { type: "end"; appTid?: string };

export const initialChat: ChatState = { turns: [], streaming: false, nextId: 1 };

/** The stream closed without a final answer or an error event. */
export const STREAM_ENDED = "The answer stream ended before the answer was complete.";

function updateLast(state: ChatState, change: (turn: Turn) => Turn): ChatState {
  if (state.turns.length === 0) return state;
  const turns = state.turns.slice();
  turns[turns.length - 1] = change(turns[turns.length - 1]);
  return { ...state, turns };
}

export function chatReducer(state: ChatState, action: Action): ChatState {
  switch (action.type) {
    case "ask":
      return {
        turns: [
          ...state.turns,
          {
            id: state.nextId,
            question: action.question,
            region: action.region
              ? { documentId: action.region.documentId, page: action.region.page, label: action.region.label }
              : null,
            steps: [],
            draft: "",
            final: null,
            error: null,
          },
        ],
        streaming: true,
        nextId: state.nextId + 1,
      };
    case "step":
      return updateLast(state, (t) => ({ ...t, steps: [...t.steps, action.step] }));
    case "token":
      return updateLast(state, (t) => (t.final ? t : { ...t, draft: t.draft + action.text }));
    case "final":
      return { ...updateLast(state, (t) => ({ ...t, final: action.answer, draft: action.answer.text })), streaming: false };
    case "fail":
      return {
        ...updateLast(state, (t) => (t.final ? t : { ...t, error: { message: action.message, appTid: action.appTid } })),
        streaming: false,
      };
    case "end": {
      if (!state.streaming) return state;
      return {
        ...updateLast(state, (t) =>
          t.final || t.error ? t : { ...t, error: { message: STREAM_ENDED, appTid: action.appTid } },
        ),
        streaming: false,
      };
    }
  }
}

const MAX_HISTORY = 20; // POST /api/chat accepts at most 20 turns of 4000 characters
const MAX_CONTENT = 4000;

/** The finished question/answer pairs, newest last, within the backend's limits. */
export function historyOf(turns: Turn[]): ChatTurn[] {
  const history: ChatTurn[] = [];
  for (const turn of turns) {
    const answer = turn.final?.text.trim();
    if (!answer) continue; // an unanswered or failed question is not context
    history.push({ role: "user", content: turn.question.slice(0, MAX_CONTENT) });
    history.push({ role: "assistant", content: answer.slice(0, MAX_CONTENT) });
  }
  return history.slice(-MAX_HISTORY);
}
