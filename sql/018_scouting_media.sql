-- Career-scoped scouting, watchlist and press feed foundations. Safe to re-run.
CREATE TABLE IF NOT EXISTS sm27_transfer_watchlist (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_source_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (game_state_id, player_source_id)
);
CREATE INDEX IF NOT EXISTS sm27_transfer_watchlist_game_created_idx
    ON sm27_transfer_watchlist(game_state_id, created_at DESC);

CREATE TABLE IF NOT EXISTS sm27_scouting_agents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_source_id text NOT NULL,
    sent_on date NOT NULL,
    returns_on date NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (returns_on > sent_on)
);
CREATE INDEX IF NOT EXISTS sm27_scouting_agents_game_return_idx
    ON sm27_scouting_agents(game_state_id, returns_on);

CREATE TABLE IF NOT EXISTS sm27_market_actions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_source_id text NOT NULL,
    interest_declared_on date,
    negotiation_stage text NOT NULL DEFAULT 'none'
        CHECK (negotiation_stage IN ('none','club','player','completed')),
    negotiation_status text NOT NULL DEFAULT 'none',
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (game_state_id, player_source_id)
);
CREATE INDEX IF NOT EXISTS sm27_market_actions_game_updated_idx
    ON sm27_market_actions(game_state_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS sm27_news_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    event_key text NOT NULL,
    category text NOT NULL CHECK (category IN ('club','world','tournament','transfer')),
    headline text NOT NULL,
    body text NOT NULL DEFAULT '',
    occurred_on date NOT NULL,
    player_source_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (game_state_id, event_key)
);
CREATE INDEX IF NOT EXISTS sm27_news_items_game_date_idx
    ON sm27_news_items(game_state_id, occurred_on DESC, created_at DESC);
