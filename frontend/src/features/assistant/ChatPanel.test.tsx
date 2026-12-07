import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { APP_TID_HEADER } from "../../shared/api";
import { EventBusProvider, createEventBus } from "../../shared/events";
import { frame, jsonResponse, mockFetch, sseResponse } from "../../shared/testing";
import { ChatPanel } from "./ChatPanel";
import { KIND_LABELS } from "./AnswerView";
import type { AnswerKind, FinalAnswer } from "./api";

const REFUSAL =
  "I can only help with semiconductor and electronic-hardware questions, such as part specifications, packages, ordering codes, compliance and design use of the parts in your uploaded datasheets.";
const DOC_A = "11111111-1111-4111-8111-111111111111";

function renderChat(selected = [{ id: DOC_A, title: "ESD5581" }]) {
  const bus = createEventBus();
  if (selected.length > 0) bus.emit("documents:selected", { documents: selected });
  render(
    <EventBusProvider bus={bus}>
      <ChatPanel />
    </EventBusProvider>,
  );
  return bus;
}

function final(over: Partial<FinalAnswer> = {}): FinalAnswer {
  return { kind: "cited", text: "Vdd is 1.8 V [1].", citations: [], sources: [], ...over };
}
const citation = (over = {}) => ({
  marker: 1,
  document_id: DOC_A,
  page: 3,
  bboxes: [[0.1, 0.2, 0.6, 0.45]],
  source: "text_layer",
  snippet: "Vdd 1.8 V",
  ...over,
});

function ask(text = "What is Vdd?") {
  fireEvent.change(screen.getByLabelText("Question"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
}

/** A stream the test feeds by hand, to look at the screen between frames. */
function controlled() {
  const encoder = new TextEncoder();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) });
  return {
    response: new Response(body, { headers: { "Content-Type": "text/event-stream" } }),
    push: (text: string) => act(async () => controller.enqueue(encoder.encode(text))),
    close: () => act(async () => controller.close()),
  };
}

const answerOfKind = (kind: AnswerKind) =>
  waitFor(() => {
    const el = document.querySelector(`.answer[data-kind="${kind}"]`);
    if (!el) throw new Error(`no ${kind} answer yet`);
    return el as HTMLElement;
  });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

test("with no selection the question box is disabled and a hint says why", () => {
  mockFetch(() => sseResponse([]));
  renderChat([]);
  expect((screen.getByLabelText("Question") as HTMLTextAreaElement).disabled).toBe(true);
  expect(screen.getByText(/Select at least one ready document/)).toBeTruthy();
});

test("a blank question is not sent", () => {
  const { calls } = mockFetch(() => sseResponse([]));
  renderChat();
  fireEvent.change(screen.getByLabelText("Question"), { target: { value: "   " } });
  expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.submit(screen.getByLabelText("Question").closest("form")!);
  expect(calls).toHaveLength(0);
});

// ---- AC10: the stream

test("steps show in order, tokens append to the draft, final replaces it, and input is locked meanwhile", async () => {
  const stream = controlled();
  const { calls } = mockFetch(() => stream.response);
  renderChat();
  ask();

  await screen.findByRole("button", { name: "Answering…" });
  expect((screen.getByLabelText("Question") as HTMLTextAreaElement).disabled).toBe(true);
  expect(screen.getByText("What is Vdd?")).toBeTruthy();

  await stream.push(frame("step", { step: "Reading the datasheets" }));
  await stream.push(frame("step", { step: "Checking the sources" }));
  const steps = within(screen.getByRole("list", { name: "Progress" })).getAllByRole("listitem");
  expect(steps.map((li) => li.textContent)).toEqual(["Reading the datasheets", "Checking the sources"]);

  await stream.push(frame("token", { text: "Vdd is " }));
  await stream.push(frame("token", { text: "about 1.8" }));
  expect(screen.getByText("Vdd is about 1.8")).toBeTruthy();

  await stream.push(frame("final", final({ text: "Vdd is 1.8 V.", citations: [] })));
  expect(screen.queryByText("Vdd is about 1.8")).toBeNull();
  expect(screen.getByText("Vdd is 1.8 V.")).toBeTruthy();
  expect(screen.queryByRole("list", { name: "Progress" })).toBeNull();
  await stream.close();

  await waitFor(() => expect((screen.getByLabelText("Question") as HTMLTextAreaElement).disabled).toBe(false));
  const post = calls[0];
  expect(post.method).toBe("POST");
  expect(post.url).toBe("/api/chat");
  expect(post.headers.get("Content-Type")).toBe("application/json");
  expect(post.headers.get(APP_TID_HEADER)).toMatch(/^[0-9a-f]{32}$/);
  expect(post.headers.get("traceparent")).toContain(post.headers.get(APP_TID_HEADER));
  expect(JSON.parse(post.init.body as string)).toEqual({ question: "What is Vdd?", document_ids: [DOC_A], history: [] });
});

