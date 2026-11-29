from __future__ import annotations

import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from urllib.parse import quote

from psycopg.types.json import Jsonb

from app.db import connection
from app.player_baselines import build_baseline_values
from scripts.import_rpl_transfermarkt_live import (
    SEASON_ID,
    SEASON_LABEL,
    TM_SITE,
    _api_data,
    _as_date,
    _country_name,
    _current_club_id,
    _json_dict,
    _name_key,
    _position_code,
)

LOGGER = logging.getLogger("sm27.catalog.missing-rosters")
MIN_CLUB_PLAYERS = 18
MAX_WORKERS = 4
PLAYER_BATCH_SIZE = 200
RETRY_DAYS = 14


def _load_squad(club: dict) -> tuple[dict, list[dict], str | None]:
    try:
        payload = _api_data(
            "/club/" + str(club["transfermarkt_id"]) + "/squad",
            [("season", str(SEASON_ID))],
        )
        squad = (payload or {}).get("squad") if isinstance(payload, dict) else None
        if not isinstance(squad, list):
            return club, [], "Transfermarkt did not return a squad array"
        if len(squad) < MIN_CLUB_PLAYERS:
            return club, [], "Transfermarkt squad below the safe minimum: " + str(len(squad))
        return club, squad, None
    except Exception as error:
        return club, [], str(error)[:400]


def _fc27_name_index(rows: list[dict]) -> dict[str, list[dict]]:
    index: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        key = str(row.get("name_key") or _name_key(row.get("display_name")))
        if key:
            index[key].append(row)
    return index


