// Helpers for tests only (nothing in the app imports this file).
import { vi } from "vitest";

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** An SSE response whose body arrives as the given chunks (frames may be split anywhere). */
export function sseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

export function frame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

export type Call = { method: string; url: string; init: RequestInit; headers: Headers };

/** Replaces fetch; `handler` answers by method and URL. Returns the recorded calls. */
export function mockFetch(
  handler: (call: Call) => Response | Promise<Response>,
): { calls: Call[] } {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init = {}) => {
    const call: Call = {
      method: (init.method ?? "GET").toUpperCase(),
      url: String(input),
      init,
      headers: new Headers(init.headers),
    };
    calls.push(call);
    return handler(call);
  });
  return { calls };
}
