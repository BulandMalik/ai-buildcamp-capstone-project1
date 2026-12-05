-- 0002: parsed layout elements and document metadata (build-plan phase 2).
-- Forward-only and additive: nullable columns and a new table; nothing from 0001 changes.

ALTER TABLE documents ADD COLUMN IF NOT EXISTS manufacturer    text;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS part_family     text;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS document_number text;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS revision        text;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS published       text;

-- documents.stage_progress (0001) now holds {"stage", "pages_done", "pages_total"} while a
-- document is parsing; it stays '{}' otherwise.

CREATE TABLE IF NOT EXISTS elements (
    id           uuid PRIMARY KEY,
    document_id  uuid    NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    -- Position in reading order; (document_id, ordinal) is the order the API returns.
    ordinal      integer NOT NULL CHECK (ordinal >= 0),
    kind         text    NOT NULL
        CHECK (kind IN ('heading', 'text', 'list_item', 'table', 'figure', 'caption',
                        'formula', 'footnote', 'page_furniture')),
    label        text,
    text         text    NOT NULL,
    source       text    NOT NULL
        CHECK (source IN ('text_layer', 'ocr', 'vision_model')),
    section_path text[]  NOT NULL DEFAULT '{}',
    -- Pages the element touches (1-based), for "elements of page N" lookups.
    pages        integer[] NOT NULL,
    -- [{"page": 3, "bbox": [x0, y0, x1, y1]}], boxes normalized to [0, 1], top-left origin.
    provenance   jsonb   NOT NULL,
    -- Tables only: {"header_rows", "rows", "row_notes"} with spanning cells expanded.
    table_data   jsonb
);

CREATE INDEX IF NOT EXISTS elements_document_idx ON elements (document_id, ordinal);
