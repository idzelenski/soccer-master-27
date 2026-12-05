from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]


def test_daily_world_market_and_personal_transfer_windows_are_distinct():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    history = main.split('@app.get("/api/market/transfers")', 1)[1].split(
        '@app.post("/api/market/incoming-offers/{offer_id}")', 1
    )[0]
    assert 'd.arrival_on=%s' in history
    assert 'd.proposed_on' in history
    assert '(d.selling_club_id=%s OR d.buying_club_id=%s)' in history
    assert '"game_date": serialise(game_date)' in history
    assert 'ORDER BY overall DESC,d.transfer_fee DESC' in history
    assert "Мировые трансферы за сегодня" in js
    assert "const worldItems = allWorldItems;" in js
    assert "const upcomingItems = (payload.upcoming_items || [])" in js
    assert "Трансферы в пути" in js
    assert "Посмотреть ещё 10" not in js
    assert 'id="world-transfers-load-more"' not in js
    assert "allWorldItems.length > worldItems.length" not in js
    assert "Мои трансферы" in js
    assert "career-window-prev" in js and "career-window-next" in js


def test_ai_transfer_decisions_consider_development_position_need_and_rivalries():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    career = main.split("def process_career_transfer_market", 1)[1].split(
        "def simulate_matchday", 1
    )[0]
    assert "HISTORIC_RIVALRY_GROUPS" in main
    assert "def clubs_are_historic_rivals(" in main
    assert 'clubs_are_historic_rivals(managed["seller_name"],target["club_name"])' in career
    assert 'random.random()>=0.01' in career
    assert "p.potential,p.age" in career
    assert "position_depth" in career
    assert "target.league_code<>%s" in career
    assert "seller_continent" in career
    assert "premium_fee >= 1.8" in main
    assert "random.random() < 0.012" in main
    assert "_ensure_market_club_identity_in_save" in career
    assert "_ensure_market_club_roster_in_save(conn,save_context,target" not in career


def test_match_simulation_batches_player_development_once_per_round():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    simulation = main.split("def simulate_matchday(", 1)[1].split(
        '@app.post("/api/game/advance")', 1
    )[0]
    assert simulation.count("update_players_after_matchday(") == 1
    assert "fixture_ids.append(uuid.UUID(str(fixture[\"id\"])))" in simulation
    assert "update_matchday_tables(conn,table_fixtures)" in simulation
    assert "update_player_conditions_for_matchday(" in simulation
    assert "FROM (VALUES" in simulation
    advance = main.split('@app.post("/api/game/advance")', 1)[1].split(
        '@app.post("/api/game/advance-to-date")', 1
    )[0]
    assert "for day_offset in range(1, (match_date - current_date).days + 1)" not in advance
    date_advance = main.split('@app.post("/api/game/advance-to-date")', 1)[1].split(
        '@app.post(', 1
    )[0]
    assert "for day_offset in range(1, (target_date - current_date).days + 1)" not in date_advance


def test_reset_uses_base_condition_values_and_office_shows_club_finances():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    insert = main.split("player_insert_sql =", 1)[1].split(
        "player_inserts: list[tuple]", 1
    )[0]
    assert "50,70,85" in insert
    assert "AS weekly_payroll" in main
    assert "c.budget" in main.split("def require_save(", 1)[1].split(
        "def display_club_name(", 1
    )[0]
    assert "save.budget" in js
    assert "squad.weekly_payroll" in js
    assert "ЗАРПЛАТА / НЕДЕЛЯ" in js


def test_player_value_trend_and_scouting_profile_initialization_are_safe():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    profile = js.split("function renderMarketPlayerDetails(player)", 1)[1].split(
        "async function showMarketPlayerDetails", 1
    )[0]
    assert '"sm27_market_value_trend"' in main
    assert "market_value_trend" in main.split('@app.get("/api/squad")', 1)[1].split(
        '@app.post("/api/players/', 1
    )[0]
    assert "valueTrend" in js and "↓ " in js and "↑ " in js
    assert profile.count("const dealUnavailable") == 1
    assert profile.index("const dealUnavailable") < profile.index("dealUnavailable ?")


