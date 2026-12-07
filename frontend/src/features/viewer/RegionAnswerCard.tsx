import { useEffect, useRef, useState, type FormEvent } from "react";
import { describeError } from "../../shared/api";
import type { SelectedRegion } from "../../shared/types";
import { Button } from "../../shared/ui/Button";
import { ErrorText } from "../../shared/ui/ErrorText";
import { askRegion, type RegionAnswer } from "./api";

export const VERIFY_LABEL = "Vision model reading — verify against the figure";

type Result = { answer: RegionAnswer } | { error: { message: string; appTid?: string } };

/** Ask the vision model about the selected region and show its answer next to the exact crop it
 * saw. Mount with `key` = the region, so a new selection starts clean. Everything shown from
 * the server is rendered as text; the crop is an `<img>` with a fixed `data:image/png` prefix. */
export function RegionAnswerCard({ region, onClear }: { region: SelectedRegion; onClear: () => void }) {
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const abort = useRef<AbortController | null>(null);

  // A new selection, closing diagram mode or leaving the page cancels a running request.
  useEffect(() => () => abort.current?.abort(), []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const text = question.trim();
    if (!text || asking) return;
    const ctrl = new AbortController();
    abort.current = ctrl;
    setAsking(true);
    setResult(null);
    try {
      const answer = await askRegion(region.documentId, { page: region.page, bbox: region.bbox, question: text }, ctrl.signal);
      if (!ctrl.signal.aborted) setResult({ answer });
    } catch (e) {
      if (!ctrl.signal.aborted) setResult({ error: describeError(e) });
    } finally {
      if (!ctrl.signal.aborted) setAsking(false);
    }
  }

  const what = region.label ? `${region.label} on page ${region.page}` : `Region on page ${region.page}`;
  return (
    <div className="region-card" aria-label="Selected region">
      <div className="region-card-head">
        <strong>{what}</strong>
        <Button onClick={onClear}>Clear selection</Button>
      </div>
      <form className="region-ask" onSubmit={submit}>
        <input
          aria-label="Region question"
          type="text"
          maxLength={2000}
          value={question}
          disabled={asking}
          placeholder="Ask about this region, e.g. which pin is CLK?"
          onChange={(e) => setQuestion(e.target.value)}
        />
        <Button type="submit" variant="primary" disabled={asking || question.trim() === ""}>
          {asking ? "Asking…" : "Ask region"}
        </Button>
      </form>
      {result && "error" in result && <ErrorText message={result.error.message} appTid={result.error.appTid} />}
      {result && "answer" in result && (
        <div className="region-answer" aria-label="Region answer">
          <img
            className="region-crop"
            alt="The crop the vision model saw"
            src={`data:image/png;base64,${result.answer.cropPngBase64}`}
          />
          <span className="approximate">{VERIFY_LABEL}</span>
          <p className="answer-text">{result.answer.answer}</p>
        </div>
      )}
    </div>
  );
}
