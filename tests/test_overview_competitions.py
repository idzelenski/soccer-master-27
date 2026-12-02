from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_overview_loads_all_competitions_and_shows_each_upcoming_fixture():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    home=js.split("function renderHome(data)",1)[1].split("function renderSquad(",1)[0]
    assert "api('/api/tournaments')" in js
    assert "api('/api/fixtures?limit=400')" in js
    assert "data.selectedCompetition.id" in js
    assert "overview-tournament-select" in home
    assert "Ближайшие матчи по турнирам" in home
    assert "f.matchday" in home and "f.stage" in home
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
