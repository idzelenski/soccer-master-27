from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_overview_loads_competitions_and_follows_upcoming_competition_without_extra_list():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    home=js.split("function renderHome(data)",1)[1].split("function renderSquad(",1)[0]
    current=js.split("if (tab === 'home')",1)[1].split("} else if (tab === 'squad')",1)[0]
    assert "api('/api/tournaments')" in js
    assert "api('/api/fixtures?limit=400')" in js
    assert "earliestCompetition" in current
    assert "const selectedCompetition = earliestCompetition" in current
    assert "overview-tournament-select" not in home
    assert "Ближайшие матчи по турнирам" not in home
    assert "competitionRoundLabel(matchTournament,match)" in home
    assert "renderTournamentStandings(detail.standings||[],t,{managedClubId:save.managed_club_id,compact:true})" in home
    assert "AS is_managed" in main.split("def tournament_details(",1)[1].split("def standings(",1)[0]


def test_overview_standings_are_centred_on_managed_club_and_first_place_stays_at_top():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    fn=js.split("function renderTournamentStandings(",1)[1].split("function renderTopTen(",1)[0]
    assert "managedIndex-3" in fn
    assert "allRows.slice(offset,offset+6)" in fn
    assert "overview-compact-standings" in fn
    assert "<th>И</th><th>ОЧКИ</th>" in fn
    assert "Math.max(0" in fn
    assert "options.managedClubId" in fn


def test_overview_cup_ties_are_highlighted_and_european_competitions_have_distinct_themes():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    css=(ROOT/"app"/"static"/"app.css").read_text(encoding="utf-8")
    bracket=js.split("function renderCupBracket(",1)[1].split("function renderTable(",1)[0]
    assert "legs.some(x=>x.is_managed)?'cup-tie-managed'" in bracket
    assert "renderCupBracket(detail.matches,t.id,true)" in js
    assert ".overview-theme-ucl" in css and ".overview-theme-uel" in css and ".overview-theme-uecl" in css
    assert ".cup-tie-managed" in css


def test_overview_defaults_to_earliest_competition_and_featured_match_is_global():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    home=js.split("function renderHome(data)",1)[1].split("function renderSquad(",1)[0]
    current=js.split("if (tab === 'home')",1)[1].split("} else if (tab === 'squad')",1)[0]
    assert "const match=fixtures.find(f=>f.status==='scheduled')" in home
    assert "competitionRoundLabel(matchTournament,match)" in home
    assert "const earliestUpcoming = data.fixtures.find(item => item.status === 'scheduled')" in current
    assert "const selectedCompetition = earliestCompetition" in current
    assert "ОБЩИЙ ЭТАП · ТУР " in js


def test_uefa_knockout_rounds_are_available_as_highlighted_brackets():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    detail=main.split("def tournament_details(",1)[1].split("def standings(",1)[0]
    assert "t.format" in detail
    assert "is_uefa_swiss" in detail
    assert 'stage_filter = ""' in detail
    assert "coalesce(f.stage,'') <> 'League phase'" not in detail
    assert "f.leg" in detail
    assert "leagueStandings" in js
    assert "isUefaKnockout" in js
    assert "managedPending" in js


def test_match_scorers_assists_and_card_icons_use_requested_display():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    assert "goal_events.home_scorers" in main and "goal_events.away_scorers" in main
    assert "scorerForEvent" in js and "' (' + event.assist_name + ')'" in js
    assert "🟨'.repeat" in js and "'🟥'.repeat" in js
    assert "Вторая жёлтая карточка" in main


def test_overview_and_tournament_pages_have_league_specific_themes():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    css=(ROOT/"app"/"static"/"app.css").read_text(encoding="utf-8")
    assert "function competitionTheme(t)" in js
    for theme in ("pl","laliga","bundesliga","seriea","ligue1","rpl","ucl","uel","uecl"):
        assert f"tournament-theme-{theme}" in js or f"overview-theme-{theme}" in css


def test_tournament_selector_prioritizes_domestic_league_then_europe_then_cups():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    selector=js.split("function renderTable(",1)[1].split("function marketOptionIcon(",1)[0]
    endpoint=main.split('@app.get("/api/tournaments")',1)[1].split('@app.get("/api/tournaments/{tournament_id}")',1)[0]
    assert "const isEuropean" in selector
    assert "if (item.tournament_type==='league' && !isEuropean) return 0" in selector
    assert "if (isEuropean) return 1" in selector
    assert "return 2" in selector and "return 3" in selector
    assert "ORDER BY CASE" in endpoint
    assert "SM27-UCL','SM27-UEL','SM27-UECL" in endpoint


def test_match_simulation_batches_large_stat_writes_and_limits_recent_form_scan():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    simulation=main.split("def simulate_matchday(",1)[1].split("def publish_2026_ballondor_news(",1)[0]
    player_updates=main.split("def update_players_after_matchday(",1)[1].split("def update_player_conditions_for_matchday(",1)[0]
    assert 'detail_write_batch = {"injuries": [], "player_stats": [], "events": []}' in simulation
    assert 'detail_write_batch["player_stats"]' in simulation
    assert 'detail_write_batch["events"]' in simulation
    assert "JOIN current_stats relevant ON relevant.player_id=s.player_id" in player_updates


def test_tournament_endpoint_sql_has_no_unescaped_psycopg_percent_literals():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    endpoint=main.split('@app.get("/api/tournaments")',1)[1].split('@app.get("/api/tournaments/{tournament_id}")',1)[0]
    assert "LIKE '%" not in endpoint
    assert "%" not in endpoint.replace("%s","").replace("%b","").replace("%t","")
    assert "position('super cup' in lower(t.name))>0" in endpoint
    assert "position('суперкубок' in lower(t.name))>0" in endpoint


def test_me_includes_club_header_and_overview_survives_optional_api_failure():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    me=main.split('@app.get("/api/me")',1)[1].split('@app.get("/api/catalog/summary")',1)[0]
    home=js.split("async function renderCurrent()",1)[1].split("async function saveTactics()",1)[0]
    assert "c.name AS club_name" in me
    assert "LEFT JOIN clubs c ON c.id=gs.managed_club_id AND c.game_state_id=gs.id" in me
    assert "const data = await loadTabData('home'" in home
    assert "state.save = data.save" in home
    assert "Promise.allSettled" in home
    assert "competitionsResult.status === 'fulfilled'" in home


def test_ai_training_only_scans_players_in_clubs_with_recent_completed_fixtures():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    fn=main.split("def advance_individual_training(",1)[1].split("\ndef ",1)[0]
    assert "OR EXISTS (" in fn
    assert "f.status='completed'" in fn
    assert "f.home_club_id=p.club_id OR f.away_club_id=p.club_id" in fn
    assert "p.training_last_date" in fn


def test_match_simulation_batches_suspension_return_date_queries_and_profiles_stages():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    detail=main.split("def _record_match_detail(",1)[1].split("def update_players_after_matchday(",1)[0]
    simulation=main.split("def simulate_matchday(",1)[1].split("def publish_2026_ballondor_news(",1)[0]
    assert "return_offsets: dict[str, int]" in detail
    assert "FROM (VALUES " in detail
    assert "return_row = conn.execute(" not in detail
    assert "lineups_ms=%.1f detail_ms=%.1f persist_ms=%.1f total_ms=%.1f" in simulation