def test_fixture_details_liverpool_and_premier_league_marks_and_favicon_are_wired():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    fixtures = js.split("} else if (tab === 'fixtures')", 1)[1].split(
        "} else if (tab === 'table')", 1
    )[0]
    assert "showMatchDetails(button.dataset.fixtureId)" in fixtures
    assert "LIVERPOOL_BIRD_LOGO" in js
    assert "liverpool" in js and "crestLogoOverride" in js
    assert 'return "https://commons.wikimedia.org/wiki/Special:FilePath/Pl-logo-light.svg"' in main
    assert "LIVERPOOL_BIRD_LOGO = 'https://raw.githubusercontent.com/JoseArroyave/football-logos/main/logos/england/Liverpool_FC.svg'" in js
    assert "/static/favicon.svg" in html
    assert (ROOT / "app" / "static" / "favicon.svg").exists()


def test_league_fixture_order_changes_by_season_and_nationality_aliases_are_canonical():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "fixture-order" in main
    assert "random.Random(order_seed).shuffle(ids)" in main
    assert '"IRN":"IR Iran"' in main
    assert '"BOL":"Bolivia"' in main
    assert '"GBS":"Guinea-Bissau"' in main
    assert '"KVX":"Kosovo"' in main
    assert '"zuid africa":"South Africa"' in main
    assert '"zanzibar":"Tanzania"' in main
    assert "def _canonical_nationality_name_full(" in main
    assert main.count("def canonical_nationality_name(") == 1



def test_match_strength_and_formation_drive_lineup_quality():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    engine = (ROOT / "app" / "engine.py").read_text(encoding="utf-8")
    assert "def lineup_match_strength(" in main
    assert "POSITION_MATCH_ATTRIBUTE_WEIGHTS" in main
    assert "coalesce(t.formation,'4-3-3') AS formation" in main
    assert "player_available_for_match" in main
    assert "home_overall = lineup_match_strength(home_players)" in main
    assert "home_reputation * 0.20 + home_overall * 0.80" in engine
    assert "away_reputation * 0.20 + away_overall * 0.80" in engine


def test_annual_awards_and_multi_league_season_rollover_are_wired():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "def finalize_season_awards(" in main
    assert "player_of_the_season" in main
    assert "golden_boot" in main
    assert "goalkeeper_of_the_season" in main
    rollover = main.split('@app.post("/api/game/advance")',1)[1].split('@app.post("/api/game/advance-to-date")',1)[0]
    assert "SELECT DISTINCT t.id AS tournament_id" in rollover
    assert "for competition in next_competitions" in rollover
    assert "created_competitions" in rollover


def test_individual_training_has_monthly_progress_and_role_specific_attributes():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "def advance_individual_training(" in main
    training = main.split("def advance_individual_training(",1)[1].split(
        "def advance_position_training(",1
    )[0]
    assert "sessions = max(0,(training_date-last_date).days//28)" in training
    assert "progress = (progress+8) % 100" in training
    assert "attributes[primary] = min(99" in training
    assert "attributes[secondary] = min(99" in training
    assert "rng.random() < 0.06" in training
    assert "rng.random() < 0.005" in training
    assert "_execute_values(" in training
    assert "training_last_date<=%s::date-interval '28 days'" in training
    assert "training_focus IS NULL" in training
    assert "save-individual-training" in js
    assert "Развитие позиции" not in js



def test_termination_guard_and_ui_cover_squad_size_goalkeeper_and_budget():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    guard = main.split("def ensure_player_can_leave_club(",1)[1].split('@app.post("/api/players/{player_id}/terminate-contract")',1)[0]
    assert "pending_departures" in guard
    assert "pending_goalkeeper_departures" in guard
    assert "remaining < 16" in guard
    assert "remaining_gk < 1" in guard
    assert "club_budget" in js
    assert "Недостаточно средств" in js
    assert "contract-action-warning" in js and ".contract-action-warning" in css
    assert "noGoalkeeperAfterDeparture" in js
    assert "goalkeepersAfterAgreedDepartures - (keeper ? 1 : 0) < 1" in js


def test_liverpool_crest_uses_verified_api_football_logo():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "media.api-sports.io/football/teams/40.png" in main
    assert "Liverpool_FC.svg" in js


def test_young_regular_good_performers_can_gain_ovr_even_with_low_condition():
    from app.engine import calculate_season_development
    delta, _ = calculate_season_development(
        overall=70, potential=82, age=28, minutes_played=900, team_matches=20,
        average_rating=6.7, form=0, morale=0, growth_progress=0,
    )
    assert delta >= 1


