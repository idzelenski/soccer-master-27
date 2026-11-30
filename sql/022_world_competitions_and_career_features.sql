-- 022: scalable world competitions, transfer negotiation terms and individual training.
-- All changes are additive and safe to re-run.

ALTER TABLE tactics
    ADD COLUMN IF NOT EXISTS left_corner_taker_id uuid REFERENCES players(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS right_corner_taker_id uuid REFERENCES players(id) ON DELETE SET NULL;

ALTER TABLE players
    ADD COLUMN IF NOT EXISTS training_program text,
    ADD COLUMN IF NOT EXISTS training_started_on date,
    ADD COLUMN IF NOT EXISTS training_ends_on date,
    ADD COLUMN IF NOT EXISTS training_target_position text;

ALTER TABLE sm27_transfer_deals
    ADD COLUMN IF NOT EXISTS sell_on_percentage numeric(5,2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS exchange_player_id uuid REFERENCES players(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS personal_bonuses jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS player_role text NOT NULL DEFAULT 'rotation';

ALTER TABLE sm27_news_items
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS sm27_transfer_negotiation_cooldowns (
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_source_id text NOT NULL,
    club_source_id text NOT NULL,
    blocked_until date NOT NULL,
    reason text NOT NULL DEFAULT 'talks_collapsed',
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (game_state_id, player_source_id, club_source_id)
);

CREATE TABLE IF NOT EXISTS sm27_world_competition_state (
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    season text NOT NULL,
    version integer NOT NULL DEFAULT 1,
    initialized_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (game_state_id, season)
);

CREATE TABLE IF NOT EXISTS sm27_tournament_champions (
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    tournament_id uuid NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    season text NOT NULL,
    club_id uuid NOT NULL REFERENCES clubs(id) ON DELETE CASCADE,
    final_fixture_id uuid REFERENCES fixtures(id) ON DELETE SET NULL,
    awarded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (game_state_id, tournament_id, season)
);

CREATE TABLE IF NOT EXISTS sm27_season_finance_awards (
    game_state_id uuid NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    season text NOT NULL,
    tournament_id uuid NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    club_id uuid NOT NULL REFERENCES clubs(id) ON DELETE CASCADE,
    award_type text NOT NULL,
    amount bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (game_state_id, season, tournament_id, club_id, award_type)
);

CREATE INDEX IF NOT EXISTS idx_fixtures_home_team_schedule
    ON fixtures (game_state_id, season, home_club_id, match_date)
    WHERE status = 'scheduled';

CREATE INDEX IF NOT EXISTS idx_fixtures_away_team_schedule
    ON fixtures (game_state_id, season, away_club_id, match_date)
    WHERE status = 'scheduled';

CREATE INDEX IF NOT EXISTS idx_fixtures_tournament_status_date
    ON fixtures (game_state_id, tournament_id, season, status, match_date);

CREATE INDEX IF NOT EXISTS idx_club_tournaments_world_view
    ON club_tournaments (game_state_id, season, tournament_id, club_id);

CREATE INDEX IF NOT EXISTS idx_sm27_transfer_deals_arrival_history
    ON sm27_transfer_deals (game_state_id, arrival_on, selling_club_id, buying_club_id);

CREATE INDEX IF NOT EXISTS idx_sm27_news_items_date
    ON sm27_news_items (game_state_id, occurred_on DESC);
