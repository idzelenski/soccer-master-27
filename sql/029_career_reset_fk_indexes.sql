-- Supporting indexes for safe, bounded-time cascade deletion of a career.
-- The player/event/statistics tables contain many rows but several foreign-key
-- columns had no index whose first column matched the reference. Without these,
-- deleting one career scans those child tables repeatedly for every player/club.
-- This migration is additive and does not update or delete any career data.

CREATE INDEX IF NOT EXISTS idx_fixture_player_stats_player_id
    ON fixture_player_stats(player_id);

CREATE INDEX IF NOT EXISTS idx_fixture_player_stats_club_id
    ON fixture_player_stats(club_id);

CREATE INDEX IF NOT EXISTS idx_fixtures_home_club_id
    ON fixtures(home_club_id);

CREATE INDEX IF NOT EXISTS idx_fixtures_away_club_id
    ON fixtures(away_club_id);

CREATE INDEX IF NOT EXISTS idx_match_events_player_id
    ON match_events(player_id);

ALTER TABLE public.match_events
    ADD COLUMN IF NOT EXISTS related_player_id UUID REFERENCES public.players(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_match_events_related_player_id
    ON match_events(related_player_id);

CREATE INDEX IF NOT EXISTS idx_match_events_assist_player_id
    ON match_events(assist_player_id);

CREATE INDEX IF NOT EXISTS idx_match_events_club_id
    ON match_events(club_id);

CREATE INDEX IF NOT EXISTS idx_players_loan_parent_club_id
    ON players(loan_parent_club_id);

CREATE INDEX IF NOT EXISTS idx_player_competition_discipline_player_id
    ON player_competition_discipline(player_id);

CREATE INDEX IF NOT EXISTS idx_club_tournaments_club_id
    ON club_tournaments(club_id);
