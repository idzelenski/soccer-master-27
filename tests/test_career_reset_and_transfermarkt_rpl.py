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


def test_transfermarkt_import_updates_rpl_values_and_reconciles_real_squad_counts():
    source = Path("scripts/import_catalog.py").read_text(encoding="utf-8")
    assert "rpl_value_updates" in source
    assert "baseline_market_value_source='Transfermarkt'" in source
    assert "transfermarkt_player_id" in source
    assert "WHERE p.league_code='RUS-L1'" in source
    assert "squad_counts" in source
    assert "has_squad=(s.squad_count>0)" in source
