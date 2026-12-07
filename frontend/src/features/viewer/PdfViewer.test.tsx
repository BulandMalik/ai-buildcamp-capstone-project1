import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect, type ReactNode } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { APP_TID_HEADER } from "../../shared/api";
import { EventBusProvider, createEventBus, type EventBus } from "../../shared/events";
import { jsonResponse, mockFetch } from "../../shared/testing";
import type { BBox } from "../../shared/types";
import { PdfViewer, ZOOM_LEVELS } from "./PdfViewer";

// A US-letter page at 100%: what the stub "renders", so overlay maths can be checked.
const PAGE = { width: 612, height: 792 };
const PAGES = 16;

type StubProps = {
  pageNumber: number;
  scale: number;
  onLoaded: (n: number) => void;
  onRendered?: () => void;
  children?: ReactNode;
};
vi.mock("./PdfPage", () => ({
  PdfPage: function PdfPageStub({ pageNumber, scale, onLoaded, onRendered, children }: StubProps) {
    useEffect(() => {
      onLoaded(16);
      onRendered?.();
    }, [onLoaded, onRendered, pageNumber, scale]);
    return (
      <div data-testid="pdf-page" data-page={pageNumber} data-scale={scale}>
        {children}
      </div>
    );
  },
}));

const bytes = () => new Response(new Blob(["%PDF-1.7"], { type: "application/pdf" }));

function renderViewer(bus: EventBus = createEventBus()) {
  render(
    <EventBusProvider bus={bus}>
      <PdfViewer />
    </EventBusProvider>,
  );
  return bus;
}

const cite = (bus: EventBus, over: Partial<{ documentId: string; page: number; bboxes: BBox[]; source: "text_layer" | "ocr" | "vision_model" }> = {}) =>
  act(() => {
    bus.emit("citation:open", {
      documentId: "doc-a",
      page: 3,
      bboxes: [[0.1, 0.2, 0.6, 0.45]],
      source: "text_layer",
      ...over,
    });
  });

const scrollIntoView = vi.fn();
beforeEach(() => {
  Element.prototype.scrollIntoView = scrollIntoView;
});
afterEach(() => {
  cleanup();
  scrollIntoView.mockReset();
  vi.restoreAllMocks();
});

test("it starts with a hint and no request", () => {
  const { calls } = mockFetch(() => bytes());
  renderViewer();
  expect(screen.getByText(/click a citation/)).toBeTruthy();
  expect(calls).toHaveLength(0);
});

test("a citation opens that document and page, loading the file with the app_tid headers", async () => {
  const { calls } = mockFetch(() => bytes());
  const bus = renderViewer();
  bus.emit("documents:selected", { documents: [{ id: "doc-a", title: "ESD5581" }] });
  await cite(bus);

  const page = await screen.findByTestId("pdf-page");
  expect(page.getAttribute("data-page")).toBe("3");
  expect(screen.getByText("ESD5581")).toBeTruthy();
  expect(screen.getByTestId("page-indicator").textContent).toBe(`Page 3 of ${PAGES}`);
  expect(calls[0].url).toBe("/api/documents/doc-a/file");
  expect(calls[0].headers.get(APP_TID_HEADER)).toMatch(/^[0-9a-f]{32}$/);
  expect(calls[0].headers.get("traceparent")).toBeTruthy();
  expect(page.querySelectorAll("[data-highlight]")).toHaveLength(1);
  expect(scrollIntoView).toHaveBeenCalled();
});

