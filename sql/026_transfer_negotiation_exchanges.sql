-- Additive, idempotent player-exchange support for career transfer negotiations.
ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS exchange_player_id UUID REFERENCES players(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_sm27_transfer_deals_exchange_player
    ON sm27_transfer_deals (game_state_id, exchange_player_id)
    WHERE exchange_player_id IS NOT NULL;
