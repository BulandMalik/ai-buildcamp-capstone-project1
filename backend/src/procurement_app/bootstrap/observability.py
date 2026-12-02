"""Tracing to a self-hosted Langfuse (add-on file `compose.observability.yml`).

Off unless `PROCUREMENT_LANGFUSE_ENABLED=true`. Traces stay on this machine: the
Langfuse containers have no published ports except the UI on 127.0.0.1:3000, and
media upload is disabled so page crops are not copied into traces.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from procurement_app.bootstrap.settings import Settings

_SECRET = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|pk-lf-[A-Za-z0-9\-]{8,}|"
    r"(?i:api[-_]?key|password|secret)\s*[:=]\s*\S+)"
)


def redact_secrets(*, data: Any, **_: Any) -> Any:
    """Langfuse `mask` hook: strip anything that looks like a credential before export."""
    if isinstance(data, str):
        return _SECRET.sub("[REDACTED]", data)
    if isinstance(data, dict):
        return {k: redact_secrets(data=v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [redact_secrets(data=v) for v in data]
    return data


class TraceCallbacks:
    """Per-run callbacks for the assistant: `callbacks_for(app_tid)`.

    The Langfuse client is created once. Each run gets a Langfuse handler whose trace
    id *is* the app_tid, so a trace found in logs, Postgres or Grafana opens directly
    in Langfuse, plus any always-on handlers (e.g. model KPIs).
    """

    def __init__(self, settings: Settings, always: Sequence[BaseCallbackHandler] = ()) -> None:
        self._always = list(always)
        self._public_key: str | None = None
        if not settings.langfuse_enabled:
            return
        from langfuse import Langfuse

        assert settings.langfuse_secret_key is not None  # noqa: S101 - validated by Settings
        os.environ.setdefault("LANGFUSE_MEDIA_UPLOAD_ENABLED", "false")
        Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key.get_secret_value(),
            base_url=settings.langfuse_base_url,
            environment=settings.langfuse_environment,
            mask=redact_secrets,
        )
        self._public_key = settings.langfuse_public_key

    def __call__(self, app_tid: str) -> list[BaseCallbackHandler]:
        if self._public_key is None:
            return list(self._always)
        from langfuse.langchain import CallbackHandler

        handler = CallbackHandler(public_key=self._public_key, trace_context={"trace_id": app_tid})
        return [handler, *self._always]
