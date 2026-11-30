from __future__ import annotations

import hashlib
import math
import random
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from psycopg import Connection
from psycopg.types.json import Jsonb

from app.engine import round_robin


LEAGUE_MIN_CLUBS = 6
CUP_MAX_CLUBS = 32
EURO_TEAMS_PER_COMPETITION = 36
EURO_LEAGUE_PHASE_ROUNDS = 8
MIN_REST_DAYS = 2

COUNTRY_NAMES = {
    "ENG": "England", "SCO": "Scotland", "WAL": "Wales",
    "NIR": "Northern Ireland", "IRL": "Ireland", "ESP": "Spain",
    "GER": "Germany", "ITA": "Italy", "FRA": "France", "POR": "Portugal",
    "NED": "Netherlands", "BEL": "Belgium", "TUR": "Türkiye", "RUS": "Russia",
    "UKR": "Ukraine", "POL": "Poland", "AUT": "Austria", "SUI": "Switzerland",
    "GRE": "Greece", "CRO": "Croatia", "SRB": "Serbia", "DEN": "Denmark",
    "SWE": "Sweden", "NOR": "Norway", "FIN": "Finland", "CZE": "Czechia",
    "SVK": "Slovakia", "HUN": "Hungary", "ROU": "Romania", "BUL": "Bulgaria",
    "USA": "United States", "MEX": "Mexico", "ARG": "Argentina", "BRA": "Brazil",
    "JPN": "Japan", "KOR": "South Korea", "AUS": "Australia", "CHN": "China",
    "SAU": "Saudi Arabia", "UAE": "United Arab Emirates", "EGY": "Egypt",
    "MAR": "Morocco", "RSA": "South Africa",
}

CUP_NAMES = {
    "ENG": ("FA Cup", "EFL Cup"),
    "SCO": ("Scottish Cup",),
    "WAL": ("Welsh Cup",),
    "NIR": ("Irish Cup",),
    "IRL": ("FAI Cup",),
    "ESP": ("Copa del Rey",),
    "GER": ("DFB-Pokal",),
    "ITA": ("Coppa Italia",),
    "FRA": ("Coupe de France",),
    "POR": ("Taça de Portugal",),
    "NED": ("KNVB Beker",),
    "BEL": ("Belgian Cup",),
    "TUR": ("Turkish Cup",),
    "RUS": ("Russian Cup",),
    "UKR": ("Ukrainian Cup",),
}


def _season_year(season: str) -> int:
    return int(str(season)[:4])


def _season_start(season: str, supplied: date | None = None) -> date:
    if supplied:
        return supplied
    year = _season_year(season)
    return date(year, 7, 1) if "/" in str(season) else date(year, 1, 1)


def _country_prefix(league_code: str | None) -> str:
    return str(league_code or "").split("-", 1)[0].strip().upper()


def _kickoff(day: date, index: int, weekday_offset: int = 0) -> datetime:
    slot = index % 3
    offsets = (0, 1, 2)
    hours = (18, 16, 14)
    match_day = day + timedelta(days=offsets[slot] + weekday_offset)
    return datetime.combine(match_day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=hours[slot])


def _ensure_club_catalog(conn: Connection, game_state_id: str) -> int:
    inserted = conn.execute(
        """
        INSERT INTO clubs (
            game_state_id, external_id, name, short_name, country, league,
            original_league, continent, star_rating, budget, stadium_name,
            stadium_capacity, logo_url, primary_color, secondary_color, reputation
        )
        SELECT
            %s,
            cp.source_id,
            COALESCE(NULLIF(cp.club_name,''), cp.source_id),
            COALESCE(NULLIF(cp.short_name,''), left(COALESCE(cp.club_name, cp.source_id), 18)),
            COALESCE(NULLIF(cp.country,''), 'International'),
            COALESCE(NULLIF(cp.league_name,''), 'League'),
            COALESCE(NULLIF(cp.league_name,''), 'League'),
            COALESCE(NULLIF(cp.continent,''), 'UEFA'),
            GREATEST(1, LEAST(5, COALESCE(cp.fifa_stars, 2))),
            GREATEST(
                350000,
                LEAST(
                    220000000,
                    COALESCE(cp.team_strength, 50)::bigint
                    * COALESCE(cp.team_strength, 50)::bigint * 22000
                )
            ),
            cp.stadium_name,
            cp.stadium_capacity,
            cp.logo_url,
            cp.primary_color,
            cp.secondary_color,
            GREATEST(1, LEAST(100, COALESCE(cp.team_strength, 50)))
        FROM sm27_club_pool cp
        WHERE cp.source_id IS NOT NULL
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (game_state_id,),
    ).fetchall()
    return len(inserted)


def _ensure_tournament(
    conn: Connection,
    code: str,
    name: str,
    country: str | None,
    continent: str,
    tournament_type: str,
    tier: int | None,
    fmt: dict,
) -> str:
    row = conn.execute(
        """
        INSERT INTO tournaments (
            code, name, country, continent, tournament_type, tier, format, active
        )
        VALUES (%s,%s,%s,%s,%s,%s,%s,true)
        ON CONFLICT (code) DO UPDATE SET
            name = EXCLUDED.name,
            country = EXCLUDED.country,
            continent = EXCLUDED.continent,
            tournament_type = EXCLUDED.tournament_type,
            tier = EXCLUDED.tier,
            format = EXCLUDED.format,
            active = true
        RETURNING id::text AS id
        """,
        (code, name, country, continent, tournament_type, tier, Jsonb(fmt)),
    ).fetchone()
    return str(row["id"])


def _insert_members(
    conn: Connection,
    game_state_id: str,
    tournament_id: str,
    season: str,
    club_ids: list[str],
) -> None:
    if not club_ids:
        return
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO club_tournaments (game_state_id,tournament_id,club_id,season)
            VALUES (%s,%s,%s,%s)
            ON CONFLICT (game_state_id,tournament_id,club_id,season) DO NOTHING
            """,
            [(game_state_id, tournament_id, club_id, season) for club_id in club_ids],
        )


