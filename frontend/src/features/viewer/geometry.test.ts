import { expect, test } from "vitest";
import { MIN_REGION_AREA, bboxFromPoints, bboxToPercentStyle, hasMinRegionArea } from "./geometry";

test("a normalized box becomes percentages of the page", () => {
  expect(bboxToPercentStyle([0.1, 0.2, 0.6, 0.45])).toEqual({
    left: "10%",
    top: "20%",
    width: "50%",
    height: "25%" ,
  });
});

test("out-of-range, reversed and non-finite values are clamped into the page", () => {
  const style = bboxToPercentStyle([1.2, -0.5, 0.5, Number.NaN]);
  expect(style.left).toBe("50%");
  expect(style.top).toBe("0%");
  expect(style.width).toBe("50%");
  expect(style.height).toBe("0%");
});

test("a drag becomes an ordered box in either direction and is clamped into the page", () => {
  expect(bboxFromPoints({ x: 0.2, y: 0.3 }, { x: 0.6, y: 0.7 })).toEqual([0.2, 0.3, 0.6, 0.7]);
  expect(bboxFromPoints({ x: 0.6, y: 0.7 }, { x: 0.2, y: 0.3 })).toEqual([0.2, 0.3, 0.6, 0.7]);
  expect(bboxFromPoints({ x: -0.2, y: 0.5 }, { x: 1.4, y: 0.9 })).toEqual([0, 0.5, 1, 0.9]);
});

test("a box needs at least 0.05% of the page area, like the API", () => {
  expect(MIN_REGION_AREA).toBe(0.0005);
  expect(hasMinRegionArea([0.1, 0.1, 0.5, 0.5])).toBe(true);
  expect(hasMinRegionArea([0.1, 0.1, 0.1 + 0.025, 0.1 + 0.02])).toBe(true); // exactly 0.0005
  expect(hasMinRegionArea([0.1, 0.1, 0.11, 0.11])).toBe(false); // an accidental click
  expect(hasMinRegionArea([0.1, 0.1, 0.1, 0.9])).toBe(false);
});
