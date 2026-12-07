// The only file that imports react-pdf (and so pdf.js). Everything else renders through
// this component, which keeps the PDF library replaceable and easy to stub in tests.
import type { ReactNode } from "react";
import { Document, Page, pdfjs } from "react-pdf";

// The worker comes from the same package react-pdf uses, so the versions always match.
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

// A PDF can be hostile: never let pdf.js evaluate font programs as code. Module-level so
// react-pdf does not reload the document on every render.
const OPTIONS = { isEvalSupported: false } as const;

type Props = {
  /** The PDF bytes. Keep the same object between renders, or the document reloads. */
  file: Blob;
  pageNumber: number;
  /** 1 = 100%: the page is drawn at its natural size times this factor. */
  scale: number;
  onLoaded: (pageCount: number) => void;
  onError: (error: Error) => void;
  /** The page canvas finished drawing (its size is final for this scale). */
  onRendered?: () => void;
  /** Drawn on top of the page, in a box that is exactly as large as the page. */
  children?: ReactNode;
};

export function PdfPage({ file, pageNumber, scale, onLoaded, onError, onRendered, children }: Props) {
  return (
    <div className="pdf-page">
      <Document
        file={file}
        options={OPTIONS}
        onLoadSuccess={(pdf) => onLoaded(pdf.numPages)}
        onLoadError={onError}
        loading={<p className="hint">Loading PDF…</p>}
        error={<p className="hint">The PDF could not be shown.</p>}
      >
        <Page
          pageNumber={pageNumber}
          scale={scale}
          renderTextLayer={false}
          renderAnnotationLayer={false}
          onRenderSuccess={onRendered}
        />
      </Document>
      {children}
    </div>
  );
}
