import type { BBox } from "../../shared/types";

const clamp = (v: number): number => Math.min(1, Math.max(0, Number.isFinite(v) ? v : 0));

/**
 * A normalized box ([0, 1], top-left origin) as CSS percentages of the page. Percentages
 * follow the page when it is zoomed, so no pixel size is needed and the box cannot drift.
 */
export function bboxToPercentStyle([x0, y0, x1, y1]: BBox): {
  left: string;
  top: string;
  width: string;
  height: string;
} {
  const left = clamp(Math.min(x0, x1));
  const top = clamp(Math.min(y0, y1));
  const right = clamp(Math.max(x0, x1));
  const bottom = clamp(Math.max(y0, y1));
  return {
    left: `${left * 100}%`,
    top: `${top * 100}%`,
    width: `${(right - left) * 100}%`,
    height: `${(bottom - top) * 100}%`,
  };
}

/** Smallest selectable region (share of the page area); the API rejects anything smaller. */
export const MIN_REGION_AREA = 0.0005;

export type Point = { x: number; y: number };

/** The box between two normalized points, in either drag direction, clamped into the page. */
export function bboxFromPoints(a: Point, b: Point): BBox {
  const x0 = clamp(Math.min(a.x, b.x));
  const y0 = clamp(Math.min(a.y, b.y));
  const x1 = clamp(Math.max(a.x, b.x));
  const y1 = clamp(Math.max(a.y, b.y));
  return [x0, y0, x1, y1];
}

/** False for an accidental click or a sliver: such a box is not a region. */
export function hasMinRegionArea([x0, y0, x1, y1]: BBox): boolean {
  return (x1 - x0) * (y1 - y0) >= MIN_REGION_AREA;
}
