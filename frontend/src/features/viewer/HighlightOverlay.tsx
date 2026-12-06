import type { BBox } from "../../shared/types";
import { bboxToPercentStyle } from "./geometry";

/** Boxes over the cited text. Place inside the page wrapper: it fills it exactly. */
export function HighlightOverlay({ bboxes }: { bboxes: BBox[] }) {
  return (
    <div className="highlight-layer" aria-hidden="true">
      {bboxes.map((box, i) => (
        <div key={i} className="highlight" data-highlight style={bboxToPercentStyle(box)} />
      ))}
    </div>
  );
}
