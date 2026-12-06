import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { config } from "../../config";
import { APP_TID_HEADER } from "../../shared/api";
import { EventBusProvider, createEventBus, type EventBus } from "../../shared/events";
import { jsonResponse, mockFetch, type Call } from "../../shared/testing";
import type { DocumentDto } from "./api";
import { LibraryPanel, MAX_SELECTED } from "./LibraryPanel";

function doc(id: string, over: Partial<DocumentDto> = {}): DocumentDto {
  return {
    id,
    filename: `${id}.pdf`,
    status: "ready",
    stage: "ready",
    failed_stage: null,
    page_count: 4,
    error: null,
    created_at: "2026-12-06T00:00:00Z",
    metadata: { part_family: null, manufacturer: null },
    progress: null,
    ...over,
  };
}

function renderPanel(bus: EventBus = createEventBus()) {
  render(
    <EventBusProvider bus={bus}>
      <LibraryPanel />
    </EventBusProvider>,
  );
  return bus;
}

const listCalls = (calls: Call[]) => calls.filter((c) => c.method === "GET" && c.url === "/api/documents");

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test("an empty library shows a hint", async () => {
  mockFetch(() => jsonResponse([]));
  renderPanel();
  expect(await screen.findByText(/No documents yet/)).toBeTruthy();
});

test("a failed list shows the error with its ref", async () => {
  mockFetch(() => jsonResponse({ detail: "database down" }, 503));
  renderPanel();
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("database down");
  expect(alert.textContent).toMatch(/ref [0-9a-f]{32}/);
});

test("titles use the part family, falling back to the filename", async () => {
  mockFetch(() =>
    jsonResponse([
      doc("a", { metadata: { part_family: "ESD5581", manufacturer: "onsemi" } }),
      doc("b"),
    ]),
  );
  renderPanel();
  expect(await screen.findByText("ESD5581")).toBeTruthy();
  expect(screen.getByText("b.pdf")).toBeTruthy();
});

// ---- AC2 and AC4: live status and timeline

test("the list re-polls while a document is in progress and stops when all are terminal", async () => {
  vi.useFakeTimers();
  const steps: DocumentDto[] = [
    doc("a", { status: "queued", stage: "queued" }),
    doc("a", { status: "parsing", stage: "parsing", progress: { pages_done: 3, pages_total: 16 } }),
    doc("a", { status: "indexing", stage: "chunking" }),
    doc("a", { status: "indexing", stage: "embedding" }),
    doc("a", { status: "indexing", stage: "storing" }),
    doc("a", { status: "ready", stage: "ready" }),
  ];
  let n = 0;
  const { calls } = mockFetch(() => jsonResponse([steps[Math.min(n++, steps.length - 1)]]));
  renderPanel();
  await act(async () => {});
  const states = () => within(screen.getByRole("list", { name: "Ingestion stages" })).getAllByRole("listitem").map((li) => li.getAttribute("data-state"));

  expect(screen.getByText("queued", { selector: ".badge" })).toBeTruthy();
  expect(states()).toEqual(["active", "pending", "pending", "pending", "pending", "pending"]);

  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs));
  expect(screen.getByText("3/16 pages")).toBeTruthy();
  expect(states()).toEqual(["done", "active", "pending", "pending", "pending", "pending"]);

  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs));
  expect(states()).toEqual(["done", "done", "active", "pending", "pending", "pending"]);
  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs));
  expect(states()).toEqual(["done", "done", "done", "active", "pending", "pending"]);
  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs));
  expect(states()).toEqual(["done", "done", "done", "done", "active", "pending"]);

  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs));
  expect(screen.getByText("ready", { selector: ".badge" })).toBeTruthy();
  const afterReady = listCalls(calls).length;
  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs * 5));
  expect(listCalls(calls).length).toBe(afterReady); // polling stopped
});

test("an all-terminal library is read once and never polled", async () => {
  vi.useFakeTimers();
  const { calls } = mockFetch(() => jsonResponse([doc("a"), doc("b", { status: "failed", stage: "failed", error: "x" })]));
  renderPanel();
  await act(async () => {});
  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs * 4));
  expect(listCalls(calls)).toHaveLength(1);
});

test("a document that failed at embedding shows its stage, error and a Retry action", async () => {
  mockFetch(() =>
    jsonResponse([doc("a", { status: "failed", stage: "failed", failed_stage: "embedding", error: "processing failed because of an internal error" })]),
  );
  renderPanel();
  expect(await screen.findByText(/processing failed because of an internal error/)).toBeTruthy();
  expect(screen.getByText(/failed while embedding/)).toBeTruthy();
  const items = within(screen.getByRole("list", { name: "Ingestion stages" })).getAllByRole("listitem");
  expect(items.map((li) => li.getAttribute("data-state"))).toEqual(["done", "done", "done", "failed", "pending", "pending"]);
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
});

