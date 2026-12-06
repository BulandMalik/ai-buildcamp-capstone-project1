import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