def test_ai_free_agents_are_processed_outside_transfer_windows():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    helper = main.split("def process_ai_free_agent_signings(",1)[1].split(
        "def process_career_transfer_market(",1
    )[0]
    market = main.split("def process_career_transfer_market(",1)[1].split(
        "def announce_clinched_league_titles(",1
    )[0]
    assert "p.club_id IS NULL" in helper
    assert "pending_arrival" in helper
    assert "signing_bonus" in helper
    assert "process_ai_free_agent_signings(conn,game_state_id,game_date,managed_club_id)" in market
    assert market.index("process_ai_free_agent_signings(") < market.index("window = _transfer_window_name(game_date)")
    assert "if not window:" in market


def test_every_managed_club_exit_uses_the_same_roster_and_goalkeeper_guard():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    accept = main.split('@app.post("/api/market/incoming-offers/{offer_id}")',1)[1].split(
        '@app.patch("/api/market/incoming-offers/{offer_id}")',1
    )[0]
    counter = main.split('@app.patch("/api/market/incoming-offers/{offer_id}")',1)[1].split(
        '@app.get("/api/news")',1
    )[0]
    terminate = main.split('@app.post("/api/players/{player_id}/terminate-contract")',1)[1].split(
        '@app.put("/api/players/{player_id}/individual-training")',1
    )[0]
    assert "ensure_player_can_leave_club(" in accept
    assert "ensure_player_can_leave_club(" in counter
    assert "ensure_player_can_leave_club(" in terminate


def test_awards_are_reachable_in_the_career_ui_and_loaded_from_the_api():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "['awards','Награды']" in js
    assert "function renderAwards(items)" in js
    assert "api('/api/season/awards')" in js
    assert '@app.get("/api/season/awards")' in main


def test_rpl_star_tiers_are_not_replaced_by_generic_catalog_value_bands():
    importer = (ROOT / "scripts" / "import_catalog.py").read_text(encoding="utf-8")
    assert "WHEN league_code='RUS-L1' THEN" in importer
    assert "SM27 manually calibrated RPL 2026/27 club star tier" in importer



def test_ai_market_buyer_budgets_use_country_division_ceiling_and_league_tier():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "def _league_country_factor(" in main
    assert "def estimate_club_budget(" in main
    assert "def league_market_tier(" in main
    assert "def cap_ai_club_budget(" in main
    assert "target_budget=estimate_club_budget(" in main
    assert "buyer_budget=cap_ai_club_budget(" in main
    assert "coalesce(target.team_strength,50)::numeric" in main
    assert "united kingdom" in main


def test_transfer_market_sql_does_not_pass_raw_like_wildcards_to_psycopg():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    market = main.split("def process_career_transfer_market(", 1)[1].split(
        "def announce_clinched_league_titles(", 1
    )[0]
    # Psycopg treats an unescaped percent in a parameterized query as a placeholder.
    # Keep wildcard checks parameter-free (position/strpos) or bind the pattern.
    assert "LIKE '%" not in market
    assert 'LIKE "%' not in market
    assert "ILIKE '%" not in market
    assert 'ILIKE "%' not in market
    for term in ("premier league", "championship", "scottish", "segunda", "serie b", "ligue 2", "2. bundesliga"):
        assert f"position('{term}' IN lower(coalesce(target.league_name,'')))>0" in market


def test_ai_transfer_departures_preserve_sixteen_players_and_a_goalkeeper():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    market = main.split("def process_career_transfer_market(", 1)[1].split(
        "def announce_clinched_league_titles(", 1
    )[0]
    assert "remaining_squad = int(candidate[\"squad_size\"] or 0) - int(candidate.get(\"pending_departures\") or 0)" in market
    assert "if remaining_squad <= 16:" in market
    assert "remaining_goalkeepers = int(candidate.get(\"goalkeeper_count\") or 0) - int(candidate.get(\"pending_goalkeeper_departures\") or 0)" in market
    assert 'if str(candidate.get("position") or "").upper() == "GK" and remaining_goalkeepers <= 1:' in market



def test_ai_clubs_evolve_and_make_contract_renewal_decisions():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    renewals = main.split("def process_ai_contract_renewals(", 1)[1].split(
        "def process_career_transfer_market(", 1
    )[0]
    assert "ai_contract_renewal_probability(" in renewals
    assert "ai_contract_renewal_roll(" in renewals
    assert "sm27_ai_contract_decision" in renewals
    assert "IS DISTINCT FROM p.contract_end::text" in renewals
    assert "sm27_contract_events" in renewals
    assert "'renewal'" in renewals
    assert "new_contract_end" in renewals
    assert "p.contract_end>=%s AND p.contract_end<=%s" in renewals
    assert "decision_date = min(game_date,old_end-timedelta(days=90))" in renewals
    market = main.split("def process_career_transfer_market(", 1)[1].split(
        "def ", 1
    )[0]
    assert "process_ai_contract_renewals(conn,game_state_id,game_date,managed_club_id)" in market


