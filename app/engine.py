from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta, timezone
from typing import Any


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def morale_overall_modifier(morale: float | int | None) -> int:
    """Slow dynamic-OVR adjustment from morale only; match fitness is separate."""
    try:
        value = 70.0 if morale is None else float(morale)
    except (TypeError, ValueError):
        value = 70.0
    return int(round(clamp((clamp(value, 0, 100) - 70) * 0.05, -3, 2)))


def player_match_fitness_modifier(player: dict[str, Any]) -> int:
    """A small match-only penalty; sharpness/fatigue never reduce a player's base OVR."""
    try:
        sharpness = 85.0 if player.get("sharpness") is None else float(player["sharpness"])
    except (TypeError, ValueError):
        sharpness = 85.0
    try:
        fatigue = 0.0 if player.get("fatigue") is None else float(player["fatigue"])
    except (TypeError, ValueError):
        fatigue = 0.0
    penalty = (clamp(sharpness, 0, 100) - 85) * 0.02 - clamp(fatigue, 0, 100) * 0.015
    return int(round(clamp(penalty, -2, 0)))




def dynamic_overall_modifier(player: dict[str, Any]) -> int:
    """Temporary Dynamic OVR from form, morale and match fitness."""
    try:
        form = 50.0 if player.get("form") is None else float(player["form"])
    except (TypeError, ValueError):
        form = 50.0
    form_modifier = int(round(clamp((clamp(form, 0, 100) - 50) * 0.04, -2, 2)))
    morale_modifier = morale_overall_modifier(player.get("morale"))
    fitness_modifier = player_match_fitness_modifier(player)
    total_modifier = form_modifier + morale_modifier + fitness_modifier
    recent_minutes = player.get("recent_minutes")
    recent_rating = player.get("recent_average_rating")
    if recent_minutes is not None and int(recent_minutes or 0) < 90:
        try:
            recent_rating_value = None if recent_rating is None else float(recent_rating)
        except (TypeError, ValueError):
            recent_rating_value = None
        if recent_rating_value is None or recent_rating_value >= 6.4:
            total_modifier = max(total_modifier, -4)
    return int(clamp(total_modifier, -5, 6))


POSITION_OVR_WEIGHTS: dict[str, dict[str, float]] = {
    "GK": {"DIV": 0.22, "HAN": 0.16, "KIC": 0.06, "REF": 0.24, "SPE": 0.06, "POS": 0.16, "GKP": 0.10},
    "CB": {"PAC": 0.06, "SHO": 0.03, "PAS": 0.08, "DRI": 0.05, "DEF": 0.43, "PHY": 0.35},
    "RB": {"PAC": 0.17, "SHO": 0.05, "PAS": 0.13, "DRI": 0.14, "DEF": 0.29, "PHY": 0.22},
    "LB": {"PAC": 0.17, "SHO": 0.05, "PAS": 0.13, "DRI": 0.14, "DEF": 0.29, "PHY": 0.22},
    "RWB": {"PAC": 0.20, "SHO": 0.05, "PAS": 0.14, "DRI": 0.16, "DEF": 0.25, "PHY": 0.20},
    "LWB": {"PAC": 0.20, "SHO": 0.05, "PAS": 0.14, "DRI": 0.16, "DEF": 0.25, "PHY": 0.20},
    "CDM": {"PAC": 0.08, "SHO": 0.07, "PAS": 0.18, "DRI": 0.14, "DEF": 0.30, "PHY": 0.23},
    "CM": {"PAC": 0.10, "SHO": 0.12, "PAS": 0.23, "DRI": 0.18, "DEF": 0.17, "PHY": 0.20},
    "CAM": {"PAC": 0.14, "SHO": 0.18, "PAS": 0.22, "DRI": 0.23, "DEF": 0.07, "PHY": 0.16},
    "RM": {"PAC": 0.22, "SHO": 0.18, "PAS": 0.15, "DRI": 0.22, "DEF": 0.06, "PHY": 0.17},
    "LM": {"PAC": 0.22, "SHO": 0.18, "PAS": 0.15, "DRI": 0.22, "DEF": 0.06, "PHY": 0.17},
    "RW": {"PAC": 0.22, "SHO": 0.18, "PAS": 0.15, "DRI": 0.22, "DEF": 0.06, "PHY": 0.17},
    "LW": {"PAC": 0.22, "SHO": 0.18, "PAS": 0.15, "DRI": 0.22, "DEF": 0.06, "PHY": 0.17},
    "ST": {"PAC": 0.18, "SHO": 0.30, "PAS": 0.10, "DRI": 0.18, "DEF": 0.06, "PHY": 0.18},
    "CF": {"PAC": 0.16, "SHO": 0.25, "PAS": 0.18, "DRI": 0.18, "DEF": 0.06, "PHY": 0.17},
}

MATCH_ATTRIBUTE_WEIGHTS: dict[str, tuple[str, ...]] = {
    "GK": ("REA", "DIV", "REF", "HAN", "POS", "KIC", "GKP"),
    "CB": ("AWR", "INT", "AGR", "STR", "JMP", "HEA", "STA"),
    "RB": ("AWR", "INT", "CRS", "ACC", "SPR", "STA", "BAL"),
    "LB": ("AWR", "INT", "CRS", "ACC", "SPR", "STA", "BAL"),
    "RWB": ("AWR", "INT", "CRS", "ACC", "SPR", "STA", "BAL"),
    "LWB": ("AWR", "INT", "CRS", "ACC", "SPR", "STA", "BAL"),
    "CDM": ("AWR", "INT", "AGR", "COM", "LP", "SP", "STA", "STR"),
    "CM": ("VIS", "COM", "AWR", "LP", "SP", "STA", "BAL", "REA"),
    "CAM": ("VIS", "COM", "BC", "DRB", "AGI", "CRV", "FIN"),
    "RM": ("ACC", "SPR", "CRS", "VIS", "DRB", "AGI", "STA"),
    "LM": ("ACC", "SPR", "CRS", "VIS", "DRB", "AGI", "STA"),
    "RW": ("ACC", "SPR", "CRS", "VIS", "DRB", "AGI", "FIN"),
    "LW": ("ACC", "SPR", "CRS", "VIS", "DRB", "AGI", "FIN"),
    "ST": ("FIN", "POS", "HEA", "STR", "JMP", "COM", "VOL"),
    "CF": ("FIN", "POS", "VIS", "BC", "DRB", "COM", "HEA"),
}


