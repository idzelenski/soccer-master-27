from pathlib import Path


def test_fede_valverde_short_name_matches_official_ea_name():
    from scripts.import_fc27_ratings import choose_match, match_candidates

    record = {
        "ea_player_id": 239053,
        "display_name": "Federico Valverde",
        "name_key": "federicovalverde",
        "first_name": "Federico",
        "last_name": "Valverde",
        "nationality_code": "URY",
        "club_name": "Real Madrid",
        "position": "CM",
        "overall": 87,
    }
    matched = choose_match("Fede Valverde", "Uruguay", "Real Madrid CF", "MF", match_candidates([record]))
    assert matched is not None
    assert matched["ea_player_id"] == 239053
    assert matched["overall"] == 87


def test_new_careers_read_frozen_baseline_catalog_and_cache_initial_values():
    source = Path("app/main.py").read_text(encoding="utf-8")
    create_save = source.split('@app.post("/api/saves")', 1)[1].split(
        '@app.post("/api/saves/restart")', 1
    )[0]
    assert "FROM sm27_player_baseline_catalog b" in create_save
    assert "FROM world_player_catalog wp" not in create_save
    assert "baseline_overall=coalesce(baseline_overall,%s)" in create_save
    assert "baseline_market_value=coalesce(baseline_market_value,%s)" in create_save
    assert "baseline_attributes=coalesce(baseline_attributes,%s)" in create_save


def test_baseline_migration_preserves_fede_valverde_official_starting_data():
    migration = Path("sql/006_player_baseline_catalog.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS sm27_player_baseline_catalog" in migration
    assert "source_id='Q19509544'" in migration
    assert "baseline_overall=87" in migration
    assert "baseline_potential=90" in migration
    assert "baseline_market_value=120000000" in migration


def test_jose_gimenez_short_name_matches_the_exact_ea_catalog_record():
    from scripts.import_fc27_ratings import choose_match, match_candidates

    record = {
        "ea_player_id": 216460,
        "display_name": "José María Giménez",
        "name_key": "josemariagimenez",
        "first_name": "José María",
        "last_name": "Giménez",
        "nationality_code": "URY",
        "club_name": "Atlético de Madrid",
        "position": "CB",
        "overall": 82,
    }
    matched = choose_match(
        "José Giménez", "Uruguay", "Deportivo de La Coruña", "DF",
        match_candidates([record]),
    )
    assert matched is not None
    assert matched["ea_player_id"] == 216460
    assert matched["overall"] == 82


def test_fc27_career_reconciliation_has_verified_profiles_and_preserves_manual_rows():
    migration = Path("sql/007_fc27_career_mode_reconciliation.sql").read_text(encoding="utf-8")
    expected = {
        "Q127452": ("82", "86"),
        "Q16972254": ("79", "81"),
        "Q644989": ("75", "80"),
        "Q13634114": ("82", "85"),
        "name:f27dfdcb96eb0bfb5288": ("67", "82"),
        "Q139073564": ("69", "78"),
        "Q116213056": ("72", "77"),
        "Q15221199": ("74", "79"),
        "Q116908746": ("72", "80"),
    }
    for source_id, (overall, potential) in expected.items():
        assert source_id in migration
        assert overall in migration and potential in migration
    assert "AND b.baseline_model_version='sm27-fc27-attribute-regression-2026-11-v1'" in migration
    assert "world_player_catalog SET fc27_player_id=216460" in migration
    assert "baseline_attributes=COALESCE(b.baseline_attributes,'{}'::jsonb) || v.attributes" in migration
    assert "Nathan" in migration or "Nathan Saliba" in migration


def test_six_additional_fc27_career_profiles_are_reconciled_without_overwriting_other_baselines():
    migration = Path("sql/008_fc27_career_additional_profiles.sql").read_text(encoding="utf-8")
    expected = {
        "Q113154245": ("74", "77"),
        "Q103838851": ("72", "77"),
        "Q127868977": ("61", "77"),
        "Q141175719": ("66", "76"),
        "name:4b0e79e0dac39ceefb52": ("68", "81"),
        "name:7bd4a18521dd951f15ea": ("68", "81"),
    }
    for source_id, (overall, potential) in expected.items():
        assert source_id in migration
        assert overall in migration and potential in migration
    assert "AND b.baseline_model_version IN (" in migration
    assert "sm27-fc27-attribute-regression-2026-11-v1" in migration
    assert "sm27-fc27-gk-regression-2026-11-v1" in migration
    assert "attributes_are_modelled" in migration
    assert "baseline_attributes=COALESCE(b.baseline_attributes,'{}'::jsonb) || v.attributes" in migration
    assert "name:4b0e79e0dac39ceefb52" in migration


def test_valverde_frozen_baseline_contains_the_complete_fc27_detailed_attribute_profile():
    migration = Path("sql/009_valverde_detailed_baseline_attributes.sql").read_text(encoding="utf-8")
    assert "source_id='Q19509544'" in migration
    assert "fc27_player_id=239053" in migration
    assert "baseline_overall=87" in migration
    assert "baseline_potential=90" in migration
    assert "attributes_count',40" in migration
    assert "baseline_attributes=" in migration
    assert "LakshmiKanth11/EA_FC_ANALYSIS" in migration


def test_asier_hierro_fifacm_baseline_uses_verified_team_listing():
    migration = Path("sql/010_fifacm_asier_morante_profiles.sql").read_text(encoding="utf-8")
    assert "source_id='Q123738735'" in migration
    assert "baseline_overall=60" in migration
    assert "baseline_potential=74" in migration
    assert "baseline_position='ST'" in migration
    assert "baseline_weekly_wage=4600" in migration


def test_jose_antonio_morante_fifacm_profile_has_source_attributes():
    migration = Path("sql/010_fifacm_asier_morante_profiles.sql").read_text(encoding="utf-8")
    assert "source_id='Q138993965'" in migration
    assert "baseline_overall=66" in migration
    assert "baseline_potential=83" in migration
    assert "baseline_position='LW'" in migration
    assert "baseline_weekly_wage=6400" in migration
    assert "attributes_are_modelled',true" in migration
