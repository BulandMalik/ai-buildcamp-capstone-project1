import { render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

afterEach(() => vi.restoreAllMocks());

test("shows API status from /api/health", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), { status: 200 }),
  );
  render(<App />);
  expect(await screen.findByText("API ok (v0.1.0)")).toBeTruthy();
});

test("shows an error when the API is down", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("", { status: 503 }));
  render(<App />);
  expect(await screen.findByRole("alert")).toBeTruthy();
});
