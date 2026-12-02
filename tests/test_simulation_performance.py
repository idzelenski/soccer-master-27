from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def test_match_detail_statistics_and_events_are_flushed_once_per_simulation_batch():
    source=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    record=source.split("def _record_match_detail(",1)[1].split("def _flush_match_detail_batch(",1)[0]
    flush=source.split("def _flush_match_detail_batch(",1)[1].split("def simulate_matchday(",1)[0]
    simulate=source.split("def simulate_matchday(",1)[1].split("def publish_2026_ballondor_news(",1)[0]
    assert "write_batch: dict | None = None" in record
    assert 'write_batch["player_stats"].extend(insert_player_stats)' in record
    assert 'write_batch["events"].extend(event_rows)' in record
    assert 'batch["player_stats"]' in flush and 'batch["events"]' in flush
    assert 'detail_batch={"injuries":[],"player_stats":[],"events":[]}' in simulate
    assert "rng,detail_batch" in simulate
    assert '_flush_match_detail_batch(conn,str(save["id"]),detail_batch)' in simulate


def test_recent_player_form_scan_is_limited_to_clubs_simulated_in_this_batch():
    source=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    update=source.split("def update_players_after_matchday(",1)[1].split("def _record_match_detail(",1)[0]
    recent=update.split("recent_player_rows AS (",1)[1].split("recent_player_form AS (",1)[0]
    assert "JOIN players recent_player" in recent
    assert "JOIN relevant_clubs recent_club" in recent


def test_champion_checks_only_visit_leagues_affected_by_the_simulated_fixtures():
    source=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    announce=source.split("def announce_clinched_league_titles(",1)[1].split("def _flush_match_detail_batch(",1)[0]
    simulate=source.split("def simulate_matchday(",1)[1].split("def publish_2026_ballondor_news(",1)[0]
    assert "tournament_ids: list[str] | None = None" in announce
    assert "t.id=ANY(%s::uuid[])" in announce
    assert "affected_league_ids" in simulate
    assert "affected_league_ids," in simulate
