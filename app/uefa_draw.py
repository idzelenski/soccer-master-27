from __future__ import annotations

import random
from collections.abc import Mapping, Sequence


def _country(country_by_club: Mapping[str, str] | None, club_id: str) -> str:
    return str((country_by_club or {}).get(str(club_id)) or "")


def _different_country(a: str, b: str, country_by_club: Mapping[str, str] | None) -> bool:
    ca, cb = _country(country_by_club, a), _country(country_by_club, b)
    return not ca or not cb or ca != cb


def _perfect_cross_matching(
    left: Sequence[str], right: Sequence[str], country_by_club: Mapping[str, str] | None,
    rng: random.Random,
) -> list[tuple[str, str]] | None:
    """Find a country-safe one-to-one matching between two six/nine-club pots."""
    candidates = {
        str(club): [str(other) for other in right if _different_country(str(club), str(other), country_by_club)]
        for club in left
    }
    order = sorted((str(club) for club in left), key=lambda club: len(candidates[club]))
    for values in candidates.values():
        rng.shuffle(values)
    assigned: dict[str, str] = {}

    def place(index: int, used: set[str]) -> bool:
        if index >= len(order):
            return True
        club = order[index]
        for opponent in candidates[club]:
            if opponent in used:
                continue
            assigned[club] = opponent
            if place(index + 1, used | {opponent}):
                return True
            assigned.pop(club, None)
        return False

    if not place(0, set()):
        return None
    return [(club, assigned[club]) for club in left]


def _intra_pot_pairs(
    pot: Sequence[str], country_by_club: Mapping[str, str] | None, rng: random.Random,
) -> list[tuple[str, str]] | None:
    clubs = list(map(str, pot))
    rng.shuffle(clubs)
    pairs: list[tuple[str, str]] = []

    def pair_remaining(remaining: list[str]) -> bool:
        if not remaining:
            return True
        first = remaining[0]
        options = remaining[1:]
        rng.shuffle(options)
        for other in options:
            if not _different_country(first, other, country_by_club):
                continue
            pairs.append((first, other))
            rest = [club for club in remaining[1:] if club != other]
            if pair_remaining(rest):
                return True
            pairs.pop()
        return False

    return pairs if pair_remaining(clubs) else None


def _orient_six_pot_matches(
    games: list[tuple[str, str, int]], pot_by_club: Mapping[str, int],
    rng: random.Random,
) -> list[tuple[str, str]] | None:
    """Orient matches so every club hosts exactly one game in each paired-pot group."""
    clubs = sorted(pot_by_club)
    club_index = {club: index for index, club in enumerate(clubs)}
    game_count = len(games)
    group_count = len(clubs) * 3
    source, game_start, group_start = 0, 1, 1 + game_count
    sink = group_start + group_count
    graph: list[list[list[int]]] = [[] for _ in range(sink + 1)]

    def add_edge(a: int, b: int, cap: int) -> list[int]:
        forward = [b, len(graph[b]), cap]
        backward = [a, len(graph[a]), 0]
        graph[a].append(forward)
        graph[b].append(backward)
        return forward

    choices: list[tuple[list[int], list[int]] | None] = [None] * game_count
    game_order = list(range(game_count))
    rng.shuffle(game_order)
    for index in game_order:
        add_edge(source, game_start + index, 1)
        a, b, _ = games[index]
        a_group = club_index[a] * 3 + pot_by_club[b] // 2
        b_group = club_index[b] * 3 + pot_by_club[a] // 2
        options = [(a_group, b_group), (b_group, a_group)]
        rng.shuffle(options)
        edge_a = add_edge(game_start + index, group_start + options[0][0], 1)
        edge_b = add_edge(game_start + index, group_start + options[1][0], 1)
        choices[index] = (edge_a, edge_b)
    for group_index in range(group_count):
        add_edge(group_start + group_index, sink, 1)

    flow = 0
    while flow < game_count:
        parent: list[tuple[int, int] | None] = [None] * len(graph)
        queue = [source]
        for node in queue:
            if node == sink:
                break
            for edge_index, edge in enumerate(graph[node]):
                if edge[2] > 0 and parent[edge[0]] is None and edge[0] != source:
                    parent[edge[0]] = (node, edge_index)
                    queue.append(edge[0])
        if parent[sink] is None:
            return None
        node = sink
        while node != source:
            previous, edge_index = parent[node]
            edge = graph[previous][edge_index]
            edge[2] -= 1
            graph[node][edge[1]][2] += 1
            node = previous
        flow += 1

    oriented: list[tuple[str, str] | None] = [None] * game_count
    for index, (a, b, _) in enumerate(games):
        selected = choices[index]
        if selected is None:
            return None
        first, second = selected
        if first[2] == 0:
            home = a if first[0] == group_start + club_index[a] * 3 + pot_by_club[b] // 2 else b
        elif second[2] == 0:
            home = a if second[0] == group_start + club_index[a] * 3 + pot_by_club[b] // 2 else b
        else:
            return None
        away = b if home == a else a
        oriented[index] = (home, away)
    return [game for game in oriented if game is not None]


