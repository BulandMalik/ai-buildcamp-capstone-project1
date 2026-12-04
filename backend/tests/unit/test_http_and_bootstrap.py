from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from procurement_app import __version__
from procurement_app.bootstrap.container import build_container
from procurement_app.bootstrap.main import create_app
from procurement_app.bootstrap.settings import (
    ModelProvider,
    OcrEngine,
    OcrMode,
    Settings,
    VectorStoreKind,
)


@pytest.fixture
def client() -> TestClient:
    settings = Settings(_env_file=None)
    return TestClient(create_app(build_container(settings)), base_url="http://localhost")


def test_health_returns_ok_and_version(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_unknown_route_is_404(client: TestClient) -> None:
    assert client.get("/api/nope").status_code == 404


def test_api_serves_only_the_configured_host_names(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None).allowed_hosts == ["localhost", "127.0.0.1"]
    monkeypatch.setenv("PROCUREMENT_ALLOWED_HOSTS", '["procurement.lan", "*.home.arpa"]')
    client = TestClient(create_app(build_container(Settings(_env_file=None))))

    def status(host: str) -> int:
        return client.get("/api/health", headers={"Host": host}).status_code

    assert status("procurement.lan:8080") == 200 and status("nas.home.arpa") == 200
    assert status("localhost") == 200 and status("127.0.0.1:8000") == 200  # always served
    assert status("evil.example") == 400 and status("testserver") == 400


@pytest.mark.parametrize("hosts", ['["*"]', '[""]', '["evil.example/x"]', '["a b"]'])
def test_allowed_hosts_reject_wildcards_and_junk(
    monkeypatch: pytest.MonkeyPatch, hosts: str
) -> None:
    monkeypatch.setenv("PROCUREMENT_ALLOWED_HOSTS", hosts)
    with pytest.raises(ValidationError, match="allowed_hosts"):
        Settings(_env_file=None)


def test_settings_defaults() -> None:
    s = Settings(_env_file=None)
    assert s.ocr_mode is OcrMode.AUTO
    assert s.ocr_engine is OcrEngine.RAPIDOCR
    assert s.vector_store is VectorStoreKind.PGVECTOR
    assert s.figure_enrichment is True
    assert s.formula_enrichment is False
    assert s.embedding_dim == 1024


def test_default_provider_is_azure_and_needs_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PROCUREMENT_LLM_PROVIDER")
    monkeypatch.delenv("PROCUREMENT_EMBEDDING_PROVIDER")
    with pytest.raises(ValidationError, match="ALLOW_EXTERNAL_MODELS"):
        Settings(_env_file=None)
    monkeypatch.setenv("PROCUREMENT_ALLOW_EXTERNAL_MODELS", "true")
    with pytest.raises(ValidationError, match="AZURE_OPENAI_ENDPOINT"):
        Settings(_env_file=None)
    monkeypatch.setenv("PROCUREMENT_AZURE_OPENAI_ENDPOINT", "https://r.openai.azure.com")
    monkeypatch.setenv("PROCUREMENT_AZURE_OPENAI_API_KEY", "az-test")
    s = Settings(_env_file=None)
    assert s.llm_provider is s.embedding_provider is ModelProvider.AZURE_OPENAI


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"CHUNK_MAX_CHARS": "400", "CHUNK_OVERLAP_CHARS": "200"}, "chunk_overlap_chars"),
        ({"RETRIEVAL_TOP_K": "10", "RETRIEVAL_CANDIDATES": "5"}, "retrieval_candidates"),
        ({"OCR_ENGINE": "azure_document_intelligence"}, "ALLOW_EXTERNAL_MODELS"),
        (
            {"OCR_ENGINE": "azure_document_intelligence", "ALLOW_EXTERNAL_MODELS": "true"},
            "DOCUMENT_INTELLIGENCE",
        ),
    ],
)
def test_invalid_ingestion_settings(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], message: str
) -> None:
    for k, v in env.items():
        monkeypatch.setenv(f"PROCUREMENT_{k}", v)
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None)


def test_faiss_allows_large_embeddings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROCUREMENT_VECTOR_STORE", "faiss")
    monkeypatch.setenv("PROCUREMENT_EMBEDDING_DIM", "3072")
    assert Settings(_env_file=None).embedding_dim == 3072


def test_settings_read_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROCUREMENT_OCR_MODE", "force")
    monkeypatch.setenv("PROCUREMENT_RETRIEVAL_TOP_K", "5")
    s = Settings(_env_file=None)
    assert s.ocr_mode is OcrMode.FORCE
    assert s.retrieval_top_k == 5


def test_settings_reject_out_of_range(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROCUREMENT_RETRIEVAL_TOP_K", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_milvus_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROCUREMENT_VECTOR_STORE", "milvus")
    monkeypatch.setenv("PROCUREMENT_MILVUS_URI", "http://milvus:19530")
    s = Settings(_env_file=None)
    assert s.vector_store is VectorStoreKind.MILVUS
    assert s.milvus_uri == "http://milvus:19530"
    assert s.embedding_dim == 1024
