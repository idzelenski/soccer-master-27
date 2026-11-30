from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_press_feed_is_on_overview_not_a_separate_tab():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert '"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"' in main
    assert '"Pragma": "no-cache"' in main
    assert "Новости СМИ" in js
    assert "renderNewsCards(data.news || [])" in js
    assert "api('/api/news?limit=8')" in js
    assert "['news','Новости СМИ']" not in js
    assert "if (tab === 'news')" not in js
    assert "SM27 DAILY" not in js
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert html.count("sm27-transfer-market-20261130") == 2
    assert "sm27-scouting-media-20261129" not in html


def test_scouting_uses_generic_placeholders_and_normalized_english_nationalities():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    market = js.split("function renderTransfers(payload)", 1)[1].split("function renderMarketTransfers", 1)[0]
    assert 'placeholder="..."' in market
    assert "Jude Bellingham" not in market
    assert "def canonical_nationality_name" in main
    assert '"bielorussie": "Belarus"' in main
    assert '"afrique du sud": "South Africa"' in main
    assert '"vlag van brazilië": "Brazil"' in main
    assert '"ban": "bd"' in main
    assert '"geq": "gq"' in main
    assert '"ple": "ps"' in main
    assert "canonical_nationality_name(row[\"nationality\"])" in main
    assert "flag_for_nationality(row[\"nationality\"]) == selected_flag" in main


def test_league_logos_are_cropped_and_all_filter_controls_can_be_cleared():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert "data-market-clear" in js
    assert "marketClearButton('name')" in js
    assert "marketClearButton('position')" in js
    assert "marketClearButton('contractYear')" in js
    assert "marketClearButton('freeAgents')" in js
    assert "marketClearButton(kind)" in js
    assert "data-market-clear" in js
    assert "f.valueMin,f.valueMax,5000000" in js
    assert ".market-league-cell .tournament-mark img" in css
    assert "object-fit:cover" in css
    assert "object-position:center 34%" in css


def test_contract_expiry_and_free_agent_filters_are_wired_front_to_back():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "contract_year:String(f.contractYear||0)" in js
    assert "free_agents:String(Boolean(f.freeAgents))" in js
    assert "contract_year: int = 0" in main
    assert "free_agents: bool = False" in main
    assert "extract(year FROM coalesce(cp.contract_end,b.baseline_contract_end))=%s" in main
    assert "coalesce(cp.contract_end,b.baseline_contract_end)<%s" in main
    assert "LEFT JOIN clubs career_club" in main
    assert "CASE WHEN cp.id IS NOT NULL THEN career_club.name ELSE c.club_name END AS club_name" in main
    assert "cp.id IS NOT NULL AND cp.club_id IS NULL" in main
    assert 'player["contract_end"] is not None and player["contract_end"] < game_date' in main


def test_transfer_windows_ai_volume_squad_floor_and_realism_checks():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "def _transfer_window_name(game_date: date)" in main
    assert "if game_date.month in (6, 7, 8)" in main
    assert "return \"winter\"" in main
    assert "random.randint(0, 10 if window == \"summer\" else 4)" in main
    assert "if int(candidate[\"squad_size\"] or 0) <= 16" in main
    assert "HAVING count(p.id)<32" in main
    assert "abs(c.reputation-%s)<=28" in main
    assert "injured.injury_until>=%s+interval '45 days'" in main
    assert "count(p.id) FILTER (WHERE p.position=%s)" in main


def test_club_player_negotiations_release_clause_refusals_and_installments():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    migration = (ROOT / "sql" / "019_realistic_transfer_market.sql").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'body: dict' in main.split('@app.post("/api/market/players/{source_id}/negotiations")', 1)[1].split('@app.post("/api/market/players/{source_id}/loan")', 1)[0]
    assert "pay_release_clause" in main
    assert "Игрок только недавно перешёл в новый клуб. Сейчас возможна только аренда." in main
    assert "Клуб окончательно отказался от переговоров" in main
    assert "Игрок отказался от предложения по зарплате" in main
    assert "installments" in main
    assert "sm27_transfer_payments" in main
    assert "pay_release_clause:payRelease" in js
    assert "Предложить личный контракт" in js
    assert "release_clause BIGINT" in migration


