"""Typed configuration from environment variables (prefix `PROCUREMENT_`)."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Self

from pydantic import Field, PostgresDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ModelProvider(StrEnum):
    """Where models run. All are reached through the OpenAI-compatible API."""

    AZURE_OPENAI = "azure_openai"  # default; model names are Azure *deployment* names
    OPENAI = "openai"  # api.openai.com, or any OpenAI-compatible server via base URL
    OLLAMA = "ollama"  # fully local


class VectorStoreKind(StrEnum):
    PGVECTOR = "pgvector"  # default: same Postgres as everything else
    MILVUS = "milvus"  # vector database server (build-plan phase 7)
    FAISS = "faiss"  # in-process library + index file (adapter on demand)
    QDRANT = "qdrant"  # single-container server (adapter on demand)


class OcrEngine(StrEnum):
    """Who reads text that exists only as pixels (raster images, scanned pages)."""

    RAPIDOCR = "rapidocr"  # default: local, fast, returns word boxes
    TESSERACT = "tesseract"
    VISION_LLM = "vision_llm"  # the configured vision model transcribes the region
    AZURE_DOCUMENT_INTELLIGENCE = "azure_document_intelligence"  # purpose-built OCR
    OFF = "off"


class OcrMode(StrEnum):
    AUTO = "auto"  # OCR raster regions only (embedded bitmaps, scanned pages)
    OFF = "off"
    FORCE = "force"


class QaEngine(StrEnum):
    AGENT = "agent"  # default: LangGraph agent with scope guard and tools
    WORKFLOW = "workflow"  # fixed retrieve -> answer pipeline; eval baseline


EXTERNAL_PROVIDERS = frozenset({ModelProvider.OPENAI, ModelProvider.AZURE_OPENAI})
HNSW_MAX_DIM = 2000  # pgvector HNSW index limit for `vector` columns


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PROCUREMENT_", env_file=".env", extra="ignore")

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql://procurement:procurement@localhost:5432/procurement"),
    )
    blob_dir: Path = Path("./data/blobs")
    # Numbered SQL files applied at startup. Relative to backend/ in local development;
    # docker-compose sets /app/db/migrations in the images.
    migrations_dir: Path = Path("../db/migrations")

    # --- Models. `llm_provider` serves chat + vision + figure enrichment;
    # embeddings can use a different provider.
    llm_provider: ModelProvider = ModelProvider.AZURE_OPENAI
    embedding_provider: ModelProvider = ModelProvider.AZURE_OPENAI
    # Confirms that datasheet text and images may be sent to openai/azure_openai.
    allow_external_models: bool = False

    azure_openai_endpoint: str | None = None  # https://<resource>.openai.azure.com
    azure_openai_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    ollama_base_url: str = "http://localhost:11434"

    # Azure: your deployment names. OpenAI: model ids. Ollama: model tags.
    chat_model: str = "chat"
    vision_model: str = "chat"  # the chat deployment must be vision-capable
    embedding_model: str = "embedding"
    embedding_dim: int = Field(default=1024, gt=0)
    model_timeout_s: float = Field(default=120.0, gt=0)

    # --- Retrieval storage
    vector_store: VectorStoreKind = VectorStoreKind.PGVECTOR
    milvus_uri: str = "http://localhost:19530"
    milvus_token: SecretStr | None = None  # only if Milvus auth is enabled
    milvus_collection: str = "procurement_chunks"
    faiss_index_dir: Path = Path("./data/faiss")
    retrieval_top_k: int = Field(default=8, gt=0, le=50)
    retrieval_candidates: int = Field(default=30, gt=0, le=200)  # per retriever, before fusion

    # --- Ingestion
    max_upload_mb: int = Field(default=100, gt=0)
    max_pages: int = Field(default=1000, gt=0)
    parse_timeout_s: int = Field(default=1200, gt=0)
    # Worker and job queue (build-plan phase 1).
    worker_poll_interval_s: float = Field(default=2.0, gt=0)
    job_max_attempts: int = Field(default=2, ge=1)
    # A `running` job older than this is treated as abandoned and claimed again.
    # None means parse_timeout_s + 300 (see `stale_after_s`).
    job_stale_after_s: int | None = Field(default=None, gt=0)
    ocr_mode: OcrMode = OcrMode.AUTO
    ocr_engine: OcrEngine = OcrEngine.RAPIDOCR
    azure_document_intelligence_endpoint: str | None = None
    azure_document_intelligence_key: SecretStr | None = None
    formula_enrichment: bool = False
    # Vision model describes every figure/picture/diagram (and checks complex
    # tables) at ingestion, so their content becomes searchable.
    figure_enrichment: bool = True
    chunk_max_chars: int = Field(default=1200, ge=200, le=8000)
    chunk_overlap_chars: int = Field(default=200, ge=0)

    # --- Assistant (LangGraph)
    qa_engine: QaEngine = QaEngine.AGENT
    agent_max_tool_rounds: int = Field(default=4, ge=1, le=10)

    # --- Observability: self-hosted Langfuse (add-on file `compose.observability.yml`)
    langfuse_enabled: bool = False
    langfuse_base_url: str = "http://localhost:3000"
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_environment: str = "local"

    log_level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARNING|ERROR)$")

    region_render_dpi: int = Field(default=220, ge=72, le=600)
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    # `Host` names the API answers to (DNS-rebinding guard). localhost and 127.0.0.1 always
    # work; add the name or IP you open the app with. "*.example.com" is allowed, "*" is not.
    allowed_hosts: list[Annotated[str, Field(pattern=r"^(\*\.)?[A-Za-z0-9.-]+$")]] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1"]
    )

    @property
    def stale_after_s(self) -> int:
        """Seconds after which a `running` job counts as abandoned."""
        return self.job_stale_after_s or self.parse_timeout_s + 300

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @model_validator(mode="after")
    def _check(self) -> Self:
        used = {self.llm_provider, self.embedding_provider}
        external = bool(used & EXTERNAL_PROVIDERS) or (
            self.ocr_engine is OcrEngine.AZURE_DOCUMENT_INTELLIGENCE
        )
        if external and not self.allow_external_models:
            raise ValueError(
                "openai/azure_openai/azure_document_intelligence receive datasheet text and "
                "images; set PROCUREMENT_ALLOW_EXTERNAL_MODELS=true to confirm"
            )
        if ModelProvider.AZURE_OPENAI in used and not (
            self.azure_openai_endpoint and self.azure_openai_api_key
        ):
            raise ValueError(
                "azure_openai needs PROCUREMENT_AZURE_OPENAI_ENDPOINT and "
                "PROCUREMENT_AZURE_OPENAI_API_KEY"
            )
        if ModelProvider.OPENAI in used and self.openai_api_key is None:
            raise ValueError("openai needs PROCUREMENT_OPENAI_API_KEY")
        if self.ocr_engine is OcrEngine.AZURE_DOCUMENT_INTELLIGENCE and not (
            self.azure_document_intelligence_endpoint and self.azure_document_intelligence_key
        ):
            raise ValueError(
                "azure_document_intelligence needs PROCUREMENT_AZURE_DOCUMENT_INTELLIGENCE_"
                "ENDPOINT and PROCUREMENT_AZURE_DOCUMENT_INTELLIGENCE_KEY"
            )
        if self.vector_store is VectorStoreKind.PGVECTOR and self.embedding_dim > HNSW_MAX_DIM:
            raise ValueError(
                f"embedding_dim must be <= {HNSW_MAX_DIM} for the pgvector HNSW index; "
                "text-embedding-3 models accept a smaller `dimensions`"
            )
        if self.chunk_overlap_chars * 2 >= self.chunk_max_chars:
            raise ValueError("chunk_overlap_chars must be less than half of chunk_max_chars")
        if self.langfuse_enabled and not (self.langfuse_public_key and self.langfuse_secret_key):
            raise ValueError(
                "langfuse_enabled needs PROCUREMENT_LANGFUSE_PUBLIC_KEY and "
                "PROCUREMENT_LANGFUSE_SECRET_KEY"
            )
        if self.retrieval_candidates < self.retrieval_top_k:
            raise ValueError("retrieval_candidates must be >= retrieval_top_k")
        return self
