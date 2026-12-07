import { render } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { EventBusProvider, createEventBus, useEventBus } from "./events";

test("subscribers receive payloads until they unsubscribe", () => {
  const bus = createEventBus();
  const handler = vi.fn();
  const off = bus.on("document:deleted", handler);
  bus.emit("document:deleted", { documentId: "a" });
  off();
  bus.emit("document:deleted", { documentId: "b" });
  expect(handler).toHaveBeenCalledTimes(1);
  expect(handler).toHaveBeenCalledWith({ documentId: "a" });
});

test("events of other types are not delivered", () => {
  const bus = createEventBus();
  const handler = vi.fn();
  bus.on("document:open", handler);
  bus.emit("document:deleted", { documentId: "a" });
  expect(handler).not.toHaveBeenCalled();
});

test("documents:selected is replayed to a late subscriber, other events are not", () => {
  const bus = createEventBus();
  bus.emit("documents:selected", { documents: [{ id: "a", title: "A" }] });
  bus.emit("document:deleted", { documentId: "a" });
  const selected = vi.fn();
  const deleted = vi.fn();
  bus.on("documents:selected", selected);
  bus.on("document:deleted", deleted);
  expect(selected).toHaveBeenCalledWith({ documents: [{ id: "a", title: "A" }] });
  expect(deleted).not.toHaveBeenCalled();
});

test("a handler may unsubscribe while an event is delivered", () => {
  const bus = createEventBus();
  const second = vi.fn();
  const off = bus.on("document:open", () => off());
  bus.on("document:open", second);
  bus.emit("document:open", { documentId: "a" });
  expect(second).toHaveBeenCalled();
});

test("useEventBus needs a provider and shares one bus below it", () => {
  const seen: unknown[] = [];
  function Probe() {
    seen.push(useEventBus());
    return null;
  }
  vi.spyOn(console, "error").mockImplementation(() => {});
  expect(() => render(<Probe />)).toThrow("EventBusProvider");
  vi.restoreAllMocks();
  const bus = createEventBus();
  render(
    <EventBusProvider bus={bus}>
      <Probe />
    </EventBusProvider>,
  );
  expect(seen.at(-1)).toBe(bus);
});
