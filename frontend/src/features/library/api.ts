// Library API calls. Every request goes through apiFetch (app_tid + traceparent).
import { apiFetch, apiUrl } from "../../shared/api";

export type DocumentStatus = "queued" | "parsing" | "indexing" | "ready" | "failed";

/** A document as `GET /api/documents` returns it. */
export type DocumentDto = {
  id: string;
  filename: string;
  status: DocumentStatus;
  stage: string;
  failed_stage: string | null;
  page_count: number | null;
  error: string | null;
  created_at: string;
  metadata: { part_family: string | null; manufacturer: string | null };
  progress: { pages_done: number; pages_total: number } | null;
};

export type UploadResult = { document: DocumentDto; duplicate: boolean };

/** The name shown to people: the part family when the parser found one, else the filename. */
export const titleOf = (doc: DocumentDto): string => doc.metadata.part_family ?? doc.filename;

/** Documents the worker still has to finish: the list keeps refreshing while any exists. */
export const isActive = (doc: DocumentDto): boolean =>
  doc.status === "queued" || doc.status === "parsing" || doc.status === "indexing";

export async function listDocuments(signal?: AbortSignal): Promise<DocumentDto[]> {
  const res = await apiFetch(apiUrl("/documents"), { signal });
  return (await res.json()) as DocumentDto[];
}

/** One upload is one user action: the caller passes its own app_tid so it can show it. */
export async function uploadDocument(file: File, appTid: string): Promise<UploadResult> {
  const form = new FormData();
  form.append("file", file);
  const res = await apiFetch(apiUrl("/documents"), { method: "POST", body: form, appTid });
  const { duplicate, ...document } = (await res.json()) as DocumentDto & { duplicate: boolean };
  return { document, duplicate };
}

export async function deleteDocument(id: string): Promise<void> {
  await apiFetch(apiUrl(`/documents/${id}`), { method: "DELETE" });
}

export async function retryDocument(id: string): Promise<DocumentDto> {
  const res = await apiFetch(apiUrl(`/documents/${id}/retry`), { method: "POST" });
  return (await res.json()) as DocumentDto;
}
