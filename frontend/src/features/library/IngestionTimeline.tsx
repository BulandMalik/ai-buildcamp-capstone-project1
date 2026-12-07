import type { DocumentDto } from "./api";
import { timeline } from "./stages";

const MARK = { done: "✓", active: "…", pending: "○", failed: "✗" } as const;

/** The stages of one document with their state; the state is text, not only colour. */
export function IngestionTimeline({ doc }: { doc: DocumentDto }) {
  return (
    <ol className="timeline" aria-label="Ingestion stages">
      {timeline(doc).map((item) => (
        <li key={item.stage} className={`stage stage-${item.state}`} data-state={item.state}>
          <span aria-hidden="true">{MARK[item.state]}</span> {item.label}
          {item.detail && <span className="stage-detail"> {item.detail}</span>}
          <span className="visually-hidden"> ({item.state})</span>
        </li>
      ))}
    </ol>
  );
}
