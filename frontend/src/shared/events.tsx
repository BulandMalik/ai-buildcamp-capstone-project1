// A small typed event bus: the only way features talk to each other (besides routes).
// Features import this module, never each other (checked by src/architecture.test.ts).
import { createContext, createElement, useContext, useMemo, type ReactNode } from "react";
import type { BBox, ContentSource, SelectedRegion } from "./types";

export type DocumentRef = { id: string; title: string };

/** Every event, with its payload. Add new cross-feature events here. */
export type EventMap = {
  /** A citation was clicked: show this page and highlight these boxes. */
  "citation:open": { documentId: string; page: number; bboxes: BBox[]; source: ContentSource };
  /** A document was chosen in the library: show it from page 1. */
  "document:open": { documentId: string; title?: string };
  /** The set of documents chat may search changed (replayed to late subscribers). */
  "documents:selected": { documents: DocumentRef[] };
  /** A document was deleted. */
  "document:deleted": { documentId: string };
  /** Diagram mode was switched on or off (state; replayed to late subscribers). */
  "diagram:mode": { enabled: boolean };
  /** The region selected in the viewer changed; `null` clears it (state; replayed). */
  "region:selected": { region: SelectedRegion | null };
};

type Handler<K extends keyof EventMap> = (payload: EventMap[K]) => void;

export type EventBus = {
  /** Subscribes; returns the function that unsubscribes. */
  on<K extends keyof EventMap>(type: K, handler: Handler<K>): () => void;
  emit<K extends keyof EventMap>(type: K, payload: EventMap[K]): void;
};

// State events: a subscriber that arrives after the last emit still gets the current value.
const REPLAYED: ReadonlySet<keyof EventMap> = new Set([
  "documents:selected",
  "diagram:mode",
  "region:selected",
]);

export function createEventBus(): EventBus {
  const handlers = new Map<keyof EventMap, Set<(payload: never) => void>>();
  const last = new Map<keyof EventMap, unknown>();
  return {
    on(type, handler) {
      const set = handlers.get(type) ?? new Set();
      handlers.set(type, set);
      set.add(handler as (payload: never) => void);
      if (REPLAYED.has(type) && last.has(type)) handler(last.get(type) as EventMap[typeof type]);
      return () => {
        set.delete(handler as (payload: never) => void);
      };
    },
    emit(type, payload) {
      if (REPLAYED.has(type)) last.set(type, payload);
      for (const handler of [...(handlers.get(type) ?? [])]) {
        (handler as Handler<typeof type>)(payload);
      }
    },
  };
}

const BusContext = createContext<EventBus | null>(null);

export function EventBusProvider({ bus, children }: { bus?: EventBus; children: ReactNode }) {
  const value = useMemo(() => bus ?? createEventBus(), [bus]);
  return createElement(BusContext.Provider, { value }, children);
}

export function useEventBus(): EventBus {
  const bus = useContext(BusContext);
  if (!bus) throw new Error("useEventBus needs an <EventBusProvider>");
  return bus;
}