test("a ready document has no Retry action and no timeline", async () => {
  mockFetch(() => jsonResponse([doc("a")]));
  renderPanel();
  await screen.findByText("a.pdf");
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  expect(screen.queryByRole("list", { name: "Ingestion stages" })).toBeNull();
});

// ---- AC7: retry

test("Retry posts to the retry route, shows queued, disables the button meanwhile and resumes polling", async () => {
  const failed = doc("a", { status: "failed", stage: "failed", failed_stage: "parsing", error: "the PDF could not be parsed" });
  let release: (r: Response) => void = () => {};
  const { calls } = mockFetch((call) => {
    if (call.method === "POST") return new Promise<Response>((resolve) => (release = resolve));
    return jsonResponse([failed]);
  });
  renderPanel();
  const button = (await screen.findByRole("button", { name: "Retry" })) as HTMLButtonElement;

  fireEvent.click(button);
  await waitFor(() => expect(button.disabled).toBe(true));
  fireEvent.click(button);
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);

  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  await act(async () => release(jsonResponse(doc("a", { status: "queued", stage: "queued" }), 202)));
  const post = calls.find((c) => c.method === "POST")!;
  expect(post.url).toBe("/api/documents/a/retry");
  expect(post.headers.get(APP_TID_HEADER)).toMatch(/^[0-9a-f]{32}$/);
  expect(screen.getByText("queued", { selector: ".badge" })).toBeTruthy();
  expect(screen.queryByText(/could not be parsed/)).toBeNull();

  const before = listCalls(calls).length;
  await act(() => vi.advanceTimersByTimeAsync(config.pollIntervalMs));
  expect(listCalls(calls).length).toBeGreaterThan(before); // polling is back
});

test("a failed retry shows the backend message with its ref", async () => {
  mockFetch((call) =>
    call.method === "POST"
      ? jsonResponse({ detail: "only a failed document can be retried; this one is ready" }, 409)
      : jsonResponse([doc("a", { status: "failed", stage: "failed", error: "x" })]),
  );
  renderPanel();
  fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
  const alert = await screen.findByText(/only a failed document can be retried/);
  expect(alert.parentElement?.textContent).toMatch(/ref [0-9a-f]{32}/);
});

// ---- AC6: delete

test("Delete asks first, then sends DELETE, removes the row, drops the selection and tells the viewer", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  const { calls } = mockFetch((call) => (call.method === "DELETE" ? new Response(null, { status: 204 }) : jsonResponse([doc("a"), doc("b")])));
  const bus = createEventBus();
  const deleted = vi.fn();
  const selected = vi.fn();
  bus.on("document:deleted", deleted);
  bus.on("documents:selected", selected);
  renderPanel(bus);
  fireEvent.click(await screen.findByRole("checkbox", { name: "Search a.pdf" }));
  await waitFor(() => expect(selected).toHaveBeenLastCalledWith({ documents: [{ id: "a", title: "a.pdf" }] }));

  fireEvent.click(screen.getByRole("button", { name: "Delete a.pdf" }));
  expect(confirm).toHaveBeenCalled();
  expect(calls.some((c) => c.method === "DELETE")).toBe(false); // declined

  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByRole("button", { name: "Delete a.pdf" }));
  await waitFor(() => expect(screen.queryByText("a.pdf")).toBeNull());
  const del = calls.find((c) => c.method === "DELETE")!;
  expect(del.url).toBe("/api/documents/a");
  expect(del.headers.get(APP_TID_HEADER)).toMatch(/^[0-9a-f]{32}$/);
  expect(deleted).toHaveBeenCalledWith({ documentId: "a" });
  expect(selected).toHaveBeenLastCalledWith({ documents: [] });
  expect(screen.getByText("b.pdf")).toBeTruthy();
});

// ---- AC9: upload

function pdf(name = "ds.pdf"): File {
  return new File(["%PDF-1.7"], name, { type: "application/pdf" });
}

test("choosing a file sends a multipart POST with app_tid and shows the new document queued", async () => {
  const { calls } = mockFetch((call) =>
    call.method === "POST"
      ? jsonResponse({ ...doc("n", { status: "queued", stage: "queued", filename: "ds.pdf" }), duplicate: false }, 202)
      : jsonResponse([]),
  );
  renderPanel();
  await screen.findByText(/No documents yet/);
  fireEvent.change(screen.getByLabelText("Choose files"), { target: { files: [pdf()] } });

  expect(await screen.findByText("ds.pdf")).toBeTruthy();
  expect(screen.getByText("queued", { selector: ".badge" })).toBeTruthy();
  const post = calls.find((c) => c.method === "POST")!;
  expect(post.url).toBe("/api/documents");
  expect(post.init.body).toBeInstanceOf(FormData);
  expect((post.init.body as FormData).get("file")).toBeInstanceOf(File);
  expect(post.headers.get(APP_TID_HEADER)).toMatch(/^[0-9a-f]{32}$/);
  expect(post.headers.get("traceparent")).toContain(post.headers.get(APP_TID_HEADER));
});

