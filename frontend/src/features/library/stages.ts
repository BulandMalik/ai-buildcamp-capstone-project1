// The ingestion timeline as pure data: given a document, which stage is done, active,
// pending or failed. Phase 2b adds one stage here (and one backend IndexingStep).
import type { DocumentDto } from "./api";

export const STAGES = ["queued", "parsing", "chunking", "embedding", "storing", "ready"] as const;
export type Stage = (typeof STAGES)[number];
export type StageState = "done" | "active" | "pending" | "failed";
export type TimelineItem = { stage: Stage; label: string; state: StageState; detail?: string };

const LABELS: Record<Stage, string> = {
  queued: "Queued",
  parsing: "Parsing",
  chunking: "Chunking",
  embedding: "Embedding",
  storing: "Storing",
  ready: "Ready",
};

// Backend stage values that are not on the timeline map to the nearest step: a document
// that is `indexing` but has not reported its first step is about to chunk.
function indexOfStage(stage: string | null): number {
  if (stage === "indexing") return STAGES.indexOf("chunking");
  return STAGES.indexOf(stage as Stage); // -1 when unknown (for example a failure from an older version)
}

export function timeline(doc: Pick<DocumentDto, "status" | "stage" | "failed_stage" | "progress">): TimelineItem[] {
  const failed = doc.status === "failed";
  const current = failed ? indexOfStage(doc.failed_stage) : indexOfStage(doc.stage);
  return STAGES.map((stage, i): TimelineItem => {
    let state: StageState;
    if (doc.status === "ready") state = "done";
    else if (current === -1) state = "pending";
    else if (i < current) state = "done";
    else if (i === current) state = failed ? "failed" : "active";
    else state = "pending";
    const item: TimelineItem = { stage, label: LABELS[stage], state };
    if (stage === "parsing" && state === "active" && doc.progress) {
      item.detail = `${doc.progress.pages_done}/${doc.progress.pages_total} pages`;
    }
    return item;
  });
}