def overall_from_attribute_delta(
    position: str,
    baseline_overall: int,
    baseline_attributes: dict[str, Any] | None,
    current_attributes: dict[str, Any] | None,
) -> int:
    """Derive base OVR from positional attribute changes; POT is never a ceiling."""
    baseline = {str(key).upper(): value for key, value in (baseline_attributes or {}).items()}
    current = {str(key).upper(): value for key, value in (current_attributes or {}).items()}
    weights = POSITION_OVR_WEIGHTS.get((position or "CM").upper(), POSITION_OVR_WEIGHTS["CM"])
    weighted_delta = 0.0
    total_weight = 0.0
    for key, weight in weights.items():
        if key not in baseline or key not in current:
            continue
        try:
            delta = float(current[key]) - float(baseline[key])
        except (TypeError, ValueError):
            continue
        weighted_delta += delta * weight
        total_weight += weight
    if total_weight <= 0:
        return int(clamp(int(baseline_overall), 40, 100))
    average_delta = weighted_delta / total_weight
    rounded_delta = math.floor(average_delta + 0.5) if average_delta >= 0 else math.ceil(average_delta - 0.5)
    return int(clamp(int(baseline_overall) + rounded_delta, 40, 100))


def apply_match_attribute_progress(
    position: str,
    attributes: dict[str, Any] | None,
    stats: dict[str, Any],
    *,
    growth_multiplier: float = 1.0,
    random_factor: float = 0.0,
) -> dict[str, float]:
    """Apply small, immediate, position-aware skill changes after one match."""
    updated: dict[str, float] = {}
    for key, value in (attributes or {}).items():
        try:
            updated[str(key).upper()] = float(clamp(float(value), 1, 99))
        except (TypeError, ValueError):
            continue
    try:
        minutes = max(0, min(90, int(stats.get("minutes_played") or 0)))
        rating = float(stats.get("rating") if stats.get("rating") is not None else 6.5)
    except (TypeError, ValueError):
        return updated
    if minutes <= 0 or not updated:
        return updated

    role = (position or "CM").upper()
    role_weights = POSITION_OVR_WEIGHTS.get(role, POSITION_OVR_WEIGHTS["CM"])
    minutes_factor = minutes / 90.0
    growth = clamp(float(growth_multiplier), 0.45, 1.40)
    random_adjustment = clamp(float(random_factor), -0.025, 0.025)
    # A small training-by-playing component exists even in an average-rated match;
    # exceptional displays accelerate growth and weak displays can cause regression.
    performance = clamp(0.008 + (rating - 6.5) * 0.055 + random_adjustment, -0.12, 0.13)
    performance *= minutes_factor * growth

    additions: dict[str, float] = {}

    def add(key: str, amount: float) -> None:
        code = str(key).upper()
        if code in updated and amount:
            additions[code] = additions.get(code, 0.0) + float(amount)

    for key, weight in role_weights.items():
        add(key, performance * (0.50 + weight * 1.35))

    for key in MATCH_ATTRIBUTE_WEIGHTS.get(role, MATCH_ATTRIBUTE_WEIGHTS["CM"]):
        add(key, performance * 0.46)

    goals = max(0, int(stats.get("goals") or 0))
    assists = max(0, int(stats.get("assists") or 0))
    shots = max(0, int(stats.get("shots") or 0))
    shots_on_target = max(0, int(stats.get("shots_on_target") or 0))
    passes = max(0, int(stats.get("passes") or 0))
    accurate_passes = max(0, int(stats.get("accurate_passes") or 0))
    tackles = max(0, int(stats.get("tackles") or 0))
    interceptions = max(0, int(stats.get("interceptions") or 0))
    key_passes = max(0, int(stats.get("key_passes") or 0))
    saves = max(0, int(stats.get("saves") or 0))
    yellow_cards = max(0, int(stats.get("yellow_cards") or 0))
    red_cards = max(0, int(stats.get("red_cards") or 0))
    clean_sheet = bool(stats.get("clean_sheet"))
    is_mvp = bool(stats.get("is_mvp"))

    add("SHO", goals * 0.14 + shots_on_target * 0.025 + shots * 0.008)
    add("FIN", goals * 0.20 + shots_on_target * 0.025)
    add("POS", goals * 0.07)
    add("HEA", goals * 0.06 if role in {"CB", "ST", "CF"} else 0)
    add("PAS", assists * 0.10 + key_passes * 0.018)
    add("VIS", assists * 0.18 + key_passes * 0.03)
    add("CRS", assists * 0.05 + key_passes * 0.012)
    if passes >= 5 and accurate_passes / max(1, passes) >= 0.90:
        add("PAS", 0.05)
        add("LP", 0.035)
        add("SP", 0.035)
    add("DEF", tackles * 0.018 + interceptions * 0.022)
    add("INT", tackles * 0.012 + interceptions * 0.04)
    add("AWR", interceptions * 0.018)
    add("REF", saves * 0.04)
    add("DIV", saves * 0.025)
    add("REA", saves * 0.025)
    if clean_sheet and role == "GK":
        add("REF", 0.08)
        add("DIV", 0.06)
        add("POS", 0.035)
    elif clean_sheet and role in {"CB", "RB", "LB", "RWB", "LWB"}:
        add("DEF", 0.06)
        add("INT", 0.04)
        add("AWR", 0.025)
    add("AGR", -(yellow_cards * 0.04 + red_cards * 0.18))
    add("DEF", -red_cards * 0.08)
    if is_mvp:
        add("COM", 0.045)
        add("AWR", 0.025)

    for key, amount in additions.items():
        updated[key] = round(clamp(updated[key] + amount, 1, 99), 4)
    return updated


