from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def test_duplicate_simulation_fails_fast_instead_of_waiting_for_a_neon_pool_connection():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    db=(ROOT/"app"/"db.py").read_text(encoding="utf-8")
    for route in ('@app.post("/api/game/advance")','@app.post("/api/game/advance-to-date")'):
        block=main.split(route,1)[1].split("@app.",1)[0]
        assert "lock_manager_for_simulation(conn" in block
    assert "FOR UPDATE NOWAIT" in main and "errors.LockNotAvailable" in main
    assert "timeout=30" in db and "max_waiting=16" in db
    assert "_pool_max_size(settings.database_url)" in db
    assert "return 3 if is_prisma else 4" in db

def test_duplicate_rodri_is_excluded_without_deleting_catalog_or_career_rows():
    exclusions=(ROOT/"app"/"catalog_exclusions.py").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert '"Q113826249"' in exclusions
    market=main.split("def market_players(",1)[1].split('@app.get("/api/market/players/{source_id}")',1)[0]
    assert "NOT (w.source_id = ANY(%s))" in market and "INVALID_DUPLICATE_WORLD_PLAYER_SOURCE_IDS" in main

def test_multi_player_exchange_remains_visible_and_transfer_offer_starts_at_zero():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert 'id="negotiation-exchange-players"' in js and "selectedExchange().map(option=>option.value).slice(0,5)" in js
    assert 'id="negotiation-transfer-fee"' in js and 'value="0">' in js
    assert "data-market-value" in js
    assert "Для согласия клуба нужно от тебя" not in js
    assert "Итоговая стоимость предложения" not in js
    assert 'id="negotiation-acceptance"' not in js
    assert "minimum_acceptable_offer" in main
    assert "minimum_ratio = max(" in main and "max(0.78, 0.72 +" in main
    assert "exchange_cash_from_seller" in main

def test_negotiation_counteroffers_update_screen_without_silent_refresh():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    assert "showNegotiationResponse" in js and "Отправить новое предложение" in js
    assert "result.counter_offer" in js and "result.counter_wage" in js

def test_contract_milestones_are_sent_for_new_signings_and_renewals():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    for field in ("contract-appearance-threshold","contract-goal-threshold","contract-clean-sheet-threshold","contract-extension-option","showContractCounterOfferModal"):
        assert field in js
    assert "window.confirm(question)" not in js
    assert "appearance_bonus_threshold=%s" in main and "contract_terms_start=%s" in main

def test_loan_fee_has_market_value_floor_and_zero_wage_is_preserved():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    loan=main.split('@app.post("/api/market/players/{source_id}/loan")',1)[1].split('@app.get("/api/market/watchlist")',1)[0]
    assert "minimum_loan_fee" in loan and "club_accepts = fee >= minimum_loan_fee" in loan
    assert 'cap_negotiation_money(body.get("weekly_wage_offer"),"Недельная зарплата")' in loan

def test_historic_rival_transfer_requires_premium_and_blocks_generic_random_acceptance():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    route=main.split('@app.post("/api/market/players/{source_id}/negotiations")',1)[1].split('@app.post("/api/market/players/{source_id}/loan")',1)[0]
    assert 'clubs_are_historic_rivals(player["seller_name"], player["buyer_name"])' in route
    assert "1.35 if historic_rivalry else 0.0" in route and "not historic_rivalry and ratio >= 0.88" in route

def test_termination_shortfall_is_explained_when_the_action_is_clicked():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert "Недостаточно средств для расторжения:" in js and "if(payout>clubBudget)" in js
    assert "Недостаточно средств для расторжения:" in main
    profile=js.split("const terminationCost",1)[1].split("const contractMarkup",1)[0]
    assert "insufficientTerminationFunds" not in profile

def test_scouting_controls_are_aligned_with_consistent_heights_and_mobile_columns():
    css=(ROOT/"app"/"static"/"app.css").read_text(encoding="utf-8")
    assert "grid-template-columns:repeat(5,minmax(0,1fr))" in css
    assert "height:42px; min-height:42px; width:100%" in css


def test_contract_extension_checkbox_is_not_treated_as_a_numeric_field():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    assert "!['accept_counter','contract_extension_option'].includes(key)" in js

def test_overview_uses_the_fixtures_returned_by_all_settled_instead_of_an_undefined_variable():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    overview=js.split("if (tab === 'home') {",1)[1].split("} else if (tab === 'fixtures')",1)[0]
    assert "data.fixtures = fixturesResult.status === 'fulfilled' ? fixturesResult.value : [];" in overview
    assert "const earliestUpcoming = data.fixtures.find(" in overview
    assert "const earliestUpcoming = fixtures.find(" not in overview


def test_reset_indexes_support_large_cascade_delete_paths_without_touching_career_data():
    migration=(ROOT/"sql"/"029_career_reset_fk_indexes.sql").read_text(encoding="utf-8")
    for index_name in (
        "idx_fixture_player_stats_player_id",
        "idx_fixture_player_stats_club_id",
        "idx_fixtures_home_club_id",
        "idx_fixtures_away_club_id",
        "idx_match_events_player_id",
        "idx_match_events_related_player_id",
        "idx_match_events_assist_player_id",
        "idx_match_events_club_id",
        "idx_players_loan_parent_club_id",
        "idx_player_competition_discipline_player_id",
        "idx_club_tournaments_club_id",
    ):
        assert f"CREATE INDEX IF NOT EXISTS {index_name}" in migration
    assert "DROP INDEX" not in migration.upper()
