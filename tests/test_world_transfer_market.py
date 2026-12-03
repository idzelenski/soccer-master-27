from pathlib import Path

from app.main import ai_world_destination_allowed


ROOT = Path(__file__).resolve().parents[1]


def test_world_transfer_schema_is_career_scoped_and_idempotent():
    migration = (ROOT / "sql" / "020_world_transfer_market.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS sm27_world_transfer_window_runs" in migration
    assert "CREATE TABLE IF NOT EXISTS sm27_world_transfer_deals" in migration
    assert "game_state_id UUID NOT NULL REFERENCES game_states(id)" in migration
    assert "player_source_id TEXT NOT NULL" in migration
    assert "from_club_source_id TEXT NOT NULL REFERENCES sm27_club_pool(source_id)" in migration
    assert "to_club_source_id TEXT NOT NULL REFERENCES sm27_club_pool(source_id)" in migration
    assert "arrival_on DATE NOT NULL" in migration
    assert "visible_on DATE NOT NULL" in migration
    assert "sm27_world_transfer_one_pending_player_idx" in migration


def test_world_ai_market_uses_all_catalog_clubs_and_generates_cross_league_moves():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    helper = main.split("def process_world_transfer_market", 1)[1].split(
        "def _transfer_window_name", 1
    )[0]
    assert "FROM world_player_catalog w" in helper
    assert "JOIN sm27_player_baseline_catalog b" in helper
    assert "JOIN sm27_club_pool seller" in helper
    assert "FROM sm27_club_pool target" in helper
    assert "target.league_code<>%s" in helper
    assert "seller.has_squad IS TRUE" in helper
    assert "seller_squad_size" in helper
    assert "club_transfer_flow AS (" in helper
    assert "seller_flow.incoming" in helper
    assert "target_flow.incoming" in helper
    assert "stage IN ('completed','pending_arrival')" in helper
    assert "target.squad_count" in helper
    assert "random.randint(14, 17)" in helper
    assert "_remaining_transfer_slots(conn,game_state_id,game_date)" in helper
    assert "elite_target_count" in helper
    assert "baseline_overall,b.fc27_overall,60)>=85" in helper
    assert "LIMIT 240" in helper
    assert helper.index("candidates = conn.execute") < helper.index("for _ in range(target_count)")
    assert "attempted_sources" in helper
    assert "AND abs(coalesce(target.team_strength,50)-%s)<=22" in helper
    assert "pending.stage='pending_arrival'" in helper
    assert "arrival_on<=%s" in helper
    assert "visible_on=arrival_on" in helper


def test_global_market_runs_during_career_simulation_and_is_returned_by_api():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    career = main.split("def process_career_transfer_market", 1)[1].split(
        "def simulate_matchday", 1
    )[0]
    history = main.split('@app.get("/api/market/transfers")', 1)[1].split(
        '@app.post("/api/market/incoming-offers/{offer_id}")', 1
    )[0]
    assert "process_world_transfer_market(conn, game_state_id, game_date, managed_club_id)" in career
    assert "FROM sm27_world_transfer_deals d" in history
    assert "JOIN world_player_catalog w ON w.source_id=d.player_source_id" in history
    assert "JOIN sm27_club_pool seller ON seller.source_id=d.from_club_source_id" in history
    assert "JOIN sm27_club_pool buyer ON buyer.source_id=d.to_club_source_id" in history
    assert '"world_items": serialise(world_items)' in history
    assert '"world_total": len(world_items)' in history
    assert "d.stage='pending_arrival'" in history
    world_history = history.split("FROM sm27_world_transfer_deals d", 1)[1].split("world_items = []", 1)[0]
    assert "d.arrival_on=%s" in world_history
    assert "d.visible_on<=%s" not in world_history
    assert '@app.post("/api/market/world-transfers/process")' in main
    starter = main.split('@app.post("/api/market/world-transfers/process")', 1)[1].split(
        '@app.get("/api/market/transfers")', 1
    )[0]
    assert 'process_career_transfer_market(' in starter
    assert 'str(save["managed_club_id"])' in starter


def test_transfers_screen_separates_world_history_from_current_career_history():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "const allWorldItems = (payload.world_items || []).slice().sort" in js
    assert "const worldItems = allWorldItems;" in js
    assert "const upcomingItems = (payload.upcoming_items || [])" in js
    assert "Трансферы в пути" in js
    assert "Мировые трансферы" in js
    assert "Мои трансферы" in js
    assert "rowsFor(worldItems,true)" in js
    assert "item.from_league" in js
    assert "item.to_league" in js
    assert "item.stage === 'pending_arrival' ? 'В пути' : 'Завершён'" in js
    market_tab = js.split("} else if (tab === 'market-transfers')", 1)[1].split(
        "} else if (tab === 'watchlist')", 1
    )[0]
    assert "await api('/api/market/world-transfers/process'" not in market_tab
    assert "api('/api/market/transfers')" in market_tab


def test_scouting_player_rows_open_on_touch_and_keyboard():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    scouting = js.split("function renderTransfers(payload)", 1)[1].split(
        "function renderMarketTransfers", 1
    )[0]
    assert "data-market-player=" in scouting
    assert 'tabindex="0" role="button"' in scouting
    assert "function bindMarketPlayerRows()" in js
    assert "row.addEventListener('pointerup', openProfile)" in js
    assert "row.addEventListener('click', openProfile)" in js
    assert "row.addEventListener('keydown', openProfile)" in js
    assert "bindMarketPlayerRows();" in js
    assert "touch-action:manipulation" in css
    assert "aria-label=\"Открыть профиль " in scouting


def test_russia_aliases_collapse_and_requested_league_emblems_have_square_assets():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert '"ru":"Russia"' in main
    assert 'canonical_flag_name = NATIONALITY_FLAG_NAMES.get(special_flag or "")' in main
    assert '"eliteserien" in title' in main
    assert "assets.football-logos.cc/logos/norway/700x700/eliteserien--no-text.5ff5cbeb.png" in main
    assert "dezigma.com/files/logos/rpl/icon.svg" in main
    assert "https://assets.footylogos.com/logos/ligue-1-france-logo-square-footylogos.png" in main
    assert '"russian federation": "Russia"' in main
    assert "tournament-mark--rpl" in js
    assert "tournament-mark--eliteserien" in js
    assert "tournament-mark--ligue1" in js
    assert ".tournament-mark--rpl img" in css
    assert ".tournament-mark--eliteserien img" in css
    assert ".tournament-mark--ligue1 img" in css
    assert "transform:none !important;" in css
    
def test_nationality_options_deduplicate_by_iso_flag():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    options = main.split("def market_options(", 1)[1].split("@app.get(\"/api/market/players\")", 1)[0]
    assert "nationality_by_identity" in options
    assert 'identity = f"flag:{flag}"' in options
    assert "NATIONALITY_FLAG_NAMES.get(flag, label)" in options
    assert '"russian federation": "Russia"' in main



def test_world_and_career_markets_are_idempotent_per_game_day_not_per_window():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    migration = (ROOT / "sql" / "021_daily_transfer_market.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS sm27_transfer_market_daily_runs" in migration
    assert "PRIMARY KEY (game_state_id, market_date)" in migration
    assert "def _claim_transfer_market_day(" in main
    assert '_claim_transfer_market_day(conn, game_state_id, game_date, "world")' in main
    assert '_claim_transfer_market_day(conn, game_state_id, game_date, "career")' in main
    assert "random.randint(5, 6)" in main
    assert "random.randint(14, 17)" in main
    assert "def _remaining_transfer_slots(" in main
    assert "world_transfers_generated=%s" in main
    assert "career_transfers_generated=%s,offers_generated=%s" in main


def test_ai_cannot_auto_sell_managed_club_players():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    career = main.split("def process_career_transfer_market", 1)[1].split(
        "def simulate_matchday", 1
    )[0]
    response = main.split('@app.post("/api/market/incoming-offers/{offer_id}")', 1)[1].split(
        '@app.get("/api/market/watchlist")', 1
    )[0]
    assert "WHERE p.game_state_id=%s AND p.club_id<>%s" in career
    assert "status='pending'" in career
    assert 'if decision == "reject"' in response
    assert 'decision not in {"accept", "reject"}' in response
    assert "arrival_on = game_date + timedelta(days=random.randint(2, 3))" in response
    assert "UPDATE players SET club_id=NULL" in career
    assert "p.contract_end<%s" in career


def test_incoming_offer_expiry_uses_seven_to_fourteen_game_days():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    migration = (ROOT / "sql" / "021_daily_transfer_market.sql").read_text(encoding="utf-8")
    assert "expires_on DATE" in migration
    assert "random.randint(7,14)" in main
    assert "expires_on<%s" in main
    assert "o.expires_on>=%s" in main
    assert "expires_at,expires_on,terms" in main


def test_world_transfer_history_shows_contract_expiry_year():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "d.contract_end" in main
    migration = (ROOT / "sql" / "021_daily_transfer_market.sql").read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS contract_end DATE" in migration
    assert "const contractYear = item.contract_end ? String(item.contract_end).slice(0,4) : '';" in js
    assert "<th>КОНТРАКТ ДО</th>" in js
    assert "До ' + esc(contractYear)" in js


def test_mobile_horizontal_swipe_does_not_open_player_or_pull_refresh():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert "marketPointerStartX" in js and "marketPointerSwipedAt" in js
    assert "Math.abs(event.clientX - startX) > 9" in js
    assert "event.target.closest('.player-modal,.player-modal-backdrop')" in js
    assert "overscroll-behavior-y: none" in css
    assert "overscroll-behavior-x: contain" in css


def test_scouting_search_ignores_diacritics_and_flag_duplicates():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "normalize(lower(w.name), NFD)" in main
    assert "SEARCH_COMBINING_MARKS" in main
    assert "normalise_market_search(q)" in main
    assert "normalizeSearchText" in js
    assert "const seenFlags=new Set()" in js
    assert "flagAssetUrl(item.flag || item.value)" in js


def test_market_negotiation_and_loan_actions_can_prepare_missing_in_save_player():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "def _ensure_market_player_in_save(" in main
    assert "_ensure_market_player_in_save(conn, save, source_id)" in main
    assert "def _ensure_market_club_roster_in_save(" in main
    assert "_ensure_market_club_roster_in_save(conn, save, source[\"club_source_id\"])" in main
    assert "available_pool_club" in main
    assert "buyer.budget AS buyer_budget" in main
    assert "player.market_deal_available === false" in js
    assert "dealUnavailable || player.is_free_agent" in js


def test_match_simulation_player_development_imports_clamp():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "from app.engine import (" in main
    assert "    clamp," in main


def test_transfer_market_daily_volume_and_cross_league_selection():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    career = main.split("def process_career_transfer_market", 1)[1].split(
        "def simulate_matchday", 1
    )[0]
    assert "random.randint(5, 6)" in main
    assert "random.randint(14, 17)" in main
    assert "def _remaining_transfer_slots(" in main
    assert "seller.league AS seller_league" in career
    assert "lower(coalesce(c.league,''))=lower(coalesce(%s,''))" in career
    assert "target.league_code<>(SELECT league_code FROM sm27_club_pool WHERE source_id=%s)" in career


def test_favicon_route_and_local_liverpool_and_premier_league_marks():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert '@app.get("/favicon.ico", include_in_schema=False)' in main
    assert 'FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")' in main
    assert "LIVERPOOL_BIRD_LOGO = 'https://raw.githubusercontent.com/JoseArroyave/football-logos/main/logos/england/Liverpool_FC.svg'" in js
    assert 'return "https://commons.wikimedia.org/wiki/Special:FilePath/Pl-logo-light.svg"' in main


def test_world_market_never_selects_the_managed_club_as_an_ai_buyer():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    world = main.split("def process_world_transfer_market", 1)[1].split(
        "def transfer_negotiation_period_start", 1
    )[0]
    career = main.split("def process_career_transfer_market", 1)[1].split(
        "def announce_clinched_league_titles", 1
    )[0]
    assert "managed_club_id: str | None = None" in main
    assert "managed_club.external_id=target.source_id" in world
    assert "managed_club.external_id=target.source_id" in career
    assert "process_world_transfer_market(conn, game_state_id, game_date, managed_club_id)" in career



def test_world_market_blocks_elite_players_from_lower_stature_clubs_and_limits_spend():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    world = main.split("def process_world_transfer_market", 1)[1].split(
        "def _transfer_window_name", 1
    )[0]
    assert "def ai_world_destination_allowed(" in main
    assert "coalesce(target_finance.window_spend,0)::bigint AS window_spend" in world
    assert "club_transfer_finance AS (" in world
    assert "transfer_budget=max(1_500_000,int(estimated_budget*0.55))" in world
    assert "ai_world_destination_allowed(" in world



def test_elite_player_stays_with_top_level_destination_and_not_an_underdog():
    assert not ai_world_destination_allowed(
        90,93,85,"United Kingdom","Premier League",1,
        72,"Portugal","Primeira Liga",1,
    )
    assert ai_world_destination_allowed(
        90,93,85,"United Kingdom","Premier League",1,
        87,"Portugal","Primeira Liga",1,
    )
    assert not ai_world_destination_allowed(
        88,91,85,"England","Premier League",1,
        60,"Italy","Serie B",2,
    )
