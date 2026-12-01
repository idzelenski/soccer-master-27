-- Additive, idempotent indexes for fast career simulation, standings and match detail reads.
CREATE INDEX IF NOT EXISTS idx_fixtures_save_competition_season_status_date
    ON fixtures (game_state_id, tournament_id, season, status, match_date);

CREATE INDEX IF NOT EXISTS idx_fixtures_save_status_date
    ON fixtures (game_state_id, status, match_date);

CREATE INDEX IF NOT EXISTS idx_fixtures_save_home_status_date
    ON fixtures (game_state_id, home_club_id, status, match_date);

CREATE INDEX IF NOT EXISTS idx_fixtures_save_away_status_date
    ON fixtures (game_state_id, away_club_id, status, match_date);

CREATE INDEX IF NOT EXISTS idx_fixture_player_stats_save_fixture_player
    ON fixture_player_stats (game_state_id, fixture_id, player_id);

CREATE INDEX IF NOT EXISTS idx_club_tournaments_save_season_competition
    ON club_tournaments (game_state_id, season, tournament_id, club_id);
