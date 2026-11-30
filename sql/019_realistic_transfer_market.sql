-- Realistic career transfers and contract metadata. Additive and safe to re-run.
ALTER TABLE players ADD COLUMN IF NOT EXISTS release_clause BIGINT;
ALTER TABLE players ADD COLUMN IF NOT EXISTS last_transfer_date DATE;
ALTER TABLE players ADD COLUMN IF NOT EXISTS loan_until DATE;
ALTER TABLE players ADD COLUMN IF NOT EXISTS loan_parent_club_id UUID REFERENCES clubs(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS sm27_transfer_deals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_id UUID NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    player_source_id TEXT NOT NULL,
    selling_club_id UUID REFERENCES clubs(id) ON DELETE SET NULL,
    buying_club_id UUID REFERENCES clubs(id) ON DELETE SET NULL,
    deal_type TEXT NOT NULL DEFAULT 'permanent'
        CHECK (deal_type IN ('permanent','loan')),
    stage TEXT NOT NULL DEFAULT 'club'
        CHECK (stage IN ('club','player','pending_arrival','completed','rejected')),
    transfer_fee BIGINT NOT NULL DEFAULT 0 CHECK (transfer_fee >= 0),
    signing_bonus BIGINT NOT NULL DEFAULT 0 CHECK (signing_bonus >= 0),
    weekly_wage_offer BIGINT NOT NULL DEFAULT 0 CHECK (weekly_wage_offer >= 0),
    installments SMALLINT NOT NULL DEFAULT 1 CHECK (installments BETWEEN 1 AND 6),
    contract_years SMALLINT NOT NULL DEFAULT 3 CHECK (contract_years BETWEEN 1 AND 5),
    loan_months SMALLINT NOT NULL DEFAULT 0 CHECK (loan_months BETWEEN 0 AND 24),
    proposed_on DATE NOT NULL,
    accepted_on DATE,
    arrival_on DATE,
    visible_on DATE,
    last_message TEXT NOT NULL DEFAULT '',
    is_ai BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS sm27_transfer_deals_history_idx
    ON sm27_transfer_deals(game_state_id, stage, visible_on DESC);
CREATE INDEX IF NOT EXISTS sm27_transfer_deals_arrival_idx
    ON sm27_transfer_deals(game_state_id, stage, arrival_on);
CREATE UNIQUE INDEX IF NOT EXISTS sm27_transfer_deals_one_active_player_idx
    ON sm27_transfer_deals(game_state_id, player_source_id)
    WHERE stage IN ('club','player','pending_arrival');

CREATE TABLE IF NOT EXISTS sm27_transfer_window_runs (
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    window_year SMALLINT NOT NULL,
    window_name TEXT NOT NULL CHECK (window_name IN ('summer','winter')),
    transfers_generated SMALLINT NOT NULL DEFAULT 0,
    processed_on DATE NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (game_state_id, window_year, window_name)
);

-- Release clauses are modeled only as labelled estimates where the player value
-- is significant. Existing sourced player ratings/values are not modified.
UPDATE players
SET release_clause = GREATEST(market_value * 2, market_value + 1000000)
WHERE release_clause IS NULL
  AND market_value >= 10000000
  AND external_id IS NOT NULL
  AND get_byte(decode(substr(md5(external_id), 1, 2), 'hex'), 0) % 4 = 0;

CREATE INDEX IF NOT EXISTS players_transfer_club_idx
    ON players(game_state_id, club_id, last_transfer_date);


-- Installment ledger for permanent transfer fees. The first payment is due on arrival;
-- later payments become due monthly without creating a query-per-player loop.
CREATE TABLE IF NOT EXISTS sm27_transfer_payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    deal_id UUID NOT NULL REFERENCES sm27_transfer_deals(id) ON DELETE CASCADE,
    buyer_club_id UUID REFERENCES clubs(id) ON DELETE SET NULL,
    seller_club_id UUID REFERENCES clubs(id) ON DELETE SET NULL,
    due_on DATE NOT NULL,
    amount BIGINT NOT NULL CHECK (amount >= 0),
    paid_on DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (deal_id, due_on)
);
CREATE INDEX IF NOT EXISTS sm27_transfer_payments_due_idx
    ON sm27_transfer_payments(game_state_id, due_on)
    WHERE paid_on IS NULL;


ALTER TABLE players ADD COLUMN IF NOT EXISTS loan_original_wage BIGINT;

-- Correct older club-interest headlines so the feed always names the actual club.
UPDATE sm27_news_items AS n
SET headline = replace(n.headline, 'Клуб проявил интерес к ', c.name || ' проявил интерес к '),
    body = c.name || ' публично сообщил об интересе к футболисту. Переговоры и переход не подтверждены.'
FROM game_states AS gs
JOIN clubs AS c ON c.id=gs.managed_club_id
WHERE n.game_state_id=gs.id
  AND n.category='club'
  AND n.headline LIKE 'Клуб проявил интерес к %';