def test_world_domestic_leagues_and_uefa_match_dates_are_complete():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert '"ENG-PL", "ESP-LL", "ITA-SA", "DEU-BL", "FRA-L1"' in main
    assert '"PRT-PL", "TUR-SL", "NLD-ED", "BEL-PL", "RUS-L1"' in main
    assert '"RUS-L1": 16' in main
    assert 'def uefa_league_phase_start_date(' in main
    assert 'date(int(str(season)[:4]),9,15)' in main
    assert 'uefa_league_phase_start_date(season,start_date)' in main
    assert 'str(fixture.get("stage") or "") == "League phase"' in main
    training = main.split("def advance_individual_training(", 1)[1].split(
        "def advance_position_training(", 1
    )[0]
    assert "club_id<>%s::uuid" in training
    assert 'keeper_focuses = ("diving","handling","kicking","reflexes","positioning")' in training
    assert 'SET training_focus=v.training_focus,attributes=v.attributes,overall=v.overall' in training
    assert 'FROM (VALUES ' in training
    assert "_execute_values(" in training



def test_2026_27_uefa_participants_are_real_and_never_duplicated():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    source_ids = main.split("UEFA_2026_SOURCE_IDS = {",1)[1].split("\n}",1)[0]
    groups = re.findall(r'"(SM27-(?:UCL|UEL|UECL))": \(([\s\S]*?)\)',source_ids)
    assert len(groups) == 3
    by_comp = {code: re.findall(r'"([^"]+)"',values) for code,values in groups}
    assert set(by_comp) == {"SM27-UCL","SM27-UEL","SM27-UECL"}
    assert all(len(items)==36 and len(set(items))==36 for items in by_comp.values())
    all_ids = [item for items in by_comp.values() for item in items]
    assert len(all_ids)==108 and len(set(all_ids))==108
    assert "Q19467" not in by_comp["SM27-UCL"] and "Q19467" in by_comp["SM27-UEL"]
    assert "Q1120838" in by_comp["SM27-UCL"]
    assert all("Q1120838" not in by_comp[code] for code in ("SM27-UEL","SM27-UECL"))
    assert "UEFA_QUALIFICATION_RULES" in main
    assert '"RUS-L1": (2,2,2,1,2)' in main
    assert "country_counts.get(country,0)>=2" in main


def test_rest_rescheduler_enforces_two_clear_days_and_repairs_overdue_fixtures():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    rescheduler=main.split("def reschedule_fixtures_with_rest(",1)[1].split(
        "def create_uefa_league_phase_schedule(",1
    )[0]
    assert "last_by_club" in rescheduler
    assert "home_last+timedelta(days=3)" in rescheduler
    assert "away_last+timedelta(days=3)" in rescheduler
    assert "max(old_day,start_date)" in rescheduler
    assert "f.status='scheduled'" in rescheduler
    assert "cursor.executemany(" in rescheduler


def test_calendar_ballondor_and_golden_boot_use_fixed_annual_dates():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    calendar=main.split("def _record_calendar_player_awards(",1)[1].split(
        "def finalize_season_awards(",1
    )[0]
    assert "date(year,10,26)" in calendar
    assert "date(year,1,1)" in calendar
    assert '("ballon_dor","Золотой мяч"' in calendar
    assert '("golden_boot","Золотая бутса"' in calendar
    assert "calendar-award:" in calendar
    assert "ON CONFLICT (game_state_id,event_key) DO NOTHING" in calendar
    assert "ON CONFLICT (game_state_id,season,award_code) DO NOTHING" in calendar
    final=main.split("def finalize_season_awards(",1)[1].split("def advance_game(",1)[0]
    assert '("golden_boot",' not in final
    assert '("ballon_dor",' not in final
    advance=main.split('@app.post("/api/game/advance")',1)[1].split(
        '@app.post("/api/game/advance-to-date")',1
    )[0]
    assert "publish_2026_ballondor_news(" in advance
    date_advance=main.split('@app.post("/api/game/advance-to-date")',1)[1].split(
        '@app.get("/api/season/awards")',1
    )[0]
    assert "publish_2026_ballondor_news(" in date_advance