test.each([0.5, 1, 1.5, 2])("the highlight is within 1%% of bbox x page size at zoom %s", async (zoom) => {
  mockFetch(() => bytes());
  const bus = renderViewer();
  const boxes: BBox[] = [
    [0.1, 0.2, 0.6, 0.45],
    [0.05, 0.9, 0.95, 0.97],
  ];
  await cite(bus, { bboxes: boxes });
  await screen.findByTestId("pdf-page");
  const target = ZOOM_LEVELS.indexOf(zoom as (typeof ZOOM_LEVELS)[number]);
  const current = ZOOM_LEVELS.indexOf(1);
  for (let i = current; i < target; i++) fireEvent.click(screen.getByLabelText("Zoom in"));
  for (let i = current; i > target; i--) fireEvent.click(screen.getByLabelText("Zoom out"));

  const page = screen.getByTestId("pdf-page");
  const scale = Number(page.getAttribute("data-scale"));
  expect(scale).toBe(zoom);
  const width = PAGE.width * scale;
  const height = PAGE.height * scale;
  const rendered = Array.from(page.querySelectorAll<HTMLElement>("[data-highlight]"));
  expect(rendered).toHaveLength(2);
  rendered.forEach((el, i) => {
    const px = (value: string, size: number) => (parseFloat(value) / 100) * size;
    const [x0, y0, x1, y1] = boxes[i];
    const near = (actual: number, expected: number, size: number) =>
      expect(Math.abs(actual - expected)).toBeLessThanOrEqual(size * 0.01);
    near(px(el.style.left, width), x0 * width, width);
    near(px(el.style.top, height), y0 * height, height);
    near(px(el.style.width, width), (x1 - x0) * width, width);
    near(px(el.style.height, height), (y1 - y0) * height, height);
  });
});

test("a second citation switches document and page", async () => {
  const { calls } = mockFetch(() => bytes());
  const bus = renderViewer();
  await cite(bus);
  await screen.findByTestId("pdf-page");
  await cite(bus, { documentId: "doc-b", page: 7 });
  await waitFor(() => expect(calls.map((c) => c.url)).toEqual(["/api/documents/doc-a/file", "/api/documents/doc-b/file"]));
  await waitFor(() => expect(screen.getByTestId("pdf-page").getAttribute("data-page")).toBe("7"));
});

test("a citation on the same document only changes the page and highlight", async () => {
  const { calls } = mockFetch(() => bytes());
  const bus = renderViewer();
  await cite(bus);
  await screen.findByTestId("pdf-page");
  await cite(bus, { page: 9, bboxes: [[0, 0, 0.5, 0.5], [0.5, 0.5, 1, 1]] });
  expect(screen.getByTestId("pdf-page").getAttribute("data-page")).toBe("9");
  expect(screen.getByTestId("pdf-page").querySelectorAll("[data-highlight]")).toHaveLength(2);
  expect(calls).toHaveLength(1);
});

test("opening a document from the library shows page 1 without a highlight", async () => {
  mockFetch(() => bytes());
  const bus = renderViewer();
  await cite(bus, { page: 5 });
  await screen.findByTestId("pdf-page");
  act(() => bus.emit("document:open", { documentId: "doc-a", title: "A" }));
  expect(screen.getByTestId("pdf-page").getAttribute("data-page")).toBe("1");
  expect(screen.getByTestId("pdf-page").querySelectorAll("[data-highlight]")).toHaveLength(0);
});

