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



def test_calendar_matchday_processing_includes_the_current_date_and_is_sequential():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    sim = js.split("const advanceCalendarToDate = async targetDate => {",1)[1].split(
        "const cancelCalendarSimulation",1
    )[0]
    assert ".filter(day => day >= initialDate && day <= targetDate)" in sim
    assert "key >= advancedDate" in sim
    assert "processedMatchDates.has(key)" in sim
    assert "await persistThroughDate(key)" in sim


def test_date_advance_can_roll_into_the_next_season_without_using_old_season_date_validation():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    endpoint = main.split('@app.post("/api/game/advance-to-date")',1)[1].split(
        '@app.get("/api/season/awards")',1
    )[0]
    assert "while True:" in endpoint
    assert "if target_date<=season_end:" in endpoint
    assert "advance_game(manager,conn)" in endpoint
    assert 'Выбери дату внутри текущего игрового сезона' not in endpoint
    assert "seasons_opened" in endpoint


def test_league_table_counts_are_rebuilt_from_completed_fixture_sides_for_all_clubs():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    update = main.split("def update_matchday_tables(",1)[1].split(
        "def update_player_conditions_for_matchday(",1
    )[0]
    assert "affected_comp(game_state_id,tournament_id,season)" in update
    assert "affected AS (" in update
    assert "UNION ALL" in update
    assert "WHERE f.status='completed'" in update
    assert "count(*) FILTER (WHERE scored>conceded)::int AS won" in update
    assert "count(*) FILTER (WHERE scored=conceded)::int AS drawn" in update
    assert "SET played=coalesce(stats.played,0)" in update
    assert "ct.played=ct.played+" not in update


def test_generated_league_calendar_checks_every_club_receives_a_complete_fixture_count():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    schedule = main.split("def create_schedule(",1)[1].split(
        "NATIONAL_CUP_DEFINITIONS",1
    )[0]
    assert "expected_per_club" in schedule
    assert "counts_by_club" in schedule
    assert "if mismatches:" in schedule
    assert "raise ValueError" in schedule


def test_laliga_relegation_zone_is_enabled():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "t.code='SM27-ESP-LL' OR EXISTS" in main
    assert "'ESP-LL':{ucl:4,uel:2,uecl:1,playoff:0,relegation:3}" in js


def test_career_registration_saves_coach_profile_budget_and_difficulty():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    schemas = (ROOT / "app" / "schemas.py").read_text(encoding="utf-8")
    create = main.split('@app.post("/api/saves")',1)[1].split(
        '@app.post("/api/saves/restart")',1
    )[0]
    assert "coach_name" in schemas and "coach_age" in schemas and "coach_nationality" in schemas
    assert "negotiation_difficulty" in schemas
    assert "career_profile" in create
    assert "UPDATE clubs SET budget=budget+%s" in create
    assert "openCareerRegistrationModal" in js
    assert "Дополнительный бюджет" in js
    assert "Сложность переговоров" in js


def test_negotiation_difficulty_and_money_cap_apply_server_side():
    from app.main import cap_negotiation_money, negotiation_difficulty_profile

    easy = negotiation_difficulty_profile({"career_profile":{"negotiation_difficulty":1}})
    hard = negotiation_difficulty_profile({"career_profile":{"negotiation_difficulty":5}})
    assert easy[0] < hard[0]
    assert easy[1] < hard[1]
    assert cap_negotiation_money(1_500_000_000) == 1_000_000_000
    assert cap_negotiation_money(0) == 0
    assert cap_negotiation_money(-500) == 0


def test_uefa_league_phase_and_two_leg_ties_share_one_stage_selector():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    detail = main.split("def tournament_details(",1)[1].split("def standings(",1)[0]
    bracket = js.split("function renderCupBracket(",1)[1].split("function renderTable(",1)[0]
    assert "stage_filter = \"\"" in detail
    assert "f.leg" in detail
    assert "normaliseStage" in bracket
    assert "League phase" in bracket
    assert "renderTournamentStandings(leagueStandings,tournament||{})" in bracket
    assert "cup-tie-two-leg" in bracket
    assert "ПЕРВЫЙ" in bracket and "ВТОРОЙ" in bracket


def test_transfer_history_displays_zero_for_free_and_exchange_transfers():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    money = js.split("const money = (value) => {",1)[1].split("};",1)[0]
    assert "if (n === 0) return '0';" in money
    assert "function renderMarketTransfers" in js


def test_top_clubs_do_not_sign_low_rated_free_agents_and_ai_moves_respect_potential():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    free_agents = main.split("def process_ai_free_agent_signings(",1)[1].split(
        "def ",1
    )[0]
    destination = main.split("def ai_world_destination_allowed(",1)[1].split(
        "def ",1
    )[0]
    assert "player_quality<70" in free_agents
    assert "player_quality<66" in free_agents
    assert "potential_value>=90" in destination
    assert "potential_value>=85" in destination
    assert "strength<seller_rating-12" in destination