def test_standings_are_set_based_and_other_tournament_tab_is_separate():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    assert "WITH match_results AS" in main
    assert "row_number() OVER(PARTITION BY club_id ORDER BY match_date DESC,fixture_id DESC)" in main
    assert "is_participant" in main
    assert "other-tournaments" in js
    assert "allRows.filter(item => item.is_participant)" in js
    assert "allRows.filter(item => !item.is_participant)" in js
    assert "Плей-офф" in js and "Стыковые матчи" in js


def test_all_twelve_requested_leagues_are_simulated_and_complete_lower_tiers_are_used():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    core=main.split("CORE_EUROPEAN_LEAGUES = (",1)[1].split(")",1)[0]
    assert all(code in core for code in (
        "ENG-PL","ESP-LL","ITA-SA","DEU-BL","FRA-L1","PRT-PL",
        "TUR-SL","NLD-ED","BEL-PL","RUS-L1","GRC-L1","UKR-L1"
    ))
    expected=main.split("EXPECTED_CLUBS_BY_LEAGUE = {",1)[1].split("}",1)[0]
    assert '"GRC-L1": 8' in expected
    assert '"UKR-L1": 6' in expected
    assert "WHERE league_code='FRA-L2' AND country='France'" in main
    assert "if len(ligue2_pool)==18" in main
    assert "SM27-FRA-L2" in main
    for lower_code,expected_count,country in (("DEU-B2",18,"Germany"),("ITA-SB",19,"Italy")):
        assert f"league_code='{lower_code}' AND country='{country}'" in main
        assert f'"{lower_code}"' in main
        assert str(expected_count) in main
    assert '("FRA-L1","FRA-L2",2,18,18)' in main
    assert '("DEU-BL","DEU-B2",2,18,18)' in main
    assert '("ITA-SA","ITA-SB",3,20,19)' in main
    movement=main.split("def apply_promotion_relegation(",1)[1].split(
        '@app.post("/api/game/advance")',1
    )[0]
    assert "if len(top_rows)!=expected_top or len(lower_rows)!=expected_lower:" in movement
    assert "continue" in movement


def test_cup_setup_is_cached_after_all_current_season_competitions_exist():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    setup=main.split("def ensure_domestic_cups(",1)[1].split(
        "def advance_domestic_cup_bracket(",1
    )[0]
    assert "required_codes.issubset(existing_codes)" in setup
    assert "if english_top:" in setup and 'required_codes.add("SM27-ENG-CH")' in setup
    assert "if french_top:" in setup and 'required_codes.add("SM27-FRA-L2")' in setup
    assert "if german_top:" in setup and 'required_codes.add("SM27-DEU-B2")' in setup
    assert "if italian_top:" in setup and 'required_codes.add("SM27-ITA-SB")' in setup
    assert "ensure_secondary_league_from_catalog(" in setup
    assert 'current_clubs.update({str(item["id"]):dict(item) for item in secondary_rows})' in setup


def test_advance_endpoints_log_total_latency_including_training():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    advance=main.split('@app.post("/api/game/advance")',1)[1].split(
        '@app.post("/api/game/advance-to-date")',1
    )[0]
    date_advance=main.split('@app.post("/api/game/advance-to-date")',1)[1].split(
        '@app.get("/api/season/awards")',1
    )[0]
    assert "advance_started=time.perf_counter()" in advance
    assert "players_trained=%s duration_ms=%.1f" in advance
    assert "advance_started=time.perf_counter()" in date_advance
    assert "players_trained=%s duration_ms=%.1f" in date_advance


def test_match_simulation_records_runtime_for_actual_latency_verification():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    simulation=main.split("def simulate_matchday(",1)[1].split(
        "def publish_2026_ballondor_news(",1
    )[0]
    assert "simulation_started=time.perf_counter()" in simulation
    assert "lineups_ms=%.1f detail_ms=%.1f persist_ms=%.1f total_ms=%.1f" in simulation
    assert "lineup_duration_ms" in simulation
    assert "detail_duration_ms" in simulation
    assert "persist_duration_ms" in simulation
    assert "update_players_after_matchday(conn,str(save[\"id\"]),fixture_ids)" in simulation


