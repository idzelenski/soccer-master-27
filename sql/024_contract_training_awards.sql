-- Additive SM27 contract, individual training, UEFA and season awards metadata.
ALTER TABLE players ADD COLUMN IF NOT EXISTS clean_sheet_bonus BIGINT NOT NULL DEFAULT 0;
ALTER TABLE players ADD COLUMN IF NOT EXISTS training_focus TEXT;
ALTER TABLE players ADD COLUMN IF NOT EXISTS training_progress INTEGER NOT NULL DEFAULT 0;
ALTER TABLE players ADD COLUMN IF NOT EXISTS training_last_date DATE;
ALTER TABLE fixtures ADD COLUMN IF NOT EXISTS tie_key TEXT;
CREATE TABLE IF NOT EXISTS sm27_season_awards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    season TEXT NOT NULL,
    player_id UUID NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    club_id UUID REFERENCES clubs(id) ON DELETE SET NULL,
    award_code TEXT NOT NULL,
    score NUMERIC(12,4) NOT NULL DEFAULT 0,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (game_state_id, season, award_code)
);
CREATE INDEX IF NOT EXISTS idx_sm27_season_awards_player
    ON sm27_season_awards (game_state_id, player_id, season);
