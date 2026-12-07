// Viewer API calls for diagram mode. Every request goes through apiFetch (app_tid + traceparent).
import { apiFetch, apiUrl } from "../../shared/api";
import type { BBox } from "../../shared/types";

/** A detected figure or table box on one page: what a click can snap to. */
export type RegionCandidate = { id: string; kind: "figure" | "table"; bbox: BBox };

type ElementDto = { id: string; kind: string; provenance: { page: number; bbox: BBox }[] };

/** Figure and table boxes the parser found on `page` (`GET /documents/{id}/elements`). */
export async function fetchPageElements(
  documentId: string,
  page: number,
  signal?: AbortSignal,
): Promise<RegionCandidate[]> {
  const res = await apiFetch(apiUrl(`/documents/${documentId}/elements?page=${page}&kind=figure,table`), { signal });
  const elements = (await res.json()) as ElementDto[];
  return elements.flatMap((e) =>
    e.kind === "figure" || e.kind === "table"
      ? e.provenance.filter((p) => p.page === page).map((p) => ({ id: e.id, kind: e.kind as "figure" | "table", bbox: p.bbox }))
      : [],
  );
}

export type RegionAnswer = {
  answer: string;
  /** PNG of exactly what the vision model saw, base64 encoded by the server. */
  cropPngBase64: string;
  /** Text-layer words found inside the region. */
  regionText: string;
};

/** Ask the vision model about a region (`POST /documents/{id}/regions/ask`). */
export async function askRegion(
  documentId: string,
  body: { page: number; bbox: BBox; question: string },
  signal?: AbortSignal,
): Promise<RegionAnswer> {
  const res = await apiFetch(apiUrl(`/documents/${documentId}/regions/ask`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  const data = (await res.json()) as { answer: string; crop_png_base64: string; region_text: string };
  return { answer: data.answer, cropPngBase64: data.crop_png_base64, regionText: data.region_text };
}