test("frames split across chunks still render", async () => {
  mockFetch(() => sseResponse([`event: fin`, `al\ndata: ${JSON.stringify(final({ text: "Split answer." }))}`, "\n\n"]));
  renderChat();
  ask();
  expect(await screen.findByText("Split answer.")).toBeTruthy();
});

test("an error event shows its message with the ref", async () => {
  mockFetch(() => sseResponse([frame("token", { text: "par" }), frame("error", { message: "The assistant could not answer right now." })]));
  renderChat();
  ask();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("The assistant could not answer right now.");
  expect(alert.textContent).toMatch(/ref [0-9a-f]{32}/);
  await waitFor(() => expect((screen.getByLabelText("Question") as HTMLTextAreaElement).disabled).toBe(false));
});

test("a stream that ends without a final answer shows an error", async () => {
  mockFetch(() => sseResponse([frame("step", { step: "Searching" }), frame("token", { text: "half an ans" })]));
  renderChat();
  ask();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("ended before the answer was complete");
  expect(alert.textContent).toMatch(/ref [0-9a-f]{32}/);
});

test("a rejected request (422 before the stream) shows an error with the ref", async () => {
  mockFetch(() => jsonResponse({ detail: [{ msg: "too long" }] }, 422));
  renderChat();
  ask();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("Request failed (status 422)");
  expect(alert.textContent).toMatch(/ref [0-9a-f]{32}/);
});

test("the next question sends the earlier answers as history", async () => {
  const { calls } = mockFetch(() => sseResponse([frame("final", final({ text: "Vdd is 1.8 V." }))]));
  renderChat();
  ask("What is Vdd?");
  await screen.findByText("Vdd is 1.8 V.");
  await waitFor(() => expect((screen.getByLabelText("Question") as HTMLTextAreaElement).disabled).toBe(false));
  ask("And Idd?");
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(JSON.parse(calls[1].init.body as string).history).toEqual([
    { role: "user", content: "What is Vdd?" },
    { role: "assistant", content: "Vdd is 1.8 V." },
  ]);
});

test("leaving the page aborts a running stream", async () => {
  const stream = controlled();
  const { calls } = mockFetch(() => stream.response);
  renderChat();
  ask();
  await screen.findByRole("button", { name: "Answering…" });
  cleanup();
  expect((calls[0].init.signal as AbortSignal).aborted).toBe(true);
});

// ---- AC11 and AC12: kinds

test.each<[AnswerKind, string]>([
  ["cited", "Vdd is 1.8 V."],
  ["general", "General knowledge (not from your datasheets): LDOs drop out."],
  ["library", "You have 1 document."],
  ["not_found", "I couldn't find this in the selected datasheets."],
  ["refused", REFUSAL],
])("a %s answer has its own class and a visible label", async (kind, text) => {
  mockFetch(() => sseResponse([frame("final", final({ kind, text }))]));
  renderChat();
  ask();
  const answer = await answerOfKind(kind);
  expect(answer.classList.contains(`answer-${kind}`)).toBe(true);
  expect(within(answer).getByText(KIND_LABELS[kind])).toBeTruthy();
  expect(answer.textContent).toContain(text);
});

