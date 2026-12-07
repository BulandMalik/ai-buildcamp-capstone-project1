import { useEventBus } from "../../shared/events";
import type { Citation } from "./api";

type Props = {
  citation: Citation;
  title: string;
  /** "marker" is the inline [n]; "full" shows the document title and page. */
  variant: "marker" | "full";
};

/** Click to open the cited page with the source boxes highlighted in the viewer. */
export function CitationChip({ citation, title, variant }: Props) {
  const bus = useEventBus();
  const approximate = citation.source === "vision_model";
  const open = () =>
    bus.emit("citation:open", {
      documentId: citation.document_id,
      page: citation.page,
      bboxes: citation.bboxes,
      source: citation.source,
    });
  const label = `Citation ${citation.marker}: ${title}, page ${citation.page}${approximate ? " (approximate)" : ""}`;
  if (variant === "marker") {
    return (
      <button type="button" className="chip chip-marker" aria-label={label} title={label} onClick={open}>
        [{citation.marker}]
      </button>
    );
  }
  return (
    <button type="button" className={`chip${approximate ? " chip-approximate" : ""}`} title={citation.snippet} onClick={open}>
      [{citation.marker}] {title} · p.{citation.page}
      {approximate && <span className="chip-note"> approximate</span>}
    </button>
  );
}
