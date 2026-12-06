// Reads a Server-Sent Events response (`event: name\ndata: json\n\n` frames) from fetch.
// EventSource cannot send a POST body or custom headers, so the stream is parsed here.

/** Called once per frame. `data` is the parsed JSON, or the raw text if it is not JSON. */
export type SseHandler = (event: string, data: unknown) => void;

function parseFrame(block: string): { event: string; data: unknown } | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line === "" || line.startsWith(":")) continue; // blank line or comment
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    // A single space after the colon is not part of the value.
    const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  if (data.length === 0) return null; // a frame without data is only a keep-alive
  const text = data.join("\n");
  try {
    return { event, data: JSON.parse(text) as unknown };
  } catch {
    return { event, data: text };
  }
}

/** Feeds every frame of `res.body` to `onEvent`; resolves when the stream ends. */
export async function readSse(res: Response, onEvent: SseHandler): Promise<void> {
  if (!res.body) return;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const flush = (final: boolean) => {
    // CRLF is normalised on the whole buffer, so a "\r" and "\n" split across chunks join up.
    buffer = buffer.replace(/\r\n/g, "\n");
    let end = buffer.indexOf("\n\n");
    while (end !== -1) {
      const frame = parseFrame(buffer.slice(0, end));
      buffer = buffer.slice(end + 2);
      if (frame) onEvent(frame.event, frame.data);
      end = buffer.indexOf("\n\n");
    }
    if (final && buffer.trim() !== "") {
      const frame = parseFrame(buffer);
      buffer = "";
      if (frame) onEvent(frame.event, frame.data);
    }
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    flush(false);
  }
  buffer += decoder.decode();
  flush(true);
}
