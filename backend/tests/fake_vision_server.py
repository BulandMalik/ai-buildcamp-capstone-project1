"""A fake OpenAI-compatible `/v1/chat/completions` server for vision tests (no network)."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

KEY = "sk-test-secret-key"


@dataclass
class FakeVisionServer:
    """Programmable `/v1/chat/completions`: `plan` holds the status codes to answer with
    (default 200). A 200 answers `reply` with token usage."""

    reply: str | None = "Pin 6 is CLK."
    plan: list[int] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)

    def answer(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        status = self.plan.pop(0) if self.plan else 200
        if status == 429:
            return 429, {"error": {"message": "rate limited", "type": "rate_limit"}}
        if status == 401:
            return 401, {"error": {"message": f"Incorrect API key provided: {KEY}"}}
        if status != 200:
            return status, {"error": {"message": "boom with data:image/png;base64,AAAA"}}
        return 200, {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "created": 0,
            "model": body["model"],
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": self.reply},
                }
            ],
            "usage": {"prompt_tokens": 120, "completion_tokens": 7, "total_tokens": 127},
        }


@contextmanager
def serve(fake: FakeVisionServer) -> Iterator[str]:
    """Run `fake` on a local port; yields its OpenAI base URL."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fake.requests.append(body)
            status, payload = fake.answer(body)
            raw = json.dumps(payload).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                if status == 429:
                    self.send_header("retry-after-ms", "5")
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format: str, *args: object) -> None:
            return None

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=lambda: httpd.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}/v1"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
