undefined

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
    assert "name:4b0e79e0dac39ceefb52" in migration