def _club_ids_for_league(
    conn: Connection,
    game_state_id: str,
    league_code: str,
) -> list[str]:
    rows = conn.execute(
        """
        SELECT c.id::text AS id
        FROM sm27_club_pool cp
        JOIN clubs c
          ON c.game_state_id=%s AND c.external_id=cp.source_id
        WHERE cp.league_code=%s
        ORDER BY COALESCE(cp.team_strength,50) DESC, cp.club_name
        """,
        (game_state_id, league_code),
    ).fetchall()
    return [str(row["id"]) for row in rows]


def _league_groups(conn: Connection) -> list[dict]:
    return conn.execute(
        """
        SELECT
            league_code,
            max(league_name) AS league_name,
            max(country) AS country,
            max(continent) AS continent,
            min(COALESCE(league_level,1))::int AS tier,
            count(DISTINCT source_id)::int AS club_count
        FROM sm27_club_pool
        WHERE league_code IS NOT NULL AND source_id IS NOT NULL
        GROUP BY league_code
        HAVING count(DISTINCT source_id) >= %s
        ORDER BY league_code
        """,
        (LEAGUE_MIN_CLUBS,),
    ).fetchall()


def _create_leagues(
    conn: Connection,
    game_state_id: str,
    season: str,
    current_league_code: str | None,
    create_schedule: Callable,
) -> int:
    created = 0
    for group in _league_groups(conn):
        code = str(group["league_code"])
        name = str(group["league_name"] or code)
        country = str(group["country"] or "")
        continent = str(group["continent"] or "UEFA")
        tier = int(group["tier"] or 1)
        tournament_id = _ensure_tournament(
            conn,
            f"SM27-{code}",
            name,
            country,
            continent,
            "league",
            tier,
            {"system": "league", "world": True, "league_code": code},
        )
        club_ids = _club_ids_for_league(conn, game_state_id, code)
        _insert_members(conn, game_state_id, tournament_id, season, club_ids)
        existing = conn.execute(
            """
            SELECT count(*)::int AS n
            FROM fixtures
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s
            """,
            (game_state_id, tournament_id, season),
        ).fetchone()["n"]
        if existing == 0 and len(club_ids) >= 2:
            create_schedule(
                conn,
                game_state_id,
                tournament_id,
                [{"id": club_id} for club_id in club_ids],
                season,
                _season_start(season),
            )
            created += 1
    return created


def _country_clubs(conn: Connection, game_state_id: str) -> dict[str, list[dict]]:
    rows = conn.execute(
        """
        SELECT
            cp.source_id,
            cp.club_name,
            cp.league_code,
            COALESCE(cp.league_level,9)::int AS league_level,
            COALESCE(cp.country,'') AS country,
            COALESCE(cp.continent,'UEFA') AS continent,
            COALESCE(cp.team_strength,50)::int AS team_strength,
            c.id::text AS club_id
        FROM sm27_club_pool cp
        JOIN clubs c
          ON c.game_state_id=%s AND c.external_id=cp.source_id
        WHERE cp.source_id IS NOT NULL
        ORDER BY COALESCE(cp.team_strength,50) DESC, cp.club_name
        """,
        (game_state_id,),
    ).fetchall()
    result: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        prefix = _country_prefix(row["league_code"])
        if prefix:
            result[prefix].append(dict(row))
    return result


def _stage_for_count(count: int) -> str:
    return {
        32: "1/16 финала",
        16: "1/8 финала",
        8: "1/4 финала",
        4: "Полуфинал",
        2: "Финал",
    }.get(count, "Раунд")


