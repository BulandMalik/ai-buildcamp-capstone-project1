import { afterEach, expect, test, vi } from "vitest";
import { APP_TID_HEADER, ApiError, apiFetch, apiUrl, newAppTid, traceparent } from "./api";

afterEach(() => vi.restoreAllMocks());

test("app_tid is a W3C trace id", () => {
  const tid = newAppTid();
  expect(tid).toMatch(/^[0-9a-f]{32}$/);
  expect(newAppTid()).not.toBe(tid);
  expect(traceparent(tid)).toMatch(new RegExp(`^00-${tid}-[0-9a-f]{16}-01$`));
});

test("every request carries the same app_tid in both headers", async () => {
  const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}"));
  await apiFetch("/api/x", { appTid: "4bf92f3577b34da6a3ce929d0e0e4736" });
  const headers = new Headers(spy.mock.calls[0][1]?.headers);
  expect(headers.get(APP_TID_HEADER)).toBe("4bf92f3577b34da6a3ce929d0e0e4736");
  expect(headers.get("traceparent")).toContain("-4bf92f3577b34da6a3ce929d0e0e4736-");
});

test("errors include the app_tid as a reference", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("", { status: 503 }));
  const err = await apiFetch("/api/x", { appTid: "a".repeat(32) }).catch((e: unknown) => e);
  expect(err).toBeInstanceOf(ApiError);
  expect((err as ApiError).message).toContain(`ref ${"a".repeat(32)}`);
});

test("apiUrl uses the configured base path", () => {
  expect(apiUrl("/health")).toBe("/api/health");
  expect(apiUrl("documents")).toBe("/api/documents");
});
