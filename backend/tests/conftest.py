from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from procurement_app.library.domain.models import Document
from procurement_app.shared.kernel import BBox, Passage, Provenance


@pytest.fixture
def new_document() -> Document:
    return Document.register(uuid4(), "sit7101.pdf", "a" * 64, datetime.now(UTC))


def make_passage(text: str = "VDD max 3.47 V", page: int = 5) -> Passage:
    return Passage(
        document_id=uuid4(),
        text=text,
        provenance=(Provenance(page, BBox(0.1, 0.2, 0.9, 0.3)),),
        section_path=("DC Characteristics",),
        score=1.0,
    )


@pytest.fixture(autouse=True)
def local_models_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never need cloud credentials: run every test against local Ollama
    settings unless the test sets something else."""
    import os

    for key in list(os.environ):
        if key.startswith("PROCUREMENT_"):
            monkeypatch.delenv(key)
    # Never read the developer's .env (real keys; and its values would change results).
    from procurement_app.bootstrap.settings import Settings

    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("PROCUREMENT_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("PROCUREMENT_EMBEDDING_PROVIDER", "ollama")
