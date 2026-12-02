from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cup_stage_selector_keeps_every_past_and_future_stage_selectable():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    bracket = js.split("function renderCupBracket(", 1)[1].split(
        "function renderTable(", 1
    )[0]
    assert "const stageOptions=sortedRounds.map((_,index)=>index).map(index=>" in bracket
    assert "availableIndices" not in bracket
    assert "sortedRounds.some((_,index)=>index===storedIndex)" in bracket


def test_cup_round_dates_are_spread_to_may_and_carabao_final_is_in_february():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    helpers = main.split("def _domestic_cup_first_round_date(", 1)[1].split(
        "def ensure_domestic_cups(", 1
    )[0]
    assert "def _domestic_cup_final_date(" in helpers
    assert 'if str(tournament_code) == "SM27-ENG-EFL-CUP":' in helpers
    assert "february_end = date(final_year, 3, 1) - timedelta(days=1)" in helpers
    assert "may_anchor = date(final_year, 5, 15)" in helpers
    assert "def _domestic_cup_stage_date(" in helpers
    assert "def reschedule_scheduled_domestic_cup_rounds(" in helpers
    assert "bool_or(status='completed') AS has_completed" in helpers
    bracket = main.split("def advance_domestic_cup_bracket(", 1)[1].split(
        "CORE_EUROPEAN_LEAGUES", 1
    )[0]
    assert "planned_date=_domestic_cup_stage_date(" in bracket
    assert "timedelta(days=14)" in bracket
    assert "timedelta(days=10)" not in bracket


def test_overview_next_round_comes_from_managed_club_primary_league_only():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    dashboard = main.split('@app.get("/api/dashboard")', 1)[1].split(
        '@app.get("/api/squad")', 1
    )[0]
    next_match = dashboard.split("next_match = conn.execute(", 1)[1].split(
        ").fetchone()", 1
    )[0]
    assert "t.tournament_type='league'" in next_match
    assert "own_t.tournament_type='league'" in next_match
    assert "own_ct.club_id=%s" in next_match


def test_calendar_simulation_updates_date_each_cell_and_can_stop_without_duplicate_advances():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert "calendarSimulation: null" in js
    assert 'id="calendar-simulation-stop"' in js
    assert "simulation.cancelRequested = true" in js
    assert "simulation.currentDate = key" in js
    assert "state.save.game_date = key" in js
    assert 'document.querySelector(".career-date small")' in js
    assert "if (state.calendarSimulation?.running) return;" in js
    assert "if (state.calendarSimulation?.running) {" in js
    assert "Останавливаем…" in js
    assert "simulation.currentDate > advancedDate" in js
    assert ".calendar-simulation-toolbar" in css


def test_club_logos_use_vector_liverpool_asset_and_no_internal_padding():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert "Liverpool_FC.svg" in js
    crest_image = css.split(".crest img {", 1)[1].split("}", 1)[0]
    assert "padding: 0" in crest_image
    assert "background: transparent" in crest_image
