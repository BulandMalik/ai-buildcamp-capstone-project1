import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