test("page buttons move one page and clear the highlight; the ends are disabled", async () => {
  mockFetch(() => bytes());
  const bus = renderViewer();
  await cite(bus, { page: 1 });
  await screen.findByTestId("pdf-page");
  expect((screen.getByLabelText("Previous page") as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByLabelText("Next page"));
  expect(screen.getByTestId("pdf-page").getAttribute("data-page")).toBe("2");
  expect(screen.getByTestId("pdf-page").querySelectorAll("[data-highlight]")).toHaveLength(0);
  await cite(bus, { page: PAGES });
  expect((screen.getByLabelText("Next page") as HTMLButtonElement).disabled).toBe(true);
});

test("a cited page beyond the end is clamped to the last page", async () => {
  mockFetch(() => bytes());
  const bus = renderViewer();
  await cite(bus, { page: 99 });
  await screen.findByTestId("pdf-page");
  await waitFor(() => expect(screen.getByTestId("pdf-page").getAttribute("data-page")).toBe(String(PAGES)));
});

test("deleting the open document closes the viewer, other deletions do not", async () => {
  mockFetch(() => bytes());
  const bus = renderViewer();
  await cite(bus);
  await screen.findByTestId("pdf-page");
  act(() => bus.emit("document:deleted", { documentId: "other" }));
  expect(screen.queryByTestId("pdf-page")).not.toBeNull();
  act(() => bus.emit("document:deleted", { documentId: "doc-a" }));
  expect(screen.queryByTestId("pdf-page")).toBeNull();
  expect(screen.getByText(/click a citation/)).toBeTruthy();
});

test("vision-model citations are labelled approximate", async () => {
  mockFetch(() => bytes());
  const bus = renderViewer();
  await cite(bus, { source: "vision_model" });
  await screen.findByTestId("pdf-page");
  expect(screen.getByText(/Approximate/)).toBeTruthy();
});

test("a file that cannot be loaded shows the error with its ref", async () => {
  mockFetch(() => jsonResponse({ detail: "the stored file is missing" }, 404));
  const bus = renderViewer();
  await cite(bus);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("the stored file is missing");
  expect(alert.textContent).toMatch(/ref [0-9a-f]{32}/);
  expect(screen.queryByTestId("pdf-page")).toBeNull();
});

// ---- Diagram mode (AC6)

const DOC = "doc-a";
const LAYER_RECT = { left: 0, top: 0, width: 1000, height: 2000, right: 1000, bottom: 2000, x: 0, y: 0, toJSON: () => ({}) };
const PNG_B64 = "iVBORw0KGgo=";

type Region = { documentId: string; page: number; bbox: BBox; label?: string } | null;

function diagramFetch(over: { elements?: unknown; ask?: () => Response } = {}) {
  const elements = over.elements ?? [
    { id: "e1", kind: "figure", provenance: [{ page: 3, bbox: [0.1, 0.2, 0.6, 0.45] }, { page: 4, bbox: [0, 0, 0.1, 0.1] }] },
    { id: "e2", kind: "table", provenance: [{ page: 3, bbox: [0.1, 0.5, 0.9, 0.7] }] },
  ];
  return mockFetch((call) => {
    if (call.url.includes("/elements")) return jsonResponse(elements);
    if (call.url.endsWith("/regions/ask")) {
      return (
        over.ask?.() ??
        jsonResponse({
          document_id: DOC,
          page: 3,
          bbox: [0.1, 0.2, 0.5, 0.6],
          answer: "CLK is pin 6.",
          crop_png_base64: PNG_B64,
          region_text: "CLK 6",
          source: "vision_model",
        })
      );
    }
    return bytes();
  });
}

/** Opens page 3, switches diagram mode on and records every region the viewer announces. */
async function diagramViewer() {
  const bus = renderViewer();
  const regions: Region[] = [];
  bus.on("region:selected", ({ region }) => regions.push(region));
  await cite(bus, { page: 3 });
  await screen.findByTestId("pdf-page");
  fireEvent.click(screen.getByRole("button", { name: "Diagram mode" }));
  return { bus, layer: await currentLayer(), regions };
}

/** The page layer is sized by CSS in a browser; jsdom has no layout, so give it 1000 x 2000. */
async function currentLayer(): Promise<HTMLElement> {
  const layer = await screen.findByTestId("region-layer");
  vi.spyOn(layer, "getBoundingClientRect").mockReturnValue(LAYER_RECT as DOMRect);
  return layer;
}

const drag = (layer: HTMLElement, from: [number, number], to: [number, number]) => {
  fireEvent.pointerDown(layer, { clientX: from[0], clientY: from[1], button: 0, buttons: 1, pointerId: 1 });
  fireEvent.pointerMove(layer, { clientX: to[0], clientY: to[1], buttons: 1, pointerId: 1 });
  fireEvent.pointerUp(layer, { clientX: to[0], clientY: to[1], button: 0, pointerId: 1 });
};

test("the diagram mode toggle shows and hides the selection layer and tells the bus", async () => {
  diagramFetch();
  const bus = renderViewer();
  const modes: boolean[] = [];
  bus.on("diagram:mode", ({ enabled }) => modes.push(enabled));
  await cite(bus);
  await screen.findByTestId("pdf-page");
  const toggle = screen.getByRole("button", { name: "Diagram mode" });
  expect(toggle.getAttribute("aria-pressed")).toBe("false");
  expect(screen.queryByTestId("region-layer")).toBeNull();

  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByTestId("region-layer")).toBeTruthy();
  expect(screen.getByText(/Drag a box over a figure/)).toBeTruthy();

  fireEvent.click(toggle);
  expect(screen.queryByTestId("region-layer")).toBeNull();
  expect(modes).toEqual([true, false]);
});