test("dropping a file uploads it", async () => {
  const { calls } = mockFetch((call) =>
    call.method === "POST" ? jsonResponse({ ...doc("n", { status: "queued", stage: "queued" }), duplicate: false }, 202) : jsonResponse([]),
  );
  renderPanel();
  await screen.findByText(/No documents yet/);
  fireEvent.drop(screen.getByTestId("dropzone"), { dataTransfer: { files: [pdf("dropped.pdf")] } });
  await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
  expect(await screen.findByText("n.pdf")).toBeTruthy();
});

test("a rejected upload shows the backend message with its ref", async () => {
  mockFetch((call) => (call.method === "POST" ? jsonResponse({ detail: "the file is not a PDF" }, 400) : jsonResponse([])));
  renderPanel();
  await screen.findByText(/No documents yet/);
  fireEvent.change(screen.getByLabelText("Choose files"), { target: { files: [pdf("notes.txt")] } });
  const alert = await screen.findByText(/the file is not a PDF/);
  expect(alert.parentElement?.textContent).toContain("notes.txt");
  expect(alert.parentElement?.textContent).toMatch(/ref [0-9a-f]{32}/);
});

test("a too-large upload (413) shows the backend message", async () => {
  mockFetch((call) => (call.method === "POST" ? jsonResponse({ detail: "the file is over the 100 MB limit" }, 413) : jsonResponse([])));
  renderPanel();
  await screen.findByText(/No documents yet/);
  fireEvent.change(screen.getByLabelText("Choose files"), { target: { files: [pdf()] } });
  expect(await screen.findByText(/over the 100 MB limit/)).toBeTruthy();
});

test("a duplicate upload says it was already uploaded and does not add a second row", async () => {
  mockFetch((call) =>
    call.method === "POST" ? jsonResponse({ ...doc("a"), duplicate: true }, 200) : jsonResponse([doc("a")]),
  );
  renderPanel();
  await screen.findByText("a.pdf");
  fireEvent.change(screen.getByLabelText("Choose files"), { target: { files: [pdf("again.pdf")] } });
  expect(await screen.findByText(/again\.pdf was already uploaded/)).toBeTruthy();
  expect(screen.getAllByText("a.pdf")).toHaveLength(1);
});

// ---- selection and opening

test("only ready documents can be selected, and the selection is announced", async () => {
  mockFetch(() => jsonResponse([doc("a"), doc("b", { status: "parsing", stage: "parsing" })]));
  const bus = createEventBus();
  const selected = vi.fn();
  bus.on("documents:selected", selected);
  renderPanel(bus);
  const queued = (await screen.findByRole("checkbox", { name: "Search b.pdf" })) as HTMLInputElement;
  expect(queued.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: "Search a.pdf" }));
  await waitFor(() => expect(selected).toHaveBeenLastCalledWith({ documents: [{ id: "a", title: "a.pdf" }] }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Search a.pdf" }));
  await waitFor(() => expect(selected).toHaveBeenLastCalledWith({ documents: [] }));
});

test(`at most ${MAX_SELECTED} documents can be selected`, async () => {
  mockFetch(() => jsonResponse(Array.from({ length: MAX_SELECTED + 1 }, (_, i) => doc(`d${String(i).padStart(2, "0")}`))));
  renderPanel();
  await screen.findByText("d00.pdf");
  for (let i = 0; i < MAX_SELECTED; i++) {
    fireEvent.click(screen.getByRole("checkbox", { name: `Search d${String(i).padStart(2, "0")}.pdf` }));
  }
  const last = screen.getByRole("checkbox", { name: `Search d${MAX_SELECTED}.pdf` }) as HTMLInputElement;
  await waitFor(() => expect(last.disabled).toBe(true));
  expect(screen.getByText(/At most 20 documents/)).toBeTruthy();
});

test("clicking a title asks the viewer to open that document", async () => {
  mockFetch(() => jsonResponse([doc("a")]));
  const bus = createEventBus();
  const open = vi.fn();
  bus.on("document:open", open);
  renderPanel(bus);
  fireEvent.click(await screen.findByText("a.pdf"));
  expect(open).toHaveBeenCalledWith({ documentId: "a", title: "a.pdf" });
});

beforeEach(() => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
});
