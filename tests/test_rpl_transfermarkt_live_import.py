from datetime import date
from pathlib import Path

from app.player_baselines import build_baseline_values
from scripts.import_rpl_transfermarkt_live import (
    _as_date,
    _country_name,
    _current_club_id,
    _position_code,
    _calibrate_rpl_model_profile,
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
    assert source.count("'rpl_roster_current',false,'rpl_roster_season','2026/27'::text") == 2
    assert "Transfermarkt — no published value" in source
    assert "transfermarkt_player_id" in source
    assert "UPDATE players" not in source
    assert "DELETE FROM game_states" not in source
    assert "sm27_rpl_transfermarkt_import_state" in migration



def test_rpl_rating_calibration_caps_only_model_profiles():
    model = {
        "baseline_overall": 85,
        "baseline_potential": 94,
        "baseline_attributes": {"PAC": 90, "SHO": 82, "PAS": 78},
        "baseline_profile_source": "SM27 model estimate · no EA FC 27 player match",
        "baseline_model_version": "sm27-full-catalog-baseline-v1",
        "baseline_research": {},
    }
    calibrated = _calibrate_rpl_model_profile(model, None)
    assert calibrated["baseline_overall"] == 80
    assert calibrated["baseline_potential"] == 90
    assert calibrated["baseline_attributes"] == {"PAC": 85, "SHO": 77, "PAS": 73}
    assert "RPL-calibrated ceiling 80" in calibrated["baseline_profile_source"]

    official = {"baseline_overall": 85, "baseline_potential": 94,
                "baseline_attributes": {"PAC": 90},
                "baseline_profile_source": "EA SPORTS FC 27 official ratings database"}
    assert _calibrate_rpl_model_profile(official, 12345)["baseline_overall"] == 85

    researched = {"baseline_overall": 83, "baseline_potential": 88,
                  "baseline_attributes": {"PAC": 86},
                  "baseline_profile_source": "SM27 researched estimate · FotMob"}
    assert _calibrate_rpl_model_profile(researched, None)["baseline_overall"] == 83
