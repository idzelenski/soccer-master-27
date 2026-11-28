from pathlib import Path

from app.catalog_exclusions import (
    HISTORICAL_ROSTER_EXCLUSIONS,
    is_historical_roster_excluded,
)


def test_levante_historical_exclusions_are_complete_and_unique():
    excluded = HISTORICAL_ROSTER_EXCLUSIONS["Q8823"]
    assert len(excluded) == 14
    assert len(set(excluded)) == 14
    assert "Q351473" in excluded
    assert "Q7358599" in excluded


def test_historical_exclusion_is_scoped_to_levante():
    assert is_historical_roster_excluded("Q8823", "Q351473")
    assert not is_historical_roster_excluded("Q8701", "Q351473")
    assert not is_historical_roster_excluded("Q8823", "Q116908746")
    assert not is_historical_roster_excluded(None, "Q351473")
    assert not is_historical_roster_excluded("Q8823", None)


def test_roster_endpoints_and_match_engine_ignore_quarantined_players():
    source = Path("app/main.py").read_text(encoding="utf-8")
    assert source.count("COALESCE(p.original_data->>'roster_excluded','false') <> 'true'") >= 4
    assert "COALESCE(p2.original_data->>'roster_excluded','false') <> 'true'" in source
    assert "COALESCE(original_data->>'roster_excluded','false') <> 'true'" in source


def test_levante_quarantine_migration_preserves_player_rows():
    migration = Path("sql/011_levante_roster_source_cleanup.sql").read_text(encoding="utf-8")
    assert "UPDATE players p" in migration
    assert "'roster_excluded', true" in migration
    assert "DELETE FROM players" not in migration.upper()
    assert "roster_exclusion_source" in migration


def test_jorge_domínguez_position_correction_keeps_rating_modelled():
    migration = Path("sql/012_jorge_dominguez_position_correction.sql").read_text(encoding="utf-8")
    assert "baseline_position = 'CB'" in migration
    assert "position = 'CB'" in migration
    assert "'fc27_exact_match_found', false" in migration
    assert "'rating_is_official', false" in migration


def test_izei_secondary_positions_are_not_invented():
    migration = Path("sql/011_levante_roster_source_cleanup.sql").read_text(encoding="utf-8")
    assert "secondary_positions = ARRAY[]::text[]" in migration
    assert "ARRAY['LM','ST']" not in migration
