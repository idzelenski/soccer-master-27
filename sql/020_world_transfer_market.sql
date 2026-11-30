-- Career-scoped world transfer feed. Baseline player/club catalogs remain immutable.
CREATE TABLE IF NOT EXISTS sm27_world_transfer_window_runs (
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    window_year SMALLINT NOT NULL,
    window_name TEXT NOT NULL CHECK (window_name IN ('summer','winter')),
    transfers_generated SMALLINT NOT NULL DEFAULT 0,
    processed_on DATE NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (game_state_id, window_year, window_name)
);

CREATE TABLE IF NOT EXISTS sm27_world_transfer_deals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_source_id TEXT NOT NULL,
    from_club_source_id TEXT NOT NULL REFERENCES sm27_club_pool(source_id),
    to_club_source_id TEXT NOT NULL REFERENCES sm27_club_pool(source_id),
    deal_type TEXT NOT NULL DEFAULT 'permanent'
        CHECK (deal_type IN ('permanent','loan')),
    stage TEXT NOT NULL DEFAULT 'pending_arrival'
        CHECK (stage IN ('pending_arrival','completed','rejected')),
    transfer_fee BIGINT NOT NULL DEFAULT 0 CHECK (transfer_fee >= 0),
    loan_months SMALLINT NOT NULL DEFAULT 0 CHECK (loan_months BETWEEN 0 AND 24),
    proposed_on DATE NOT NULL,
    arrival_on DATE NOT NULL,
    visible_on DATE NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (from_club_source_id <> to_club_source_id)
);

CREATE INDEX IF NOT EXISTS sm27_world_transfer_history_idx
    ON sm27_world_transfer_deals(game_state_id, stage, visible_on DESC);
CREATE INDEX IF NOT EXISTS sm27_world_transfer_player_idx
    ON sm27_world_transfer_deals(game_state_id, player_source_id, arrival_on DESC);
CREATE UNIQUE INDEX IF NOT EXISTS sm27_world_transfer_one_pending_player_idx
    ON sm27_world_transfer_deals(game_state_id, player_source_id)
    WHERE stage = 'pending_arrival';
