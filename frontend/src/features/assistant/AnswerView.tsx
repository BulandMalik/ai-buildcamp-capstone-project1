import { Fragment } from "react";
import { ErrorText } from "../../shared/ui/ErrorText";
import type { AnswerKind, Citation } from "./api";
import type { Turn } from "./chatState";
import { CitationChip } from "./CitationChip";

export const KIND_LABELS: Record<AnswerKind, string> = {
  cited: "From your datasheets",
  general: "General knowledge",
  library: "About your library",
  not_found: "Not found",
  refused: "Out of scope",
};

// Text and [n] markers; a marker without a matching citation stays plain text.
function WithMarkers({ text, citations, titleOf }: { text: string; citations: Citation[]; titleOf: (id: string) => string }) {
  return (
    <>
      {text.split(/(\[\d+\])/).map((part, i) => {
        const marker = /^\[(\d+)\]$/.exec(part);
        const citation = marker ? citations.find((c) => c.marker === Number(marker[1])) : undefined;
        return citation ? (
          <CitationChip key={i} citation={citation} title={titleOf(citation.document_id)} variant="marker" />
        ) : (
          <Fragment key={i}>{part}</Fragment>
        );
      })}
    </>
  );
}

/** One question and its answer. Answer text is always rendered as text, never as HTML. */
export function AnswerView({ turn, titles }: { turn: Turn; titles: ReadonlyMap<string, string> }) {
  const titleOf = (id: string) => titles.get(id) ?? "Document";
  const { final } = turn;
  const waiting = !final && !turn.error;
  return (
    <article className="turn">
      <p className="question">
        {turn.question}
        {turn.region && (
          <span className="turn-region" title={`Asked about a selected region of ${titleOf(turn.region.documentId)}`}>
            Diagram region · p.{turn.region.page}
          </span>
        )}
      </p>
      {waiting && turn.steps.length > 0 && (
        <ol className="steps" aria-label="Progress">
          {turn.steps.map((step, i) => (
            <li key={i} className={i === turn.steps.length - 1 ? "step-current" : undefined}>
              {step}
            </li>
          ))}
        </ol>
      )}
      {waiting && turn.draft && <p className="answer answer-draft">{turn.draft}</p>}
      {waiting && !turn.draft && <p className="hint" role="status">Working on it…</p>}
      {final && (
        <div className={`answer answer-${final.kind}`} data-kind={final.kind}>
          <span className="answer-label">{KIND_LABELS[final.kind]}</span>
          <p className="answer-text">
            <WithMarkers text={final.text} citations={final.kind === "refused" ? [] : final.citations} titleOf={titleOf} />
          </p>
          {final.kind !== "refused" && final.citations.length > 0 && (
            <div className="citations" aria-label="Sources">
              {final.citations.map((c) => (
                <CitationChip key={`${c.marker}-${c.page}`} citation={c} title={titleOf(c.document_id)} variant="full" />
              ))}
            </div>
          )}
        </div>
      )}
      {turn.error && <ErrorText message={turn.error.message} appTid={turn.error.appTid} />}
    </article>
  );
}
