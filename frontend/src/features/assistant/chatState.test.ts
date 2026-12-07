import { expect, test } from "vitest";
import type { FinalAnswer } from "./api";
import { STREAM_ENDED, chatReducer, historyOf, initialChat, type ChatState } from "./chatState";

const answer = (text: string, kind: FinalAnswer["kind"] = "cited"): FinalAnswer => ({ kind, text, citations: [], sources: [] });
const run = (actions: Parameters<typeof chatReducer>[1][], from: ChatState = initialChat) =>
  actions.reduce(chatReducer, from);

test("a question streams steps and tokens, then the final replaces the draft", () => {
  const mid = run([{ type: "ask", question: "Vdd?" }, { type: "step", step: "Searching" }, { type: "token", text: "It is " }, { type: "token", text: "1.8 V" }]);
  expect(mid.streaming).toBe(true);
  expect(mid.turns[0]).toMatchObject({ question: "Vdd?", steps: ["Searching"], draft: "It is 1.8 V", final: null });
  const done = run([{ type: "final", answer: answer("Vdd is 1.8 V [1].") }], mid);
  expect(done.streaming).toBe(false);
  expect(done.turns[0].draft).toBe("Vdd is 1.8 V [1].");
  expect(done.turns[0].final?.text).toBe("Vdd is 1.8 V [1].");
});

test("an error event ends the question with its message and ref", () => {
  const state = run([{ type: "ask", question: "q" }, { type: "token", text: "par" }, { type: "fail", message: "unavailable", appTid: "a".repeat(32) }]);
  expect(state.streaming).toBe(false);
  expect(state.turns[0].error).toEqual({ message: "unavailable", appTid: "a".repeat(32) });
});

test("a stream that ends without final or error becomes an error", () => {
  const state = run([{ type: "ask", question: "q" }, { type: "token", text: "par" }, { type: "end", appTid: "b".repeat(32) }]);
  expect(state.turns[0].error).toEqual({ message: STREAM_ENDED, appTid: "b".repeat(32) });
  expect(state.streaming).toBe(false);
});

test("ending after a final or an error changes nothing", () => {
  const finalState = run([{ type: "ask", question: "q" }, { type: "final", answer: answer("a") }, { type: "end" }]);
  expect(finalState.turns[0].error).toBeNull();
  const failed = run([{ type: "ask", question: "q" }, { type: "fail", message: "x" }, { type: "end" }]);
  expect(failed.turns[0].error?.message).toBe("x");
});

test("tokens after the final answer are ignored", () => {
  const state = run([{ type: "ask", question: "q" }, { type: "final", answer: answer("done") }, { type: "token", text: "late" }]);
  expect(state.turns[0].draft).toBe("done");
});

test("history holds only answered questions, in order, within the backend limits", () => {
  const state = run([
    { type: "ask", question: "one" },
    { type: "final", answer: answer("first") },
    { type: "ask", question: "two" },
    { type: "fail", message: "x" },
    { type: "ask", question: "three" },
    { type: "final", answer: answer("x".repeat(5000)) },
  ]);
  const history = historyOf(state.turns);
  expect(history.map((h) => h.role)).toEqual(["user", "assistant", "user", "assistant"]);
  expect(history[0].content).toBe("one");
  expect(history[3].content).toHaveLength(4000);
});

test("history is capped at the newest 20 messages", () => {
  const actions = Array.from({ length: 15 }, (_, i) => [
    { type: "ask" as const, question: `q${i}` },
    { type: "final" as const, answer: answer(`a${i}`) },
  ]).flat();
  const history = historyOf(run(actions).turns);
  expect(history).toHaveLength(20);
  expect(history[0].content).toBe("q5");
  expect(history[19].content).toBe("a14");
});

test("a question asked with a region keeps where it was asked, one asked without keeps none", () => {
  const region = { documentId: "doc-a", page: 3, bbox: [0.1, 0.1, 0.5, 0.5] as [number, number, number, number], label: "Figure" };
  const state = run([
    { type: "ask", question: "which pin is CLK?", region },
    { type: "final", answer: answer("Pin 6 [1].") },
    { type: "ask", question: "and VDD?" },
  ]);
  expect(state.turns[0].region).toEqual({ documentId: "doc-a", page: 3, label: "Figure" });
  expect(state.turns[1].region).toBeNull();
});
