-- Idempotent initial schema for Team Knowledge Copilot (M1-DB).
-- Exact vector scans are intentionally preserved (no ANN index in M1; see ADR-0001).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    title text NOT NULL,
    allowed_user_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[],
    allowed_group_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[],
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chunks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ord integer NOT NULL CHECK (ord >= 0),
    content text NOT NULL,
    embedding vector(768) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, ord)
);

CREATE INDEX IF NOT EXISTS idx_documents_tenant_id
    ON documents (tenant_id);

CREATE INDEX IF NOT EXISTS idx_documents_allowed_user_ids
    ON documents USING GIN (allowed_user_ids);

CREATE INDEX IF NOT EXISTS idx_documents_allowed_group_ids
    ON documents USING GIN (allowed_group_ids);

CREATE INDEX IF NOT EXISTS idx_chunks_document_id_ord
    ON chunks (document_id, ord);
