from datetime import date
from pathlib import Path

from app.player_baselines import build_baseline_values
from scripts.import_rpl_transfermarkt_live import (
    _as_date,
    _country_name,
    _current_club_id,
    _position_code,
)


def test_transfermarkt_api_profile_fields_are_parsed_without_guessing():
    player = {
        "lifeDates": {"age": 26, "dateOfBirth": "2000-07-21"},
        "nationalityDetails": {"nationalities": {"nationalityId": 125, "secondNationalityId": 0}},
        "attributes": {
            "positionGroup": "FORWARD",
            "position": {"id": 14, "name": "Centre-Forward", "shortName": "CF"},
            "contractUntil": "2034-06-30",
        },
        "clubAssignments": [{"type": "current", "clubId": "3725"}],
    }
    assert _as_date(player["lifeDates"]["dateOfBirth"]) == date(2000, 7, 21)
    assert _country_name(player, {"125": "Norway"}) == "Norway"
    assert _position_code(player, {}) == "CF"
    assert _current_club_id(player) == "3725"


def test_live_transfermarkt_value_overrides_model_but_does_not_claim_official_rating():
    values = build_baseline_values({
        "source_id": "tm:rpl:live-test",
        "name": "SM27 RPL live import test",
        "club_name": "Baltika Kaliningrad",
        "country": "Russia",
        "league_name": "Russian Premier League",
        "league_code": "RUS-L1",
        "team_strength": 65,
        "date_of_birth": date(2005, 1, 1),
        "source_position": "CM",
        "market_value_eur": 1_500_000,
        "market_value_as_of": date(2026, 11, 15),
        "source_url": "https://www.transfermarkt.com/",
        "raw_data": {"transfermarkt_age": 21},
    })
    assert values["baseline_market_value"] == 1_500_000
    assert values["baseline_market_value_source"] == "Transfermarkt"
    assert values["baseline_profile_source"].startswith("SM27 model estimate")


def test_live_transfermarkt_import_is_catalog_only_and_validates_all_rpl_clubs():
    source = Path("scripts/import_rpl_transfermarkt_live.py").read_text(encoding="utf-8")
    migration = Path("sql/017_rpl_live_transfermarkt_import.sql").read_text(encoding="utf-8")
    assert "MIN_TOTAL_PLAYERS = 350" in source
    assert "MIN_CLUB_PLAYERS = 18" in source
    assert "marketValueDetails" in source
    assert "transfermarkt_player_id" in source
    assert "UPDATE players" not in source
    assert "DELETE FROM game_states" not in source
    assert "sm27_rpl_transfermarkt_import_state" in migration


def test_jsonb_roster_season_parameters_are_explicitly_typed():
    from pathlib import Path

    source = Path("scripts/import_rpl_transfermarkt_live.py").read_text(encoding="utf-8")
    import re
    assert len(re.findall(r"rpl_roster_season'\\s*,\\s*%s::text", source)) == 2
    assert not re.search(r"rpl_roster_season'\\s*,\\s*%s(?!::text)", source)


def test_failed_rpl_import_is_retried_after_the_type_fix():
    from pathlib import Path

    migration = Path("sql/018_rpl_transfermarkt_retry_2026_11.sql").read_text(encoding="utf-8")
    assert "status='failed'" in migration
    assert "attempted_at=now()-interval '31 minutes'" in migration
    assert "status<>'succeeded'" in migration
