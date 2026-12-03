from datetime import date
from pathlib import Path

from app.main import ai_transfer_window_budget_share, transfer_negotiation_period_start


ROOT = Path(__file__).resolve().parents[1]


def test_incoming_offers_can_be_changed_and_display_the_buyers_league():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert '@app.patch("/api/market/incoming-offers/{offer_id}")' in main
    assert "Сумма предложения изменена" in main
    assert "buyer.league AS buyer_league" in main
    assert "Изменить предложение" in js
    assert "openIncomingOfferNegotiation(offer)" in js
    assert "Переговоры по трансферу" in js
    assert "method:'PATCH'" in js
    assert "offer.buyer_league" in js


def test_monthly_incoming_offer_floor_is_five():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    market = main.split("def process_career_transfer_market(",1)[1].split(
        "def announce_clinched_league_titles(",1
    )[0]
    assert 'offers_needed = max(0,5-int(month_offer_count["n"] or 0))' in market
    assert "terms->>'game_date'" in market
    assert "END >= %s" in market
    assert "END < %s" in market
    assert "daily_offer_target = min(1,offers_needed)" in market
    assert "if bidder_created and offers_generated>=daily_offer_target" in market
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
    assert "const isGoalkeeper = String(player.position || '').toUpperCase() === 'GK';" in match
    assert "? 'Сейвы: ' + Number(player.saves || 0)" in match
    assert "season_clean_sheets" in js
    assert "season_shots" in js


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


def test_player_rejection_locks_negotiations_for_the_current_transfer_period():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "def transfer_negotiation_period_start(game_date: date) -> date:" in main
    assert "player_refused_this_period" in main
    assert "last_message LIKE 'Игрок отказался от предложения по зарплате%%'" in main
    assert "player_refused_this_window" in js
    assert "до окончания текущего трансферного периода" in js


def test_club_acceptance_returns_to_player_profile_before_personal_terms():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    flow = js.split("if(result.stage==='player'){", 1)[1].split("if(result.stage==='rejected')", 1)[0]
    assert "if(!personalStage)" in flow
    assert "await refreshProfile()" in flow
    assert "openMarketNegotiationScreen(updated,refreshProfile)" not in flow


def test_transfer_arrival_resets_previous_club_training_assignments():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "training_focus=NULL,training_progress=0,training_last_date=NULL" in main
    assert "position_training_target=NULL,position_training_progress=0" in main


def test_player_growth_is_slower_and_training_is_monthly():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    engine = (ROOT / "app" / "engine.py").read_text(encoding="utf-8")
    assert "p.training_last_date<=%s::date-interval '28 days'" in main
    assert "sessions = max(0,(training_date-last_date).days//28)" in main
    assert "rng.random() < 0.06" in main
    assert "minimum_delta, maximum_delta" in engine


def test_legacy_ai_arrivals_to_managed_club_are_cancelled_before_processing():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    career = main.split("def process_career_transfer_market", 1)[1].split(
        "def announce_clinched_league_titles", 1
    )[0]
    assert "unauthorized_arrivals=conn.execute(" in career
    assert "d.buying_club_id=%s" in career
    assert "d.is_ai IS TRUE AND d.stage='pending_arrival'" in career
    assert "stage='rejected',rejected_on=%s" in career
    assert 'refund=int(unauthorized.get("transfer_fee") or 0)+int(unauthorized.get("signing_bonus") or 0)' in career


def test_player_refusal_uses_a_dedicated_game_date_column():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    migration = (ROOT / "sql" / "031_player_negotiation_refusal_date.sql").read_text(encoding="utf-8")
    assert "SET stage='rejected',rejected_on=%s" in main
    assert "rejected_on >= %s" in main
    assert "ADD COLUMN IF NOT EXISTS rejected_on DATE" in migration
    assert "rejected_on=proposed_on" in migration


def test_player_refusal_cooldown_tracks_the_previous_window_until_the_next_opens():
    assert transfer_negotiation_period_start(date(2026, 1, 15)) == date(2026, 1, 1)
    assert transfer_negotiation_period_start(date(2026, 4, 30)) == date(2026, 1, 1)
    assert transfer_negotiation_period_start(date(2026, 8, 31)) == date(2026, 6, 1)
    assert transfer_negotiation_period_start(date(2026, 9, 2)) == date(2026, 6, 1)
    assert transfer_negotiation_period_start(date(2026, 12, 31)) == date(2026, 6, 1)



def test_ai_transfer_window_budget_share_respects_club_stature():
    assert ai_transfer_window_budget_share(87, "Spain", "La Liga", 1) == 1.0
    assert ai_transfer_window_budget_share(83, "Italy", "Serie A", 1) == 0.82
    assert ai_transfer_window_budget_share(75, "Spain", "La Liga", 1) == 0.50


def test_career_ai_market_checks_player_fit_and_cumulative_spending():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    career = main.split("def process_career_transfer_market(", 1)[1].split(
        "def announce_clinched_league_titles(", 1
    )[0]
    assert "ai_window_spend" in career
    assert "ai_world_destination_allowed(" in career
    assert "ai_transfer_window_budget_share(" in career
    assert "ai_window_spend[selected_buyer_source_id]" in career
