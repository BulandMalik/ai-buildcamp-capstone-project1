import { useState } from "react";
import { describeError } from "../../shared/api";
import { Button } from "../../shared/ui/Button";
import { ErrorText } from "../../shared/ui/ErrorText";
import { deleteDocument, retryDocument, titleOf, type DocumentDto } from "./api";

type Props = {
  doc: DocumentDto;
  onRetried: (doc: DocumentDto) => void;
  onDeleted: (id: string) => void;
};

/** Delete (after a confirmation) for every document, Retry only for failed ones. */
export function DocumentActions({ doc, onRetried, onDeleted }: Props) {
  const [busy, setBusy] = useState<"retry" | "delete" | null>(null);
  const [error, setError] = useState<{ message: string; appTid?: string } | null>(null);

  async function run(kind: "retry" | "delete", action: () => Promise<void>) {
    setBusy(kind);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(describeError(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="doc-actions">
      {doc.status === "failed" && (
        <Button
          disabled={busy !== null}
          onClick={() => run("retry", async () => onRetried(await retryDocument(doc.id)))}
        >
          {busy === "retry" ? "Retrying…" : "Retry"}
        </Button>
      )}
      <Button
        variant="danger"
        disabled={busy !== null}
        aria-label={`Delete ${titleOf(doc)}`}
        onClick={() => {
          if (!window.confirm(`Delete "${titleOf(doc)}"? This cannot be undone.`)) return;
          void run("delete", async () => {
            await deleteDocument(doc.id);
            onDeleted(doc.id);
          });
        }}
      >
        {busy === "delete" ? "Deleting…" : "Delete"}
      </Button>
      {error && <ErrorText message={error.message} appTid={error.appTid} />}
    </div>
  );
}
