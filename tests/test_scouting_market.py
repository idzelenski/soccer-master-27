from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_scouting_filter_is_applied_before_results_and_caps_at_twenty():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")

    assert "if (state.marketSubmitted)" in js
    assert "Настрой фильтры поиска" in js
    assert "LIMIT 20" in main
    assert "ORDER BY coalesce(cp.overall,b.baseline_overall) DESC,w.name" in main
    assert "overall_min" in main and "potential_min" in main
    assert "age_min" in main and "value_min" in main


def test_scouting_position_filter_includes_primary_and_secondary_positions():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert "coalesce(cp.position,b.baseline_position,w.position)=%s" in main
    assert "ANY(coalesce(fc.alternate_positions,ARRAY[]::text[]))" in main
    assert "ANY(coalesce(cp.secondary_positions,ARRAY[]::text[]))" in main


def test_scouting_lists_have_flag_and_crest_fallback_does_not_overlay_logo():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "flagIcon(item.flag || item.value" in js
    assert "crest-fallback" in js
    assert "safeLogo ? ' hidden' : ''" in js
    assert "onerror=" in js
    assert "this.previousElementSibling.hidden=false" in js
    assert '"belgian pro league" in title' in main
    assert '"süper lig" in title or "super lig" in title' in main


def test_scouting_agent_cap_and_game_day_report_window():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    route = main.split("def send_market_scouting_agent(", 1)[1].split("@app.post", 1)[0]
    assert "FOR UPDATE" in route
    assert "int(active) >= 5" in route
    assert "random.randint(2, 7)" in route
    assert "returns_on = game_date + timedelta(days=days)" in route


def test_watchlist_news_and_negotiation_foundations_exist():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    migration = (ROOT / "sql" / "018_scouting_media.sql").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for route in (
        "/api/market/watchlist",
        "/api/market/transfers",
        "/api/news",
        "/api/market/players/{source_id}/interest",
        "/api/market/players/{source_id}/negotiations",
    ):
        assert route in main
    assert "sm27_transfer_watchlist" in migration
    assert "sm27_scouting_agents" in migration
    assert "sm27_market_actions" in migration
    assert "sm27_news_items" in migration
    assert "Новости СМИ" in js
    assert "Список отслеживания" in js
    assert "market-transfers" in js
