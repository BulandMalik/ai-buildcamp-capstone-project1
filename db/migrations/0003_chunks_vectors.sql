-- 0003: chunks, their vectors and full-text tokens (build-plan phase 3).
-- Forward-only and additive: two new tables; nothing from 0001/0002 changes.
-- Needs the `vector` extension (db/init/00-extensions.sql installs it in `public`).

CREATE TABLE IF NOT EXISTS chunks (
    id           uuid PRIMARY KEY,
    document_id  uuid    NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    -- Position in reading order; (document_id, ordinal) is unique per indexing run.
    ordinal      integer NOT NULL CHECK (ordinal >= 0),
    kind         text    NOT NULL
        CHECK (kind IN ('heading', 'text', 'list_item', 'table', 'figure', 'caption',
                        'formula', 'footnote', 'page_furniture')),
    source       text    NOT NULL
        CHECK (source IN ('text_layer', 'ocr', 'vision_model')),
    -- What the user sees and citations quote: no context header.
    text         text    NOT NULL,
    -- What is embedded and keyword-indexed: "title | section path | label" + text.
    embed_text   text    NOT NULL,
    section_path text[]  NOT NULL DEFAULT '{}',
    -- [{"page": 3, "bbox": [x0, y0, x1, y1]}], boxes normalized to [0, 1], top-left origin.
    provenance   jsonb   NOT NULL,
    -- Keyword search: 'simple' keeps part numbers, units and symbols as written (no stemming).
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('simple', embed_text)) STORED
);

CREATE INDEX IF NOT EXISTS chunks_document_idx ON chunks (document_id, ordinal);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON chunks USING GIN (tsv);

-- Vectors live apart from the chunks so the vector store stays replaceable (ids + vectors
-- only). 1024 dimensions is the default `PROCUREMENT_EMBEDDING_DIM`.
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id        uuid PRIMARY KEY REFERENCES chunks (id) ON DELETE CASCADE,
    document_id     uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    embedding       vector(1024) NOT NULL,
    -- The model that produced the vector; a startup check warns when it differs from config.
    embedding_model text NOT NULL
);

CREATE INDEX IF NOT EXISTS chunk_vectors_embedding_idx
    ON chunk_vectors USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunk_vectors_document_idx ON chunk_vectors (document_id);
