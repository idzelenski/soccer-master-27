from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_incoming_offers_can_be_changed_and_display_the_buyers_league():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert '@app.patch("/api/market/incoming-offers/{offer_id}")' in main
    assert "Сумма предложения изменена" in main
    assert "buyer.league AS buyer_league" in main
    assert "Изменить сумму" in js
    assert "method:'PATCH'" in js
    assert "offer.buyer_league" in js


def test_monthly_incoming_offer_floor_is_five():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    market = main.split("def process_career_transfer_market(",1)[1].split(
        "def announce_clinched_league_titles(",1
    )[0]
    assert 'offers_needed = max(0,5-int(month_offer_count["n"] or 0))' in market
    assert "offered_at::date>=%s AND offered_at::date<%s" in market
    assert "if offers_generated>=offers_needed" in market
    assert "random.random() < 0.10" not in market


def test_strong_players_are_protected_from_top_to_lower_division_moves():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    market = main.split("def process_career_transfer_market(",1)[1].split(
        "def announce_clinched_league_titles(",1
    )[0]
    assert "seller_pool.league_level" in market
    assert "target.league_level" in market
    assert 'int(candidate["overall"] or 0)>=70' in market
    assert "random.random()>=0.005" in market


def test_match_report_and_player_profile_use_position_specific_stats():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    match = js.split("const playerRows = players.map(player => {",1)[1].split("const keyMoments",1)[0]
    assert "const specialStats = isGoalkeeper" in match
    assert "Сухие матчи:" not in match
    profile = js.split("function showPlayerDetails(playerId)",1)[1].split("function ",1)[0]
    assert "keeper ? 'Сейвы:" in profile
    assert "season_clean_sheets" in profile
    assert "season_shots" in profile


def test_title_news_is_emitted_when_the_league_is_mathematically_clinched():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "def announce_clinched_league_titles(" in main
    matchday = main.split("def simulate_matchday(",1)[1].split(
        '@app.post("/api/game/advance")',1
    )[0]
    assert "announce_clinched_league_titles(" in matchday
    assert "count(f.id) FILTER (WHERE f.status='scheduled')" in main
    assert 'f"champion:{tournament_id_value}:{tournament_season}"' in main


def test_standings_updates_are_scoped_to_the_fixture_tournament_and_season():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    update_table = main.split("def update_table(",1)[1].split("def update_player_condition(",1)[0]
    assert "tournament_id=%s AND season=%s AND club_id=%s" in update_table
