-- Soccer Master 27: clean-install bootstrap schema.
-- This file creates only the original core tables that pre-date the additive
-- upgrade migrations in this directory. All statements are idempotent.
-- Existing databases are not truncated, dropped, or rewritten.

CREATE TABLE IF NOT EXISTS managers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manager_name TEXT NOT NULL,
    auth_subject TEXT NOT NULL UNIQUE,
    password_hash TEXT,
    session_token_hash TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS game_states (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manager_id UUID NOT NULL REFERENCES managers(id) ON DELETE CASCADE,
    save_slot INTEGER NOT NULL DEFAULT 1,
    game_date DATE NOT NULL DEFAULT DATE '2026-07-01',
    season TEXT NOT NULL DEFAULT '2026/27',
    difficulty TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'active',
    save_name TEXT NOT NULL DEFAULT 'Моя карьера',
    game_settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT game_states_manager_save_slot_key UNIQUE (manager_id, save_slot)
);

CREATE TABLE IF NOT EXISTS world_club_catalog (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    league_code TEXT,
    league_name TEXT,
    country TEXT,
    continent TEXT NOT NULL DEFAULT 'UEFA',
    logo_url TEXT,
    logo_source TEXT,
    source_name TEXT,
    source_url TEXT,
    source_updated_at TIMESTAMPTZ,
    raw_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS world_player_catalog (
    source_id TEXT PRIMARY KEY,
    club_source_id TEXT NOT NULL REFERENCES world_club_catalog(source_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    date_of_birth DATE,
    nationality TEXT,
    position TEXT,
    market_value_eur BIGINT NOT NULL DEFAULT 0 CHECK (market_value_eur >= 0),
    market_value_as_of DATE,
    source_name TEXT,
    source_url TEXT,
    raw_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS data_import_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_name TEXT NOT NULL,
    source_version TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    imported_clubs INTEGER NOT NULL DEFAULT 0,
    imported_players INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tournaments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    country TEXT,
    continent TEXT NOT NULL DEFAULT 'UEFA',
    tournament_type TEXT NOT NULL DEFAULT 'league',
    tier SMALLINT NOT NULL DEFAULT 1,
    format JSONB NOT NULL DEFAULT '{}'::jsonb,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    logo_url TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS clubs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    name TEXT NOT NULL,
    short_name TEXT,
    country TEXT,
    league TEXT,
    original_league TEXT,
    continent TEXT,
    star_rating NUMERIC(2,1) NOT NULL DEFAULT 2.5,
    budget BIGINT NOT NULL DEFAULT 0,
    stadium_name TEXT,
    stadium_capacity INTEGER,
    logo_url TEXT,
    primary_color TEXT,
    secondary_color TEXT,
    reputation SMALLINT NOT NULL DEFAULT 50,
    raw_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT clubs_game_state_external_id_key UNIQUE (game_state_id, external_id),
    CONSTRAINT clubs_game_state_id_id_key UNIQUE (game_state_id, id)
);

CREATE TABLE IF NOT EXISTS players (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    club_id UUID NOT NULL,
    external_id TEXT NOT NULL,
    name TEXT NOT NULL,
    nationality TEXT,
    birth_date DATE,
    age SMALLINT NOT NULL DEFAULT 24,
    position TEXT NOT NULL,
    secondary_positions TEXT[] NOT NULL DEFAULT ARRAY[]::text[],
    overall SMALLINT NOT NULL DEFAULT 40 CHECK (overall BETWEEN 1 AND 100),
    potential SMALLINT NOT NULL DEFAULT 40 CHECK (potential BETWEEN 1 AND 100),
    fatigue SMALLINT NOT NULL DEFAULT 0 CHECK (fatigue BETWEEN 0 AND 100),
    market_value BIGINT NOT NULL DEFAULT 0 CHECK (market_value >= 0),
    weekly_wage BIGINT NOT NULL DEFAULT 0 CHECK (weekly_wage >= 0),
    contract_end DATE,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    original_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_name TEXT,
    source_url TEXT,
    data_verified_at TIMESTAMPTZ,
    market_value_source TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT players_game_state_external_id_key UNIQUE (game_state_id, external_id),
    CONSTRAINT players_game_state_id_id_key UNIQUE (game_state_id, id),
    CONSTRAINT players_club_same_save_fk
        FOREIGN KEY (game_state_id, club_id)
        REFERENCES clubs(game_state_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS club_tournaments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    tournament_id UUID NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    club_id UUID NOT NULL,
    season TEXT NOT NULL,
    group_name TEXT,
    played SMALLINT NOT NULL DEFAULT 0,
    won SMALLINT NOT NULL DEFAULT 0,
    drawn SMALLINT NOT NULL DEFAULT 0,
    lost SMALLINT NOT NULL DEFAULT 0,
    goals_for SMALLINT NOT NULL DEFAULT 0,
    goals_against SMALLINT NOT NULL DEFAULT 0,
    goal_difference SMALLINT NOT NULL DEFAULT 0,
    points SMALLINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT club_tournaments_club_same_save_fk
        FOREIGN KEY (game_state_id, club_id)
        REFERENCES clubs(game_state_id, id) ON DELETE CASCADE,
    CONSTRAINT club_tournaments_entry_key
        UNIQUE (game_state_id, tournament_id, club_id, season)
);

CREATE TABLE IF NOT EXISTS fixtures (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    tournament_id UUID NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    season TEXT NOT NULL,
    match_date TIMESTAMPTZ NOT NULL,
    matchday SMALLINT NOT NULL DEFAULT 1,
    stage TEXT,
    leg SMALLINT,
    home_club_id UUID NOT NULL,
    away_club_id UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled',
    home_score SMALLINT,
    away_score SMALLINT,
    home_penalties SMALLINT,
    away_penalties SMALLINT,
    home_xg NUMERIC(5,2),
    away_xg NUMERIC(5,2),
    home_possession SMALLINT,
    away_possession SMALLINT,
    home_shots SMALLINT,
    away_shots SMALLINT,
    home_shots_on_target SMALLINT,
    away_shots_on_target SMALLINT,
    simulated_at TIMESTAMPTZ,
    notes JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fixtures_distinct_clubs CHECK (home_club_id <> away_club_id),
    CONSTRAINT fixtures_home_same_save_fk
        FOREIGN KEY (game_state_id, home_club_id)
        REFERENCES clubs(game_state_id, id) ON DELETE CASCADE,
    CONSTRAINT fixtures_away_same_save_fk
        FOREIGN KEY (game_state_id, away_club_id)
        REFERENCES clubs(game_state_id, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS match_events (
    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    fixture_id UUID NOT NULL REFERENCES fixtures(id) ON DELETE CASCADE,
    minute SMALLINT NOT NULL DEFAULT 0,
    added_time SMALLINT NOT NULL DEFAULT 0,
    event_type TEXT NOT NULL,
    club_id UUID NOT NULL REFERENCES clubs(id) ON DELETE CASCADE,
    player_id UUID NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    assist_player_id UUID REFERENCES players(id) ON DELETE SET NULL,
    related_player_id UUID REFERENCES players(id) ON DELETE CASCADE,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_match_events_fixture_minute
    ON match_events(fixture_id, minute, added_time, id);
CREATE INDEX IF NOT EXISTS idx_match_events_player_fixture
    ON match_events(player_id, fixture_id);

CREATE TABLE IF NOT EXISTS tactics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    club_id UUID NOT NULL,
    formation TEXT NOT NULL DEFAULT '4-3-3',
    mentality TEXT NOT NULL DEFAULT 'balanced',
    style JSONB NOT NULL DEFAULT '{}'::jsonb,
    starting_xi UUID[] NOT NULL DEFAULT ARRAY[]::uuid[],
    bench UUID[] NOT NULL DEFAULT ARRAY[]::uuid[],
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT tactics_club_same_save_fk
        FOREIGN KEY (game_state_id, club_id)
        REFERENCES clubs(game_state_id, id) ON DELETE CASCADE,
    CONSTRAINT tactics_game_state_club_key UNIQUE (game_state_id, club_id)
);

CREATE TABLE IF NOT EXISTS transfer_offers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    game_state_id UUID NOT NULL REFERENCES game_states(id) ON DELETE CASCADE,
    player_id UUID NOT NULL,
    buying_club_id UUID,
    selling_club_id UUID,
    offer_amount BIGINT NOT NULL DEFAULT 0 CHECK (offer_amount >= 0),
    status TEXT NOT NULL DEFAULT 'pending',
    offered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ,
    expires_on DATE,
    terms JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT transfer_offers_player_same_save_fk
        FOREIGN KEY (game_state_id, player_id)
        REFERENCES players(game_state_id, id) ON DELETE CASCADE,
    CONSTRAINT transfer_offers_buyer_same_save_fk
        FOREIGN KEY (game_state_id, buying_club_id)
        REFERENCES clubs(game_state_id, id) ON DELETE CASCADE,
    CONSTRAINT transfer_offers_seller_same_save_fk
        FOREIGN KEY (game_state_id, selling_club_id)
        REFERENCES clubs(game_state_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_game_states_manager_status
    ON game_states(manager_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_world_player_club_name
    ON world_player_catalog(club_source_id, name);
CREATE INDEX IF NOT EXISTS idx_world_players_value
    ON world_player_catalog(market_value_eur DESC);
CREATE INDEX IF NOT EXISTS idx_clubs_game_country_league
    ON clubs(game_state_id, country, league);
CREATE INDEX IF NOT EXISTS idx_players_save_club
    ON players(game_state_id, club_id, position);
CREATE INDEX IF NOT EXISTS idx_fixtures_save_date_status
    ON fixtures(game_state_id, match_date, status);
CREATE INDEX IF NOT EXISTS idx_fixtures_save_competition_season
    ON fixtures(game_state_id, tournament_id, season);
CREATE INDEX IF NOT EXISTS idx_club_tournaments_table
    ON club_tournaments(game_state_id, tournament_id, season, points DESC);
CREATE INDEX IF NOT EXISTS idx_transfer_offers_game_status
    ON transfer_offers(game_state_id, status, expires_at);