def _insert_knockout_fixtures(
    conn: Connection,
    game_state_id: str,
    tournament_id: str,
    season: str,
    club_ids: list[str],
    matchday: int,
    stage: str,
    match_date: date,
) -> int:
    if len(club_ids) < 2 or len(club_ids) % 2:
        return 0
    pairs = [(club_ids[i], club_ids[-1 - i]) for i in range(len(club_ids) // 2)]
    rows = []
    for index, (home_id, away_id) in enumerate(pairs):
        kickoff = _kickoff(match_date, index)
        if index % 2:
            home_id, away_id = away_id, home_id
        rows.append((
            game_state_id, tournament_id, season, kickoff, matchday,
            stage, 1, home_id, away_id,
        ))
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO fixtures (
                game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                home_club_id,away_club_id,status
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
            ON CONFLICT (
                game_state_id,tournament_id,season,match_date,home_club_id,away_club_id
            ) DO NOTHING
            """,
            rows,
        )
    return len(rows)


def _create_domestic_cups(
    conn: Connection,
    game_state_id: str,
    season: str,
    start_date: date,
    current_club_external_id: str | None,
) -> int:
    created = 0
    for prefix, clubs in _country_clubs(conn, game_state_id).items():
        eligible = [
            item for item in clubs
            if int(item["league_level"]) <= 2
        ]
        if len(eligible) < 8:
            continue
        eligible.sort(
            key=lambda item: (
                int(item["league_level"]),
                -int(item["team_strength"]),
                str(item["club_name"]),
            )
        )
        country = COUNTRY_NAMES.get(prefix) or str(eligible[0]["country"] or prefix)
        names = CUP_NAMES.get(prefix, (f"{country} Cup",))
        for cup_index, cup_name in enumerate(names):
            candidates = eligible[:CUP_MAX_CLUBS]
            participant_count = 2 ** int(math.floor(math.log2(len(candidates))))
            candidates = candidates[:participant_count]
            if current_club_external_id:
                current = next(
                    (item for item in eligible if str(item["source_id"]) == current_club_external_id),
                    None,
                )
                if current and all(str(item["source_id"]) != current_club_external_id for item in candidates):
                    candidates[-1] = current
            club_ids = [str(item["club_id"]) for item in candidates]
            if len(club_ids) < 8:
                continue
            suffix = f"-{cup_index + 1}" if cup_index else ""
            code = f"SM27-CUP-{prefix}{suffix}"
            tournament_id = _ensure_tournament(
                conn, code, cup_name, country, str(candidates[0]["continent"]),
                "domestic_cup", 1,
                {"system": "single_elimination", "world": True, "country_code": prefix, "teams": len(club_ids)},
            )
            _insert_members(conn, game_state_id, tournament_id, season, club_ids)
            existing = conn.execute(
                "SELECT count(*)::int AS n FROM fixtures WHERE game_state_id=%s AND tournament_id=%s AND season=%s",
                (game_state_id, tournament_id, season),
            ).fetchone()["n"]
            if existing == 0:
                stage = _stage_for_count(len(club_ids))
                _insert_knockout_fixtures(
                    conn, game_state_id, tournament_id, season, club_ids,
                    1, stage, start_date + timedelta(days=42),
                )
                created += 1
    return created


def _european_clubs(conn: Connection, game_state_id: str) -> list[dict]:
    return conn.execute(
        """
        SELECT
            cp.source_id,
            cp.club_name,
            COALESCE(cp.team_strength,50)::int AS team_strength,
            c.id::text AS club_id
        FROM sm27_club_pool cp
        JOIN clubs c ON c.game_state_id=%s AND c.external_id=cp.source_id
        WHERE upper(COALESCE(cp.continent,'')) IN ('UEFA','EUROPE')
        ORDER BY COALESCE(cp.team_strength,50) DESC, cp.club_name
        """,
        (game_state_id,),
    ).fetchall()


def _create_swiss_fixtures(
    conn: Connection,
    game_state_id: str,
    tournament_id: str,
    season: str,
    club_ids: list[str],
    start_date: date,
) -> int:
    if len(club_ids) < EURO_TEAMS_PER_COMPETITION:
        return 0
    seed = int(hashlib.sha256(
        f"{game_state_id}:{tournament_id}:{season}:swiss".encode("utf-8")
    ).hexdigest()[:8], 16)
    ordered = list(club_ids)
    random.Random(seed).shuffle(ordered)
    rounds = round_robin(ordered)[:EURO_LEAGUE_PHASE_ROUNDS]
    rows = []
    base = date(_season_year(season), 9, 15)
    for round_index, games in enumerate(rounds):
        match_day = base + timedelta(days=14 * round_index)
        for game_index, (home_id, away_id) in enumerate(games):
            rows.append((
                game_state_id, tournament_id, season,
                _kickoff(match_day, game_index),
                round_index + 1, "Общий этап", 1, home_id, away_id,
            ))
    with conn.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO fixtures (
                game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                home_club_id,away_club_id,status
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
            ON CONFLICT (
                game_state_id,tournament_id,season,match_date,home_club_id,away_club_id
            ) DO NOTHING
            """,
            rows,
        )
    return len(rows)


def _create_european_competitions(
    conn: Connection,
    game_state_id: str,
    season: str,
) -> int:
    teams = _european_clubs(conn, game_state_id)
    if len(teams) < EURO_TEAMS_PER_COMPETITION:
        return 0
    # Allocate the strongest clubs to the Champions League, then Europa and Conference.
    # The same club is never entered in more than one European competition in a season.
    created = 0
    definitions = (
        ("SM27-UCL", "UEFA Champions League", 1),
        ("SM27-UEL", "UEFA Europa League", 2),
        ("SM27-UECL", "UEFA Conference League", 3),
    )
    for index, (code, name, tier) in enumerate(definitions):
        start = index * EURO_TEAMS_PER_COMPETITION
        selected = teams[start:start + EURO_TEAMS_PER_COMPETITION]
        if len(selected) < EURO_TEAMS_PER_COMPETITION:
            break
        tournament_id = _ensure_tournament(
            conn, code, name, "Europe", "UEFA", "continental_cup", tier,
            {"system": "swiss+knockout", "world": True, "teams": EURO_TEAMS_PER_COMPETITION, "league_phase_matches": 8},
        )
        club_ids = [str(row["club_id"]) for row in selected]
        _insert_members(conn, game_state_id, tournament_id, season, club_ids)
        existing = conn.execute(
            "SELECT count(*)::int AS n FROM fixtures WHERE game_state_id=%s AND tournament_id=%s AND season=%s",
            (game_state_id, tournament_id, season),
        ).fetchone()["n"]
        if existing == 0:
            created += int(_create_swiss_fixtures(
                conn, game_state_id, tournament_id, season, club_ids, _season_start(season)
            ) > 0)
    return created


def _create_supercups(
    conn: Connection,
    game_state_id: str,
    season: str,
    start_date: date,
) -> int:
    created = 0
    countries = _country_clubs(conn, game_state_id)
    for prefix, clubs in countries.items():
        top = [row for row in clubs if int(row["league_level"]) == 1]
        if len(top) < 2:
            top = clubs
        if len(top) < 2:
            continue
        top.sort(key=lambda item: (-int(item["team_strength"]), str(item["club_name"])))
        selected = top[:2]
        country = COUNTRY_NAMES.get(prefix) or str(selected[0]["country"] or prefix)
        tournament_id = _ensure_tournament(
            conn,
            f"SM27-SUPER-{prefix}",
            f"{country} Super Cup",
            country,
            str(selected[0]["continent"]),
            "domestic_cup",
            1,
            {"system": "single_match", "world": True, "country_code": prefix},
        )
        club_ids = [str(item["club_id"]) for item in selected]
        _insert_members(conn, game_state_id, tournament_id, season, club_ids)
        existing = conn.execute(
            "SELECT count(*)::int AS n FROM fixtures WHERE game_state_id=%s AND tournament_id=%s AND season=%s",
            (game_state_id, tournament_id, season),
        ).fetchone()["n"]
        if existing == 0:
            _insert_knockout_fixtures(
                conn, game_state_id, tournament_id, season, club_ids,
                1, "Суперкубок", start_date + timedelta(days=28),
            )
            created += 1
    return created


def _create_international_supercups(
    conn: Connection,
    game_state_id: str,
    season: str,
    start_date: date,
) -> int:
    created = 0
    europe = _european_clubs(conn, game_state_id)
    if len(europe) >= 2:
        uefa_id = _ensure_tournament(
            conn, "SM27-UEFA-SUPER", "UEFA Super Cup", "Europe", "UEFA",
            "international", 1, {"system": "single_match", "world": True},
        )
        top_ids = [str(row["club_id"]) for row in europe[:2]]
        _insert_members(conn, game_state_id, uefa_id, season, top_ids)
        existing = conn.execute(
            "SELECT count(*)::int AS n FROM fixtures WHERE game_state_id=%s AND tournament_id=%s AND season=%s",
            (game_state_id, uefa_id, season),
        ).fetchone()["n"]
        if existing == 0:
            _insert_knockout_fixtures(conn, game_state_id, uefa_id, season, top_ids, 1, "Суперкубок", start_date + timedelta(days=35))
            created += 1

    rows = conn.execute(
        """
        SELECT
            cp.source_id,
            cp.club_name,
            COALESCE(cp.continent,'') AS continent,
            COALESCE(cp.team_strength,50)::int AS team_strength,
            c.id::text AS club_id
        FROM sm27_club_pool cp
        JOIN clubs c ON c.game_state_id=%s AND c.external_id=cp.source_id
        WHERE cp.continent IS NOT NULL
        ORDER BY COALESCE(cp.team_strength,50) DESC
        """,
        (game_state_id,),
    ).fetchall()
    by_continent: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_continent[str(row["continent"]).upper()].append(dict(row))
    continent_order = ("UEFA", "CONMEBOL", "AFC", "CAF", "CONCACAF", "OFC")
    selected: list[dict] = []
    for continent in continent_order:
        if by_continent.get(continent):
            selected.append(by_continent[continent][0])
    # Eight clubs: continental champions plus two additional strong clubs.
    extras = [
        row for row in rows
        if str(row["continent"]).upper() in {"UEFA", "CONMEBOL"}
        and str(row["club_id"]) not in {str(item["club_id"]) for item in selected}
    ]
    selected.extend(dict(row) for row in extras[:max(0, 8 - len(selected))])
    selected = selected[:8]
    if len(selected) >= 8:
        fifa_id = _ensure_tournament(
            conn, "SM27-FIFA-INTL", "FIFA International Cup", "World", "FIFA",
            "international", 1, {"system": "single_elimination", "world": True, "teams": 8},
        )
        club_ids = [str(row["club_id"]) for row in selected]
        _insert_members(conn, game_state_id, fifa_id, season, club_ids)
        existing = conn.execute(
            "SELECT count(*)::int AS n FROM fixtures WHERE game_state_id=%s AND tournament_id=%s AND season=%s",
            (game_state_id, fifa_id, season),
        ).fetchone()["n"]
        if existing == 0:
            _insert_knockout_fixtures(
                conn, game_state_id, fifa_id, season, club_ids,
                1, "1/4 финала", start_date + timedelta(days=155),
            )
            created += 1
    return created


def initialize_world_competitions(
    conn: Connection,
    game_state_id: str,
    season: str,
    current_league_code: str | None,
    current_club_external_id: str | None,
    create_schedule: Callable,
    start_date: date | None = None,
) -> dict:
    """
    Idempotently creates the lightweight world football universe for one career.
    Only clubs are copied into the career; the 16k-player world catalogue remains shared.
    """
    marker = conn.execute(
        """
        SELECT version FROM sm27_world_competition_state
        WHERE game_state_id=%s AND season=%s
        """,
        (game_state_id, season),
    ).fetchone()
    if marker and int(marker["version"]) >= 1:
        return {"initialized": False, "clubs_added": 0, "leagues": 0, "cups": 0, "europe": 0}

    clubs_added = _ensure_club_catalog(conn, game_state_id)
    leagues = _create_leagues(conn, game_state_id, season, current_league_code, create_schedule)
    season_start = _season_start(season, start_date)
    cups = _create_domestic_cups(
        conn, game_state_id, season, season_start, current_club_external_id
    )
    europe = _create_european_competitions(conn, game_state_id, season)
    supercups = _create_supercups(conn, game_state_id, season, season_start)
    international = _create_international_supercups(
        conn, game_state_id, season, season_start
    )
    moved = enforce_minimum_rest_days(conn, game_state_id, season)
    conn.execute(
        """
        INSERT INTO sm27_world_competition_state (game_state_id,season,version)
        VALUES (%s,%s,1)
        ON CONFLICT (game_state_id,season) DO UPDATE SET
            version=GREATEST(sm27_world_competition_state.version,1),
            initialized_at=now()
        """,
        (game_state_id, season),
    )
    return {
        "initialized": True,
        "clubs_added": clubs_added,
        "leagues": leagues,
        "cups": cups,
        "europe": europe,
        "supercups": supercups,
        "international": international,
        "fixtures_moved_for_rest": moved,
    }


def enforce_minimum_rest_days(
    conn: Connection,
    game_state_id: str,
    season: str,
    min_rest_days: int = MIN_REST_DAYS,
) -> int:
    """
    Keep at least two full calendar days between any club's matches.
    Completed fixtures are immutable; only future scheduled fixtures are moved.
    """
    min_gap = max(3, int(min_rest_days) + 1)
    rows = conn.execute(
        """
        SELECT id::text AS id,match_date,home_club_id::text AS home_id,
               away_club_id::text AS away_id,status
        FROM fixtures
        WHERE game_state_id=%s AND season=%s
          AND status IN ('completed','scheduled')
        ORDER BY match_date,id
        """,
        (game_state_id, season),
    ).fetchall()
    last_day: dict[str, date] = {}
    occupied: set[tuple[str, date]] = set()
    updates: list[tuple[datetime, str]] = []
    for row in rows:
        original = row["match_date"]
        candidate = original.date()
        home_id, away_id = str(row["home_id"]), str(row["away_id"])
        status = str(row["status"])
        if status == "completed":
            last_day[home_id] = max(last_day.get(home_id, candidate), candidate)
            last_day[away_id] = max(last_day.get(away_id, candidate), candidate)
            occupied.add((home_id, candidate))
            occupied.add((away_id, candidate))
            continue

        while True:
            earliest_home = last_day.get(home_id)
            earliest_away = last_day.get(away_id)
            if earliest_home and (candidate - earliest_home).days < min_gap:
                candidate = earliest_home + timedelta(days=min_gap)
                continue
            if earliest_away and (candidate - earliest_away).days < min_gap:
                candidate = earliest_away + timedelta(days=min_gap)
                continue
            if (home_id, candidate) in occupied or (away_id, candidate) in occupied:
                candidate += timedelta(days=1)
                continue
            break

        if candidate != original.date():
            moved = datetime.combine(candidate, original.timetz()).astimezone(timezone.utc)
            updates.append((moved, str(row["id"])))
        last_day[home_id] = candidate
        last_day[away_id] = candidate
        occupied.add((home_id, candidate))
        occupied.add((away_id, candidate))

    if updates:
        with conn.cursor() as cursor:
            cursor.executemany(
                "UPDATE fixtures SET match_date=%s WHERE id=%s AND status='scheduled'",
                updates,
            )
    return len(updates)


def _winner_for_fixture(conn: Connection, fixture: dict) -> str:
    home = str(fixture["home_club_id"])
    away = str(fixture["away_club_id"])
    home_score = int(fixture["home_score"] or 0)
    away_score = int(fixture["away_score"] or 0)
    if home_score > away_score:
        return home
    if away_score > home_score:
        return away
    if fixture.get("went_to_penalties"):
        hp = int(fixture["home_penalties"] or 0)
        ap = int(fixture["away_penalties"] or 0)
        if hp != ap:
            return home if hp > ap else away
    reps = conn.execute(
        "SELECT id::text AS id,reputation FROM clubs WHERE id=ANY(%s::uuid[])",
        ([home, away],),
    ).fetchall()
    rating = {str(row["id"]): int(row["reputation"] or 50) for row in reps}
    if rating.get(home, 50) != rating.get(away, 50):
        return home if rating.get(home, 50) > rating.get(away, 50) else away
    return home if hashlib.sha256(str(fixture["id"]).encode()).digest()[0] % 2 == 0 else away


def _publish_champion(
    conn: Connection,
    game_state_id: str,
    tournament_id: str,
    season: str,
    club_id: str,
    final_fixture_id: str | None,
    occurred_on: date,
) -> bool:
    row = conn.execute(
        """
        INSERT INTO sm27_tournament_champions (
            game_state_id,tournament_id,season,club_id,final_fixture_id
        )
        VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT (game_state_id,tournament_id,season) DO NOTHING
        RETURNING club_id
        """,
        (game_state_id, tournament_id, season, club_id, final_fixture_id),
    ).fetchone()
    if not row:
        return False
    details = conn.execute(
        """
        SELECT t.name AS tournament_name,c.name AS club_name,c.logo_url
        FROM tournaments t,clubs c
        WHERE t.id=%s AND c.id=%s
        """,
        (tournament_id, club_id),
    ).fetchone()
    if not details:
        return False
    headline = f"{details['tournament_name']}: {details['club_name']} — победитель"
    body = (
        f"{details['club_name']} выиграл турнир «{details['tournament_name']}» "
        f"в сезоне {season}. Результат внесён в историю соревнования."
    )
    conn.execute(
        """
        INSERT INTO sm27_news_items (
            game_state_id,event_key,category,headline,body,occurred_on,details
        )
        VALUES (%s,%s,'tournament',%s,%s,%s,%s)
        ON CONFLICT (game_state_id,event_key) DO NOTHING
        """,
        (
            game_state_id,
            f"world-champion:{tournament_id}:{season}",
            headline,
            body,
            occurred_on,
            Jsonb({
                "tournament_id": tournament_id,
                "tournament_name": details["tournament_name"],
                "winner_club_id": club_id,
                "winner_name": details["club_name"],
                "winner_logo": details["logo_url"],
                "season": season,
                "final_fixture_id": final_fixture_id,
            }),
        ),
    )
    return True


def _insert_next_round(
    conn: Connection,
    game_state_id: str,
    tournament_id: str,
    season: str,
    winners: list[str],
    matchday: int,
    stage: str,
    date_anchor: date,
) -> int:
    if len(winners) < 2 or len(winners) % 2:
        return 0
    reps = conn.execute(
        "SELECT id::text AS id,reputation FROM clubs WHERE id=ANY(%s::uuid[])",
        (winners,),
    ).fetchall()
    strength = {str(row["id"]): int(row["reputation"] or 50) for row in reps}
    seeded = sorted(winners, key=lambda club_id: (-strength.get(club_id, 50), club_id))
    return _insert_knockout_fixtures(
        conn, game_state_id, tournament_id, season, seeded,
        matchday, stage, date_anchor,
    )


def _progress_knockout(
    conn: Connection,
    game_state_id: str,
    tournament: dict,
    season: str,
    as_of: date,
) -> bool:
    tournament_id = str(tournament["id"])
    latest = conn.execute(
        """
        SELECT max(matchday)::int AS matchday
        FROM fixtures
        WHERE game_state_id=%s AND tournament_id=%s AND season=%s
        """,
        (game_state_id, tournament_id, season),
    ).fetchone()["matchday"]
    if latest is None:
        return False
    rows = conn.execute(
        """
        SELECT id::text AS id,stage,home_club_id::text AS home_club_id,
               away_club_id::text AS away_club_id,home_score,away_score,
               home_penalties,away_penalties,went_to_penalties,match_date,status
        FROM fixtures
        WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND matchday=%s
        ORDER BY match_date,id
        """,
        (game_state_id, tournament_id, season, latest),
    ).fetchall()
    if not rows or any(row["status"] != "completed" for row in rows):
        return False

    stage = str(rows[0]["stage"] or "")
    winners = [_winner_for_fixture(conn, dict(row)) for row in rows]
    if len(winners) == 1 or stage in {"Финал", "Суперкубок"}:
        return _publish_champion(
            conn, game_state_id, tournament_id, season, winners[0],
            str(rows[0]["id"]), max(row["match_date"].date() for row in rows),
        )

    next_stage = _stage_for_count(len(winners))
    next_date = max(row["match_date"].date() for row in rows) + timedelta(days=7)
    _insert_next_round(
        conn, game_state_id, tournament_id, season, winners,
        int(latest) + 1, next_stage, next_date,
    )
    enforce_minimum_rest_days(conn, game_state_id, season)
    return True


def _progress_european(
    conn: Connection,
    game_state_id: str,
    tournament: dict,
    season: str,
) -> bool:
    tournament_id = str(tournament["id"])
    latest = conn.execute(
        """
        SELECT max(matchday)::int AS matchday
        FROM fixtures
        WHERE game_state_id=%s AND tournament_id=%s AND season=%s
        """,
        (game_state_id, tournament_id, season),
    ).fetchone()["matchday"]
    if latest is None:
        return False
    rows = conn.execute(
        """
        SELECT id::text AS id,stage,home_club_id::text AS home_club_id,
               away_club_id::text AS away_club_id,home_score,away_score,
               home_penalties,away_penalties,went_to_penalties,match_date,status
        FROM fixtures
        WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND matchday=%s
        ORDER BY match_date,id
        """,
        (game_state_id, tournament_id, season, latest),
    ).fetchall()
    if not rows or any(row["status"] != "completed" for row in rows):
        return False
    stage = str(rows[0]["stage"] or "")
    last_date = max(row["match_date"].date() for row in rows)

    if stage == "Общий этап":
        if int(latest) < EURO_LEAGUE_PHASE_ROUNDS:
            return False
        table = conn.execute(
            """
            SELECT club_id::text AS club_id
            FROM club_tournaments
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s
            ORDER BY points DESC,goals_for-goals_against DESC,goals_for DESC,club_id
            """,
            (game_state_id, tournament_id, season),
        ).fetchall()
        ordered = [str(row["club_id"]) for row in table]
        if len(ordered) < 24:
            return False
        top_eight = ordered[:8]
        playoff_clubs = ordered[8:24]
        conn.execute(
            """
            UPDATE club_tournaments SET qualified=false
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s
            """,
            (game_state_id, tournament_id, season),
        )
        conn.execute(
            """
            UPDATE club_tournaments SET qualified=true
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s
              AND club_id=ANY(%s::uuid[])
            """,
            (game_state_id, tournament_id, season, top_eight),
        )
        pairs = [(playoff_clubs[i], playoff_clubs[-1-i]) for i in range(8)]
        rows_to_insert = []
        for index, (home_id, away_id) in enumerate(pairs):
            rows_to_insert.append((
                game_state_id, tournament_id, season,
                _kickoff(last_date + timedelta(days=7), index),
                int(latest) + 1, "Плей-офф", 1, home_id, away_id,
            ))
        with conn.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO fixtures (
                    game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                    home_club_id,away_club_id,status
                )
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
                ON CONFLICT (
                    game_state_id,tournament_id,season,match_date,home_club_id,away_club_id
                ) DO NOTHING
                """,
                rows_to_insert,
            )
        enforce_minimum_rest_days(conn, game_state_id, season)
        return True

    winners = [_winner_for_fixture(conn, dict(row)) for row in rows]
    if stage == "Плей-офф":
        byes = conn.execute(
            """
            SELECT club_id::text AS club_id FROM club_tournaments
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND qualified=true
            """,
            (game_state_id, tournament_id, season),
        ).fetchall()
        next_teams = [str(row["club_id"]) for row in byes] + winners
        next_teams = list(dict.fromkeys(next_teams))
        conn.execute(
            """
            UPDATE club_tournaments SET qualified=false
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s
            """,
            (game_state_id, tournament_id, season),
        )
        next_stage = "1/8 финала"
    else:
        next_teams = winners
        next_stage = _stage_for_count(len(next_teams))

    if len(next_teams) == 1 or stage == "Финал":
        return _publish_champion(
            conn, game_state_id, tournament_id, season, next_teams[0],
            str(rows[0]["id"]), last_date,
        )
    _insert_next_round(
        conn, game_state_id, tournament_id, season, next_teams,
        int(latest) + 1, next_stage, last_date + timedelta(days=7),
    )
    enforce_minimum_rest_days(conn, game_state_id, season)
    return True


def progress_tournaments(
    conn: Connection,
    game_state_id: str,
    season: str,
    as_of: date,
) -> int:
    tournaments = conn.execute(
        """
        SELECT DISTINCT t.id::text AS id,t.code,t.name,t.tournament_type
        FROM tournaments t
        JOIN club_tournaments ct ON ct.tournament_id=t.id
        WHERE ct.game_state_id=%s AND ct.season=%s
          AND t.tournament_type IN ('domestic_cup','continental_cup','international')
        """,
        (game_state_id, season),
    ).fetchall()
    progressed = 0
    for tournament in tournaments:
        changed = (
            _progress_european(conn, game_state_id, tournament, season)
            if tournament["tournament_type"] == "continental_cup"
            else _progress_knockout(conn, game_state_id, tournament, season, as_of)
        )
        progressed += int(bool(changed))
    return progressed


def publish_league_champions(
    conn: Connection,
    game_state_id: str,
    season: str,
    occurred_on: date,
) -> int:
    tournaments = conn.execute(
        """
        SELECT DISTINCT t.id::text AS id,t.name
        FROM tournaments t
        JOIN club_tournaments ct ON ct.tournament_id=t.id
        WHERE ct.game_state_id=%s AND ct.season=%s AND t.tournament_type='league'
        """,
        (game_state_id, season),
    ).fetchall()
    published = 0
    for tournament in tournaments:
        pending = conn.execute(
            """
            SELECT count(*)::int AS n FROM fixtures
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s
              AND status='scheduled'
            """,
            (game_state_id, tournament["id"], season),
        ).fetchone()["n"]
        if pending:
            continue
        winner = conn.execute(
            """
            SELECT club_id::text AS club_id
            FROM club_tournaments
            WHERE game_state_id=%s AND tournament_id=%s AND season=%s
            ORDER BY points DESC,goals_for-goals_against DESC,goals_for DESC,club_id
            LIMIT 1
            """,
            (game_state_id, tournament["id"], season),
        ).fetchone()
        if winner:
            published += int(_publish_champion(
                conn, game_state_id, str(tournament["id"]), season,
                str(winner["club_id"]), None, occurred_on,
            ))
    return published


def award_season_finances(
    conn: Connection,
    game_state_id: str,
    season: str,
) -> int:
    """Pay league prize money once per club and tournament without deleting history."""
    tournaments = conn.execute(
        """
        SELECT DISTINCT t.id::text AS id
        FROM tournaments t
        JOIN club_tournaments ct ON ct.tournament_id=t.id
        WHERE ct.game_state_id=%s AND ct.season=%s AND t.tournament_type='league'
        """,
        (game_state_id, season),
    ).fetchall()
    paid = 0
    for tournament in tournaments:
        rows = conn.execute(
            """
            SELECT ct.club_id::text AS club_id,c.reputation
            FROM club_tournaments ct
            JOIN clubs c ON c.id=ct.club_id
            WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
            ORDER BY ct.points DESC,ct.goals_for-ct.goals_against DESC,ct.goals_for DESC,ct.club_id
            """,
            (game_state_id, tournament["id"], season),
        ).fetchall()
        total = len(rows)
        for position, row in enumerate(rows, start=1):
            rep = int(row["reputation"] or 50)
            prize_pool = max(1_000_000, rep * 120_000)
            amount = max(250_000, int(prize_pool * (total - position + 1) / max(1, total)))
            inserted = conn.execute(
                """
                INSERT INTO sm27_season_finance_awards (
                    game_state_id,season,tournament_id,club_id,award_type,amount
                )
                VALUES (%s,%s,%s,%s,'league_prize',%s)
                ON CONFLICT DO NOTHING
                RETURNING amount
                """,
                (game_state_id, season, tournament["id"], row["club_id"], amount),
            ).fetchone()
            if inserted:
                conn.execute(
                    "UPDATE clubs SET budget=budget+%s WHERE id=%s AND game_state_id=%s",
                    (int(inserted["amount"]), row["club_id"], game_state_id),
                )
                paid += 1
    return paid


def simulate_world_matches_bulk(
    conn: Connection,
    game_state_id: str,
    season: str,
    match_day: date,
) -> int:
    """
    Simulate matches for clubs without a full career roster in one SQL batch.
    Managed-club matches and leagues with imported squads remain on the detailed engine.
    """
    result = conn.execute(
        """
        WITH rostered AS (
            SELECT club_id
            FROM players
            WHERE game_state_id=%s AND club_id IS NOT NULL
            GROUP BY club_id
            HAVING count(*) >= 11
        ),
        candidates AS (
            SELECT
                f.id,
                f.game_state_id,
                f.tournament_id,
                f.season,
                f.home_club_id,
                f.away_club_id,
                h.reputation::int AS home_rep,
                a.reputation::int AS away_rep,
                (abs(hashtext(f.id::text || ':home')::bigint) % 4)::int AS home_roll,
                (abs(hashtext(f.id::text || ':away')::bigint) % 4)::int AS away_roll,
                (abs(hashtext(f.id::text || ':shots-h')::bigint) % 8)::int AS home_shots_roll,
                (abs(hashtext(f.id::text || ':shots-a')::bigint) % 8)::int AS away_shots_roll
            FROM fixtures f
            JOIN clubs h ON h.id=f.home_club_id
            JOIN clubs a ON a.id=f.away_club_id
            WHERE f.game_state_id=%s
              AND f.season=%s
              AND f.status='scheduled'
              AND f.match_date::date=%s
              AND NOT EXISTS (SELECT 1 FROM rostered r WHERE r.club_id=f.home_club_id)
              AND NOT EXISTS (SELECT 1 FROM rostered r WHERE r.club_id=f.away_club_id)
        ),
        scored AS (
            SELECT
                id,game_state_id,tournament_id,season,home_club_id,away_club_id,
                LEAST(6,GREATEST(0,1+home_roll+round((home_rep-away_rep)::numeric/25)::int))::smallint AS home_score,
                LEAST(6,GREATEST(0,1+away_roll+round((away_rep-home_rep)::numeric/32)::int))::smallint AS away_score,
                LEAST(65,GREATEST(35,50+round((home_rep-away_rep)::numeric/7)::int))::numeric AS home_possession,
                LEAST(65,GREATEST(35,50-round((home_rep-away_rep)::numeric/7)::int))::numeric AS away_possession,
                (8+home_shots_roll+home_roll)::smallint AS home_shots,
                (8+away_shots_roll+away_roll)::smallint AS away_shots
            FROM candidates
        ),
        enriched AS (
            SELECT
                s.*,
                LEAST(s.home_shots, s.home_score+2+(abs(hashtext(s.id::text||':soth')::bigint)%4)::int)::smallint AS home_sot,
                LEAST(s.away_shots, s.away_score+2+(abs(hashtext(s.id::text||':sota')::bigint)%4)::int)::smallint AS away_sot,
                (8+(abs(hashtext(s.id::text||':foulh')::bigint)%12)::int)::smallint AS home_fouls,
                (8+(abs(hashtext(s.id::text||':foula')::bigint)%12)::int)::smallint AS away_fouls
            FROM scored s
        ),
        updated AS (
            UPDATE fixtures f
            SET
                status='completed',
                home_score=e.home_score,
                away_score=e.away_score,
                home_possession=e.home_possession,
                away_possession=e.away_possession,
                home_shots=e.home_shots,
                away_shots=e.away_shots,
                home_shots_on_target=e.home_sot,
                away_shots_on_target=e.away_sot,
                home_xg=round((e.home_sot*0.28)::numeric,2),
                away_xg=round((e.away_sot*0.28)::numeric,2),
                notes=jsonb_set(
                    COALESCE(f.notes,'{}'::jsonb),
                    '{match}',
                    jsonb_build_object(
                        'stats_available',true,
                        'world_simulated',true,
                        'home',jsonb_build_object(
                            'possession',e.home_possession,'shots',e.home_shots,
                            'shots_on_target',e.home_sot,'xg',round((e.home_sot*0.28)::numeric,2),
                            'fouls',e.home_fouls,'yellow_cards',(abs(hashtext(e.id::text||':yh')::bigint)%3)::int,
                            'red_cards',0,'corners',(abs(hashtext(e.id::text||':ch')::bigint)%8)::int,
                            'offsides',(abs(hashtext(e.id::text||':oh')::bigint)%4)::int,
                            'passes',300+(abs(hashtext(e.id::text||':ph')::bigint)%180)::int,
                            'accurate_passes',250+(abs(hashtext(e.id::text||':aph')::bigint)%160)::int
                        ),
                        'away',jsonb_build_object(
                            'possession',e.away_possession,'shots',e.away_shots,
                            'shots_on_target',e.away_sot,'xg',round((e.away_sot*0.28)::numeric,2),
                            'fouls',e.away_fouls,'yellow_cards',(abs(hashtext(e.id::text||':ya')::bigint)%3)::int,
                            'red_cards',0,'corners',(abs(hashtext(e.id::text||':ca')::bigint)%8)::int,
                            'offsides',(abs(hashtext(e.id::text||':oa')::bigint)%4)::int,
                            'passes',300+(abs(hashtext(e.id::text||':pa')::bigint)%180)::int,
                            'accurate_passes',250+(abs(hashtext(e.id::text||':apa')::bigint)%160)::int
                        ),
                        'events','[]'::jsonb,
                        'players','[]'::jsonb
                    ),
                    true
                ),
                simulated_at=now()
            FROM enriched e
            WHERE f.id=e.id
            RETURNING
                f.game_state_id,f.tournament_id,f.season,f.home_club_id,f.away_club_id,
                f.home_score,f.away_score,f.stage
        ),
        team_rows AS (
            SELECT
                u.game_state_id,u.tournament_id,u.season,u.home_club_id AS club_id,
                1 AS played,
                CASE WHEN u.home_score>u.away_score THEN 1 ELSE 0 END AS won,
                CASE WHEN u.home_score=u.away_score THEN 1 ELSE 0 END AS drawn,
                CASE WHEN u.home_score<u.away_score THEN 1 ELSE 0 END AS lost,
                u.home_score AS goals_for,u.away_score AS goals_against
            FROM updated u
            JOIN tournaments t ON t.id=u.tournament_id
            WHERE t.tournament_type='league' OR u.stage='Общий этап'
            UNION ALL
            SELECT
                u.game_state_id,u.tournament_id,u.season,u.away_club_id,
                1,
                CASE WHEN u.away_score>u.home_score THEN 1 ELSE 0 END,
                CASE WHEN u.away_score=u.home_score THEN 1 ELSE 0 END,
                CASE WHEN u.away_score<u.home_score THEN 1 ELSE 0 END,
                u.away_score,u.home_score
            FROM updated u
            JOIN tournaments t ON t.id=u.tournament_id
            WHERE t.tournament_type='league' OR u.stage='Общий этап'
        ),
        totals AS (
            SELECT
                game_state_id,tournament_id,season,club_id,
                sum(played)::int AS played,
                sum(won)::int AS won,
                sum(drawn)::int AS drawn,
                sum(lost)::int AS lost,
                sum(goals_for)::int AS goals_for,
                sum(goals_against)::int AS goals_against,
                sum(won*3+drawn)::int AS points
            FROM team_rows
            GROUP BY game_state_id,tournament_id,season,club_id
        ),
        standings_update AS (
            UPDATE club_tournaments ct
            SET
                played=ct.played+x.played,
                won=ct.won+x.won,
                drawn=ct.drawn+x.drawn,
                lost=ct.lost+x.lost,
                goals_for=ct.goals_for+x.goals_for,
                goals_against=ct.goals_against+x.goals_against,
                goal_difference=(ct.goals_for+x.goals_for)-(ct.goals_against+x.goals_against),
                points=ct.points+x.points
            FROM totals x
            WHERE ct.game_state_id=x.game_state_id
              AND ct.tournament_id=x.tournament_id
              AND ct.season=x.season
              AND ct.club_id=x.club_id
            RETURNING ct.id
        )
        SELECT count(*)::int AS simulated FROM updated
        """,
        (game_state_id, game_state_id, season, match_day),
    ).fetchone()
    return int(result["simulated"] or 0)


def world_tournaments_for_save(
    conn: Connection,
    game_state_id: str,
    season: str,
) -> list[dict]:
    return conn.execute(
        """
        SELECT
            t.id::text AS id,t.code,t.name,t.country,t.continent,t.tournament_type,t.tier,t.format,
            count(DISTINCT ct.club_id)::int AS teams,
            count(DISTINCT f.id)::int AS fixtures,
            count(DISTINCT f.id) FILTER (WHERE f.status='completed')::int AS completed,
            count(DISTINCT f.id) FILTER (WHERE f.status='scheduled')::int AS scheduled
        FROM club_tournaments ct
        JOIN tournaments t ON t.id=ct.tournament_id
        LEFT JOIN fixtures f
          ON f.game_state_id=ct.game_state_id
         AND f.tournament_id=ct.tournament_id
         AND f.season=ct.season
        WHERE ct.game_state_id=%s AND ct.season=%s
        GROUP BY t.id
        ORDER BY
            CASE t.tournament_type
                WHEN 'league' THEN 1
                WHEN 'domestic_cup' THEN 2
                WHEN 'continental_cup' THEN 3
                ELSE 4
            END,
            t.continent,t.country,t.name
        """,
        (game_state_id, season),
    ).fetchall()


def my_tournaments_for_save(
    conn: Connection,
    game_state_id: str,
    season: str,
    managed_club_id: str,
) -> list[dict]:
    return conn.execute(
        """
        SELECT
            t.id::text AS id,t.code,t.name,t.country,t.continent,t.tournament_type,t.tier,t.format,
            count(DISTINCT ct.club_id)::int AS teams,
            count(DISTINCT f.id)::int AS fixtures,
            count(DISTINCT f.id) FILTER (WHERE f.status='completed')::int AS completed,
            count(DISTINCT f.id) FILTER (WHERE f.status='scheduled')::int AS scheduled
        FROM club_tournaments own
        JOIN tournaments t ON t.id=own.tournament_id
        JOIN club_tournaments ct
          ON ct.game_state_id=own.game_state_id
         AND ct.tournament_id=own.tournament_id
         AND ct.season=own.season
        LEFT JOIN fixtures f
          ON f.game_state_id=ct.game_state_id
         AND f.tournament_id=ct.tournament_id
         AND f.season=ct.season
        WHERE own.game_state_id=%s AND own.season=%s AND own.club_id=%s
        GROUP BY t.id
        ORDER BY
            CASE t.tournament_type
                WHEN 'league' THEN 1
                WHEN 'domestic_cup' THEN 2
                WHEN 'continental_cup' THEN 3
                ELSE 4
            END,
            t.continent,t.country,t.name
        """,
        (game_state_id, season, managed_club_id),
    ).fetchall()
