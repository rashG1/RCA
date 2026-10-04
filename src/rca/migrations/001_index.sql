-- Knowledge index: sources, their sync runs, documents with version history, and searchable chunks.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE sources (
    id               text PRIMARY KEY,          -- the source id in rca.yaml
    type             text NOT NULL,             -- confluence, ...
    name             text NOT NULL,
    last_run_id      bigint,
    last_success_at  timestamptz
);

CREATE TABLE sync_runs (
    id               bigserial PRIMARY KEY,
    source_id        text NOT NULL REFERENCES sources (id),
    trigger          text NOT NULL,             -- cli, dashboard, search
    status           text NOT NULL,             -- running, succeeded, failed, blocked
    started_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    pages_seen       int NOT NULL DEFAULT 0,
    created          int NOT NULL DEFAULT 0,
    updated          int NOT NULL DEFAULT 0,
    unchanged        int NOT NULL DEFAULT 0,
    removed          int NOT NULL DEFAULT 0,
    chunks_embedded  int NOT NULL DEFAULT 0,
    chunks_reused    int NOT NULL DEFAULT 0,
    changes          jsonb NOT NULL DEFAULT '[]', -- [{action, external_id, title, from_version, to_version}]
    message          text
);

CREATE TABLE documents (
    id                bigserial PRIMARY KEY,
    source_id         text NOT NULL REFERENCES sources (id),
    external_id       text NOT NULL,            -- Confluence page id
    title             text NOT NULL,
    url               text NOT NULL,
    path              text[] NOT NULL DEFAULT '{}', -- breadcrumb above the page: space, parent pages
    labels            text[] NOT NULL DEFAULT '{}',
    version           int NOT NULL,
    source_updated_at timestamptz,
    content_hash      text NOT NULL,
    active            boolean NOT NULL DEFAULT true, -- false once deleted, archived or restricted at the source
    inactive_reason   text,
    indexed_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_id, external_id)
);

-- Every version the sync has seen, so later stages can show what changed in a spec.
CREATE TABLE document_versions (
    document_id       bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    version           int NOT NULL,
    title             text NOT NULL,
    markdown          text NOT NULL,
    content_hash      text NOT NULL,
    source_updated_at timestamptz,
    indexed_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (document_id, version)
);

-- Only chunks of the current version of active documents exist; a page update swaps them in one transaction.
CREATE TABLE chunks (
    id           bigserial PRIMARY KEY,
    document_id  bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    ordinal      int NOT NULL,
    heading      text NOT NULL,
    text         text NOT NULL,                 -- breadcrumb + section text: what is embedded and searched
    content_hash text NOT NULL,                 -- sha256 of text; equal hash = embedding can be reused
    tokens       int NOT NULL,
    embed_model  text NOT NULL,
    embedding    vector(768) NOT NULL,
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);

CREATE INDEX chunks_document_idx ON chunks (document_id);
CREATE INDEX chunks_hash_idx ON chunks (content_hash, embed_model);
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);
