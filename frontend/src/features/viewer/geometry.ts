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
