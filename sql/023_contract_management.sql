-- Additive, idempotent contract management and transfer listing.
ALTER TABLE players ADD COLUMN IF NOT EXISTS contract_signing_bonus BIGINT NOT NULL DEFAULT 0;
ALTER TABLE players ADD COLUMN IF NOT EXISTS appearance_bonus BIGINT NOT NULL DEFAULT 0;
ALTER TABLE players ADD COLUMN IF NOT EXISTS goal_bonus BIGINT NOT NULL DEFAULT 0;
ALTER TABLE players ADD COLUMN IF NOT EXISTS transfer_listed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE players ADD COLUMN IF NOT EXISTS transfer_list_min_fee BIGINT;
ALTER TABLE players ADD COLUMN IF NOT EXISTS transfer_listed_at DATE;
CREATE INDEX IF NOT EXISTS idx_players_transfer_listed
    ON players(game_state_id,club_id,transfer_listed) WHERE transfer_listed IS TRUE;
CREATE TABLE IF NOT EXISTS sm27_contract_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_id UUID NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    club_id UUID REFERENCES clubs(id) ON DELETE SET NULL,
    action TEXT NOT NULL CHECK (action IN ('renewal','listed','unlisted','terminated')),
    occurred_on DATE NOT NULL,
    amount_paid BIGINT NOT NULL DEFAULT 0,
    previous_weekly_wage BIGINT,
    new_weekly_wage BIGINT,
    previous_contract_end DATE,
    new_contract_end DATE,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_sm27_contract_events_player
    ON sm27_contract_events(game_state_id,player_id,occurred_on DESC);
