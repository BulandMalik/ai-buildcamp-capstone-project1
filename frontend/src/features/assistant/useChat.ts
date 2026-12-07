import { useCallback, useEffect, useReducer, useRef } from "react";
import { describeError, newAppTid } from "../../shared/api";
import type { SelectedRegion } from "../../shared/types";
import { streamChat } from "./api";
import { chatReducer, historyOf, initialChat } from "./chatState";

/** Streamed questions over the given documents. One question at a time. */
export function useChat() {
  const [state, dispatch] = useReducer(chatReducer, initialChat);
  const turns = useRef(state.turns);
  turns.current = state.turns;
  const streaming = useRef(false);
  const abort = useRef<AbortController | null>(null);

  // Leaving the page cancels a running stream (the server stops generating).
  useEffect(() => () => abort.current?.abort(), []);

  const send = useCallback(async (question: string, documentIds: string[], region: SelectedRegion | null = null) => {
    const text = question.trim();
    if (!text || documentIds.length === 0 || streaming.current) return;
    streaming.current = true;
    const history = historyOf(turns.current);
    const ctrl = new AbortController();
    abort.current = ctrl;
    const appTid = newAppTid();
    dispatch({ type: "ask", question: text, region });
    try {
      await streamChat(
        { question: text, documentIds, history, region },
        (event) => {
          if (event.type === "error") dispatch({ type: "fail", message: event.message, appTid });
          else dispatch(event);
        },
        { signal: ctrl.signal, appTid },
      );
      dispatch({ type: "end", appTid });
    } catch (e) {
      if (!ctrl.signal.aborted) dispatch({ type: "fail", ...describeError(e) });
    } finally {
      streaming.current = false;
    }
  }, []);

  return { turns: state.turns, streaming: state.streaming, send };
}
