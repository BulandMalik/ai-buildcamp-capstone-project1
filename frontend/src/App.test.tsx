import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { frame, jsonResponse, mockFetch, sseResponse } from "./shared/testing";

// react-pdf cannot draw in jsdom; the viewer feature is tested with this stub too.
vi.mock("./features/viewer/PdfPage", () => ({
  PdfPage: ({ pageNumber, children }: { pageNumber: number; children?: ReactNode }) => (
    <div data-testid="pdf-page" data-page={pageNumber}>
      {children}
    </div>
  ),
}));

const DOC = {
  id: "11111111-1111-4111-8111-111111111111",
  filename: "esd5581.pdf",
  status: "ready",
  stage: "ready",
  failed_stage: null,
  page_count: 8,
  error: null,
  created_at: "2026-12-06T00:00:00Z",
  metadata: { part_family: "ESD5581", manufacturer: "onsemi" },
  progress: null,
};

afterEach(() => vi.restoreAllMocks());

test("shows the header with the API status and the three panels", async () => {
  mockFetch((call) =>
    call.url === "/api/health" ? jsonResponse({ status: "ok", version: "0.1.0" }) : jsonResponse([]),
  );
  render(<App />);
  expect(await screen.findByText("API ok (v0.1.0)")).toBeTruthy();
  expect(screen.getByRole("region", { name: "Documents" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "Assistant" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "PDF viewer" })).toBeTruthy();
});

test("shows an error badge when the API is down", async () => {
  mockFetch(() => new Response("", { status: 503 }));
  render(<App />);
  expect(await screen.findByText("API unreachable")).toBeTruthy();
});

test("select a document, ask, click the citation: the viewer opens that page with the box", async () => {
  const { calls } = mockFetch((call) => {
    if (call.url === "/api/health") return jsonResponse({ status: "ok", version: "0.1.0" });
    if (call.url === "/api/documents") return jsonResponse([DOC]);
    if (call.url === "/api/chat") {
      return sseResponse([
        frame("final", {
          kind: "cited",
          text: "Clamping is 8 V [1].",
          citations: [
            { marker: 1, document_id: DOC.id, page: 4, bboxes: [[0.1, 0.2, 0.5, 0.3]], source: "text_layer", snippet: "VC 8 V" },
          ],
          sources: [],
        }),
      ]);
    }
    return new Response(new Blob(["%PDF-1.7"]));
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("checkbox", { name: "Search ESD5581" }));
  await waitFor(() => expect((screen.getByLabelText("Question") as HTMLTextAreaElement).disabled).toBe(false));
  fireEvent.change(screen.getByLabelText("Question"), { target: { value: "Clamping voltage?" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));

  const marker = await screen.findByRole("button", { name: "Citation 1: ESD5581, page 4" });
  await act(async () => fireEvent.click(marker));

  const page = await screen.findByTestId("pdf-page");
  expect(page.getAttribute("data-page")).toBe("4");
  expect(page.querySelectorAll("[data-highlight]")).toHaveLength(1);
  expect(calls.some((c) => c.url === `/api/documents/${DOC.id}/file`)).toBe(true);
  expect(JSON.parse(calls.find((c) => c.url === "/api/chat")!.init.body as string).document_ids).toEqual([DOC.id]);
});

test("diagram mode end to end: pick a figure, ask in chat, the cited region highlights in the viewer", async () => {
  const bbox = [0.1, 0.2, 0.6, 0.45];
  const { calls } = mockFetch((call) => {
    if (call.url === "/api/health") return jsonResponse({ status: "ok", version: "0.1.0" });
    if (call.url === "/api/documents") return jsonResponse([DOC]);
    if (call.url.includes("/elements")) {
      return jsonResponse([{ id: "e1", kind: "figure", label: null, text: "", provenance: [{ page: 1, bbox }] }]);
    }
    if (call.url === "/api/chat") {
      return sseResponse([
        frame("final", {
          kind: "cited",
          text: "CLK is pin 6 [1] (approximate).",
          citations: [{ marker: 1, document_id: DOC.id, page: 1, bboxes: [bbox], source: "vision_model", snippet: "CLK 6" }],
          sources: [],
        }),
      ]);
    }
    return new Response(new Blob(["%PDF-1.7"]));
  });
  render(<App />);
  const chat = within(await screen.findByRole("region", { name: "Assistant" }));
  const viewer = within(screen.getByRole("region", { name: "PDF viewer" }));

  fireEvent.click(await screen.findByRole("checkbox", { name: "Search ESD5581" }));
  fireEvent.click(screen.getByRole("button", { name: "ESD5581" }));
  await screen.findByTestId("pdf-page");

  fireEvent.click(chat.getByRole("button", { name: "Diagram mode" })); // the viewer follows the chat
  expect(viewer.getByRole("button", { name: "Diagram mode" }).getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(await viewer.findByRole("button", { name: "Select figure" }));
  expect(chat.getByLabelText("Active region").textContent).toContain("Region: ESD5581, page 1 (figure)");

  fireEvent.change(chat.getByLabelText("Question"), { target: { value: "which pin is CLK?" } });
  fireEvent.click(chat.getByRole("button", { name: "Ask" }));
  const marker = await chat.findByRole("button", { name: "Citation 1: ESD5581, page 1 (approximate)" });

  const body = JSON.parse(calls.find((c) => c.url === "/api/chat")!.init.body as string);
  expect(body.region).toEqual({ document_id: DOC.id, page: 1, bbox });
  expect(body.document_ids).toEqual([DOC.id]);

  fireEvent.click(chat.getByRole("button", { name: "Clear region" }));
  expect(viewer.queryByTestId("region-selected")).toBeNull();
  await act(async () => fireEvent.click(marker));
  const page = await screen.findByTestId("pdf-page");
  expect(page.querySelectorAll("[data-highlight]")).toHaveLength(1);
  expect(viewer.getByText(/Approximate/)).toBeTruthy();
});