def _build_six_pot_draw(
    pots: Sequence[Sequence[str]], seed: int, country_by_club: Mapping[str, str] | None,
) -> list[list[tuple[str, str]]]:
    flattened = [str(club) for pot in pots for club in pot]
    rng = random.Random(int(seed))
    seeded_pots = [list(map(str, pot)) for pot in pots]
    for pot in seeded_pots:
        rng.shuffle(pot)

    # Each club meets every other pot once. A circle schedule pairs the six pots
    # exactly once over five rounds; the sixth round is an intra-pot round.
    pot_order = list(range(6))
    pot_pair_rounds: list[list[tuple[int, int]]] = []
    for _ in range(5):
        pot_pair_rounds.append([(pot_order[i], pot_order[-1-i]) for i in range(3)])
        pot_order = [pot_order[0], pot_order[-1], *pot_order[1:-1]]

    for attempt in range(300):
        attempt_rng = random.Random(int(seed) + attempt * 7919)
        cross_rounds: list[list[tuple[str, str, int]]] = [[] for _ in range(5)]
        for round_index, pot_pairs in enumerate(pot_pair_rounds):
            for left_index, right_index in pot_pairs:
                matched = _perfect_cross_matching(
                    seeded_pots[left_index], seeded_pots[right_index], country_by_club, attempt_rng
                )
                if matched is None:
                    break
                cross_rounds[round_index].extend((a, b, round_index) for a, b in matched)
            else:
                continue
            break
        else:
            intra_pairs: list[tuple[str, str, int]] = []
            valid = True
            for pot in seeded_pots:
                pairs = _intra_pot_pairs(pot, country_by_club, attempt_rng)
                if pairs is None:
                    valid = False
                    break
                intra_pairs.extend((first, second, 5) for first, second in pairs)
            if not valid:
                continue
            pot_by_club = {
                club: pot_index
                for pot_index, pot in enumerate(seeded_pots)
                for club in pot
            }
            flat_games = [game for round_games in cross_rounds for game in round_games] + intra_pairs
            oriented = _orient_six_pot_matches(flat_games, pot_by_club, attempt_rng)
            if oriented is None:
                continue
            oriented_by_pair = {frozenset((a, b)): (a, b) for a, b in oriented}
            rounds: list[list[tuple[str, str]]] = []
            for round_games in cross_rounds:
                rounds.append([
                    oriented_by_pair[frozenset((a, b))] for a, b, _ in round_games
                ])
            rounds.append([
                oriented_by_pair[frozenset((a, b))] for a, b, _ in intra_pairs
            ])
            _validate_draw(rounds, seeded_pots, 6, country_by_club)
            return rounds
    raise ValueError("Не удалось составить жеребьёвку Лиги конференций без клубов из одной страны")


def _build_four_pot_draw_from_order(seeded_pots: Sequence[Sequence[str]]) -> list[list[tuple[str, str]]]:
    rounds: list[list[tuple[str, str]]] = [[] for _ in range(8)]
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
    return rounds


def _build_four_pot_draw_unchecked(
    pots: Sequence[Sequence[str]], seed: int,
) -> list[list[tuple[str, str]]]:
    rng = random.Random(int(seed))
    seeded_pots = [list(map(str, pot)) for pot in pots]
    for pot in seeded_pots:
        rng.shuffle(pot)
    return _build_four_pot_draw_from_order(seeded_pots)


def _country_clashes(
    rounds: Sequence[Sequence[tuple[str, str]]], country_by_club: Mapping[str, str] | None,
) -> int:
    if not country_by_club:
        return 0
    return sum(
        1 for games in rounds for home, away in games
        if _country(country_by_club, home)
        and _country(country_by_club, home) == _country(country_by_club, away)
    )


