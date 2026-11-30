-- Daily, career-scoped transfer market runs and in-game offer deadlines.
CREATE TABLE IF NOT EXISTS sm27_transfer_market_daily_runs (
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    market_date DATE NOT NULL,
    world_processed BOOLEAN NOT NULL DEFAULT false,
    career_processed BOOLEAN NOT NULL DEFAULT false,
    world_transfers_generated SMALLINT NOT NULL DEFAULT 0,
    career_transfers_generated SMALLINT NOT NULL DEFAULT 0,
    offers_generated SMALLINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (game_state_id, market_date)
);

CREATE INDEX IF NOT EXISTS sm27_transfer_market_daily_date_idx
    ON sm27_transfer_market_daily_runs(market_date DESC);

ALTER TABLE transfer_offers
    ADD COLUMN IF NOT EXISTS expires_on DATE;

ALTER TABLE sm27_world_transfer_deals
    ADD COLUMN IF NOT EXISTS contract_end DATE;

UPDATE sm27_world_transfer_deals d
SET contract_end = b.baseline_contract_end
FROM sm27_player_baseline_catalog b
WHERE b.source_id = d.player_source_id
  AND d.contract_end IS NULL;

UPDATE transfer_offers o
SET expires_on = (
    CASE
        WHEN coalesce(o.terms->>'game_date', '') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            THEN (o.terms->>'game_date')::date
        ELSE gs.game_date::date
    END
) + (7 + floor(random() * 8))::integer
FROM game_states gs
WHERE gs.id = o.game_state_id
  AND o.status = 'pending'
  AND o.expires_on IS NULL;

CREATE INDEX IF NOT EXISTS idx_transfer_offers_game_expiry
    ON transfer_offers(game_state_id, status, expires_on);
