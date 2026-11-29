from datetime import date

from app.player_baselines import build_baseline_values


def test_transfermarkt_market_value_precedes_sofascore_research(monkeypatch):
    from app import player_baselines

    monkeypatch.setattr(
        player_baselines,
        "get_researched_profile",
        lambda *_: {
            "overall": 70,
            "potential": 78,
            "position": "ST",
            "attributes": {"PAC": 72, "SHO": 73, "PAS": 55, "DRI": 67, "DEF": 30, "PHY": 68},
            "profile_source": "SM27 researched estimate based on FotMob",
            "source_url": "https://www.fotmob.com/",
            "market_value": 900_000,
            "market_value_as_of": date(2026, 11, 1),
            "research": {},
        },
    )
    values = build_baseline_values({
        "source_id": "tm:rpl:test:player",
        "name": "SM27 RPL test player",
        "club_name": "Test RPL Club",
        "country": "Russia",
        "league_name": "Russian Premier League",
        "league_code": "RUS-L1",
        "team_strength": 72,
        "date_of_birth": date(2000, 1, 1),
        "source_position": "ST",
        "market_value_eur": 3_000_000,
        "market_value_as_of": date(2026, 11, 15),
        "source_name": "Transfermarkt",
        "source_url": "https://www.transfermarkt.com/",
        "raw_data": {"rpl_roster_current": True},
    })
    assert values["baseline_market_value"] == 3_000_000
    assert values["baseline_market_value_source"] == "Transfermarkt"
    assert values["baseline_market_value_as_of"] == date(2026, 11, 15)


def test_current_rpl_transfermarkt_position_overrides_different_ea_primary_role():
    values = build_baseline_values({
        "source_id": "tm:rpl:dynamo:rw-player",
        "name": "SM27 RPL EA-linked player",
        "club_name": "Dynamo Moscow",
        "country": "Russia",
        "league_name": "Russian Premier League",
        "league_code": "RUS-L1",
        "team_strength": 72,
        "date_of_birth": date(2002, 1, 1),
        "source_position": "RW",
        "market_value_eur": 2_000_000,
        "market_value_as_of": date(2026, 11, 15),
        "fc27_player_id": 71740,
        "fc27_overall": 68,
        "fc27_potential": None,
        "fc27_position": "RM",
        "fc27_attributes": {"PAC": 80, "SHO": 65, "PAS": 64, "DRI": 73, "DEF": 35, "PHY": 60},
        "raw_data": {"rpl_roster_current": True},
    })
    assert values["baseline_overall"] == 68
    assert values["baseline_position"] == "RW"
    assert values["baseline_profile_source"] == "EA SPORTS FC 27 official ratings database"


def test_transfermarkt_contract_end_is_used_when_published():
    values = build_baseline_values({
        "source_id": "tm:rpl:test:contract",
        "name": "SM27 RPL contract test",
        "club_name": "Test RPL Club",
        "country": "Russia",
        "league_name": "Russian Premier League",
        "league_code": "RUS-L1",
        "team_strength": 60,
        "date_of_birth": date(2000, 1, 1),
        "source_position": "CB",
        "market_value_eur": 1_000_000,
        "market_value_as_of": date(2026, 11, 15),
        "source_name": "Transfermarkt",
        "source_url": "https://www.transfermarkt.com/",
        "raw_data": {
            "rpl_roster_current": True,
            "contract_until": "2028-06-30",
        },
    })
    assert values["baseline_contract_end"] == date(2028, 6, 30)
