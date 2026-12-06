import { expect, test } from "vitest";
import type { DocumentDto } from "./api";
import { timeline } from "./stages";

type Doc = Pick<DocumentDto, "status" | "stage" | "failed_stage" | "progress">;
const doc = (over: Partial<Doc>): Doc => ({
  status: "queued",
  stage: "queued",
  failed_stage: null,
  progress: null,
  ...over,
});
const states = (d: Doc) => timeline(d).map((i) => `${i.stage}:${i.state}`);

test("successive polls walk the timeline from queued to ready", () => {
  expect(states(doc({}))).toEqual([
    "queued:active", "parsing:pending", "chunking:pending", "embedding:pending", "storing:pending", "ready:pending",
  ]);
  const parsing = doc({ status: "parsing", stage: "parsing", progress: { pages_done: 3, pages_total: 16 } });
  expect(states(parsing)).toEqual([
    "queued:done", "parsing:active", "chunking:pending", "embedding:pending", "storing:pending", "ready:pending",
  ]);
  expect(timeline(parsing)[1].detail).toBe("3/16 pages");
  expect(states(doc({ status: "indexing", stage: "chunking" }))).toEqual([
    "queued:done", "parsing:done", "chunking:active", "embedding:pending", "storing:pending", "ready:pending",
  ]);
  expect(states(doc({ status: "indexing", stage: "embedding" })).slice(0, 4)).toEqual([
    "queued:done", "parsing:done", "chunking:done", "embedding:active",
  ]);
  expect(states(doc({ status: "indexing", stage: "storing" })).slice(3)).toEqual([
    "embedding:done", "storing:active", "ready:pending",
  ]);
  expect(states(doc({ status: "ready", stage: "ready" })).every((s) => s.endsWith(":done"))).toBe(true);
});

test("an indexing document that has not reported a step is about to chunk", () => {
  expect(states(doc({ status: "indexing", stage: "indexing" }))[2]).toBe("chunking:active");
});

test("a document that failed at embedding shows earlier stages done and later ones pending", () => {
  expect(states(doc({ status: "failed", stage: "failed", failed_stage: "embedding" }))).toEqual([
    "queued:done", "parsing:done", "chunking:done", "embedding:failed", "storing:pending", "ready:pending",
  ]);
});

test("a failure without a known stage marks nothing as failed", () => {
  expect(states(doc({ status: "failed", stage: "failed", failed_stage: null })).every((s) => s.endsWith(":pending"))).toBe(true);
});

test("page progress is only shown while parsing", () => {
  const items = timeline(doc({ status: "indexing", stage: "chunking", progress: { pages_done: 1, pages_total: 2 } }));
  expect(items.every((i) => i.detail === undefined)).toBe(true);
});
