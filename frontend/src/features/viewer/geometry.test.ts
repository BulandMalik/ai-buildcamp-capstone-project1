import { expect, test } from "vitest";
import { bboxToPercentStyle } from "./geometry";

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
