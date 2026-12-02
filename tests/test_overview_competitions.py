from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_overview_loads_all_competitions_and_shows_each_upcoming_fixture():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    home=js.split("function renderHome(data)",1)[1].split("function renderSquad(",1)[0]
    assert "api('/api/tournaments')" in js
    assert "api('/api/fixtures?limit=400')" in js
    assert "data.selectedCompetition=chosen" in js
    assert "earliestCompetition" in js
    assert "overview-tournament-select" in home
    assert "Ближайшие матчи по турнирам" in home
    assert "competitionRoundLabel(t,f)" in home
    assert "competitionRoundLabel(matchTournament,match)" in home
    assert "AS is_managed" in main.split("def tournament_details(",1)[1].split("def standings(",1)[0]


def test_overview_standings_are_centred_on_managed_club_and_first_place_stays_at_top():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    fn=js.split("function renderTournamentStandings(",1)[1].split("function renderTopTen(",1)[0]
    assert "managedIndex-3" in fn
    assert "allRows.slice(offset,offset+6)" in fn
    assert "Math.max(0" in fn
    assert "options.managedClubId" in fn


def test_overview_cup_ties_are_highlighted_and_european_competitions_have_distinct_themes():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    css=(ROOT/"app"/"static"/"app.css").read_text(encoding="utf-8")
    bracket=js.split("function renderCupBracket(",1)[1].split("function renderTable(",1)[0]
    assert "match.is_managed?'cup-tie-managed'" in bracket
    assert "renderCupBracket(detail.matches,t.id,true)" in js
    assert ".overview-theme-ucl" in css and ".overview-theme-uel" in css and ".overview-theme-uecl" in css
    assert ".cup-tie-managed" in css


def test_overview_defaults_to_earliest_competition_and_featured_match_is_global():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    home=js.split("function renderHome(data)",1)[1].split("function bindOverviewTournamentSelect",1)[0]
    current=js.split("if (tab === 'home')",1)[1].split("} else if (tab === 'squad')",1)[0]
    assert "const match=fixtures.find(f=>f.status==='scheduled')" in home
    assert "competitionRoundLabel(matchTournament,match)" in home
    assert "const earliestUpcoming = fixtures.find(item => item.status === 'scheduled')" in current
    assert "|| earliestCompetition" in current
    assert "ОБЩИЙ ЭТАП · ТУР " in js


def test_uefa_knockout_rounds_are_available_as_highlighted_brackets():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    detail=main.split("def tournament_details(",1)[1].split("def standings(",1)[0]
    assert "t.format" in detail
    assert "is_uefa_swiss" in detail
    assert "coalesce(f.stage,'') <> 'League phase'" in detail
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


def test_career_table_dropdown_defaults_to_domestic_league_then_europe_then_cups():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    sort_fn=js.split("function sortCareerTournaments(",1)[1].split("function renderTable(",1)[0]
    current=js.split("} else if (tab === 'table' || tab === 'other-tournaments')",1)[1].split("} else if (tab === 'transfers')",1)[0]
    assert "type==='league'&&!isUefaCompetition(t)" in sort_fn
    assert "if(isUefaCompetition(t))return 1" in sort_fn
    assert "type==='domestic_cup'||type==='continental_cup'" in sort_fn
    assert "type.includes('super')" in sort_fn
    assert "sortCareerTournaments(allRows.filter(item => item.is_participant))" in current
    select=js.split("async function selectClub(",1)[1].split("const CAREER_NAV_GROUPS",1)[0]
    assert "state.selectedTournamentId=null" in select
