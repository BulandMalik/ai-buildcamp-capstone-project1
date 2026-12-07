import { useEffect, useRef, useState, type FormEvent } from "react";
import { useEventBus, type DocumentRef } from "../../shared/events";
import type { SelectedRegion } from "../../shared/types";
import { Button } from "../../shared/ui/Button";
import { AnswerView } from "./AnswerView";
import { useChat } from "./useChat";

export function ChatPanel() {
  const bus = useEventBus();
  const { turns, streaming, send } = useChat();
  const [selected, setSelected] = useState<DocumentRef[]>([]);
  // Titles of every document seen so far, so old answers keep their chip names.
  const [titles, setTitles] = useState<ReadonlyMap<string, string>>(new Map());
  const [question, setQuestion] = useState("");
  // Diagram mode: set by the toggle here or in the viewer, and the region picked in the viewer.
  const [diagram, setDiagram] = useState(false);
  const [region, setRegion] = useState<SelectedRegion | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(
    () =>
      bus.on("documents:selected", ({ documents }) => {
        setSelected(documents);
        setTitles((cur) => new Map([...cur, ...documents.map((d): [string, string] => [d.id, d.title])]));
      }),
    [bus],
  );

  useEffect(() => bus.on("diagram:mode", ({ enabled }) => setDiagram(enabled)), [bus]);
  useEffect(() => bus.on("region:selected", ({ region: next }) => setRegion(next)), [bus]);

  // The region goes with the question only in diagram mode and when its document is ticked.
  const activeRegion = diagram && region && selected.some((d) => d.id === region.documentId) ? region : null;
  const regionNotTicked = diagram && region !== null && activeRegion === null;
  const regionTitle = region ? (titles.get(region.documentId) ?? "Document") : "";

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [turns]);

  const canAsk = selected.length > 0 && !streaming && question.trim() !== "";
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!canAsk) return;
    const text = question;
    setQuestion("");
    void send(text, selected.map((d) => d.id), activeRegion);
  }

  return (
    <section className="chat" aria-label="Assistant">
      <h2>Ask your datasheets</h2>
      <div className="turns" aria-live="polite">
        {turns.length === 0 && <p className="hint">Ask about parts, packages, ratings or ordering codes.</p>}
        {turns.map((turn) => (
          <AnswerView key={turn.id} turn={turn} titles={titles} />
        ))}
        <div ref={end} />
      </div>
      {selected.length === 0 && <p className="hint">Select at least one ready document to ask a question.</p>}
      <div className="chat-tools">
        <Button
          aria-pressed={diagram}
          variant={diagram ? "primary" : "plain"}
          onClick={() => bus.emit("diagram:mode", { enabled: !diagram })}
        >
          Diagram mode
        </Button>
        {diagram && !region && (
          <span className="hint">Select a figure or table in the viewer, then ask about it.</span>
        )}
      </div>
      {activeRegion && (
        <div className="region-pill" aria-label="Active region">
          <span>
            Region: {regionTitle}, page {activeRegion.page}
            {activeRegion.label ? ` (${activeRegion.label.toLowerCase()})` : ""}
          </span>
          <Button aria-label="Clear region" onClick={() => bus.emit("region:selected", { region: null })}>
            ×
          </Button>
        </div>
      )}
      {regionNotTicked && (
        <p className="hint">
          The selected region is in {regionTitle}, which is not ticked in the library. Tick it to ask about the
          region.
        </p>
      )}
      <form className="ask" onSubmit={submit}>
        <textarea
          aria-label="Question"
          rows={2}
          maxLength={2000}
          value={question}
          disabled={streaming || selected.length === 0}
          placeholder={selected.length === 0 ? "Select a document first" : "Ask a question"}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <Button type="submit" variant="primary" disabled={!canAsk}>
          {streaming ? "Answering…" : "Ask"}
        </Button>
      </form>
    </section>
  );
}
