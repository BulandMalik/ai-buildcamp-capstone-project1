// Chat API: POST /api/chat answers as a Server-Sent Events stream
// (step*, token*, then final or error). Goes through apiFetch for the app_tid headers.
import { apiFetch, apiUrl } from "../../shared/api";
import { readSse } from "../../shared/sse";
import type { BBox, ContentSource, SelectedRegion } from "../../shared/types";

export type AnswerKind = "cited" | "general" | "library" | "not_found" | "refused";

export type Citation = {
  marker: number;
  document_id: string;
  page: number;
  bboxes: BBox[];
  source: ContentSource;
  snippet: string;
};

export type FinalAnswer = {
  kind: AnswerKind;
  text: string;
  citations: Citation[];
  sources: { marker: number; document_id: string; pages: number[]; source: ContentSource; section_path: string[] }[];
};

export type ChatEvent =
  | { type: "step"; step: string }
  | { type: "token"; text: string }
  | { type: "final"; answer: FinalAnswer }
  | { type: "error"; message: string };

export type ChatTurn = { role: "user" | "assistant"; content: string };
export type ChatRequest = {
  question: string;
  documentIds: string[];
  history: ChatTurn[];
  /** Diagram mode: the region the question is about (its document is one of `documentIds`). */
  region?: SelectedRegion | null;
};

// The wire format is ours, but a malformed frame must not crash the UI: unknown or broken
// frames are skipped, and a stream without final or error is reported by the caller.
function toEvent(name: string, data: unknown): ChatEvent | null {
  const d = (data ?? {}) as Record<string, unknown>;
  switch (name) {
    case "step":
      return typeof d.step === "string" ? { type: "step", step: d.step } : null;
    case "token":
      return typeof d.text === "string" ? { type: "token", text: d.text } : null;
    case "final":
      return typeof d.text === "string" && typeof d.kind === "string"
        ? { type: "final", answer: { citations: [], sources: [], ...d } as unknown as FinalAnswer }
        : null;
    case "error":
      return { type: "error", message: typeof d.message === "string" ? d.message : "The assistant failed." };
    default:
      return null;
  }
}

/** Sends the question and calls `onEvent` for each frame; resolves when the stream ends. */
export async function streamChat(
  request: ChatRequest,
  onEvent: (event: ChatEvent) => void,
  options: { signal: AbortSignal; appTid: string },
): Promise<void> {
  const res = await apiFetch(apiUrl("/chat"), {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({
      question: request.question,
      document_ids: request.documentIds,
      history: request.history,
      ...(request.region
        ? { region: { document_id: request.region.documentId, page: request.region.page, bbox: request.region.bbox } }
        : {}),
    }),
    signal: options.signal,
    appTid: options.appTid,
  });
  await readSse(res, (name, data) => {
    const event = toEvent(name, data);
    if (event) onEvent(event);
  });
}