test("the five kinds have five different labels", () => {
  expect(new Set(Object.values(KIND_LABELS)).size).toBe(5);
});

test("a refusal shows the scope message with the Out of scope label and no citation chips", async () => {
  mockFetch(() => sseResponse([frame("final", final({ kind: "refused", text: REFUSAL, citations: [citation() as never] }))]));
  renderChat();
  ask("What is the best pizza?");
  const answer = await answerOfKind("refused");
  expect(within(answer).getByText("Out of scope")).toBeTruthy();
  expect(answer.textContent).toContain(REFUSAL);
  expect(screen.queryByRole("button", { name: /Citation/ })).toBeNull();
  expect(document.querySelectorAll(".chip")).toHaveLength(0);
});

// ---- AC13: chips

test("citation chips show the document title and page, and [n] markers are clickable", async () => {
  mockFetch(() =>
    sseResponse([
      frame("final", final({ text: "Vdd is 1.8 V [1] and 3.3 V [2]. Unknown [9].", citations: [citation(), citation({ marker: 2, page: 5, bboxes: [[0, 0, 1, 1]] })] as never })),
    ]),
  );
  const bus = renderChat();
  const opened = vi.fn();
  bus.on("citation:open", opened);
  ask();

  const sources = await screen.findByLabelText("Sources");
  expect(within(sources).getByText(/ESD5581 · p\.3/)).toBeTruthy();
  expect(within(sources).getByText(/ESD5581 · p\.5/)).toBeTruthy();
  const marker = screen.getByRole("button", { name: "Citation 1: ESD5581, page 3" });
  expect(marker.textContent).toBe("[1]");
  expect(screen.getByText(/Unknown \[9\]/)).toBeTruthy(); // no matching citation: plain text

  fireEvent.click(marker);
  expect(opened).toHaveBeenCalledWith({ documentId: DOC_A, page: 3, bboxes: [[0.1, 0.2, 0.6, 0.45]], source: "text_layer" });
  fireEvent.click(within(sources).getByText(/ESD5581 · p\.5/));
  expect(opened).toHaveBeenLastCalledWith(expect.objectContaining({ page: 5 }));
});

