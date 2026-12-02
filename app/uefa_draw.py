from __future__ import annotations

import random
from collections.abc import Sequence


def build_uefa_pot_draw(
    pots: Sequence[Sequence[str]], seed: int,
) -> list[list[tuple[str, str]]]:
    """Build an eight-round, 36-club draw: two opponents from each of four pots."""
    if len(pots) != 4 or any(len(pot) != 9 for pot in pots):
        raise ValueError("UEFA draw requires exactly four pots of nine clubs")
    flattened = [str(club_id) for pot in pots for club_id in pot]
    if any(not club_id for club_id in flattened) or len(set(flattened)) != 36:
        raise ValueError("UEFA pots must contain 36 unique, non-empty club ids")

    rng = random.Random(int(seed))
    seeded_pots = [list(map(str, pot)) for pot in pots]
    for pot in seeded_pots:
        rng.shuffle(pot)

    rounds: list[list[tuple[str, str]]] = [[] for _ in range(8)]

    # Three dates supply each club with two intra-pot fixtures. The bye in
    # each date is filled by one of the two paired-pot fixtures (0-1, 2-3).
    for pot in seeded_pots:
        for home_index, away_index in ((0, 1), (2, 3), (4, 5), (6, 7)):
            rounds[0].append((pot[home_index], pot[away_index]))
        for home_index, away_index in ((1, 2), (3, 4), (5, 6), (7, 8)):
            rounds[1].append((pot[home_index], pot[away_index]))
        rounds[2].append((pot[8], pot[0]))

    for lower_pot, upper_pot in ((0, 1), (2, 3)):
        rounds[0].append((seeded_pots[lower_pot][8], seeded_pots[upper_pot][8]))
        rounds[1].append((seeded_pots[lower_pot][0], seeded_pots[upper_pot][0]))
        for index in range(1, 8):
            rounds[2].append((seeded_pots[lower_pot][index], seeded_pots[upper_pot][index]))

    external_pairings = (
        (3, ((0, 2), (1, 3)), 0, False),
        (4, ((0, 2), (1, 3)), 1, True),
        (5, ((0, 3), (1, 2)), 0, False),
        (6, ((0, 3), (1, 2)), 1, True),
        (7, ((0, 1), (2, 3)), 2, True),
    )
    for round_index, pairings, offset, upper_hosts in external_pairings:
        for lower_pot, upper_pot in pairings:
            for index in range(9):
                lower_id = seeded_pots[lower_pot][index]
                upper_id = seeded_pots[upper_pot][(index + offset) % 9]
                home_id, away_id = (upper_id, lower_id) if upper_hosts else (lower_id, upper_id)
                rounds[round_index].append((home_id, away_id))

    appearances: dict[str, list[int]] = {club_id: [] for club_id in flattened}
    opponents: dict[str, list[str]] = {club_id: [] for club_id in flattened}
    home_counts = {club_id: 0 for club_id in flattened}
    home_by_pot = {club_id: [0, 0, 0, 0] for club_id in flattened}
    away_by_pot = {club_id: [0, 0, 0, 0] for club_id in flattened}
    pot_by_club = {str(club_id): pot_index for pot_index, pot in enumerate(seeded_pots) for club_id in pot}
    for round_index, games in enumerate(rounds):
        if len(games) != 18:
            raise ValueError(f"UEFA round {round_index + 1} must contain 18 matches")
        for home_id, away_id in games:
            appearances[home_id].append(round_index)
            appearances[away_id].append(round_index)
            opponents[home_id].append(away_id)
            opponents[away_id].append(home_id)
            home_counts[home_id] += 1
            home_by_pot[home_id][pot_by_club[away_id]] += 1
            away_by_pot[away_id][pot_by_club[home_id]] += 1
    for club_id in flattened:
        if len(appearances[club_id]) != 8 or len(set(appearances[club_id])) != 8:
            raise ValueError(f"UEFA club {club_id} does not play exactly once per round")
        if len(opponents[club_id]) != 8 or len(set(opponents[club_id])) != 8:
            raise ValueError(f"UEFA club {club_id} has a duplicate opponent")
        if home_counts[club_id] != 4:
            raise ValueError(f"UEFA club {club_id} must have four home matches")
        if home_by_pot[club_id] != [1, 1, 1, 1] or away_by_pot[club_id] != [1, 1, 1, 1]:
            raise ValueError(f"UEFA club {club_id} must play one home and one away against every pot")
    return rounds
