from collections import Counter

import pytest

from app.uefa_draw import build_uefa_pot_draw


def _assert_no_country_clashes(rounds, country_by_club):
    for round_games in rounds:
        seen = set()
        for home, away in round_games:
            assert home not in seen and away not in seen
            seen.update((home, away))
            assert country_by_club[home] != country_by_club[away]


def test_conference_league_draw_uses_six_pots_six_rounds_and_three_home_three_away():
    pots = [[f"p{pot}-c{club}" for club in range(6)] for pot in range(6)]
    countries = {
        club_id: f"country-{club_id.rsplit('-', 1)[1]}"
        for pot in pots for club_id in pot
    }

    rounds = build_uefa_pot_draw(pots, 20261202, countries)

    assert len(rounds) == 6
    assert all(len(round_games) == 18 for round_games in rounds)
    appearances = Counter()
    opponents = {club: [] for pot in pots for club in pot}
    home_counts = Counter()
    home_by_pot = {club: Counter() for pot in pots for club in pot}
    away_by_pot = {club: Counter() for pot in pots for club in pot}
    pot_by_club = {club: index for index, pot in enumerate(pots) for club in pot}
    for round_games in rounds:
        for home, away in round_games:
            appearances[home] += 1
            appearances[away] += 1
            opponents[home].append(away)
            opponents[away].append(home)
            home_counts[home] += 1
            home_by_pot[home][pot_by_club[away]] += 1
            away_by_pot[away][pot_by_club[home]] += 1
    for pot in pots:
        for club in pot:
            assert appearances[club] == 6
            assert len(set(opponents[club])) == 6
            assert sorted(pot_by_club[opponent] for opponent in opponents[club]) == list(range(6))
            assert home_counts[club] == 3
            for pair_start in (0, 2, 4):
                assert home_by_pot[club][pair_start] + home_by_pot[club][pair_start+1] == 1
                assert away_by_pot[club][pair_start] + away_by_pot[club][pair_start+1] == 1
    _assert_no_country_clashes(rounds, countries)


def test_europa_and_champions_league_draws_remain_eight_matches_and_country_safe():
    pots = [[f"p{pot}-c{club}" for club in range(9)] for pot in range(4)]
    countries = {
        club_id: f"country-{club_id}"
        for pot in pots for club_id in pot
    }

    rounds = build_uefa_pot_draw(pots, 20261203, countries)

    assert len(rounds) == 8
    assert all(len(round_games) == 18 for round_games in rounds)
    appearances = Counter()
    home_counts = Counter()
    for round_games in rounds:
        for home, away in round_games:
            appearances[home] += 1
            appearances[away] += 1
            home_counts[home] += 1
    for pot in pots:
        for club in pot:
            assert appearances[club] == 8
            assert home_counts[club] == 4
    _assert_no_country_clashes(rounds, countries)



def test_eight_match_draw_handles_realistic_country_distribution():
    country_counts = [
        ("England", 5), ("Spain", 5), ("Germany", 4), ("Italy", 4),
        ("France", 3), ("Norway", 2), ("Turkey", 2), ("Netherlands", 2),
        ("Portugal", 2), ("Greece", 1), ("Belgium", 1), ("Austria", 1),
        ("Azerbaijan", 1), ("Ukraine", 1), ("Czechia", 1), ("Slovakia", 1),
    ]
    country_by_club = {}
    pots = [[] for _ in range(4)]
    index = 0
    for country, count in country_counts:
        for _ in range(count):
            pot_index = index % 4
            club_id = f"realistic-{index}"
            pots[pot_index].append(club_id)
            country_by_club[club_id] = country
            index += 1

    rounds = build_uefa_pot_draw(pots, 20261204, country_by_club)

    assert len(rounds) == 8
    _assert_no_country_clashes(rounds, country_by_club)

def test_conference_league_rejects_wrong_pot_sizes():
    with pytest.raises(ValueError):
        build_uefa_pot_draw([[f"{pot}-{club}" for club in range(12)] for pot in range(3)], 1)