def calculate_team_hype_percentage(wins: int, draws: int) -> float:
    """Team results affect market attention only, capped at a small premium."""
    premium = max(0, int(wins)) * 0.003 + max(0, int(draws)) * 0.001
    return round(clamp(premium, 0.0, 0.02), 4)


def player_market_performance_multiplier(
    average_rating: float | None,
    goals: int = 0,
    assists: int = 0,
    saves: int = 0,
    clean_sheets: int = 0,
) -> float:
    """Individual recent form and production create a restrained value adjustment."""
    rating_delta = 0.0 if average_rating is None else clamp((float(average_rating) - 6.5) * 0.008, -0.02, 0.02)
    production = (
        max(0, int(goals)) * 0.0010
        + max(0, int(assists)) * 0.0007
        + max(0, int(saves)) * 0.00012
        + max(0, int(clean_sheets)) * 0.0005
    )
    return round(clamp(1.0 + rating_delta + min(0.025, production), 0.97, 1.05), 5)


def calculate_season_development(
    *,
    overall: int,
    potential: int,
    age: int,
    minutes_played: int,
    team_matches: int,
    average_rating: float | None,
    form: int | float = 50,
    morale: int | float = 70,
    growth_progress: int | float = 0,
) -> tuple[int, float]:
    """Return bounded permanent OVR change and the fractional progress carried forward."""
    current = int(clamp(float(overall), 40, 100))
    years = max(16, min(45, int(age or 24)))
    matches = max(0, int(team_matches or 0))
    minutes = max(0, int(minutes_played or 0))
    minutes_ratio = clamp(minutes / max(90, matches * 90), 0, 1) if matches else 0.0

    if years <= 18:
        age_factor = 2.2
    elif years <= 21:
        age_factor = 1.7
    elif years <= 23:
        age_factor = 1.1
    elif years <= 26:
        age_factor = 0.4
    elif years <= 29:
        age_factor = -0.2
    elif years <= 31:
        age_factor = -0.55
    elif years <= 33:
        age_factor = -0.85
    else:
        age_factor = -1.2

    if minutes_ratio >= 0.75:
        playing_factor = 1.6
    elif minutes_ratio >= 0.55:
        playing_factor = 1.2
    elif minutes_ratio >= 0.35:
        playing_factor = 0.7
    elif minutes_ratio >= 0.15:
        playing_factor = 0.1
    else:
        playing_factor = -0.7

    if average_rating is None:
        performance_factor = 0.0 if minutes_ratio >= 0.15 else -0.3
    else:
        rating = float(average_rating)
        if rating >= 7.5:
            performance_factor = 1.4
        elif rating >= 7.2:
            performance_factor = 1.0
        elif rating >= 6.9:
            performance_factor = 0.6
        elif rating >= 6.6:
            performance_factor = 0.2
        elif rating >= 6.3:
            performance_factor = -0.2
        elif rating >= 6.0:
            performance_factor = -0.6
        else:
            performance_factor = -0.65

    potential_gap = int(potential or current) - current
    if years <= 23:
        potential_factor = min(1.0, max(-0.4, potential_gap * 0.06))
    elif years <= 26:
        potential_factor = min(0.4, max(-0.2, potential_gap * 0.03))
    else:
        potential_factor = 0.0

    try:
        form_value = 50.0 if form is None else float(form)
    except (TypeError, ValueError):
        form_value = 50.0
    try:
        morale_value = 70.0 if morale is None else float(morale)
    except (TypeError, ValueError):
        morale_value = 70.0
    try:
        stored_progress = 0.0 if growth_progress is None else float(growth_progress)
    except (TypeError, ValueError):
        stored_progress = 0.0

    form_factor = clamp((clamp(form_value, 0, 100) - 50) * 0.012, -0.6, 0.6)
    morale_factor = clamp((clamp(morale_value, 0, 100) - 70) * 0.008, -0.56, 0.24)
    bench_only = minutes_ratio < 0.05 and average_rating is None
    minimum_delta = -2 if bench_only else -4
    accumulated = clamp(
        age_factor + playing_factor + performance_factor + potential_factor
        + form_factor + morale_factor + stored_progress, minimum_delta, 8
    )
    # A young regular starter who performs well must be able to gain base OVR;
    # POT remains a forecast, not a hard ceiling.
    if (
        average_rating is not None
        and minutes_ratio >= 0.45
        and years <= 28
        and float(average_rating) >= 6.7
        and potential_gap > 0
    ):
        accumulated = max(accumulated, 1.05 + min(0.75, potential_gap * 0.025))
    elif (
        average_rating is not None
        and minutes_ratio >= 0.70
        and years <= 30
        and float(average_rating) >= 7.25
    ):
        accumulated = max(accumulated, 1.05)
    delta = math.trunc(accumulated)
    remainder = round(accumulated - delta, 3)
    bounded_delta = int(clamp(current + delta, 40, 100)) - current
    if bounded_delta != delta:
        remainder = 0.0
    return bounded_delta, remainder


