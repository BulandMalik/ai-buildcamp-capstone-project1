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

test("diagram mode and the selected region are state events: replayed to a late subscriber", () => {
  const bus = createEventBus();
  const region = { documentId: "a", page: 2, bbox: [0.1, 0.1, 0.5, 0.5] as [number, number, number, number] };
  bus.emit("diagram:mode", { enabled: true });
  bus.emit("region:selected", { region });
  const mode = vi.fn();
  const selected = vi.fn();
  bus.on("diagram:mode", mode);
  bus.on("region:selected", selected);
  expect(mode).toHaveBeenCalledWith({ enabled: true });
  expect(selected).toHaveBeenCalledWith({ region });

  bus.emit("region:selected", { region: null });
  const later = vi.fn();
  bus.on("region:selected", later);
  expect(later).toHaveBeenCalledWith({ region: null });
});