test("the toggle follows diagram:mode events from other features", async () => {
  diagramFetch();
  const bus = renderViewer();
  await cite(bus);
  await screen.findByTestId("pdf-page");
  act(() => bus.emit("diagram:mode", { enabled: true }));
  expect(screen.getByRole("button", { name: "Diagram mode" }).getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByTestId("region-layer")).toBeTruthy();
});

test("dragging a rectangle selects that region of the page, in either direction", async () => {
  diagramFetch();
  const { layer, regions } = await diagramViewer();
  drag(layer, [100, 400], [500, 1200]);
  expect(regions.at(-1)).toEqual({ documentId: DOC, page: 3, bbox: [0.1, 0.2, 0.5, 0.6], label: undefined });
  const outline = screen.getByTestId("region-selected");
  expect(outline.style.left).toBe("10%");
  expect(outline.style.width).toBe("40%");
  expect(screen.getByLabelText("Selected region")).toBeTruthy();

  drag(layer, [800, 1800], [600, 1000]); // bottom-right to up-left
  expect(regions.at(-1)?.bbox).toEqual([0.6, 0.5, 0.8, 0.9]);
});

test("an accidental click or a sliver is not a region", async () => {
  diagramFetch();
  const { layer, regions } = await diagramViewer();
  drag(layer, [100, 400], [105, 405]);
  drag(layer, [100, 400], [100, 1200]);
  expect(regions).toEqual([]);
  expect(screen.queryByLabelText("Selected region")).toBeNull();
});

test("detected figures and tables of the page are loaded and clicking one snaps to its box", async () => {
  const { calls } = diagramFetch();
  const { regions } = await diagramViewer();
  const figure = await screen.findByRole("button", { name: "Select figure" });
  expect(screen.getByRole("button", { name: "Select table" })).toBeTruthy();
  expect(screen.getAllByRole("button", { name: /^Select (figure|table)$/ })).toHaveLength(2); // page 4 box skipped
  const elements = calls.find((c) => c.url.includes("/elements"))!;
  expect(elements.url).toBe("/api/documents/doc-a/elements?page=3&kind=figure,table");
  expect(elements.headers.get(APP_TID_HEADER)).toMatch(/^[0-9a-f]{32}$/);

  fireEvent.click(figure);
  expect(regions.at(-1)).toEqual({ documentId: DOC, page: 3, bbox: [0.1, 0.2, 0.6, 0.45], label: "Figure" });
  expect(screen.getByText("Figure on page 3")).toBeTruthy();
});

test("a page without detected figures still allows drag-select", async () => {
  diagramFetch({ elements: [] });
  const { layer, regions } = await diagramViewer();
  await waitFor(() => expect(screen.queryAllByRole("button", { name: /^Select (figure|table)$/ })).toHaveLength(0));
  drag(layer, [100, 400], [500, 1200]);
  expect(regions).toHaveLength(1);
});