def develop_attributes_for_season(
    position: str,
    attributes: dict[str, Any] | None,
    overall_delta: int,
    season: str,
) -> dict[str, int]:
    """Move role-relevant attributes with permanent OVR development."""
    updated: dict[str, int] = {}
    for key, value in (attributes or {}).items():
        try:
            updated[str(key).upper()] = int(clamp(float(value), 1, 99))
        except (TypeError, ValueError):
            continue
    if not overall_delta or not updated:
        return updated

    priorities = {
        "GK": ("REF", "DIV", "POS", "HAN", "SPE", "KIC"),
        "CB": ("DEF", "PHY", "PAC", "PAS", "DRI", "SHO"),
        "RB": ("PAC", "DEF", "PHY", "DRI", "PAS", "SHO"),
        "LB": ("PAC", "DEF", "PHY", "DRI", "PAS", "SHO"),
        "RWB": ("PAC", "DEF", "DRI", "PHY", "PAS", "SHO"),
        "LWB": ("PAC", "DEF", "DRI", "PHY", "PAS", "SHO"),
        "CDM": ("DEF", "PAS", "PHY", "PAC", "DRI", "SHO"),
        "CM": ("PAS", "DRI", "PHY", "DEF", "PAC", "SHO"),
        "CAM": ("PAS", "DRI", "SHO", "PAC", "PHY", "DEF"),
        "RM": ("PAC", "DRI", "PAS", "SHO", "PHY", "DEF"),
        "LM": ("PAC", "DRI", "PAS", "SHO", "PHY", "DEF"),
        "RW": ("PAC", "DRI", "SHO", "PAS", "PHY", "DEF"),
        "LW": ("PAC", "DRI", "SHO", "PAS", "PHY", "DEF"),
        "ST": ("SHO", "PAC", "PHY", "DRI", "PAS", "DEF"),
        "CF": ("SHO", "DRI", "PAS", "PAC", "PHY", "DEF"),
    }
    available = [key for key in priorities.get((position or "CM").upper(), priorities["CM"]) if key in updated]
    if not available:
        available = sorted(updated)
    try:
        year = int(str(season)[:4])
    except (TypeError, ValueError):
        year = 0
    cursor = year % len(available)
    direction = 1 if overall_delta > 0 else -1
    for _ in range(abs(int(overall_delta))):
        for offset in range(len(available)):
            index = (cursor + offset) % len(available)
            key = available[index]
            value = updated[key]
            if (direction > 0 and value < 99) or (direction < 0 and value > 1):
                updated[key] = value + direction
                cursor = (index + 1) % len(available)
                break
    return updated


def poisson(lam: float, rng: random.Random) -> int:
    """Knuth's Poisson sampler; lambdas are deliberately kept small for football scores."""
    lam = clamp(lam, 0.05, 5.0)
    limit = math.exp(-lam)
    product = 1.0
    count = 0
    while product > limit:
        count += 1
        product *= rng.random()
    return count - 1


def expected_goals(
    home_reputation: float,
    away_reputation: float,
    home_overall: float = 60,
    away_overall: float = 60,
    home_advantage: float = 0.16,
) -> tuple[float, float]:
    # Club reputation carries the season-long strength baseline; line-up OVR still matters,
    # but must not erase a meaningful gap between elite and lower-tier clubs.
    # The selected XI drives most match outcomes; reputation is a background factor.
    home_strength = (home_reputation * 0.20 + home_overall * 0.80) / 100
    away_strength = (away_reputation * 0.20 + away_overall * 0.80) / 100
    difference = clamp(home_strength - away_strength, -0.55, 0.55)
    home_xg = clamp(1.42 * math.exp(difference * 3.6) + home_advantage, 0.18, 3.6)
    away_xg = clamp(1.18 * math.exp(-difference * 3.6), 0.12, 3.1)
    return round(home_xg, 2), round(away_xg, 2)


def simulate_score(
    home_reputation: float,
    away_reputation: float,
    home_overall: float = 60,
    away_overall: float = 60,
    seed: int | None = None,
) -> dict[str, Any]:
    rng = random.Random(seed)
    home_xg, away_xg = expected_goals(
        home_reputation, away_reputation, home_overall, away_overall
    )
    home_score = poisson(home_xg, rng)
    away_score = poisson(away_xg, rng)
    combined_gap = (home_reputation - away_reputation) * 0.20 + (home_overall - away_overall) * 0.80
    possession_base = 50 + combined_gap * 0.20
    possession_home = int(round(clamp(possession_base + rng.uniform(-6, 6), 35, 65)))
    shots_home = max(home_score, int(round(home_xg * 3.4 + rng.uniform(2, 5))))
    shots_away = max(away_score, int(round(away_xg * 3.4 + rng.uniform(2, 5))))
    return {
        "home_score": home_score,
        "away_score": away_score,
        "home_xg": home_xg,
        "away_xg": away_xg,
        "home_possession": possession_home,
        "away_possession": 100 - possession_home,
        "home_shots": shots_home,
        "away_shots": shots_away,
        "home_shots_on_target": min(shots_home, home_score + rng.randint(1, 3)),
        "away_shots_on_target": min(shots_away, away_score + rng.randint(1, 3)),
    }


