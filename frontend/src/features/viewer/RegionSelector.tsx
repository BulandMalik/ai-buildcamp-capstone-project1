import { useRef, useState, type PointerEvent } from "react";
import type { BBox } from "../../shared/types";
import { bboxFromPoints, bboxToPercentStyle, hasMinRegionArea, type Point } from "./geometry";
import type { RegionCandidate } from "./api";

type Props = {
  /** Detected figure/table boxes on this page: one click selects one. */
  candidates: RegionCandidate[];
  /** The selected box on this page, drawn as an outline. */
  selected: BBox | null;
  /** A drag or a click on a detected box picked this region. */
  onSelect: (bbox: BBox, label?: string) => void;
};

const KIND_LABELS: Record<RegionCandidate["kind"], string> = { figure: "Figure", table: "Table" };

/** Diagram mode: drag a rectangle over the page, or click a detected figure or table. Place
 * inside the page wrapper: the layer fills it exactly, so pointer positions normalize to the page. */
export function RegionSelector({ candidates, selected, onSelect }: Props) {
  const layer = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<{ start: Point; now: Point } | null>(null);
  // A drag that began on a detected box also ends in a click on it: that click is not a pick.
  const justDragged = useRef(false);

  function point(event: PointerEvent): Point {
    const rect = layer.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return { x: 0, y: 0 };
    return { x: (event.clientX - rect.left) / rect.width, y: (event.clientY - rect.top) / rect.height };
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    // Capture only on the bare page, so a click on a detected box still reaches that box.
    if (event.target === event.currentTarget) event.currentTarget.setPointerCapture?.(event.pointerId);
    const start = point(event);
    setDrag({ start, now: start });
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    if (!drag) return;
    // The button was released outside the page: that drag is over.
    if (event.buttons === 0) setDrag(null);
    else setDrag({ ...drag, now: point(event) });
  }

  function finish(event: PointerEvent<HTMLDivElement>) {
    if (!drag) return;
    const bbox = bboxFromPoints(drag.start, point(event));
    setDrag(null);
    if (!hasMinRegionArea(bbox)) return; // a plain click is not a region
    justDragged.current = true;
    setTimeout(() => (justDragged.current = false), 0);
    onSelect(bbox);
  }

  const draft = drag ? bboxFromPoints(drag.start, drag.now) : null;
  return (
    <div
      ref={layer}
      className="region-layer"
      data-testid="region-layer"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={finish}
      onPointerCancel={() => setDrag(null)}
    >
      {candidates.map((c, i) => (
        <button
          key={`${c.id}-${i}`}
          type="button"
          className="region-snap"
          style={bboxToPercentStyle(c.bbox)}
          aria-label={`Select ${KIND_LABELS[c.kind].toLowerCase()}`}
          title={`Select this ${c.kind}`}
          onClick={() => {
            if (!justDragged.current) onSelect(c.bbox, KIND_LABELS[c.kind]);
          }}
        />
      ))}
      {selected && <div className="region-selected" data-testid="region-selected" style={bboxToPercentStyle(selected)} />}
      {draft && <div className="region-draft" style={bboxToPercentStyle(draft)} />}
    </div>
  );
}
