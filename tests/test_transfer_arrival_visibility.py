from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_transfer_history_uses_the_exact_arrival_day_and_preserves_all_same_day_deals():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    world = main.split("def process_world_transfer_market", 1)[1].split(
        "def _transfer_window_name", 1
    )[0]
    history = main.split('@app.get("/api/market/transfers")', 1)[1].split(
        '@app.post("/api/market/incoming-offers/{offer_id}")', 1
    )[0]
    world_history = history.split("FROM sm27_world_transfer_deals d", 1)[1].split(
        "world_items = []", 1
    )[0]
    assert "visible_on=arrival_on" in world
    assert "visible_on=arrival_on+1" not in world
    assert "arrival_date + timedelta(days=1)" not in main
    assert "WHERE d.game_state_id=%s AND d.arrival_on=%s" in world_history
    assert "d.visible_on<=%s" not in world_history
    assert '"upcoming_items": serialise(upcoming_items)' in history
    assert "d.arrival_on>%s" in history


def test_world_transfer_screen_shows_every_arrival_and_future_moves_in_transit():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    market = js.split("function renderMarketTransfers", 1)[1].split(
        "function renderWatchlist", 1
    )[0]
    assert "const worldItems = allWorldItems;" in market
    assert "allWorldItems.slice(0,visibleWorldCount)" not in market
    assert "const upcomingItems = (payload.upcoming_items || [])" in market
    assert "Трансферы в пути" in market
    assert "Посмотреть ещё 10" not in market
    assert "Мои трансферы" in market


def test_player_statistics_are_filtered_by_position():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    match = js.split("const playerRows = players.map(player => {", 1)[1].split(
        "const keyMoments", 1
    )[0]
    for label in ("Удары:", "Отборы:", "Перехваты:"):
        assert label in match
    assert "const specialStats = isGoalkeeper" in match
    assert "Сейвы:" in match
    assert "Сухие матчи:" not in match


def test_turkish_nationality_variants_always_resolve_to_iso_tr():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    flags = main.split("def flag_for_nationality", 1)[1].split(
        "def backfill_player_nationality_flags", 1
    )[0]
    assert 'raw_key in {"turkey", "turkiye", "turkish", "tur"}' in flags
    assert 'return "tr"' in flags



def test_multi_player_exchange_history_creates_a_zero_fee_row_for_every_outgoing_player():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    history = main.split('@app.get("/api/market/transfers")', 1)[1].split(
        '@app.post("/api/market/incoming-offers/{offer_id}")', 1
    )[0]
    assert "CROSS JOIN LATERAL unnest(" in history
    assert "coalesce(d.exchange_cash_from_seller,0)::bigint AS transfer_fee" in history
    assert "coalesce(d.transfer_fee,0)::bigint AS transfer_fee" in history
    assert "buyer.name AS from_club" in history
    assert "seller.name AS to_club" in history
    assert 'item["is_exchange"]=True' in history


def test_exchange_picker_can_add_and_remove_multiple_players_and_request_seller_cash():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert "data-exchange-player" in js
    assert "selectedExchange().map(option=>option.value).slice(0,5)" in js
    assert "Доплата с их стороны ($)" in js
    assert "exchange_cash_from_seller" in js and "exchange_cash_from_seller" in main
    assert "exchange_cash_from_seller=%s" in main
    assert "net_cash = fee-seller_cash" in main
    assert ".negotiation-exchange-choice:has(input:checked)" in css


def test_ai_free_agent_agreement_is_visible_as_news_before_arrival():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    free_agents = main.split("def process_ai_free_agent_signings(", 1)[1].split(
        "def ai_contract_renewal_probability(", 1
    )[0]
    assert "free-agent-agreed:" in free_agents
    assert "daily_limit = min(2,_remaining_transfer_slots" in free_agents
    assert "candidates.sort(" in free_agents
    assert "buyer_tier>2" in free_agents
    assert "wage*52*2" in free_agents



def test_negotiation_and_loan_support_the_existing_33_player_squad():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    negotiation = main.split('@app.post("/api/market/players/{source_id}/negotiations")', 1)[1].split(
        '@app.post("/api/market/players/{source_id}/loan")', 1
    )[0]
    loan = main.split('@app.post("/api/market/players/{source_id}/loan")', 1)[1].split(
        '@app.get("/api/market/watchlist")', 1
    )[0]
    assert "buyer_after>36" in negotiation
    assert 'int(player["buyer_squad_size"] or 0) >= 36' in loan
    assert "После трансфера в составе будет более 36 футболистов" in negotiation
    assert "уже 36 игроков" in loan