def round_robin(team_ids: list[str]) -> list[list[tuple[str, str]]]:
    """Return a double round-robin schedule; first match of each pair is one leg."""
    teams = list(team_ids)
    if len(teams) < 2:
        return []
    if len(teams) % 2:
        teams.append(None)  # type: ignore[arg-type]
    size = len(teams)
    first_leg: list[list[tuple[str, str]]] = []
    rotating = teams[:]
    for round_no in range(size - 1):
        games: list[tuple[str, str]] = []
        for index in range(size // 2):
            left, right = rotating[index], rotating[size - 1 - index]
            if left is None or right is None:
                continue
            home, away = (left, right) if (round_no + index) % 2 == 0 else (right, left)
            games.append((home, away))
        first_leg.append(games)
        rotating = [rotating[0], rotating[-1], *rotating[1:-1]]
    second_leg = [[(away, home) for home, away in games] for games in first_leg]
    return first_leg + second_leg


def schedule_dates(start: date, rounds: int, interval_days: int = 7) -> list[date]:
    return [start + timedelta(days=interval_days * index) for index in range(rounds)]


def overall_from_market_value(
    value_eur: int, age: int | None, reputation: int, seed: int = 0
) -> int:
    """Fallback rating estimate for players without an FC 27 database match."""
    age = age or 24
    rng = random.Random(seed)
    age_component = (
        5 if age <= 21 else
        3 if age <= 24 else
        0 if age <= 29 else
        -min(12, (age - 29) * 0.75)
    )
    if value_eur > 0:
        # One market-value decade changes OVR by 15 points, not 40–50.
        score = 60 + 15 * math.log10(max(value_eur, 25_000) / 1_000_000)
        score += age_component + rng.randint(-1, 1)
    else:
        score = 42 + reputation * 0.29 + age_component + rng.randint(-3, 3)
    return int(round(clamp(score, 40, 90)))


def potential_from_overall(overall: int, age: int | None, seed: int) -> int:
    rng = random.Random(seed)
    age = age or 24
    upside = rng.randint(1, 10) if age <= 21 else rng.randint(0, 6) if age <= 24 else rng.randint(0, 2)
    return int(clamp(overall + upside, overall, 96))

def estimate_transfer_value(
    overall: int,
    potential: int,
    age: int,
    league: str = "",
    country: str = "",
    attributes: dict[str, Any] | None = None,
) -> int:
    """Estimate a player's market value in euros from age, league, OVR and role traits."""
    ovr = clamp(float(overall), 40, 100)
    pot = clamp(float(potential), ovr, 100)
    years = max(16, min(43, int(age or 24)))
    league_key = (league or "").casefold()
    country_key = (country or "").casefold()

    if "premier league" in league_key and ("england" in country_key or "royaume" in country_key or "united kingdom" in country_key):
        league_factor = 1.40
    elif "la liga" in league_key or "laliga" in league_key:
        league_factor = 1.23
    elif "bundesliga" in league_key:
        league_factor = 1.20
    elif "serie a" in league_key:
        league_factor = 1.16
    elif "ligue 1" in league_key:
        league_factor = 1.12
    elif "russian premier" in league_key or "российская премьер" in league_key:
        league_factor = 0.78
    elif "saudi" in league_key or "pro league" in league_key:
        league_factor = 0.92
    elif "championship" in league_key or "segunda" in league_key or "2. bundesliga" in league_key:
        league_factor = 0.72
    else:
        league_factor = 0.86

    if years <= 19:
        age_factor = 1.58
    elif years <= 21:
        age_factor = 1.45
    elif years <= 23:
        age_factor = 1.28
    elif years <= 25:
        age_factor = 1.12
    elif years <= 29:
        age_factor = 1.0
    elif years == 30:
        age_factor = 0.88
    elif years == 31:
        age_factor = 0.76
    elif years == 32:
        age_factor = 0.64
    elif years == 33:
        age_factor = 0.52
    elif years <= 35:
        age_factor = 0.40
    else:
        age_factor = 0.28

    traits = attributes or {}
    keeper = any(str(key).upper() in {"DIV", "HAN", "REF", "POS"} for key in traits)
    relevant = ("DIV", "HAN", "REF", "POS", "KIC", "SPE") if keeper else (
        "PAC", "SHO", "PAS", "DRI", "DEF", "PHY"
    )
    values = []
    for key in relevant:
        try:
            value = float(traits.get(key, ovr))
            if math.isfinite(value):
                values.append(clamp(value, 1, 99))
        except (TypeError, ValueError):
            continue
    trait_average = sum(values) / len(values) if values else ovr
    trait_factor = clamp(0.78 + trait_average / 280, 0.82, 1.16)
    potential_factor = 1.0 + max(0.0, pot - ovr) * (0.018 if years >= 27 else 0.026)
    base = 25_000 * math.exp((ovr - 45) * 0.16)
    value = clamp(base * league_factor * age_factor * trait_factor * potential_factor, 10_000, 200_000_000)
    return int(round(value / 10_000) * 10_000)


INJURY_CATALOG: tuple[dict[str, Any], ...] = (
    {"key": "muscle_tightness", "name": "Мышечное перенапряжение", "min_days": 3, "max_days": 8},
    {"key": "hamstring_strain", "name": "Растяжение задней поверхности бедра", "min_days": 10, "max_days": 35},
    {"key": "hamstring_tear", "name": "Надрыв задней поверхности бедра", "min_days": 35, "max_days": 75},
    {"key": "calf_strain", "name": "Растяжение икроножной мышцы", "min_days": 7, "max_days": 28},
    {"key": "calf_tear", "name": "Надрыв икроножной мышцы", "min_days": 28, "max_days": 60},
    {"key": "quad_strain", "name": "Растяжение квадрицепса", "min_days": 10, "max_days": 35},
    {"key": "groin_strain", "name": "Растяжение паховых мышц", "min_days": 10, "max_days": 40},
    {"key": "hip_flexor_strain", "name": "Травма сгибателя бедра", "min_days": 14, "max_days": 42},
    {"key": "adductor_tear", "name": "Надрыв приводящей мышцы", "min_days": 28, "max_days": 70},
    {"key": "ankle_sprain", "name": "Растяжение голеностопа", "min_days": 7, "max_days": 28},
    {"key": "ankle_ligament", "name": "Повреждение связок голеностопа", "min_days": 35, "max_days": 90},
    {"key": "foot_bruise", "name": "Ушиб стопы", "min_days": 3, "max_days": 12},
    {"key": "metatarsal_fracture", "name": "Перелом плюсневой кости", "min_days": 42, "max_days": 90},
    {"key": "toe_fracture", "name": "Перелом пальца ноги", "min_days": 18, "max_days": 42},
    {"key": "achilles_tendinitis", "name": "Воспаление ахиллова сухожилия", "min_days": 14, "max_days": 45},
    {"key": "achilles_rupture", "name": "Разрыв ахиллова сухожилия", "min_days": 180, "max_days": 300},
    {"key": "knee_bruise", "name": "Ушиб колена", "min_days": 3, "max_days": 14},
    {"key": "knee_sprain", "name": "Растяжение связок колена", "min_days": 14, "max_days": 45},
    {"key": "mcl_injury", "name": "Повреждение медиальной связки колена", "min_days": 28, "max_days": 75},
    {"key": "lcl_injury", "name": "Повреждение боковой связки колена", "min_days": 21, "max_days": 60},
    {"key": "acl_tear", "name": "Разрыв крестообразной связки колена", "min_days": 180, "max_days": 270},
    {"key": "meniscus_tear", "name": "Повреждение мениска", "min_days": 35, "max_days": 120},
    {"key": "patellar_tendinitis", "name": "Воспаление связки надколенника", "min_days": 14, "max_days": 45},
    {"key": "knee_cartilage", "name": "Повреждение хряща колена", "min_days": 60, "max_days": 150},
    {"key": "shoulder_dislocation", "name": "Вывих плеча", "min_days": 28, "max_days": 70},
    {"key": "shoulder_sprain", "name": "Растяжение связок плеча", "min_days": 10, "max_days": 35},
    {"key": "collarbone_fracture", "name": "Перелом ключицы", "min_days": 45, "max_days": 100},
    {"key": "wrist_fracture", "name": "Перелом запястья", "min_days": 35, "max_days": 80},
    {"key": "finger_fracture", "name": "Перелом пальца руки", "min_days": 14, "max_days": 35},
    {"key": "rib_contusion", "name": "Ушиб рёбер", "min_days": 7, "max_days": 28},
    {"key": "rib_fracture", "name": "Перелом ребра", "min_days": 28, "max_days": 70},
    {"key": "concussion", "name": "Сотрясение мозга", "min_days": 14, "max_days": 35},
    {"key": "facial_fracture", "name": "Перелом лицевой кости", "min_days": 28, "max_days": 70},
    {"key": "nose_fracture", "name": "Перелом носа", "min_days": 7, "max_days": 25},
    {"key": "lower_back_pain", "name": "Боль в пояснице", "min_days": 5, "max_days": 21},
    {"key": "back_spasm", "name": "Спазм мышц спины", "min_days": 7, "max_days": 28},
    {"key": "stress_fracture", "name": "Стрессовый перелом", "min_days": 45, "max_days": 120},
    {"key": "plantar_fasciitis", "name": "Плантарный фасциит", "min_days": 14, "max_days": 55},
    {"key": "ankle_fracture", "name": "Перелом лодыжки", "min_days": 75, "max_days": 150},
    {"key": "dislocated_finger", "name": "Вывих пальца", "min_days": 5, "max_days": 18},
)


def _dates_between(start: date, end: date, weekday: int) -> list[date]:
    first = start + timedelta(days=(weekday - start.weekday()) % 7)
    result: list[date] = []
    current = first
    while current <= end:
        result.append(current)
        current += timedelta(days=7)
    return result


def _evenly_spaced(values: list[date], amount: int) -> list[date]:
    if amount <= 0 or not values:
        return []
    if len(values) <= amount:
        return values[:]
    if amount == 1:
        return [values[len(values) // 2]]
    indexes = [round(index * (len(values) - 1) / (amount - 1)) for index in range(amount)]
    return [values[index] for index in indexes]


def _window_dates(
    start: date,
    end: date,
    weekdays: tuple[int, ...] = (5,),
    blocked: set[date] | None = None,
) -> list[date]:
    blocked_dates = blocked or set()
    days: list[date] = []
    current = start
    while current <= end:
        if current.weekday() in weekdays and current not in blocked_dates:
            days.append(current)
        current += timedelta(days=1)
    return days


def _spaced_round_dates(
    candidate_dates: list[date],
    round_count: int,
    min_gap_days: int = 3,
) -> list[date]:
    """Choose evenly distributed rounds while guaranteeing recovery days."""
    candidates = sorted(set(candidate_dates))
    if round_count <= 0:
        return []
    if len(candidates) < round_count:
        return []

    targets = _evenly_spaced(candidates, round_count)
    size = len(candidates)
    costs: list[list[int | None]] = [[None] * round_count for _ in range(size)]
    parents: list[list[int]] = [[-1] * round_count for _ in range(size)]
    for index, candidate in enumerate(candidates):
        costs[index][0] = (candidate - targets[0]).days ** 2

    for round_index in range(1, round_count):
        target = targets[round_index]
        for index, candidate in enumerate(candidates):
            best_cost = None
            best_parent = -1
            for previous_index in range(index):
                previous_cost = costs[previous_index][round_index - 1]
                if previous_cost is None:
                    continue
                if (candidate - candidates[previous_index]).days < min_gap_days:
                    continue
                cost = previous_cost + (candidate - target).days ** 2
                if best_cost is None or cost < best_cost:
                    best_cost = cost
                    best_parent = previous_index
            costs[index][round_index] = best_cost
            parents[index][round_index] = best_parent

    final_candidates = [
        (costs[index][round_count - 1], index)
        for index in range(size)
        if costs[index][round_count - 1] is not None
    ]
    if not final_candidates:
        span_days = (candidates[-1] - candidates[0]).days
        if span_days >= min_gap_days * (round_count - 1):
            full_calendar = [
                candidates[0] + timedelta(days=offset)
                for offset in range(span_days + 1)
            ]
            return _evenly_spaced(full_calendar, round_count)
        return []
    _, current = min(final_candidates)
    selected = [candidates[current]]
    for round_index in range(round_count - 1, 0, -1):
        current = parents[current][round_index]
        if current < 0:
            return []
        selected.append(candidates[current])
    selected.reverse()
    return selected


def _combine_round_dates(
    weekend_dates: list[date],
    midweek_dates: list[date],
    round_count: int,
) -> list[date]:
    if round_count <= 0:
        return []
    candidates = sorted(set(weekend_dates + midweek_dates))
    selected = _spaced_round_dates(candidates, round_count, min_gap_days=3)
    if len(selected) == round_count:
        return selected
    return _evenly_spaced(candidates, round_count)

def league_schedule_dates(
    tournament_name: str,
    country: str,
    season_start_year: int,
    round_count: int,
) -> list[date]:
    """League-specific calendar; reserve most midweeks for domestic cups and UEFA."""
    name = (tournament_name or "").casefold()
    nation = (country or "").casefold()
    year = int(season_start_year)
    if round_count <= 0:
        return []

    # Russia: 15 rounds before the winter break, 15 after it.
    if "russian premier" in name or "рпл" in name or "российская премьер" in name or nation in {"russia", "россия"}:
        first = _dates_between(date(year, 7, 25), date(year, 12, 6), 5)
        second = _dates_between(date(year + 1, 2, 27), date(year + 1, 5, 29), 5)
        second += [date(year + 1, 3, 17), date(year + 1, 4, 14)]
        first_rounds = round_count // 2
        second_rounds = round_count - first_rounds
        return _spaced_round_dates(first, first_rounds) + _spaced_round_dates(sorted(set(second)), second_rounds)

    # Premier League: 33 weekend rounds plus five designated midweek rounds.
    if "premier league" in name and ("england" in nation or "royaume" in nation or "kingdom" in nation):
        start, end = date(year, 8, 22), date(year + 1, 5, 29)
        blocked = {
            date(year, 12, 26), date(year + 1, 1, 2),
            date(year, 9, 5), date(year, 10, 10), date(year, 11, 14), date(year + 1, 3, 20),
        }
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [
            date(year, 9, 16), date(year, 10, 28), date(year, 12, 2),
            date(year + 1, 1, 27), date(year + 1, 4, 21),
        ]
        return _combine_round_dates(weekends, midweeks, round_count)

    # German Bundesliga: 2026/27 begins Aug 28; winter pause Dec 18-Jan 8.
    if "bundesliga" in name and "2." not in name and "zweite" not in name:
        start, end = date(year, 8, 29), date(year + 1, 5, 22)
        blocked = {date(year, 12, 26), date(year + 1, 1, 2)}
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [date(year, 10, 28), date(year + 1, 3, 3)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "2. bundesliga" in name:
        start, end = date(year, 8, 8), date(year + 1, 5, 16)
        blocked = {
            date(year, 12, 26), date(year + 1, 1, 2), date(year + 1, 1, 9),
        }
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [date(year, 10, 21), date(year + 1, 2, 24)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "la liga" in name or "laliga" in name:
        start, end = date(year, 8, 16), date(year + 1, 5, 30)
        blocked = {
            date(year, 12, 20), date(year, 12, 27), date(year + 1, 1, 3),
            date(year, 9, 6), date(year, 10, 11), date(year, 11, 15), date(year + 1, 3, 28),
        }
        weekends = _window_dates(start, end, (6,), blocked)
        weekends.append(date(year + 1, 5, 29))
        midweeks = [date(year, 9, 16), date(year + 1, 4, 22)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "serie a" in name or "serie b" in name:
        start, end = date(year, 8, 22), date(year + 1, 5, 30)
        blocked = {date(year, 12, 26), date(year + 1, 1, 2)}
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [date(year, 10, 28), date(year + 1, 3, 3)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "ligue 1" in name or "ligue 2" in name:
        start, end = date(year, 8, 15), date(year + 1, 5, 22)
        blocked = {date(year, 12, 26), date(year + 1, 1, 2)}
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [date(year, 10, 21), date(year + 1, 2, 24)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "eredivisie" in name:
        start, end = date(year, 8, 8), date(year + 1, 5, 16)
        blocked = {date(year, 12, 26), date(year + 1, 1, 2), date(year + 1, 1, 9)}
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [date(year, 10, 28), date(year + 1, 3, 10)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "primeira liga" in name:
        start, end = date(year, 8, 8), date(year + 1, 5, 16)
        blocked = {date(year, 12, 26), date(year + 1, 1, 2)}
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [date(year, 11, 4), date(year + 1, 2, 10)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "süper lig" in name or "super lig" in name:
        start, end = date(year, 8, 15), date(year + 1, 5, 23)
        blocked = {date(year, 12, 26), date(year + 1, 1, 2), date(year + 1, 1, 9)}
        weekends = _window_dates(start, end, (5,), blocked)
        midweeks = [date(year, 10, 28), date(year + 1, 3, 17)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "efl championship" in name or "championship" in name:
        start, end = date(year, 8, 8), date(year + 1, 5, 8)
        weekends = _window_dates(start, end, (5,))
        midweeks = [
            date(year, 9, 16), date(year, 10, 21), date(year, 12, 9),
            date(year + 1, 1, 20), date(year + 1, 2, 24),
            date(year + 1, 3, 24), date(year + 1, 4, 21),
        ]
        return _combine_round_dates(weekends, midweeks, round_count)

    # MLS is a calendar-year competition with an explicit FIFA World Cup pause.
    if "major league soccer" in name or name == "mls":
        pre_break = _window_dates(date(year, 2, 21), date(year, 5, 23), (5,))
        post_break = _window_dates(date(year, 7, 18), date(year, 11, 7), (5,))
        weekends = pre_break + post_break
        midweeks = [date(year, 3, 11), date(year, 4, 22), date(year, 9, 16)]
        return _combine_round_dates(weekends, midweeks, round_count)

    # Brazilian Série A runs through the calendar year and finishes in early December.
    if "campeonato brasileiro" in name or "série a" in name or "serie a" in name and "ital" not in nation:
        start, end = date(year, 1, 31), date(year, 12, 2)
        weekends = _window_dates(start, end, (5,))
        midweeks = [
            date(year, 2, 11), date(year, 3, 11), date(year, 4, 8), date(year, 5, 13),
            date(year, 8, 12), date(year, 9, 16), date(year, 10, 14), date(year, 12, 2),
        ]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "argentine primera" in name:
        start, end = date(year, 2, 1), date(year, 12, 6)
        weekends = _window_dates(start, end, (5, 6))
        available_midweeks = _window_dates(date(year, 3, 11), date(year, 11, 25), (2,))
        midweek_count = min(14, max(0, round_count - 30))
        weekend_count = round_count - midweek_count
        selected_weekends = _spaced_round_dates(weekends, weekend_count)
        safe_midweeks = [
            day for day in available_midweeks
            if all(abs((day - weekend).days) >= 3 for weekend in selected_weekends)
        ]
        selected_midweeks = _spaced_round_dates(safe_midweeks, midweek_count)
        if len(selected_weekends) == weekend_count and len(selected_midweeks) == midweek_count:
            return sorted(selected_weekends + selected_midweeks)
        return _spaced_round_dates(weekends + available_midweeks, round_count)

    if "norway" in nation or "norwegian" in name or "eliteserien" in name:
        start, end = date(year, 3, 15), date(year, 11, 15)
        weekends = _window_dates(start, end, (6,))
        midweeks = [date(year, 5, 20), date(year, 7, 1), date(year, 8, 12)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "sweden" in nation or "allsvenskan" in name:
        start, end = date(year, 4, 5), date(year, 11, 29)
        weekends = _window_dates(start, end, (6,))
        midweeks = [date(year, 5, 20), date(year, 7, 1)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "finland" in nation or "finland top" in name:
        start, end = date(year, 4, 4), date(year, 10, 31)
        weekends = _window_dates(start, end, (5,))
        midweeks = [date(year, 6, 10), date(year, 7, 22)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "saudi" in name or "arabie" in nation or "saudi arabia" in nation:
        start, end = date(year, 8, 14), date(year + 1, 5, 28)
        fridays = _window_dates(
            start, end, (4,),
            {
                date(year, 12, 18), date(year, 12, 25),
                date(year + 1, 1, 1), date(year + 1, 1, 8),
                date(year + 1, 2, 12), date(year + 1, 2, 19), date(year + 1, 2, 26),
            },
        )
        return _evenly_spaced(fridays, round_count)

    # Southern-hemisphere competitions use their domestic calendar rather than an August-May season.
    if nation in {"brésil", "brazil", "argentine", "argentina", "chili", "chile", "colombie", "colombia"}:
        start, end = date(year, 2, 1), date(year, 12, 6)
        weekends = _window_dates(start, end, (5, 6))
        midweeks = [
            date(year, 3, 11), date(year, 4, 8), date(year, 5, 13), date(year, 6, 10),
            date(year, 7, 22), date(year, 8, 19), date(year, 9, 16), date(year, 10, 14),
            date(year, 11, 11),
        ]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "a-league" in name:
        start, end = date(year, 10, 10), date(year + 1, 5, 23)
        weekends = _window_dates(start, end, (4, 5))
        midweeks = [date(year + 1, 2, 10), date(year + 1, 3, 17)]
        return _combine_round_dates(weekends, midweeks, round_count)

    if "j1 league" in name or "k league" in name:
        start, end = date(year, 2, 14), date(year, 11, 28)
        weekends = _window_dates(start, end, (5, 6))
        midweeks = [
            date(year, 4, 15), date(year, 6, 10), date(year, 8, 12), date(year, 9, 23),
        ]
        return _combine_round_dates(weekends, midweeks, round_count)

    # Default European calendar: weekend rounds, winter pause, a few midweeks only if needed.
    start, end = date(year, 8, 15), date(year + 1, 5, 29)
    weekends = _window_dates(
        start, end, (5,),
        {date(year, 12, 26), date(year + 1, 1, 2)},
    )
    midweeks = [
        date(year, 10, 21), date(year + 1, 2, 24), date(year + 1, 3, 24),
        date(year + 1, 4, 21), date(year + 1, 5, 5),
    ]
    return _combine_round_dates(weekends, midweeks, round_count)