test("a vision_model citation is labelled approximate", async () => {
  mockFetch(() => sseResponse([frame("final", final({ text: "About 2 mA [1].", citations: [citation({ source: "vision_model" })] as never }))]));
  renderChat();
  ask();
  const sources = await screen.findByLabelText("Sources");
  expect(within(sources).getByText("approximate", { exact: false })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Citation 1: ESD5581, page 3 (approximate)" })).toBeTruthy();
});

test("answer text is shown as text, never as HTML", async () => {
  const hostile = '<img src=x onerror="window.pwned=1"> <script>window.pwned=2</script>';
  mockFetch(() => sseResponse([frame("final", final({ text: hostile }))]));
  renderChat();
  ask();
  await screen.findByText(/<img src=x/);
  expect(document.querySelector("img")).toBeNull();
  expect(document.querySelector("script")).toBeNull();
});

// ---- Diagram mode (AC7)

const REGION = { documentId: DOC_A, page: 3, bbox: [0.1, 0.2, 0.5, 0.6] as [number, number, number, number], label: "Figure" };

const diagramOn = (bus: ReturnType<typeof renderChat>, region: typeof REGION | null = REGION) =>
  act(() => {
    bus.emit("diagram:mode", { enabled: true });
    if (region) bus.emit("region:selected", { region });
  });

test("the diagram mode toggle tells the bus and follows it", () => {
  mockFetch(() => sseResponse([]));
  const bus = renderChat();
  const modes: boolean[] = [];
  bus.on("diagram:mode", ({ enabled }) => modes.push(enabled));
  const toggle = screen.getByRole("button", { name: "Diagram mode" });
  expect(toggle.getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByText(/Select a figure or table in the viewer/)).toBeTruthy();
  act(() => bus.emit("diagram:mode", { enabled: false })); // switched off in the viewer
  expect(toggle.getAttribute("aria-pressed")).toBe("false");
  expect(modes).toEqual([true, false]);
});

test("in diagram mode the selected region goes with the question and is cited as approximate", async () => {
  const answer = final({
    text: "CLK is pin 6 [1] (approximate).",
    citations: [citation({ source: "vision_model", bboxes: [REGION.bbox], snippet: "CLK 6" })] as never,
  });
  const { calls } = mockFetch(() => sseResponse([frame("final", answer)]));
  const bus = renderChat();
  const opened = vi.fn();
  bus.on("citation:open", opened);
  diagramOn(bus);

  const pill = screen.getByLabelText("Active region");
  expect(pill.textContent).toContain("Region: ESD5581, page 3 (figure)");
  ask("which pin is CLK?");
  await screen.findByRole("button", { name: "Citation 1: ESD5581, page 3 (approximate)" });

  expect(JSON.parse(calls[0].init.body as string)).toEqual({
    question: "which pin is CLK?",
    document_ids: [DOC_A],
    history: [],
    region: { document_id: DOC_A, page: 3, bbox: [0.1, 0.2, 0.5, 0.6] },
  });
  expect(screen.getByText("Diagram region · p.3")).toBeTruthy(); // badge on the turn
  expect(within(await screen.findByLabelText("Sources")).getByText("approximate", { exact: false })).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Citation 1: ESD5581, page 3 (approximate)" }));
  expect(opened).toHaveBeenCalledWith({ documentId: DOC_A, page: 3, bboxes: [REGION.bbox], source: "vision_model" });
});

test("the region stays selected for a follow-up question", async () => {
  const { calls } = mockFetch(() => sseResponse([frame("final", final())]));
  const bus = renderChat();
  diagramOn(bus);
  ask("first?");
  await waitFor(() => expect((screen.getByLabelText("Question") as HTMLTextAreaElement).disabled).toBe(false));
  ask("second?");
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(JSON.parse(calls[1].init.body as string).region.page).toBe(3);
});

test("without diagram mode a selected region is not sent and no pill shows", async () => {
  const { calls } = mockFetch(() => sseResponse([frame("final", final())]));
  const bus = renderChat();
  act(() => bus.emit("region:selected", { region: REGION }));
  expect(screen.queryByLabelText("Active region")).toBeNull();
  ask();
  await waitFor(() => expect(calls).toHaveLength(1));
  expect("region" in JSON.parse(calls[0].init.body as string)).toBe(false);
  expect(screen.queryByText(/Diagram region/)).toBeNull();
});

test("diagram mode without a selection sends a normal question", async () => {
  const { calls } = mockFetch(() => sseResponse([frame("final", final())]));
  const bus = renderChat();
  diagramOn(bus, null);
  ask();
  await waitFor(() => expect(calls).toHaveLength(1));
  expect("region" in JSON.parse(calls[0].init.body as string)).toBe(false);
});

test("a region of a document that is not ticked is not sent, and a hint says why", async () => {
  const { calls } = mockFetch(() => sseResponse([frame("final", final())]));
  const bus = renderChat();
  diagramOn(bus, { ...REGION, documentId: "22222222-2222-4222-8222-222222222222" });
  expect(screen.queryByLabelText("Active region")).toBeNull();
  expect(screen.getByText(/not ticked in the library/)).toBeTruthy();
  ask();
  await waitFor(() => expect(calls).toHaveLength(1));
  expect("region" in JSON.parse(calls[0].init.body as string)).toBe(false);
});

test("the pill's clear button clears the region for everyone", () => {
  mockFetch(() => sseResponse([]));
  const bus = renderChat();
  const regions: unknown[] = [];
  bus.on("region:selected", ({ region }) => regions.push(region));
  diagramOn(bus);
  fireEvent.click(screen.getByRole("button", { name: "Clear region" }));
  expect(regions.at(-1)).toBeNull();
  expect(screen.queryByLabelText("Active region")).toBeNull();
});