def test_loans_arrivals_returns_and_history_visibility_are_delayed():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    migration = (ROOT / "sql" / "019_realistic_transfer_market.sql").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert '@app.post("/api/market/players/{source_id}/loan")' in main
    assert "random.randint(2, 3)" in main
    assert "loan_parent_club_id" in main
    assert "loan_original_wage" in main
    assert "loan_until" in main
    assert "d.visible_on<=%s" in main
    assert "arrival_date + timedelta(days=1)" in main
    assert "data-offer-decision" in js or "market-loan-action" in js
    assert "CREATE TABLE IF NOT EXISTS sm27_transfer_deals" in migration
    assert "CREATE TABLE IF NOT EXISTS sm27_transfer_payments" in migration


def test_ai_offers_to_user_can_be_accepted_or_rejected():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert '"incoming": serialise(incoming)' in main
    assert '@app.post("/api/market/incoming-offers/{offer_id}")' in main
    assert "status='pending'" in main
    assert "Предложения по игрокам твоего клуба" in js
    assert "data-offer-decision=\"accept\"" in js
    assert "data-offer-decision=\"reject\"" in js


def test_scouting_profile_displays_unknown_availability_and_preserves_scroll():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "Данные доступности неполные" in js
    assert "market-loan-action" in js
    assert "window.scrollTo(scrollLeft,scrollTop)" in js
    assert "type=\"button\"" in js


def test_news_names_the_club_and_restart_rebuilds_from_immutable_baselines():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert '(save.get("club_name") or "Твой клуб") + " проявил интерес к "' in main
    assert 'def player_baseline_snapshot(' in main
    restart = main.split('@app.post("/api/saves/restart")', 1)[1].split('@app.get("/api/dashboard")', 1)[0]
    assert "DELETE FROM game_states WHERE manager_id=%s RETURNING id" in restart
    assert "DELETE FROM world_player_catalog" not in restart
    assert "DELETE FROM sm27_club_pool" not in restart

def test_russia_and_russian_federation_collapse_to_one_english_option():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert '"russia": "Russia"' in main
    assert '"russian federation": "Russia"' in main
    assert '"ru": "Russia"' in main
    assert "canonical_nationality_name(row[\"nationality\"])" in main


def test_world_transfer_feed_covers_cross_league_clubs():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    migration = (ROOT / "sql" / "020_world_transfer_market.sql").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "def process_world_transfer_market(" in main
    assert "target.league_code<>seller.league_code" in main
    assert "career_player.external_id=w.source_id" in main
    assert "random.randint(6, 10) if window == \"summer\" else random.randint(2, 4)" in main
    assert "sm27_world_transfer_window_runs" in main
    assert "sm27_world_transfer_deals" in main
    assert '"world_items": serialise(world_items)' in main
    assert "Мировые трансферы" in js
    assert "Трансферы твоей карьеры" in js
    assert "CREATE TABLE IF NOT EXISTS sm27_world_transfer_deals" in migration
    assert "CREATE TABLE IF NOT EXISTS sm27_world_transfer_window_runs" in migration


def test_global_transfer_market_has_fallback_values_for_world_players():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "nullif(w.market_value_eur,0)" in main
    assert "nullif(b.baseline_market_value,0)" in main
    assert "target.league_code<>seller.league_code" in main


def test_scouting_player_profile_has_explicit_mobile_button():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'class="market-player-open"' in js
    assert "data-market-player" in js
    assert "row.tagName !== 'BUTTON'" in js
    assert "touch-action:manipulation" in css
    assert "market-player-open:focus-visible" in css
    assert html.count("sm27-world-transfers-20261130") == 2


def test_curated_league_marks_use_centered_rpl_bear_and_ligue1_monogram():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert "https://dezigma.com/files/logos/rpl/icon.svg" in main
    assert "https://assets.footylogos.com/logos/eliteserien-norway/eliteserien-norway-logo-footylogos.svg" in main
    assert "https://dl.memuplay.com/new_market/img/com.lfp.myligue.icon.2024-12-29-19-18-49.png" in main
    assert "tournament-mark--rpl" in js
    assert "tournament-mark--eliteserien" in js
    assert "tournament-mark--ligue1" in js
    assert ".tournament-mark--rpl img" in css
    assert ".tournament-mark--ligue1 img" in css