def test_domestic_cup_schedules_and_knockout_progression_are_complete():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    assert '"ENG-PL": (' in main
    assert '"SM27-ENG-FA-CUP","FA Cup"' in main
    assert '"SM27-ENG-EFL-CUP","EFL Cup"' in main
    for code in ("ESP-LL","ITA-SA","DEU-BL","FRA-L1","PRT-PL","NLD-ED","RUS-L1","TUR-SL","BEL-PL"):
        assert f'"{code}":' in main
    assert "def create_domestic_cup_schedule(" in main
    assert "def ensure_domestic_cups(" in main
    assert "def advance_domestic_cup_bracket(" in main
    assert 'elif tournament["tournament_type"] == "domestic_cup"' in main
    assert "group_name='BYE'" in main
    assert "winners.extend(str(row[\"club_id\"]) for row in byes)" in main
    assert "renderCupBracket(detail.matches,t.id,false,detail.standings,t)" in js
    assert "t.tournament_type === 'domestic_cup'" in js


def test_no_relegation_without_a_second_division_in_the_active_save():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    endpoint=main.split('@app.get("/api/tournaments")',1)[1].split(
        '@app.get("/api/tournaments/{tournament_id}")',1
    )[0]
    assert "JOIN club_tournaments lower_ct" in endpoint
    assert "lower_ct.game_state_id=ct.game_state_id" in endpoint
    assert "lower_ct.season=ct.season" in endpoint
    assert "lower.code=CASE t.code" in endpoint
    assert "HAVING count(DISTINCT lower_ct.club_id)=CASE t.code" in endpoint
    assert "'SM27-ENG-CH'" in endpoint
    assert "'SM27-FRA-L2'" in endpoint
    assert "'SM27-DEU-B2'" in endpoint
    assert "'SM27-ITA-SB'" in endpoint


def test_personal_transfer_bonus_terms_are_saved_and_applied():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    api=main.split('def start_market_negotiations(',1)[1].split(
        '@app.post("/api/market/players/{source_id}/loan")',1
    )[0]
    market=main.split("def process_career_transfer_market(",1)[1].split(
        "def process_world_transfer_market(",1
    )[0]
    migration=(ROOT/"sql"/"027_contract_negotiation_terms.sql").read_text(encoding="utf-8")
    assert "appearance_bonus=%s" in api
    assert "goal_bonus=%s" in api
    assert "clean_sheet_bonus=%s" in api
    assert "release_clause_offer=%s" in api
    assert "appearance_bonus=%s" in market
    assert "goal_bonus=%s" in market
    assert "clean_sheet_bonus=%s" in market
    assert "ADD COLUMN IF NOT EXISTS appearance_bonus" in migration
    assert "ADD COLUMN IF NOT EXISTS release_clause_offer" in migration


def test_fixture_rest_scheduler_is_not_repeated_on_every_matchday():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    advance=main.split('@app.post("/api/game/advance")',1)[1].split(
        '@app.post("/api/game/advance-to-date")',1
    )[0]
    date_advance=main.split('@app.post("/api/game/advance-to-date")',1)[1].split(
        '@app.get("/api/season/awards")',1
    )[0]
    assert "ensure_domestic_cups(" in advance
    assert "reschedule_fixtures_with_rest(" in advance
    assert "ensure_domestic_cups(" in date_advance
    assert "reschedule_fixtures_with_rest(" in date_advance


def test_exchange_finalization_updates_tactics_for_multi_player_exchanges():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    exchange=main.split(
        'exchange_values=list(deal.get("exchange_player_ids") or [])',1
    )[1].split(
        '        conn.execute(\n            """UPDATE sm27_transfer_deals SET stage=',1
    )[0]
    assert "if exchange_values and deal.get(\"selling_club_id\"):" in exchange
    assert "for idx,value in enumerate(exchange_values):" in exchange
    assert "starting_xi=CASE WHEN club_id=%s" in exchange
    assert "bench=CASE WHEN club_id=%s" in exchange
    assert "captain_id=CASE" in exchange
    assert "penalty_taker_id=CASE" in exchange
    assert "free_kick_taker_id=CASE" in exchange
    assert "corner_taker_id=CASE" in exchange
    assert exchange.count("exchange_id,received_id,received_id,exchange_id")==6
    assert "starting_xi=array_remove(starting_xi,%s)" in exchange
    assert "bench=array_remove(bench,%s)" in exchange
    assert "array_append(bench,%s)" in exchange
    assert "WHERE game_state_id=%s AND club_id IN (%s,%s)" in exchange
    assert "WHERE game_state_id=%s AND club_id=%s" in exchange


