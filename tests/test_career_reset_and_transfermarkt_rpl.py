from pathlib import Path


def test_career_reset_keeps_immutable_baselines_and_rebuilds_from_them():
    source = Path("app/main.py").read_text(encoding="utf-8")
    create_save = source.split('@app.post("/api/saves")', 1)[1].split(
        '@app.post("/api/saves/restart")', 1
    )[0]
    reset_save = source.split('@app.post("/api/saves/restart")', 1)[1].split(
        '@app.get("/api/dashboard")', 1
    )[0]

    assert "FROM sm27_player_baseline_catalog b" in create_save
    assert "rpl_roster_current" in create_save
    assert "baseline_overall=coalesce(baseline_overall,%s)" in create_save
    assert "baseline_potential=coalesce(baseline_potential,%s)" in create_save
    assert "baseline_market_value=coalesce(baseline_market_value,%s)" in create_save
    assert "baseline_weekly_wage=coalesce(baseline_weekly_wage,%s)" in create_save
    assert "baseline_contract_end=coalesce(baseline_contract_end,%s)" in create_save
    assert "baseline_attributes=coalesce(baseline_attributes,%s)" in create_save
    assert "DELETE FROM game_states WHERE manager_id=%s RETURNING id" in reset_save
    assert "DELETE FROM sm27_player_baseline_catalog" not in reset_save
    assert "UPDATE sm27_player_baseline_catalog" not in reset_save


def test_every_career_reset_entry_point_uses_the_same_russian_label():
    source = Path("app/static/app.js").read_text(encoding="utf-8")
    assert 'id="restart-career"><span class="nav-ico">↻</span>Сброс карьеры' in source
    assert 'id="profile-restart-career"><span>↻</span>Сброс карьеры' in source
    assert "Новая карьера" not in source
    assert "Сбросить карьеру?" in source


def test_top_five_transfermarkt_snapshot_is_never_applied_to_rpl():
    source = Path("scripts/import_catalog.py").read_text(encoding="utf-8")
    assert "top-five-league" in source
    assert "RPL values must come from separate 2026/27 Transfermarkt squad data" in source
    assert "rpl_value_updates" not in source
    assert "baseline_market_value_source='Transfermarkt'" not in source


def test_catalog_squad_flags_are_derived_from_actual_source_player_rows():
    source = Path("scripts/import_catalog.py").read_text(encoding="utf-8")
    assert "squad_counts" in source
    assert "has_squad=(s.squad_count>0)" in source
    assert "squad_count=s.squad_count" in source


def test_tournament_type_values_match_the_existing_neon_constraint():
    source = Path("app/main.py").read_text(encoding="utf-8")

    assert "VALUES (%s,%s,%s,'UEFA','domestic_cup',%s,%s,true,%s)" in source
    assert "tournament_type='domestic_cup'" in source
    assert "t.tournament_type='domestic_cup'" in source
    assert 'tournament["tournament_type"] == "domestic_cup"' in source
    assert "tournament_type='cup'" not in source
    assert 'tournament["tournament_type"] == "cup"' not in source
    assert 'tournament.get("tournament_type") or "") == "cup"' not in source


def test_tournament_list_groups_by_all_correlated_outer_columns():
    source = Path("app/main.py").read_text(encoding="utf-8")
    handler = source.split('@app.get("/api/tournaments")', 1)[1].split(
        '@app.get("/api/tournaments/{tournament_id}")', 1
    )[0]

    assert "lower_ct.game_state_id=ct.game_state_id" in handler
    assert "GROUP BY t.id,ct.game_state_id,ct.season" in handler


def test_career_reset_and_simulation_share_the_manager_lock():
    source = Path("app/main.py").read_text(encoding="utf-8")

    helper = source.split("def lock_manager_for_career", 1)[1].split(
        "def require_save", 1
    )[0]
    assert "FROM managers WHERE id=%s FOR UPDATE" in helper

    create_save = source.split('@app.post("/api/saves")', 1)[1].split(
        '@app.post("/api/saves/restart")', 1
    )[0]
    reset_save = source.split('@app.post("/api/saves/restart")', 1)[1].split(
        '@app.get("/api/dashboard")', 1
    )[0]
    advance = source.split('@app.post("/api/game/advance")', 1)[1].split(
        '@app.post("/api/game/advance-to-date")', 1
    )[0]
    advance_to_date = source.split('@app.post("/api/game/advance-to-date")', 1)[1].split(
        '@app.get("/api/season/awards")', 1
    )[0]

    for route in (create_save, reset_save):
        assert 'lock_manager_for_career(conn, str(manager["id"]))' in route
    for route in (advance, advance_to_date):
        assert 'lock_manager_for_simulation(conn, str(manager["id"]))' in route
    assert advance.index("lock_manager_for_simulation") < advance.index("require_save")
    assert advance_to_date.index("lock_manager_for_simulation") < advance_to_date.index("require_save")
