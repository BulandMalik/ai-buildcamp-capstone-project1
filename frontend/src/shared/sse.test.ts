import { expect, test } from "vitest";
import { readSse } from "./sse";

function streamOf(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body);
}

async function collect(chunks: string[]): Promise<[string, unknown][]> {
  const seen: [string, unknown][] = [];
  await readSse(streamOf(chunks), (event, data) => seen.push([event, data]));
  return seen;
}

test("parses frames in order", async () => {
  const seen = await collect([
    'event: step\ndata: {"step":"Searching"}\n\nevent: token\ndata: {"text":"Hi"}\n\n',
  ]);
  expect(seen).toEqual([
    ["step", { step: "Searching" }],
    ["token", { text: "Hi" }],
  ]);
});

test("a frame split across chunks is reassembled", async () => {
  const seen = await collect(['event: tok', 'en\ndata: {"te', 'xt":"a"}\n', "\n"]);
  expect(seen).toEqual([["token", { text: "a" }]]);
});

test("a multi-byte character split across chunks survives", async () => {
  const bytes = new TextEncoder().encode('event: token\ndata: {"text":"µF"}\n\n');
  const cut = bytes.indexOf(0xb5); // the second byte of "µ" is inside the character
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(bytes.slice(0, cut));
      controller.enqueue(bytes.slice(cut));
      controller.close();
    },
  });
  const seen: unknown[] = [];
  await readSse(new Response(body), (_event, data) => seen.push(data));
  expect(seen).toEqual([{ text: "µF" }]);
});

test("CRLF line endings, even split between chunks, work", async () => {
  const seen = await collect(['event: token\r\ndata: {"text":"a"}\r', "\n\r\n"]);
  expect(seen).toEqual([["token", { text: "a" }]]);
});

test("multi-line data is joined with a newline", async () => {
  const seen = await collect(["event: x\ndata: line one\ndata: line two\n\n"]);
  expect(seen).toEqual([["x", "line one\nline two"]]);
});

test("comments and data-less frames are ignored; a missing event name is 'message'", async () => {
  const seen = await collect([": keep-alive\n\nevent: ping\n\ndata: 1\n\n"]);
  expect(seen).toEqual([["message", 1]]);
});

test("a last frame without the closing blank line is still delivered", async () => {
  const seen = await collect(['event: final\ndata: {"kind":"cited"}']);
  expect(seen).toEqual([["final", { kind: "cited" }]]);
});

test("an empty body ends without events", async () => {
  expect(await collect([])).toEqual([]);
});
