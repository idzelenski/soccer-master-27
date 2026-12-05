-- Catalog import progress fields used by scripts/import_catalog.py.
-- The bootstrap table predates these runtime columns; keep upgrades idempotent.
ALTER TABLE public.data_import_runs
    ADD COLUMN IF NOT EXISTS imported_clubs INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS imported_players INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;
