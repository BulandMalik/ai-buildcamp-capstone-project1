import { useCallback, useEffect, useRef, useState } from "react";
import { describeError } from "../../shared/api";
import { config } from "../../config";
import { isActive, listDocuments, type DocumentDto } from "./api";

export type DocumentsState = {
  documents: DocumentDto[];
  /** The last load failed (shown with its ref); cleared by the next successful load. */
  error: { message: string; appTid?: string } | null;
  loaded: boolean;
  /** Put a document (for example a fresh upload or a retried one) into the list now. */
  put: (doc: DocumentDto) => void;
  remove: (id: string) => void;
};

/**
 * The document list. It is read once on mount and then every `config.pollIntervalMs`
 * for as long as some document is queued, parsing or indexing; it stops when all
 * documents are ready or failed, and starts again when `put` brings in an active one.
 */
export function useDocuments(): DocumentsState {
  const [documents, setDocuments] = useState<DocumentDto[]>([]);
  const [error, setError] = useState<DocumentsState["error"]>(null);
  const [loaded, setLoaded] = useState(false);
  const inFlight = useRef(false);

  const load = useCallback(async (signal: AbortSignal) => {
    if (inFlight.current) return; // never let a slow response overlap the next poll
    inFlight.current = true;
    try {
      const fresh = await listDocuments(signal);
      if (signal.aborted) return;
      setDocuments(fresh);
      setError(null);
      setLoaded(true);
    } catch (e) {
      if (!signal.aborted) {
        setError(describeError(e));
        setLoaded(true);
      }
    } finally {
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    void load(ctrl.signal);
    return () => ctrl.abort();
  }, [load]);

  const polling = documents.some(isActive);
  useEffect(() => {
    if (!polling) return;
    const ctrl = new AbortController();
    const timer = setInterval(() => void load(ctrl.signal), config.pollIntervalMs);
    return () => {
      clearInterval(timer);
      ctrl.abort();
    };
  }, [polling, load]);

  const put = useCallback((doc: DocumentDto) => {
    setDocuments((current) =>
      current.some((d) => d.id === doc.id)
        ? current.map((d) => (d.id === doc.id ? doc : d))
        : [...current, doc],
    );
  }, []);
  const remove = useCallback((id: string) => {
    setDocuments((current) => current.filter((d) => d.id !== id));
  }, []);

  return { documents, error, loaded, put, remove };
}
