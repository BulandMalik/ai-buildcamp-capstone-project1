import { useRef, useState, type DragEvent } from "react";
import { describeError, newAppTid } from "../../shared/api";
import { ErrorText } from "../../shared/ui/ErrorText";
import { uploadDocument, type DocumentDto } from "./api";

type Note = { id: number; kind: "error" | "info"; message: string; appTid?: string };

/** Drop PDFs here or pick them; each file is its own upload with its own app_tid. */
export function UploadDropzone({ onUploaded }: { onUploaded: (doc: DocumentDto) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const noteId = useRef(0);
  const [over, setOver] = useState(false);
  const [uploading, setUploading] = useState(0);
  const [notes, setNotes] = useState<Note[]>([]);

  const note = (n: Omit<Note, "id">) => setNotes((cur) => [...cur, { ...n, id: ++noteId.current }]);

  async function upload(files: File[]) {
    setNotes([]);
    setUploading((n) => n + files.length);
    for (const file of files) {
      const appTid = newAppTid();
      try {
        const { document, duplicate } = await uploadDocument(file, appTid);
        onUploaded(document);
        if (duplicate) note({ kind: "info", message: `${file.name} was already uploaded.` });
      } catch (e) {
        const { message } = describeError(e);
        note({ kind: "error", message: `${file.name}: ${message}`, appTid });
      } finally {
        setUploading((n) => n - 1);
      }
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    const files = Array.from(event.dataTransfer.files);
    if (files.length > 0) void upload(files);
  }

  return (
    <section className="dropzone-wrap" aria-label="Upload datasheets">
      <div
        className={`dropzone${over ? " dropzone-over" : ""}`}
        data-testid="dropzone"
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <p>Drop datasheet PDFs here</p>
        <label className="btn btn-primary">
          Choose files
          <input
            ref={input}
            type="file"
            accept="application/pdf,.pdf"
            multiple
            className="visually-hidden"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = ""; // allows choosing the same file again
              if (files.length > 0) void upload(files);
            }}
          />
        </label>
        {uploading > 0 && <p role="status">Uploading {uploading} file(s)…</p>}
      </div>
      {notes.map((n) =>
        n.kind === "error" ? (
          <ErrorText key={n.id} message={n.message} appTid={n.appTid} />
        ) : (
          <p key={n.id} role="status" className="notice">
            {n.message}
          </p>
        ),
      )}
    </section>
  );
}
