from datetime import date
from pathlib import Path

from app.player_baselines import build_baseline_values


def test_transfermarkt_squad_age_is_used_if_dob_is_missing():
    values = build_baseline_values({
        "source_id": "tm:rpl:akron:age-fixture",
        "name": "SM27 RPL test player",
        "club_name": "Akron Togliatti",
        "country": "Russia",
        "league_name": "Russian Premier League",
        "league_code": "RUS-L1",
        "team_strength": 65,
        "date_of_birth": None,
        "source_position": "MF",
        "market_value_eur": 800_000,
        "market_value_as_of": date(2026, 11, 15),
        "source_url": "https://www.transfermarkt.com/akron-togliatti/kader/verein/71985/saison_id/2026",
        "raw_data": {"transfermarkt_age": 31, "transfermarkt_age_reference_date": "2026-11-15"},
    })
    assert values["baseline_age"] == 31
    assert values["baseline_market_value"] == 800_000
    assert values["baseline_market_value_source"] == "Transfermarkt"


def test_rpl_reconciliation_migration_is_dated_and_career_safe():
    migration = Path("sql/016_rpl_transfermarkt_2026_11_reconciliation.sql").read_text(encoding="utf-8")
    assert "tm:rpl:" in migration
    assert "2026-11-15" in migration
    assert "INSERT INTO sm27_player_baseline_catalog" in migration
    assert "UPDATE sm27_player_baseline_catalog" in migration
    assert "DELETE FROM game_states" not in migration
    assert "DELETE FROM players" not in migration