test("asking about the region posts page, box and question and shows the exact crop with the verify label", async () => {
  const { calls } = diagramFetch();
  const { layer } = await diagramViewer();
  drag(layer, [100, 400], [500, 1200]);

  fireEvent.change(screen.getByLabelText("Region question"), { target: { value: "which pin is CLK?" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask region" }));

  const answer = await screen.findByLabelText("Region answer");
  const post = calls.find((c) => c.url.endsWith("/regions/ask"))!;
  expect(post.method).toBe("POST");
  expect(post.url).toBe("/api/documents/doc-a/regions/ask");
  expect(post.headers.get(APP_TID_HEADER)).toMatch(/^[0-9a-f]{32}$/);
  expect(JSON.parse(post.init.body as string)).toEqual({ page: 3, bbox: [0.1, 0.2, 0.5, 0.6], question: "which pin is CLK?" });
  const img = answer.querySelector("img")!;
  expect(img.getAttribute("src")).toBe(`data:image/png;base64,${PNG_B64}`);
  expect(within(answer).getByText("Vision model reading — verify against the figure")).toBeTruthy();
  expect(within(answer).getByText("CLK is pin 6.")).toBeTruthy();
});

test("the region answer is plain text, never HTML", async () => {
  diagramFetch({
    ask: () =>
      jsonResponse({ answer: '<img src=x onerror="window.pwned=1"><script>window.pwned=2</script>', crop_png_base64: PNG_B64, region_text: "" }),
  });
  const { layer } = await diagramViewer();
  drag(layer, [100, 400], [500, 1200]);
  fireEvent.change(screen.getByLabelText("Region question"), { target: { value: "q" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask region" }));
  const answer = await screen.findByLabelText("Region answer");
  expect(answer.textContent).toContain("<img src=x");
  expect(answer.querySelectorAll("img")).toHaveLength(1); // only the crop
  expect(document.querySelector("script")).toBeNull();
});

test("a failed region question shows the error with its ref and allows asking again", async () => {
  let calls = 0;
  diagramFetch({
    ask: () =>
      ++calls === 1
        ? jsonResponse({ detail: "The vision model could not answer right now." }, 503)
        : jsonResponse({ answer: "CLK is pin 6.", crop_png_base64: PNG_B64, region_text: "" }),
  });
  const { layer } = await diagramViewer();
  drag(layer, [100, 400], [500, 1200]);
  fireEvent.change(screen.getByLabelText("Region question"), { target: { value: "q" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask region" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("The vision model could not answer right now.");
  expect(alert.textContent).toMatch(/ref [0-9a-f]{32}/);
  fireEvent.click(screen.getByRole("button", { name: "Ask region" }));
  await screen.findByLabelText("Region answer");
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a blank region question is not sent", async () => {
  const { calls } = diagramFetch();
  const { layer } = await diagramViewer();
  drag(layer, [100, 400], [500, 1200]);
  fireEvent.change(screen.getByLabelText("Region question"), { target: { value: "   " } });
  expect((screen.getByRole("button", { name: "Ask region" }) as HTMLButtonElement).disabled).toBe(true);
  expect(calls.some((c) => c.url.endsWith("/regions/ask"))).toBe(false);
});

test("Clear selection, a page change, closing diagram mode and deleting the document all clear the region", async () => {
  diagramFetch();
  const { bus, layer, regions } = await diagramViewer();

  drag(layer, [100, 400], [500, 1200]);
  fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
  expect(regions.at(-1)).toBeNull();
  expect(screen.queryByLabelText("Selected region")).toBeNull();

  drag(layer, [100, 400], [500, 1200]);
  fireEvent.click(screen.getByLabelText("Next page"));
  expect(regions.at(-1)).toBeNull();
  expect(screen.queryByLabelText("Selected region")).toBeNull();

  drag(await currentLayer(), [100, 400], [500, 1200]);
  expect(regions.at(-1)).not.toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Diagram mode" }));
  expect(regions.at(-1)).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Diagram mode" }));
  drag(await currentLayer(), [100, 400], [500, 1200]);
  expect(regions.at(-1)).not.toBeNull();
  act(() => bus.emit("document:deleted", { documentId: DOC }));
  expect(regions.at(-1)).toBeNull();
});

test("a region cleared elsewhere (the chat pill) disappears from the viewer", async () => {
  diagramFetch();
  const { bus, layer } = await diagramViewer();
  drag(layer, [100, 400], [500, 1200]);
  expect(screen.getByLabelText("Selected region")).toBeTruthy();
  act(() => bus.emit("region:selected", { region: null }));
  expect(screen.queryByLabelText("Selected region")).toBeNull();
  expect(screen.queryByTestId("region-selected")).toBeNull();
});