def _match_fc27_player(player: dict, index: dict[str, list[dict]]) -> dict | None:
    candidates = index.get(_name_key(player.get("name")), [])
    if not candidates:
        return None
    nationality = _name_key(player.get("nationality"))
    dob = _as_date(player.get("date_of_birth"))
    if nationality:
        same_nationality = [
            row for row in candidates
            if _name_key(row.get("nationality")) == nationality
        ]
        if dob:
            same_nationality_and_dob = [
                row for row in same_nationality
                if _as_date(row.get("raw_data", {}).get("date_of_birth")) == dob
            ]
            if len(same_nationality_and_dob) == 1:
                return same_nationality_and_dob[0]
        if len(same_nationality) == 1:
            return same_nationality[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _current_value(player: dict) -> tuple[int, date | None]:
    details = player.get("marketValueDetails") or {}
    current = details.get("current") or {}
    if str(current.get("currency") or "EUR").upper() != "EUR":
        return 0, None
    try:
        value = int(current.get("value") or 0)
    except (TypeError, ValueError):
        value = 0
    return max(0, value), _as_date(current.get("determined"))


def _player_record(
    player: dict,
    membership: dict,
    countries: dict[str, str],
    positions: dict[str, dict],
    fc27_index: dict[str, list[dict]],
) -> dict:
    life = player.get("lifeDates") or {}
    attributes = player.get("attributes") or {}
    market_value, market_value_as_of = _current_value(player)
    dob = _as_date(life.get("dateOfBirth"))
    position = _position_code(player, positions)
    nationality = _country_name(player, countries)
    player_id = str(player["id"])
    relative_url = player.get("relativeUrl")
    source_url = (
        TM_SITE + relative_url
        if isinstance(relative_url, str) and relative_url.startswith("/")
        else membership["club"]["transfermarkt_url"]
    )
    player_identity = {
        "name": str(player.get("name") or "").strip(),
        "nationality": nationality,
        "date_of_birth": dob,
    }
    fc = _match_fc27_player(player_identity, fc27_index)
    fc_attributes = _json_dict(fc.get("attributes")) if fc else {}
    fc_id = int(fc["ea_player_id"]) if fc else None
    fc_overall = int(fc["overall"]) if fc else None
    fc_potential = int(fc["potential"]) if fc and fc.get("potential") is not None else None
    fc_position = str(fc.get("position") or "") if fc else None
    club = membership["club"]
    shirt_number = (
        membership["squad_row"].get("shirtNumber")
        or membership["squad_row"].get("shirt_number")
        or membership["squad_row"].get("number")
    )
    tm_data = {
        "transfermarkt_player_id": player_id,
        "transfermarkt_club_id": str(club["transfermarkt_id"]),
        "transfermarkt_squad_season": SEASON_LABEL,
        "transfermarkt_snapshot_date": date.today().isoformat(),
        "transfermarkt_age": life.get("age"),
        "transfermarkt_age_reference_date": date.today().isoformat(),
        "transfermarkt_market_value_eur": market_value,
        "transfermarkt_market_value_as_of": market_value_as_of.isoformat() if market_value_as_of else None,
        "transfermarkt_contract_until": (
            _as_date(attributes.get("contractUntil")).isoformat()
            if _as_date(attributes.get("contractUntil")) else None
        ),
        "transfermarkt_shirt_number": shirt_number,
        "transfermarkt_is_captain": bool(membership["squad_row"].get("isCaptain")),
        "roster_source": "Transfermarkt current squad API 2026/27",
        "rpl_roster_current": None,
    }
    raw_data = {**tm_data}
    baseline_input = {
        "source_id": "tm:world:" + str(club["league_code"]) + ":" + str(club["transfermarkt_id"]) + ":" + player_id,
        "name": player_identity["name"],
        "club_name": str(club["club_name"]),
        "country": str(club.get("country") or ""),
        "league_name": str(club.get("league_name") or ""),
        "league_code": str(club["league_code"]),
        "team_strength": int(club.get("team_strength") or 60),
        "date_of_birth": dob,
        "source_position": position,
        "market_value_eur": market_value,
        "market_value_as_of": market_value_as_of,
        "source_url": source_url,
        "raw_data": raw_data,
        "fc27_player_id": fc_id,
        "fc27_position": fc_position,
        "fc27_overall": fc_overall,
        "fc27_potential": fc_potential,
        "fc27_attributes": fc_attributes,
        "ea_source_url": fc.get("source_url") if fc else None,
    }
    values = build_baseline_values(baseline_input)
    if fc_id and fc_potential is not None:
        values["baseline_potential"] = max(int(values["baseline_overall"]), fc_potential)
        values["baseline_research"] = {
            **_json_dict(values.get("baseline_research")),
            "potential_source": "EA SPORTS FC 27 official Career Mode database",
        }
    if market_value:
        values["baseline_market_value"] = market_value
        values["baseline_market_value_source"] = "Transfermarkt"
        values["baseline_market_value_as_of"] = market_value_as_of
    values["baseline_source_name"] = "Transfermarkt API 2026/27"
    values["baseline_source_url"] = source_url
    values["baseline_captured_at"] = None
    return {
        "source_id": baseline_input["source_id"],
        "club_source_id": str(club["source_id"]),
        "name": player_identity["name"],
        "date_of_birth": dob,
        "nationality": nationality,
        "position": position,
        "market_value_eur": market_value,
        "market_value_as_of": market_value_as_of,
        "source_name": "Transfermarkt API 2026/27",
        "source_url": source_url,
        "raw_data": raw_data,
        "fc27_player_id": fc_id,
        "fc27_position": fc_position,
        "fc27_overall": fc_overall,
        "fc27_potential": fc_potential,
        "fc27_attributes": fc_attributes,
        "baseline": values,
    }


def import_missing_league_rosters() -> dict:
    with connection() as conn:
        clubs = conn.execute(
            """SELECT p.source_id,p.club_name,p.country,p.league_name,p.league_code,
                      p.team_strength,
                      c.raw_data->>'transfermarkt_id' AS transfermarkt_id,
                      coalesce(
                        c.raw_data->>'transfermarkt_url',
                        'https://www.transfermarkt.com/' || lower(replace(p.club_name,' ','-'))
                          || '/kader/verein/' || (c.raw_data->>'transfermarkt_id')
                          || '/saison_id/' || %s
                      ) AS transfermarkt_url
               FROM sm27_club_pool p
               JOIN world_club_catalog c ON c.source_id=p.source_id
               WHERE p.league_code IS NOT NULL
                 AND p.league_code<>'RUS-L1'
                 AND nullif(c.raw_data->>'transfermarkt_id','') IS NOT NULL
                 AND NOT EXISTS (
                     SELECT 1 FROM world_player_catalog w
                     WHERE w.club_source_id=p.source_id
                 )
                 AND (
                     c.raw_data->>'sm27_missing_roster_attempted_at' IS NULL
                     OR c.raw_data->>'sm27_missing_roster_attempted_at'
                        < (current_date-%s)::text
                 )
               ORDER BY p.league_level,p.league_code,p.club_name""",
            (str(SEASON_ID), RETRY_DAYS),
        ).fetchall()
        fc27_rows = conn.execute(
            """SELECT ea_player_id,display_name,name_key,nationality,club_name,
                      position,overall,potential,attributes,source_url,raw_data
               FROM fc27_player_catalog"""
        ).fetchall()
        all_club_ids = conn.execute(
            """SELECT p.source_id,c.raw_data->>'transfermarkt_id' AS transfermarkt_id
               FROM sm27_club_pool p
               JOIN world_club_catalog c ON c.source_id=p.source_id
               WHERE nullif(c.raw_data->>'transfermarkt_id','') IS NOT NULL"""
        ).fetchall()

    if not clubs:
        return {
            "candidate_clubs": 0, "imported_clubs": 0, "players": 0,
            "market_values": 0, "ea_matches": 0, "skipped_clubs": 0,
            "message": "No retry-eligible empty club rosters with Transfermarkt IDs",
        }

    clubs = [dict(row) for row in clubs]
    clubs_by_tm_id = {str(row["transfermarkt_id"]): row for row in clubs}
    all_pool_tm_ids = {str(row["transfermarkt_id"]): str(row["source_id"]) for row in all_club_ids}
    fc27_index = _fc27_name_index([dict(row) for row in fc27_rows])

    squad_results: dict[str, list[dict]] = {}
    club_errors: dict[str, str] = {}
    roster_memberships: dict[str, list[dict]] = defaultdict(list)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [executor.submit(_load_squad, club) for club in clubs]
        for future in as_completed(futures):
            club, squad, error = future.result()
            tm_club_id = str(club["transfermarkt_id"])
            if error:
                club_errors[str(club["source_id"])] = error
                continue
            squad_results[str(club["source_id"])] = squad
            for squad_row in squad:
                player_id = squad_row.get("playerId") or squad_row.get("id")
                if player_id is None:
                    continue
                roster_memberships[str(player_id)].append({
                    "club": club,
                    "squad_row": squad_row,
                })

    player_ids = sorted(roster_memberships)
    player_by_id: dict[str, dict] = {}
    api_errors = 0
    for start in range(0, len(player_ids), PLAYER_BATCH_SIZE):
        chunk = player_ids[start:start + PLAYER_BATCH_SIZE]
        try:
            payload = _api_data("/players", [("ids[]", player_id) for player_id in chunk])
            rows = payload if isinstance(payload, list) else (payload or {}).get("players", [])
            for player in rows or []:
                if isinstance(player, dict) and player.get("id") is not None:
                    player_by_id[str(player["id"])] = player
        except Exception as error:
            api_errors += 1
            LOGGER.warning("Transfermarkt player hydration batch failed (%s): %s", start, error)

    attributes_data = {}
    try:
        attributes_data = _api_data("/attributes") or {}
    except Exception as error:
        LOGGER.warning("Transfermarkt attributes lookup failed: %s", error)
    countries = {
        str(row.get("id")): str(row.get("name"))
        for row in (attributes_data.get("countries") or [])
        if isinstance(row, dict) and row.get("id") is not None and row.get("name")
    }
    positions = {
        str(row.get("id")): row
        for row in (attributes_data.get("positions") or [])
        if isinstance(row, dict) and row.get("id") is not None
    }

    records: list[dict] = []
    current_membership_counts: dict[str, int] = defaultdict(int)
    for player_id, memberships in roster_memberships.items():
        player = player_by_id.get(player_id)
        if not player:
            continue
        assigned_club_id = _current_club_id(player)
        membership = None
        if assigned_club_id:
            if assigned_club_id not in all_pool_tm_ids:
                continue
            if assigned_club_id in clubs_by_tm_id:
                membership = next(
                    (
                        item for item in memberships
                        if str(item["club"]["transfermarkt_id"]) == assigned_club_id
                    ),
                    None,
                )
            else:
                # The player is currently registered at an already-populated club.
                continue
        elif len(memberships) == 1:
            membership = memberships[0]
        if membership is None:
            continue

        record = _player_record(player, membership, countries, positions, fc27_index)
        if not record["name"]:
            continue
        if record["source_id"] in {row["source_id"] for row in records}:
            continue
        records.append(record)
        current_membership_counts[str(membership["club"]["source_id"])] += 1

    accepted_clubs = {
        source_id for source_id, count in current_membership_counts.items()
        if count >= MIN_CLUB_PLAYERS
    }
    records = [
        record for record in records
        if record["club_source_id"] in accepted_clubs
    ]
    accepted_counts: dict[str, int] = defaultdict(int)
    for record in records:
        accepted_counts[record["club_source_id"]] += 1

    if not records:
        errors = {
            club["club_name"]: club_errors.get(str(club["source_id"]), "No verified current squad")
            for club in clubs
        }
        with connection() as conn:
            for club in clubs:
                error = errors[club["club_name"]]
                conn.execute(
                    """UPDATE world_club_catalog
                       SET raw_data=coalesce(raw_data,'{}'::jsonb)||jsonb_build_object(
                           'sm27_missing_roster_attempted_at',%s::text,
                           'sm27_missing_roster_import_status','skipped',
                           'sm27_missing_roster_import_note',%s::text
                       ),updated_at=now()
                       WHERE source_id=%s""",
                    (date.today().isoformat(), error[:400], club["source_id"]),
                )
        return {
            "candidate_clubs": len(clubs), "imported_clubs": 0, "players": 0,
            "market_values": 0, "ea_matches": 0, "skipped_clubs": len(clubs),
            "player_hydration_errors": api_errors,
        }

    world_rows = []
    baseline_rows = []
    market_values = 0
    ea_matches = 0
    for record in records:
        values = record["baseline"]
        if record["market_value_eur"] > 0:
            market_values += 1
        if record["fc27_player_id"] is not None:
            ea_matches += 1
        world_rows.append((
            record["source_id"], record["club_source_id"], record["name"],
            record["date_of_birth"], record["nationality"], record["position"],
            record["market_value_eur"], record["market_value_as_of"], record["source_name"],
            record["source_url"], Jsonb(record["raw_data"]), record["fc27_player_id"],
        ))
        baseline_rows.append((
            record["source_id"], record["club_source_id"], record["name"],
            record["date_of_birth"], record["nationality"], record["position"],
            record["market_value_eur"], record["market_value_as_of"], record["source_name"],
            record["source_url"], Jsonb(record["raw_data"]),
            record["fc27_player_id"], record["fc27_position"], record["fc27_overall"],
            record["fc27_potential"], Jsonb(record["fc27_attributes"]),
            int(values["baseline_age"]), values["baseline_position"],
            int(values["baseline_overall"]), int(values["baseline_potential"]),
            int(values["baseline_market_value"]), values["baseline_market_value_as_of"],
            values["baseline_market_value_source"], int(values["baseline_weekly_wage"]),
            values["baseline_contract_end"], Jsonb(values["baseline_attributes"]),
            values["baseline_profile_source"], values["baseline_source_name"],
            values["baseline_source_url"], Jsonb(values["baseline_research"]),
            values["baseline_wage_source"], values["baseline_model_version"],
        ))

    with connection() as conn:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO world_player_catalog(
                       source_id,club_source_id,name,date_of_birth,nationality,position,
                       market_value_eur,market_value_as_of,source_name,source_url,raw_data,fc27_player_id
                   ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(source_id) DO NOTHING""",
                world_rows,
            )
            cursor.executemany(
                """INSERT INTO sm27_player_baseline_catalog(
                       source_id,club_source_id,name,date_of_birth,nationality,source_position,
                       market_value_eur,market_value_as_of,source_name,source_url,raw_data,
                       fc27_player_id,fc27_position,fc27_overall,fc27_potential,fc27_attributes,
                       baseline_age,baseline_position,baseline_overall,baseline_potential,
                       baseline_market_value,baseline_market_value_as_of,baseline_market_value_source,
                       baseline_weekly_wage,baseline_contract_end,baseline_attributes,
                       baseline_profile_source,baseline_source_name,baseline_source_url,
                       baseline_research,baseline_wage_source,baseline_model_version,baseline_captured_at
                   ) VALUES(
                       %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                       %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()
                   )
                   ON CONFLICT(source_id) DO NOTHING""",
                baseline_rows,
            )

        club_results = []
        for club in clubs:
            source_id = str(club["source_id"])
            imported_count = accepted_counts.get(source_id, 0)
            if imported_count:
                avg_row = conn.execute(
                    """SELECT round(avg(b.baseline_overall))::int AS avg_overall
                       FROM sm27_player_baseline_catalog b
                       WHERE b.club_source_id=%s""",
                    (source_id,),
                ).fetchone()
                average = int(avg_row["avg_overall"] or club.get("team_strength") or 60)
                conn.execute(
                    """UPDATE sm27_club_pool
                       SET has_squad=true,squad_count=%s,team_strength=%s,
                           fifa_stars=greatest(0.5,least(5.0,round(((%s-40)/5.0)::numeric)/2.0)),
                           rating_basis='Transfermarkt 2026/27 + EA FC 27 / SM27 baseline',
                           updated_at=now()
                       WHERE source_id=%s""",
                    (imported_count, average, average, source_id),
                )
                status = "succeeded"
                note = str(imported_count) + " current registered players"
            else:
                status = "skipped"
                note = club_errors.get(source_id, "Current registered players below 18")
            conn.execute(
                """UPDATE world_club_catalog
                   SET raw_data=coalesce(raw_data,'{}'::jsonb)||jsonb_build_object(
                       'sm27_missing_roster_attempted_at',%s::text,
                       'sm27_missing_roster_import_status',%s::text,
                       'sm27_missing_roster_import_note',%s::text
                   ),updated_at=now()
                   WHERE source_id=%s""",
                (date.today().isoformat(), status, note[:400], source_id),
            )
            club_results.append({
                "club": club["club_name"],
                "league": club["league_code"],
                "players": imported_count,
                "status": status,
            })

    imported_clubs = sum(1 for item in club_results if item["status"] == "succeeded")
    return {
        "candidate_clubs": len(clubs),
        "imported_clubs": imported_clubs,
        "players": len(world_rows),
        "market_values": market_values,
        "ea_matches": ea_matches,
        "skipped_clubs": len(clubs) - imported_clubs,
        "player_hydration_errors": api_errors,
        "club_results": club_results,
        "snapshot_date": date.today().isoformat(),
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    result = import_missing_league_rosters()
    LOGGER.info("Missing-league roster import completed: %s", result)
