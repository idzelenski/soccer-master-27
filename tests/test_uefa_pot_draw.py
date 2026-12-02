from collections import Counter

import pytest

from app.uefa_draw import build_uefa_pot_draw


def test_uefa_four_pot_draw_has_eight_matches_per_club_and_four_home_away():
    pots = [[f"p{pot}-club{index}" for index in range(9)] for pot in range(4)]
    rounds = build_uefa_pot_draw(pots, seed=2701)

    assert len(rounds) == 8
    assert all(len(round_games) == 18 for round_games in rounds)

    club_to_pot = {club: pot_index for pot_index, pot in enumerate(pots) for club in pot}
    for round_games in rounds:
        appearances = [club for game in round_games for club in game]
        assert len(appearances) == 36
        assert len(set(appearances)) == 36

    for pot in pots:
        for club in pot:
            matches = [(home, away) for round_games in rounds for home, away in round_games if club in (home, away)]
            assert len(matches) == 8
            assert len({away if home == club else home for home, away in matches}) == 8
            opponents_by_pot = Counter(
                club_to_pot[away if home == club else home] for home, away in matches
            )
            assert opponents_by_pot == Counter({0: 2, 1: 2, 2: 2, 3: 2})
            assert sum(home == club for home, _ in matches) == 4
            assert sum(away == club for _, away in matches) == 4
            home_by_pot = Counter(club_to_pot[away] for home, away in matches if home == club)
            away_by_pot = Counter(club_to_pot[home] for home, away in matches if away == club)
            assert home_by_pot == Counter({0: 1, 1: 1, 2: 1, 3: 1})
            assert away_by_pot == Counter({0: 1, 1: 1, 2: 1, 3: 1})


def test_uefa_four_pot_draw_is_deterministic_and_rejects_invalid_pots():
    pots = [[f"team-{pot}-{index}" for index in range(9)] for pot in range(4)]
    assert build_uefa_pot_draw(pots, 42) == build_uefa_pot_draw(pots, 42)
    with pytest.raises(ValueError):
        build_uefa_pot_draw(pots[:3], 42)
    with pytest.raises(ValueError):
        build_uefa_pot_draw([pots[0], pots[1], pots[2], pots[0]], 42)


def test_all_three_uefa_competitions_use_eight_matches_per_club():
    from pathlib import Path
    source=(Path(__file__).resolve().parents[1]/"app"/"main.py").read_text(encoding="utf-8")
    competitions=source.split("UEFA_COMPETITIONS = (",1)[1].split(")",1)[0]
    assert competitions.count(", 8)") == 3
    assert ", 6)" not in competitions