def test_knockout_bracket_creation_rechecks_cross_competition_rest():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    simulation=main.split("def simulate_matchday(",1)[1].split(
        "def publish_2026_ballondor_news(",1
    )[0]
    assert "bracket_schedule_changed = False" in simulation
    assert simulation.count("bracket_schedule_changed = True")==2
    assert "if bracket_schedule_changed:" in simulation
    assert "last_match_date+timedelta(days=1)" in simulation
    assert "reschedule_fixtures_with_rest(" in simulation


def test_domestic_cups_use_one_bracket_engine_and_include_the_full_championship():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert main.count("def create_domestic_cup_schedule(")==1
    assert main.count("def advance_domestic_cup_bracket(")==1
    assert "SM27-ENG-FA-CUP" in main and "SM27-ENG-EFL-CUP" in main
    cups=main.split("def ensure_domestic_cups(",1)[1].split(
        "def advance_domestic_cup_bracket(",1
    )[0]
    assert "WHERE league_code='ENG-CH' AND has_squad=true AND squad_count>=16" in cups
    assert "if len(championship_pool)==24" in cups
    assert "SM27-ENG-CH" in cups
    assert "secondary_rows" in cups
    assert '"FRA-L1"' in cups and '"SM27-FRA-L2"' in cups
    assert "not has_existing_fixtures" in cups
    assert "if not int(championship_fixtures[\"n\"] or 0)" in cups
    bracket=main.split("def advance_domestic_cup_bracket(",1)[1].split(
        "CORE_EUROPEAN_LEAGUES = (",1
    )[0]
    assert "_domestic_cup_stage_date(" in bracket
    assert "timedelta(days=14)" in bracket
    assert "timedelta(days=10)" not in bracket
    assert "reschedule_fixtures_with_rest(" not in bracket
    assert "home_penalties" in bracket and "away_penalties" in bracket


def test_future_uefa_cup_winner_can_replace_any_uel_wildcard():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    allocator=main.split("def _future_uefa_participant_ids(",1)[1].split(
        "def uefa_league_phase_start_date(",1
    )[0]
    assert "WHERE t.tournament_type='domestic_cup'" in allocator
    assert "eligible=conn.execute(" in allocator
    assert "source_id in already_selected" in allocator
    assert 'wildcard_by_code["SM27-UEL"].pop()' in allocator
    assert 'participants["SM27-UEL"].append(source_id)' in allocator
    assert "source_id not in {str(row[\"source_id\"]) for row in wildcard_rows}" not in allocator


def test_fixture_rest_is_checked_without_rescheduling_every_advance():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    check=main.split("def has_scheduled_fixture_rest_violations(",1)[1].split(
        "def reschedule_fixtures_with_rest(",1
    )[0]
    assert "lag(match_date::date)" in check
    assert "match_day-previous_day<3" in check
    assert "match_day<%s::date" in check
    assert "current_date: date | None = None" in check
    assert check.count("FROM fixtures") == 2
    advance=main.split('@app.post("/api/game/advance")',1)[1].split(
        '@app.post("/api/game/advance-to-date")',1
    )[0]
    date_advance=main.split('@app.post("/api/game/advance-to-date")',1)[1].split(
        '@app.get("/api/season/awards")',1
    )[0]
    assert "has_scheduled_fixture_rest_violations(" in advance
    assert "has_scheduled_fixture_rest_violations(" in date_advance
    assert 'str(save.get("season") or ""),current_date' in advance
    assert 'str(save.get("season") or ""),current_date' in date_advance


def test_real_championship_is_created_and_promotion_relegation_requires_both_complete_divisions():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    ensure=main.split("def ensure_domestic_cups(",1)[1].split(
        "def advance_domestic_cup_bracket(",1
    )[0]
    movement=main.split("def apply_promotion_relegation(",1)[1].split(
        '@app.post("/api/game/advance")',1
    )[0]
    advance=main.split('@app.post("/api/game/advance")',1)[1].split(
        '@app.post("/api/game/advance-to-date")',1
    )[0]
    assert "league_code='ENG-CH'" in ensure
    assert "if len(championship_pool)==24:" in ensure
    assert "championship_fixtures" in ensure
    assert '("ENG-PL","ENG-CH",3,20,24)' in movement
    assert '("FRA-L1","FRA-L2",2,18,18)' in movement
    assert '("DEU-BL","DEU-B2",2,18,18)' in movement
    assert '("ITA-SA","ITA-SB",3,20,19)' in movement
    assert "if len(top_rows)!=expected_top or len(lower_rows)!=expected_lower:" in movement
    assert "DELETE FROM club_tournaments" in movement
    assert "movement=apply_promotion_relegation(" in advance
    assert '"promoted":movement["promoted"]' in advance


