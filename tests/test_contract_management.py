from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]


def test_remaining_contract_salary_uses_all_remaining_days():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert "def remaining_contract_salary(" in main
    assert "int(weekly_wage) * 52 * remaining_days / 365.25" in main


def test_contract_renewal_transfer_listing_and_termination_routes_exist():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    schemas=(ROOT/"app"/"schemas.py").read_text(encoding="utf-8")
    assert '@app.put("/api/players/{player_id}/contract")' in main
    assert '@app.put("/api/players/{player_id}/transfer-list")' in main
    assert '@app.post("/api/players/{player_id}/terminate-contract")' in main
    for field in ("weekly_wage","signing_bonus","appearance_bonus","goal_bonus","contract_years"):
        assert field in schemas


def test_transfer_listed_players_have_priority_and_minimum_fee():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert "p.transfer_listed DESC" in main
    assert "p.transfer_list_min_fee" in main
    assert 'amount = int(managed["transfer_list_min_fee"])' in main


def test_appearance_and_goal_bonuses_are_paid_after_match():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert "p.appearance_bonus" in main
    assert "p.goal_bonus*coalesce(s.goals,0)" in main
    assert "s.fixture_id=ANY(%s)" in main


def test_player_profile_exposes_contract_actions_and_buyout_estimate():
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    assert "contract-management-panel" in js
    assert "Переподписать контракт" in js
    assert "Выставить на трансфер" in js
    assert "Расторгнуть контракт" in js
    assert 'player["termination_cost"]' in main



def test_bought_player_contract_includes_age_limit_and_extension_option():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    js=(ROOT/"app"/"static"/"app.js").read_text(encoding="utf-8")
    migration=(ROOT/"sql"/"032_transfer_contract_extension_option.sql").read_text(encoding="utf-8")
    negotiation=main.split('@app.post("/api/market/players/{source_id}/negotiations")',1)[1].split(
        '@app.post("/api/market/players/{source_id}/loan")',1
    )[0]
    arrival=main.split("def process_career_transfer_market(",1)[1]
    assert "contract_year_limit_for_age(player_age)" in negotiation
    assert "contract_extension_option=%s" in negotiation
    assert "contract_extension_option=%s" in arrival
    assert "negotiation-contract-extension" in js
    assert "counter_years" in negotiation
    assert "ADD COLUMN IF NOT EXISTS contract_extension_option BOOLEAN NOT NULL DEFAULT FALSE" in migration


def test_accepted_renewal_counter_cannot_bypass_age_contract_limit():
    main=(ROOT/"app"/"main.py").read_text(encoding="utf-8")
    renewal=main.split('@app.put("/api/players/{player_id}/contract")',1)[1].split(
        '@app.',1
    )[0]
    assert "body.accept_counter" in renewal
    assert "max_contract_years=contract_year_limit_for_age(age)" in renewal
    assert "int(body.contract_years)>max_contract_years" in renewal
