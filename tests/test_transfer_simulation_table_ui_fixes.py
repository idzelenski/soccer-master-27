from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_matchday_standings_update_leaves_generated_goal_difference_alone():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    update = main.split("def update_matchday_tables(", 1)[1].split(
        "def update_player_conditions_for_matchday(", 1
    )[0]
    assert "affected_comp(game_state_id,tournament_id,season)" in update
    assert "affected AS (" in update
    assert "UNION ALL" in update
    assert "WHERE f.status='completed'" in update
    assert "played=coalesce(stats.played,0)" in update
    assert "goals_for=coalesce(stats.goals_for,0)" in update
    assert "points=coalesce(stats.won,0)*3+coalesce(stats.drawn,0)" in update
    assert "goal_difference" not in update


def test_overview_standings_are_scoped_to_managed_club_league():
    main = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    dashboard = main.split('@app.get("/api/dashboard")', 1)[1].split(
        '@app.get("/api/squad")', 1
    )[0]
    assert "t.tournament_type='league'" in dashboard
    assert "own_t.tournament_type='league'" in dashboard
    assert "own_ct.club_id=%s" in dashboard
    assert "LIMIT 30" not in dashboard


def test_world_transfer_tab_does_not_wait_for_market_generation_before_render():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    branch = js.split("} else if (tab === 'market-transfers') {", 1)[1].split(
        "} else if", 1
    )[0]
    assert "await api('/api/market/world-transfers/process'" not in branch
    assert "api('/api/market/transfers')" in branch


def test_logo_background_and_domestic_cup_grid_match_crest_dimensions():
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "app.css").read_text(encoding="utf-8")
    assert "crest-has-logo" in js and ".crest.crest-has-logo" in css
    assert "background: transparent" in css
    assert ".cup-tie-team{grid-template-columns:42px minmax(0,1fr) 24px;gap:10px" in css
    assert ".cup-tie-team .crest{width:42px;height:42px;flex-basis:42px}" in css
