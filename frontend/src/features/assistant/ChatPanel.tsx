import { useEffect, useRef, useState, type FormEvent } from "react";
import { useEventBus, type DocumentRef } from "../../shared/events";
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
  const end = useRef<HTMLDivElement>(null);

  useEffect(
    () =>
      bus.on("documents:selected", ({ documents }) => {
        setSelected(documents);
        setTitles((cur) => new Map([...cur, ...documents.map((d): [string, string] => [d.id, d.title])]));
      }),
    [bus],
  );

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [turns]);

  const canAsk = selected.length > 0 && !streaming && question.trim() !== "";
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!canAsk) return;
    const text = question;
    setQuestion("");
    void send(text, selected.map((d) => d.id));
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
