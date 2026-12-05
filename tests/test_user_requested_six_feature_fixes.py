from pathlib import Path

from scripts.import_fc27_ratings import choose_match


ROOT = Path(__file__).resolve().parents[1]


def test_manager_registration_uses_full_country_and_fifa_nationality_catalogue():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert '@app.get("/api/catalog/nationalities")' in main
    assert "pycountry.countries" in main
    assert "FIFA_NATIONALITY_CODE_NAMES.values()" in main
    registration = js.split("async function openCareerRegistrationModal()", 1)[1].split(
        "const CAREER_NAV_GROUPS", 1
    )[0]
    assert "api('/api/catalog/nationalities')" in registration
    assert '<select id="career-coach-nationality"' in registration
    assert 'id="career-coach-nationality" class="search-input" type="text"' not in registration


def test_transfer_offer_starts_at_zero_and_hides_internal_acceptance_calculation():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    modal = js.split("async function openMarketNegotiationScreen", 1)[1].split(
        "function renderMarketTransfers", 1
    )[0]
    assert 'id="negotiation-transfer-fee"' in modal
    assert 'value="0">' in modal
    assert "Для согласия клуба нужно от тебя:" not in modal
    assert "Итоговая стоимость предложения:" not in modal
    assert "negotiation-acceptance" not in modal


def test_incoming_offers_respect_the_six_month_transfer_cooldown():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    market = main.split("def process_career_transfer_market(", 1)[1].split(
        "def announce_clinched_league_titles(", 1
    )[0]
    assert "p.last_transfer_date<=%s-interval '6 months'" in market
    assert "(game_state_id, managed_club_id, game_date)" in market


def test_fc27_match_requires_same_club_to_prevent_same_name_rating_reuse():
    candidate = {
        "ea_player_id": 239085,
        "nationality_code": "COL",
        "position": "LW",
        "club_name": "FC Bayern München",
        "overall": 87,
        "alternate_positions": ["LM"],
    }
    assert choose_match(
        "Luis Díaz", "Colombia", "Liverpool FC", "LW",
        {"luisdiaz": [candidate]},
    ) is None
    assert choose_match(
        "Luis Díaz", "Colombia", "FC Bayern München", "LW",
        {"luisdiaz": [candidate]},
    ) == candidate


def test_next_season_rollover_ignores_out_of_season_fixtures_and_counts_existing_schedules():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    advance = main.split('@app.post("/api/game/advance")', 1)[1].split(
        '@app.post("/api/game/advance-to-date")', 1
    )[0]
    advance_to_date = main.split('@app.post("/api/game/advance-to-date")', 1)[1].split(
        '@app.get("/api/season/awards")', 1
    )[0]
    assert "f.match_date::date<=%s::date" in advance
    assert "scheduled_competitions+=1" in advance
    assert "AND match_date::date<=%s" in advance_to_date


def test_calendar_awards_are_saved_for_october_26_and_january_1():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    awards = main.split("def publish_2026_ballondor_news(", 1)[1].split(
        "def finalize_season_awards(", 1
    )[0]
    assert "date(year,10,26)" in awards
    assert "date(year,1,1)" in awards
    assert "ballon_dor" in awards
    assert "golden_boot" in awards
    assert "sm27_season_awards" in awards
    assert "calendar-award:" in awards
    season_awards = main.split("def finalize_season_awards(", 1)[1].split(
        "PROMOTION_PLAYOFF_DEFINITIONS", 1
    )[0]
    assert '("golden_boot",' not in season_awards
    assert '("ballon_dor",' not in season_awards