def _build_country_safe_four_pot_draw(
    pots: Sequence[Sequence[str]], seed: int, country_by_club: Mapping[str, str],
) -> list[list[tuple[str, str]]] | None:
    rng = random.Random(int(seed))
    best_score = 10**9
    best_rounds = None
    # Simulated annealing repairs country clashes by swapping seeded clubs only
    # inside their own pots; all UEFA pot and home/away constraints stay intact.
    for restart in range(18):
        ordered = [list(map(str, pot)) for pot in pots]
        for pot in ordered:
            rng.shuffle(pot)
        rounds = _build_four_pot_draw_from_order(ordered)
        score = _country_clashes(rounds, country_by_club)
        if score < best_score:
            best_score, best_rounds = score, rounds
        if score == 0:
            return rounds
        steps = 5000
        for step in range(steps):
            pot_index = rng.randrange(4)
            left, right = rng.sample(range(9), 2)
            ordered[pot_index][left], ordered[pot_index][right] = (
                ordered[pot_index][right], ordered[pot_index][left]
            )
            candidate = _build_four_pot_draw_from_order(ordered)
            candidate_score = _country_clashes(candidate, country_by_club)
            if candidate_score <= score:
                accept = True
            else:
                temperature = max(0.08, 1.25 * (1 - step / steps))
                accept = rng.random() < __import__("math").exp((score-candidate_score)/temperature)
            if accept:
                rounds, score = candidate, candidate_score
                if score < best_score:
                    best_score, best_rounds = score, rounds
                if score == 0:
                    return rounds
            else:
                ordered[pot_index][left], ordered[pot_index][right] = (
                    ordered[pot_index][right], ordered[pot_index][left]
                )
    return best_rounds if best_score == 0 else None


def _validate_draw(
    rounds: Sequence[Sequence[tuple[str, str]]], pots: Sequence[Sequence[str]],
    expected_matches: int, country_by_club: Mapping[str, str] | None,
) -> None:
    pot_by_club = {str(club): index for index, pot in enumerate(pots) for club in pot}
    all_clubs = list(pot_by_club)
    appearances = {club: 0 for club in all_clubs}
    opponents = {club: [] for club in all_clubs}
    home_counts = {club: 0 for club in all_clubs}
    home_by_pot = {club: [0] * len(pots) for club in all_clubs}
    away_by_pot = {club: [0] * len(pots) for club in all_clubs}
    for round_index, games in enumerate(rounds):
        if len(games) != 18:
            raise ValueError(f"UEFA round {round_index + 1} must contain 18 matches")
        seen: set[str] = set()
        for home, away in games:
            if home in seen or away in seen:
                raise ValueError(f"UEFA round {round_index + 1} schedules a club twice")
            seen.update((home, away))
            if not _different_country(home, away, country_by_club):
                raise ValueError(f"UEFA draw contains a same-country fixture: {home} vs {away}")
            appearances[home] += 1
            appearances[away] += 1
            opponents[home].append(away)
            opponents[away].append(home)
            home_counts[home] += 1
            home_by_pot[home][pot_by_club[away]] += 1
            away_by_pot[away][pot_by_club[home]] += 1
    for club in all_clubs:
        if appearances[club] != expected_matches or len(set(opponents[club])) != expected_matches:
            raise ValueError(f"UEFA club {club} has an invalid match/opponent count")
        if home_counts[club] != expected_matches // 2:
            raise ValueError(f"UEFA club {club} has an invalid home-match count")
        if expected_matches == 6:
            if [home_by_pot[club][i] + away_by_pot[club][i] for i in range(6)] != [1] * 6:
                raise ValueError(f"UEFA club {club} must face one opponent from every pot")
            for pair_start in (0, 2, 4):
                if home_by_pot[club][pair_start] + home_by_pot[club][pair_start+1] != 1:
                    raise ValueError(f"UEFA club {club} must host one match in each paired-pot group")
                if away_by_pot[club][pair_start] + away_by_pot[club][pair_start+1] != 1:
                    raise ValueError(f"UEFA club {club} must play away once in each paired-pot group")
        elif home_by_pot[club] != [1] * 4 or away_by_pot[club] != [1] * 4:
            raise ValueError(f"UEFA club {club} must play one home and one away against every pot")


def build_uefa_pot_draw(
    pots: Sequence[Sequence[str]], seed: int,
    country_by_club: Mapping[str, str] | None = None,
) -> list[list[tuple[str, str]]]:
    """Build UEFA Swiss league-phase fixtures while avoiding same-country pairings."""
    flattened = [str(club) for pot in pots for club in pot]
    if any(not club for club in flattened) or len(set(flattened)) != 36:
        raise ValueError("UEFA pots must contain 36 unique, non-empty club ids")
    if len(pots) == 6 and all(len(pot) == 6 for pot in pots):
        return _build_six_pot_draw(pots, seed, country_by_club)
    if len(pots) != 4 or any(len(pot) != 9 for pot in pots):
        raise ValueError("UEFA draw requires four pots of nine or six pots of six clubs")
    if country_by_club:
        rounds = _build_country_safe_four_pot_draw(pots, seed, country_by_club)
        if rounds is not None:
            _validate_draw(rounds, pots, 8, country_by_club)
            return rounds
        raise ValueError("Не удалось составить жеребьёвку еврокубка без клубов из одной страны")
    rounds = _build_four_pot_draw_unchecked(pots, seed)
    _validate_draw(rounds, pots, 8, None)
    return rounds
