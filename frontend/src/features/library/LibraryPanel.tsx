import { useEffect, useMemo, useState } from "react";
import { useEventBus } from "../../shared/events";
import { Badge } from "../../shared/ui/Badge";
import { ErrorText } from "../../shared/ui/ErrorText";
import { titleOf, type DocumentDto } from "./api";
import { DocumentActions } from "./DocumentActions";
import { IngestionTimeline } from "./IngestionTimeline";
import { UploadDropzone } from "./UploadDropzone";
import { useDocuments } from "./useDocuments";

/** The most documents chat accepts in one question (POST /api/chat). */
export const MAX_SELECTED = 20;

const TONE = { queued: "neutral", parsing: "info", indexing: "info", ready: "good", failed: "bad" } as const;

export function LibraryPanel() {
  const bus = useEventBus();
  const { documents, error, loaded, put, remove } = useDocuments();
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());

  // Only ready documents can be searched; drop ids that are gone or no longer ready.
  const selected = useMemo(
    () => documents.filter((d) => d.status === "ready" && chosen.has(d.id)),
    [documents, chosen],
  );
  const selectionKey = selected.map((d) => `${d.id}:${titleOf(d)}`).join("|");
  useEffect(() => {
    bus.emit("documents:selected", {
      documents: selected.map((d) => ({ id: d.id, title: titleOf(d) })),
    });
    // `selectionKey` captures everything `selected` contributes.
  }, [bus, selectionKey]);

  function toggle(id: string) {
    setChosen((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id);
      else if (next.size < MAX_SELECTED) next.add(id);
      return next;
    });
  }

  function onDeleted(id: string) {
    remove(id);
    setChosen((cur) => {
      const next = new Set(cur);
      next.delete(id);
      return next;
    });
    bus.emit("document:deleted", { documentId: id });
  }

  const full = selected.length >= MAX_SELECTED;
  return (
    <section className="library" aria-label="Documents">
      <h2>Documents</h2>
      <UploadDropzone onUploaded={put} />
      {error && <ErrorText message={`Could not load documents: ${error.message}`} appTid={error.appTid} />}
      {loaded && !error && documents.length === 0 && (
        <p className="hint">No documents yet. Drop a datasheet PDF above to start.</p>
      )}
      <ul className="doc-list">
        {documents.map((doc) => (
          <DocumentRow
            key={doc.id}
            doc={doc}
            checked={selected.some((d) => d.id === doc.id)}
            disabledCheck={full && !chosen.has(doc.id)}
            onToggle={() => toggle(doc.id)}
            onOpen={() => bus.emit("document:open", { documentId: doc.id, title: titleOf(doc) })}
            onRetried={put}
            onDeleted={onDeleted}
          />
        ))}
      </ul>
      {full && <p className="hint">At most {MAX_SELECTED} documents can be searched at once.</p>}
    </section>
  );
}

type RowProps = {
  doc: DocumentDto;
  checked: boolean;
  disabledCheck: boolean;
  onToggle: () => void;
  onOpen: () => void;
  onRetried: (doc: DocumentDto) => void;
  onDeleted: (id: string) => void;
};

function DocumentRow({ doc, checked, disabledCheck, onToggle, onOpen, onRetried, onDeleted }: RowProps) {
  const title = titleOf(doc);
  return (
    <li className="doc-row" data-status={doc.status}>
      <div className="doc-head">
        <input
          type="checkbox"
          aria-label={`Search ${title}`}
          checked={checked}
          disabled={doc.status !== "ready" || disabledCheck}
          onChange={onToggle}
        />
        <button type="button" className="doc-title" onClick={onOpen} title={doc.filename}>
          {title}
        </button>
        <Badge tone={TONE[doc.status]}>{doc.status}</Badge>
      </div>
      {doc.status !== "ready" && <IngestionTimeline doc={doc} />}
      {doc.status === "failed" && doc.error && (
        <p className="doc-error">
          {doc.error}
          {doc.failed_stage && <span> (failed while {doc.failed_stage})</span>}
        </p>
      )}
      <DocumentActions doc={doc} onRetried={onRetried} onDeleted={onDeleted} />
    </li>
  );
}
