-- Excel test specs read live from Microsoft Graph: the connection, the chosen workbook, and which columns to read.
-- Nothing here is indexed, so documents/chunks are untouched.

CREATE TABLE ms_credentials (
    source_id      text PRIMARY KEY,         -- the excel source id in rca.yaml
    refresh_token  text NOT NULL,            -- from the dashboard's Connect button; swapped for access tokens
    account_label  text NOT NULL,            -- display name, so the dashboard can show who is connected
    connected_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE excel_workbooks (
    source_id      text PRIMARY KEY,
    item_id        text NOT NULL,            -- Graph drive item id
    name           text NOT NULL,
    web_url        text NOT NULL,
    last_modified  timestamptz,              -- from Graph; a change invalidates the cached id -> row map
    picked_at      timestamptz NOT NULL DEFAULT now()
);

-- One row per distinct column layout. Sheets with the same header row share a signature, so a 29-sheet workbook
-- with two layouts is configured twice, not 29 times.
CREATE TABLE excel_layouts (
    source_id   text NOT NULL,
    signature   text NOT NULL,               -- hash of the header row
    sheets      text[] NOT NULL,             -- every sheet sharing this layout
    headers     text[] NOT NULL,             -- the column names, in sheet order
    selected    text[] NOT NULL DEFAULT '{}',-- columns to show the bot; empty means not configured yet
    id_column   text,                        -- which column holds the test id (NULL = this layout is skipped)
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_id, signature)
);
