-- One-time, validated refresh of all 16 RPL squads from Transfermarkt's public squad API.
-- The importer writes a complete snapshot only after every club and minimum roster count validates.
CREATE TABLE IF NOT EXISTS sm27_rpl_transfermarkt_import_state (
    import_key text PRIMARY KEY,
    status text NOT NULL CHECK (status IN ('running','succeeded','failed')),
    attempted_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    error_message text,
    imported_clubs integer NOT NULL DEFAULT 0,
    imported_players integer NOT NULL DEFAULT 0,
    market_values integer NOT NULL DEFAULT 0,
    source_snapshot date
);

CREATE INDEX IF NOT EXISTS sm27_rpl_transfermarkt_import_state_status_idx
    ON sm27_rpl_transfermarkt_import_state(status, attempted_at DESC);
