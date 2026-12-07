import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, apiUrl, describeError } from "../../shared/api";
import { useEventBus } from "../../shared/events";
import { Button } from "../../shared/ui/Button";
import { ErrorText } from "../../shared/ui/ErrorText";
import type { BBox, ContentSource } from "../../shared/types";
import { HighlightOverlay } from "./HighlightOverlay";
import { PdfPage } from "./PdfPage";

export const ZOOM_LEVELS = [0.5, 0.75, 1, 1.25, 1.5, 2] as const;
const DEFAULT_ZOOM = 2; // index of 1 (100%)

type Open = {
  documentId: string;
  title?: string;
  page: number;
  highlight: { bboxes: BBox[]; source: ContentSource } | null;
};

type Loaded = { documentId: string; file: Blob } | { documentId: string; error: { message: string; appTid?: string } };

/** One page at a time, with the cited boxes highlighted. Driven by events from the bus. */
export function PdfViewer() {
  const bus = useEventBus();
  const [open, setOpen] = useState<Open | null>(null);
  const [zoomIndex, setZoomIndex] = useState(DEFAULT_ZOOM);
  const [pageCount, setPageCount] = useState<number | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const titles = useRef(new Map<string, string>());
  const body = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const offs = [
      bus.on("documents:selected", ({ documents }) => {
        for (const d of documents) titles.current.set(d.id, d.title);
      }),
      bus.on("document:open", ({ documentId, title }) => {
        if (title) titles.current.set(documentId, title);
        setOpen({ documentId, title, page: 1, highlight: null });
      }),
      bus.on("citation:open", ({ documentId, page, bboxes, source }) => {
        setOpen({ documentId, page, highlight: { bboxes, source } });
      }),
      bus.on("document:deleted", ({ documentId }) => {
        setOpen((cur) => (cur?.documentId === documentId ? null : cur));
      }),
    ];
    return () => offs.forEach((off) => off());
  }, [bus]);

  // Load the file when the open document changes. apiFetch sends the app_tid headers.
  const documentId = open?.documentId;
  useEffect(() => {
    if (!documentId) {
      setLoaded(null);
      return;
    }
    const ctrl = new AbortController();
    setLoaded(null);
    setPageCount(null);
    apiFetch(apiUrl(`/documents/${documentId}/file`), { signal: ctrl.signal })
      .then((res) => res.blob())
      .then(
        (file) => setLoaded({ documentId, file }),
        (e: unknown) => {
          if (!ctrl.signal.aborted) setLoaded({ documentId, error: describeError(e) });
        },
      );
    return () => ctrl.abort();
  }, [documentId]);

  const scrollToHighlight = useCallback(() => {
    body.current?.querySelector("[data-highlight]")?.scrollIntoView?.({ block: "center", inline: "center" });
  }, []);
  const highlight = open?.highlight;
  useEffect(() => {
    if (highlight) scrollToHighlight();
  }, [highlight, scrollToHighlight]);

  const file = loaded && "file" in loaded && loaded.documentId === documentId ? loaded.file : null;
  const failure = loaded && "error" in loaded && loaded.documentId === documentId ? loaded.error : null;

  if (!open) {
    return (
      <section className="viewer" aria-label="PDF viewer">
        <p className="hint">Open a document, or click a citation, to see the page here.</p>
      </section>
    );
  }

  const page = pageCount ? Math.min(Math.max(1, open.page), pageCount) : Math.max(1, open.page);
  const goto = (next: number) => setOpen({ ...open, page: next, highlight: null });
  const zoom = ZOOM_LEVELS[zoomIndex];
  const title = open.title ?? titles.current.get(open.documentId) ?? "Document";
  const onPage = open.highlight !== null && page === open.page;

  return (
    <section className="viewer" aria-label="PDF viewer">
      <header className="viewer-bar">
        <strong className="viewer-title">{title}</strong>
        <Button aria-label="Previous page" disabled={page <= 1} onClick={() => goto(page - 1)}>
          ‹
        </Button>
        <span data-testid="page-indicator">
          Page {page}
          {pageCount ? ` of ${pageCount}` : ""}
        </span>
        <Button
          aria-label="Next page"
          disabled={pageCount === null || page >= pageCount}
          onClick={() => goto(page + 1)}
        >
          ›
        </Button>
        <Button aria-label="Zoom out" disabled={zoomIndex === 0} onClick={() => setZoomIndex(zoomIndex - 1)}>
          −
        </Button>
        <span data-testid="zoom-indicator">{Math.round(zoom * 100)}%</span>
        <Button
          aria-label="Zoom in"
          disabled={zoomIndex === ZOOM_LEVELS.length - 1}
          onClick={() => setZoomIndex(zoomIndex + 1)}
        >
          +
        </Button>
        {onPage && open.highlight?.source === "vision_model" && (
          <span className="approximate">Approximate: read from a figure</span>
        )}
      </header>
      <div className="viewer-body" ref={body}>
        {failure && <ErrorText message={`Could not open the PDF: ${failure.message}`} appTid={failure.appTid} />}
        {!failure && !file && <p className="hint">Loading…</p>}
        {file && (
          <PdfPage
            file={file}
            pageNumber={page}
            scale={zoom}
            onLoaded={setPageCount}
            onError={(e) => setLoaded({ documentId: open.documentId, error: describeError(e) })}
            onRendered={scrollToHighlight}
          >
            {onPage && open.highlight && <HighlightOverlay bboxes={open.highlight.bboxes} />}
          </PdfPage>
        )}
      </div>
    </section>
  );
}