def test_two_leg_french_and_german_promotion_playoffs_are_scheduled_and_resolved():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    creation=main.split("def ensure_domestic_promotion_playoffs(",1)[1].split(
        "def resolve_domestic_promotion_playoff(",1
    )[0]
    resolver=main.split("def resolve_domestic_promotion_playoff(",1)[1].split(
        "def apply_promotion_relegation(",1
    )[0]
    movement=main.split("def apply_promotion_relegation(",1)[1].split(
        '@app.post("/api/game/advance")',1
    )[0]
    simulation=main.split("def simulate_matchday(",1)[1].split(
        "def publish_2026_ballondor_news(",1
    )[0]
    assert '("DEU-BL","DEU-B2",18,18,"SM27-DEU-PROMOTION-PLAYOFF"' in main
    assert '("FRA-L1","FRA-L2",18,18,"SM27-FRA-PROMOTION-PLAYOFF"' in main
    assert "top_rows[-3]" in creation and "lower_rows[2]" in creation
    assert "timedelta(days=3)" in creation and "timedelta(days=7)" in creation
    assert "Promotion/relegation play-off" in creation
    assert "home_penalties" in resolver and "away_penalties" in resolver
    assert "ranked[0][1]!=ranked[1][1]" in resolver
    assert 'competition_format") == "promotion_playoff"' in simulation
    assert "ensure_domestic_promotion_playoffs(" in simulation
    assert 'if str(playoff_winner["id"])==lower_candidate:' in movement
    assert 'top_rows[top_position-1]' in movement
    assert 'lower_rows[lower_position-1]' in movement


def test_second_division_setup_is_not_backfilled_into_a_played_legacy_season():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    setup=main.split("def ensure_domestic_cups(",1)[1].split(
        "def advance_domestic_cup_bracket(",1
    )[0]
    assert "has_played_matches" in setup
    assert "english_lower_ready=english_top and (" in setup
    assert "french_lower_ready=french_top and (" in setup
    assert "german_lower_ready=german_top and (" in setup
    assert "italian_lower_ready=italian_top and (" in setup
    assert "not top_played.get(" in setup


def test_rollover_does_not_duplicate_lower_division_schedules():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    advance=main.split('@app.post("/api/game/advance")',1)[1].split(
        '@app.post("/api/game/advance-to-date")',1
    )[0]
    assert "existing_fixtures=conn.execute(" in advance
    assert 'if int(existing_fixtures["n"] or 0)>0:' in advance
    assert "apply_promotion_relegation(" in advance


def test_next_season_keeps_save_specific_league_entrants_and_rebuilds_cup_and_uefa_entries():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    world=main.split("def ensure_world_career_competitions(",1)[1].split(
        "def _resolve_uefa_tie(",1
    )[0]
    cups=main.split("def ensure_domestic_cups(",1)[1].split(
        "def advance_domestic_cup_bracket(",1
    )[0]
    assert "active_memberships=conn.execute(" in world
    assert "if active_memberships:" in world
    assert "DELETE FROM club_tournaments" in world
    assert "existing_uefa_fixtures=conn.execute(" in world
    assert "The previous season's UEFA entries must not leak" in world
    assert "if not has_existing_fixtures:" in cups
    assert "AND NOT (club_id=ANY(%s))" in cups


def test_secondary_division_never_relegates_without_a_real_third_tier():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    zone=js.split("function leagueZone(",1)[1].split("function renderZoneLegend(",1)[0]
    assert "const isEnglishChampionship" in zone
    assert "const promotion = isEnglishChampionship" in zone
    assert "? 2" in zone
    assert "const playoff = isEnglishChampionship" in zone
    assert "? 4" in zone
    assert "tournament?.has_lower_division && position>teamCount-3" in zone


def test_cup_stage_selector_exposes_all_rounds_including_previous_stages():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    selector=js.split("function renderCupBracket(",1)[1].split("function renderTable(",1)[0]
    assert "const firstPending=" in selector
    assert "const stageOptions=sortedRounds.map((_,index)=>index).map(index=>" in selector
    assert "const selectedIndex=overview?activeIndex:(sortedRounds.some((_,index)=>index===storedIndex)?storedIndex:activeIndex);" in selector
    assert "managedPending" in selector
    assert "availableIndices" not in selector
