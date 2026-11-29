from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from json import JSONDecodeError
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from psycopg.types.json import Jsonb

from app.db import connection
from app.player_baselines import build_baseline_values

LOGGER = logging.getLogger("sm27.rpl.import")
TM_API = "https://tmapi.transfermarkt.technology"
TM_SITE = "https://www.transfermarkt.com"
SEASON_ID = 2026
SEASON_LABEL = "2026/27"
MIN_CLUB_PLAYERS = 18
MIN_TOTAL_PLAYERS = 350
POSITION_CODES = {"GK", "RB", "CB", "LB", "RWB", "LWB", "CDM", "CM", "CAM", "RM", "LM", "RW", "LW", "ST", "CF"}


def _api_data(path: str, params: list[tuple[str, str]] | None = None):
    url = TM_API + path
    if params:
        url += "?" + urlencode(params, doseq=True)
    last_error = None
    for attempt in range(3):
        request = Request(
            url,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": TM_SITE + "/",
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
            },
        )
        try:
            with urlopen(request, timeout=25) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict) or not payload.get("success"):
                raise RuntimeError("Transfermarkt returned an unsuccessful API envelope for " + path)
            return payload.get("data")
        except (HTTPError, URLError, TimeoutError, JSONDecodeError, RuntimeError) as error:
            last_error = error
            if isinstance(error, HTTPError) and error.code in {400, 404}:
                break
            if attempt < 2:
                time.sleep(1.0 + attempt * 1.5)
    raise RuntimeError("Transfermarkt API request failed for " + path + ": " + str(last_error))


def _name_key(value: str | None) -> str:
    value = unicodedata.normalize("NFKD", value or "").casefold()
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]", "", value)


def _as_date(value):
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _json_dict(value) -> dict:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _country_name(player: dict, countries: dict[str, str]) -> str | None:
    details = player.get("nationalityDetails") or {}
    nationalities = details.get("nationalities") or {}
    if isinstance(nationalities, dict):
        nationality_id = nationalities.get("nationalityId") or nationalities.get("id")
    elif isinstance(nationalities, list) and nationalities:
        first = nationalities[0]
        nationality_id = first.get("nationalityId") or first.get("id") if isinstance(first, dict) else first
    else:
        nationality_id = None
    if nationality_id is not None and countries.get(str(nationality_id)):
        return countries[str(nationality_id)]
    for key in ("nationality", "name"):
        value = details.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _position_code(player: dict, positions: dict[str, dict]) -> str | None:
    attributes = player.get("attributes") or {}
    position = attributes.get("position") or {}
    if isinstance(position, dict):
        code = position.get("shortName") or position.get("short_name") or position.get("abbreviation")
        label = position.get("name") or ""
    else:
        code, label = None, str(position or "")
    if code:
        code = str(code).strip().upper()
        if code in POSITION_CODES:
            return code
    position_id = attributes.get("positionId")
    position_row = positions.get(str(position_id)) if position_id is not None else None
    if position_row:
        code = position_row.get("shortName") or position_row.get("short_name") or position_row.get("abbreviation")
        if code and str(code).strip().upper() in POSITION_CODES:
            return str(code).strip().upper()
        label = position_row.get("name") or label
    aliases = {
        "goalkeeper": "GK",
        "centre-back": "CB", "center-back": "CB", "left-back": "LB", "right-back": "RB",
        "defensive midfield": "CDM", "central midfield": "CM", "attacking midfield": "CAM",
        "left midfield": "LM", "right midfield": "RM", "left winger": "LW",
        "right winger": "RW", "centre-forward": "CF", "center-forward": "CF",
        "second striker": "CF", "striker": "ST",
    }
    label_key = str(label).strip().casefold()
    if label_key in aliases:
        return aliases[label_key]
    group = str(attributes.get("positionGroup") or "").upper()
    group_name = str(attributes.get("positionGroupName") or "").casefold()
    if group == "GOALKEEPER" or group_name == "goalkeeper":
        return "GK"
    if group in {"DEFENCE", "DEFENDER"} or group_name in {"defender", "defence"}:
        return "DF"
    if group in {"FORWARD", "ATTACK"} or group_name in {"striker", "forward"}:
        return "FW"
    if group in {"MIDFIELD", "MIDFIELDER"} or group_name == "midfielder":
        return "MF"
    return None


def _current_club_id(player: dict) -> str | None:
    assignments = player.get("clubAssignments") or []
    for assignment in assignments:
        if assignment.get("type") == "current" and assignment.get("clubId") not in (None, 0, "0"):
            return str(assignment.get("clubId"))
    return None


def _load_tm_rosters(clubs: list[dict]) -> tuple[list[dict], int]:
    clubs_by_tm_id = {str(row["transfermarkt_id"]): row for row in clubs}
    roster_memberships: dict[str, list[dict]] = defaultdict(list)

    def load_one(club: dict):
        data = _api_data(
            "/club/" + str(club["transfermarkt_id"]) + "/squad",
            [("season", str(SEASON_ID))],
        )
        squad = (data or {}).get("squad") if isinstance(data, dict) else None
        if not isinstance(squad, list):
            raise RuntimeError("Transfermarkt returned no squad array for " + str(club["club_name"]))
        return club, squad

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(load_one, club) for club in clubs]
        for future in as_completed(futures):
            club, squad = future.result()
            if len(squad) < MIN_CLUB_PLAYERS:
                raise RuntimeError(
                    "Transfermarkt returned only " + str(len(squad)) +
                    " squad rows for " + str(club["club_name"])
                )
            for member in squad:
                player_id = member.get("playerId") or member.get("id")
                if player_id is None:
                    continue
                roster_memberships[str(player_id)].append({
                    "club_source_id": str(club["source_id"]),
                    "club_name": str(club["club_name"]),
                    "transfermarkt_club_id": str(club["transfermarkt_id"]),
                    "club_row": club,
                    "squad_row": member,
                })

    player_ids = sorted(roster_memberships)
    player_by_id: dict[str, dict] = {}
    for start in range(0, len(player_ids), 200):
        chunk = player_ids[start:start + 200]
        params = [("ids[]", player_id) for player_id in chunk]
        payload = _api_data("/players", params)
        rows = payload if isinstance(payload, list) else (payload or {}).get("players", [])
        for player in rows or []:
            if isinstance(player, dict) and player.get("id") is not None:
                player_by_id[str(player["id"])] = player

    countries_data = _api_data("/attributes") or {}
    country_rows = countries_data.get("countries") or []
    position_rows = countries_data.get("positions") or []
    countries = {
        str(row.get("id")): str(row.get("name"))
        for row in country_rows
        if isinstance(row, dict) and row.get("id") is not None and row.get("name")
    }
    positions = {
        str(row.get("id")): row
        for row in position_rows
        if isinstance(row, dict) and row.get("id") is not None
    }

    records: list[dict] = []
    clubs_by_source = {str(row["source_id"]): row for row in clubs}
    for player_id, memberships in roster_memberships.items():
        player = player_by_id.get(player_id)
        if not player:
            continue
        assigned_club_id = _current_club_id(player)
        membership = None
        if assigned_club_id and assigned_club_id in clubs_by_tm_id:
            membership = next(
                (
                    item for item in memberships
                    if item["transfermarkt_club_id"] == assigned_club_id
                ),
                None,
            )
            if membership is None:
                assigned_club = clubs_by_tm_id[assigned_club_id]
                membership = {
                    "club_source_id": str(assigned_club["source_id"]),
                    "club_name": str(assigned_club["club_name"]),
                    "transfermarkt_club_id": assigned_club_id,
                    "club_row": assigned_club,
                    "squad_row": memberships[0]["squad_row"],
                }
        elif assigned_club_id:
            # The club page can still list a player loaned out of the RPL.
            continue
        else:
            membership = memberships[0]
        if not membership:
            continue

        life = player.get("lifeDates") or {}
        attributes = player.get("attributes") or {}
        market = (player.get("marketValueDetails") or {}).get("current") or {}
        currency = str(market.get("currency") or "EUR").upper()
        value = int(market.get("value") or 0) if currency == "EUR" else 0
        value_date = _as_date(market.get("determined"))
        relative_url = player.get("relativeUrl")
        profile_url = TM_SITE + relative_url if isinstance(relative_url, str) and relative_url.startswith("/") else None
        dob = _as_date(life.get("dateOfBirth"))
        roster_row = membership["squad_row"]
        records.append({
            "transfermarkt_player_id": player_id,
            "club_source_id": membership["club_source_id"],
            "club_name": membership["club_name"],
            "club_row": membership["club_row"],
            "name": str(player.get("name") or "").strip(),
            "date_of_birth": dob,
            "nationality": _country_name(player, countries),
            "position": _position_code(player, positions),
            "market_value_eur": value,
            "market_value_as_of": value_date,
            "transfermarkt_age": life.get("age"),
            "contract_end": _as_date(attributes.get("contractUntil")),
            "shirt_number": roster_row.get("shirtNumber") or roster_row.get("shirt_number") or roster_row.get("number"),
            "is_captain": bool(roster_row.get("isCaptain")),
            "source_url": profile_url or membership["club_row"]["transfermarkt_url"],
        })

    records = [row for row in records if row["name"] and row["club_source_id"]]
    counts = defaultdict(int)
    for row in records:
        counts[row["club_source_id"]] += 1
    for club in clubs:
        if counts[str(club["source_id"])] < MIN_CLUB_PLAYERS:
            raise RuntimeError(
                "Transfermarkt current-registration check left only " +
                str(counts[str(club["source_id"])]) + " players at " + str(club["club_name"])
            )
    if len(records) < MIN_TOTAL_PLAYERS:
        raise RuntimeError(
            "Transfermarkt returned only " + str(len(records)) +
            " unique RPL players; refusing a partial catalog import"
        )
    return records, len(roster_memberships)


def _choose_existing(record: dict, existing_by_club: dict, existing_by_name: dict, used: set[str]):
    name = _name_key(record["name"])
    nationality = (record.get("nationality") or "").casefold()
    dob = record.get("date_of_birth")
    club_candidates = [
        row for row in existing_by_club.get((record["club_source_id"], name), [])
        if str(row["source_id"]) not in used
    ]
    if dob:
        exact = [row for row in club_candidates if _as_date(row.get("date_of_birth")) == dob]
        if len(exact) == 1:
            return exact[0]
    if nationality:
        exact = [
            row for row in club_candidates
            if (row.get("nationality") or "").casefold() == nationality
        ]
        if len(exact) == 1:
            return exact[0]
    if len(club_candidates) == 1:
        return club_candidates[0]

    global_candidates = [
        row for row in existing_by_name.get(name, [])
        if str(row["source_id"]) not in used
    ]
    if dob:
        exact = [
            row for row in global_candidates
            if _as_date(row.get("date_of_birth")) == dob
            and (not nationality or (row.get("nationality") or "").casefold() == nationality)
        ]
        if len(exact) == 1:
            return exact[0]
    return None


def _calibrate_rpl_model_profile(values: dict, fc27_player_id) -> dict:
    """Conservatively calibrate only SM27-derived RPL ratings; never change EA or researched profiles."""
    profile_source = str(values.get("baseline_profile_source") or "")
    if fc27_player_id or "model estimate" not in profile_source.casefold():
        return values

    original_overall = int(values.get("baseline_overall") or 0)
    calibrated_overall = min(80, original_overall)
    delta = max(0, original_overall - calibrated_overall)
    if delta:
        attributes = _json_dict(values.get("baseline_attributes"))
        adjusted = {}
        for key, raw_value in attributes.items():
            try:
                adjusted[key] = max(20, int(raw_value) - delta)
            except (TypeError, ValueError):
                adjusted[key] = raw_value
        values["baseline_attributes"] = adjusted

    potential = int(values.get("baseline_potential") or calibrated_overall)
    values["baseline_overall"] = calibrated_overall
    values["baseline_potential"] = min(90, max(calibrated_overall, potential))
    values["baseline_profile_source"] = (
        "SM27 model estimate — RPL-calibrated ceiling 80 (not EA FC 27)"
    )
    values["baseline_model_version"] = "sm27-rpl-transfermarkt-calibrated-v2"
    research = _json_dict(values.get("baseline_research"))
    research.update({
        "rpl_model_rating_ceiling": 80,
        "rpl_model_potential_ceiling": 90,
        "rating_type": "SM27 model estimate",
    })
    values["baseline_research"] = research
    return values


def _prepare_rows(records: list[dict], existing_rows: list[dict], baseline_rows: list[dict]):
    existing_by_id = {str(row["source_id"]): row for row in existing_rows}
    baseline_by_id = {str(row["source_id"]): row for row in baseline_rows}
    existing_by_club: dict[tuple[str, str], list[dict]] = defaultdict(list)
    existing_by_name: dict[str, list[dict]] = defaultdict(list)
    for row in existing_rows:
        key = _name_key(row.get("name"))
        existing_by_club[(str(row["club_source_id"]), key)].append(row)
        existing_by_name[key].append(row)

    used: set[str] = set()
    world_rows: list[tuple] = []
    baseline_updates: list[tuple] = []
    new_players = 0
    market_values = 0
    for record in records:
        old = _choose_existing(record, existing_by_club, existing_by_name, used)
        source_id = str(old["source_id"]) if old else "tm:rpl:" + str(record["transfermarkt_player_id"])
        if source_id in used:
            raise RuntimeError("Duplicate Transfermarkt identity mapping for " + record["name"])
        used.add(source_id)
        if not old:
            new_players += 1
        old_baseline = baseline_by_id.get(source_id) or {}
        old_raw = _json_dict(old.get("raw_data")) if old else {}
        old_baseline_raw = _json_dict(old_baseline.get("raw_data"))
        tm_value = int(record.get("market_value_eur") or 0)
        if tm_value > 0:
            market_values += 1

        tm_data = {
            "transfermarkt_player_id": str(record["transfermarkt_player_id"]),
            "transfermarkt_age": record.get("transfermarkt_age"),
            "transfermarkt_age_reference_date": date.today().isoformat(),
            "transfermarkt_market_value_eur": tm_value,
            "transfermarkt_market_value_as_of": (
                record["market_value_as_of"].isoformat() if record.get("market_value_as_of") else None
            ),
            "transfermarkt_contract_until": (
                record["contract_end"].isoformat() if record.get("contract_end") else None
            ),
            "transfermarkt_shirt_number": record.get("shirt_number"),
            "transfermarkt_is_captain": bool(record.get("is_captain")),
            "transfermarkt_squad_season": SEASON_LABEL,
            "transfermarkt_snapshot_date": date.today().isoformat(),
            "rpl_roster_current": True,
            "rpl_roster_season": SEASON_LABEL,
        }
        raw_data = {**old_raw, **tm_data}
        club = record["club_row"]
        world_fc27_id = old.get("fc27_player_id") if old else None
        baseline_fc27_id = old_baseline.get("fc27_player_id")
        fc27_id = baseline_fc27_id or world_fc27_id
        fc27_attributes = _json_dict(old_baseline.get("fc27_attributes"))
        baseline_input = {
            "source_id": source_id,
            "name": record["name"],
            "club_name": record["club_name"],
            "country": club.get("country") or "Russia",
            "league_name": club.get("league_name") or "Russian Premier League",
            "league_code": "RUS-L1",
            "team_strength": club.get("team_strength") or 65,
            "date_of_birth": record.get("date_of_birth"),
            "source_position": record.get("position"),
            "market_value_eur": tm_value,
            "market_value_as_of": record.get("market_value_as_of"),
            "source_url": record.get("source_url"),
            "raw_data": raw_data,
            "fc27_player_id": fc27_id,
            "fc27_position": old_baseline.get("fc27_position"),
            "fc27_overall": old_baseline.get("fc27_overall"),
            "fc27_attributes": fc27_attributes,
            "ea_source_url": old_baseline.get("ea_source_url"),
        }
        values = build_baseline_values(baseline_input)

        old_profile = str(old_baseline.get("baseline_profile_source") or "")
        keep_curated_profile = bool(old_baseline) and bool(old_profile) and (
            "model estimate" not in old_profile.casefold()
            and "deterministic" not in old_profile.casefold()
        ) and not fc27_id
        if keep_curated_profile:
            for field in (
                "baseline_position", "baseline_overall", "baseline_potential",
                "baseline_attributes", "baseline_profile_source", "baseline_source_name",
                "baseline_source_url",
            ):
                if old_baseline.get(field) is not None:
                    values[field] = old_baseline[field]
        if old_baseline.get("baseline_research"):
            preserved_research = _json_dict(old_baseline.get("baseline_research"))
            preserved_research.update(_json_dict(values.get("baseline_research")))
            values["baseline_research"] = preserved_research

        values = _calibrate_rpl_model_profile(values, fc27_id)

        if tm_value > 0:
            values["baseline_market_value"] = tm_value
            values["baseline_market_value_source"] = "Transfermarkt"
            values["baseline_market_value_as_of"] = record.get("market_value_as_of")
        elif old_baseline.get("baseline_market_value_source") == "Transfermarkt":
            values["baseline_market_value"] = 0
            values["baseline_market_value_source"] = "Transfermarkt — no published value"
            values["baseline_market_value_as_of"] = None
        elif old_baseline.get("baseline_market_value") is not None:
            values["baseline_market_value"] = old_baseline["baseline_market_value"]
            values["baseline_market_value_source"] = old_baseline.get("baseline_market_value_source") or "SM27 estimate"
            values["baseline_market_value_as_of"] = old_baseline.get("baseline_market_value_as_of")
        if old_baseline.get("baseline_weekly_wage") is not None and old_baseline.get("baseline_wage_source") not in (None, "SM27 career wage model"):
            values["baseline_weekly_wage"] = old_baseline["baseline_weekly_wage"]
            values["baseline_wage_source"] = old_baseline["baseline_wage_source"]
        if record.get("contract_end"):
            values["baseline_contract_end"] = record["contract_end"]
        elif old_baseline.get("baseline_contract_end"):
            values["baseline_contract_end"] = old_baseline["baseline_contract_end"]

        value_date = values.get("baseline_market_value_as_of")
        if isinstance(value_date, str):
            value_date = _as_date(value_date)
        research = _json_dict(values.get("baseline_research"))
        research.update({
            "market_value_source": values.get("baseline_market_value_source"),
            "transfermarkt_player_id": str(record["transfermarkt_player_id"]),
            "transfermarkt_snapshot_date": date.today().isoformat(),
            "transfermarkt_market_value_as_of": (
                record["market_value_as_of"].isoformat() if record.get("market_value_as_of") else None
            ),
        })
        values["baseline_research"] = research
        baseline_raw = {**old_baseline_raw, **tm_data}

        world_rows.append((
            source_id, record["club_source_id"], record["name"], record.get("date_of_birth"),
            record.get("nationality"), record.get("position"), tm_value, record.get("market_value_as_of"),
            "Transfermarkt API 2026/27", record.get("source_url"), Jsonb(raw_data), fc27_id,
        ))
        baseline_updates.append((
            source_id, record["club_source_id"], record["name"], record.get("date_of_birth"),
            record.get("nationality"), record.get("position"), tm_value, record.get("market_value_as_of"),
            "Transfermarkt API 2026/27", record.get("source_url"), Jsonb(baseline_raw),
            fc27_id, old_baseline.get("fc27_position"), old_baseline.get("fc27_overall"),
            old_baseline.get("fc27_potential"), Jsonb(fc27_attributes),
            int(values["baseline_age"]), values["baseline_position"], int(values["baseline_overall"]),
            int(values["baseline_potential"]), int(values["baseline_market_value"]),
            value_date, values["baseline_market_value_source"], int(values["baseline_weekly_wage"]),
            values["baseline_contract_end"], Jsonb(values["baseline_attributes"]),
            values["baseline_profile_source"], values["baseline_source_name"], values["baseline_source_url"],
            Jsonb(research), values["baseline_wage_source"], values["baseline_model_version"],
        ))
    return world_rows, baseline_updates, new_players, market_values


def import_rpl_transfermarkt() -> dict:
    with connection() as conn:
        clubs = conn.execute(
            """SELECT p.source_id,p.club_name,p.country,p.league_name,p.league_code,
                      p.team_strength,c.raw_data->>'transfermarkt_id' AS transfermarkt_id,
                      c.raw_data->>'transfermarkt_url' AS transfermarkt_url
               FROM sm27_club_pool p
               JOIN world_club_catalog c ON c.source_id=p.source_id
               WHERE p.league_code='RUS-L1'
               ORDER BY p.club_name"""
        ).fetchall()
        existing_rows = conn.execute(
            """SELECT w.source_id,w.club_source_id,w.name,w.date_of_birth,w.nationality,
                      w.position,w.fc27_player_id,w.raw_data
               FROM world_player_catalog w
               JOIN sm27_club_pool c ON c.source_id=w.club_source_id
               WHERE c.league_code='RUS-L1'"""
        ).fetchall()
        baseline_rows = conn.execute(
            """SELECT b.*,fc.source_url AS ea_source_url
               FROM sm27_player_baseline_catalog b
               JOIN sm27_club_pool c ON c.source_id=b.club_source_id
               LEFT JOIN fc27_player_catalog fc ON fc.ea_player_id=b.fc27_player_id
               WHERE c.league_code='RUS-L1'"""
        ).fetchall()

    if len(clubs) != 16:
        raise RuntimeError("RPL catalog must contain exactly 16 club records before import")
    if any(not club.get("transfermarkt_id") for club in clubs):
        missing = [club["club_name"] for club in clubs if not club.get("transfermarkt_id")]
        raise RuntimeError("Missing Transfermarkt club IDs: " + ", ".join(missing))

    records, roster_id_count = _load_tm_rosters([dict(club) for club in clubs])
    world_rows, baseline_updates, new_players, market_values = _prepare_rows(
        records, [dict(row) for row in existing_rows], [dict(row) for row in baseline_rows]
    )
    club_source_ids = [str(club["source_id"]) for club in clubs]
    if len(world_rows) < MIN_TOTAL_PLAYERS:
        raise RuntimeError("Refusing to write an incomplete RPL Transfermarkt snapshot")

    with connection() as conn:
        conn.execute(
            """UPDATE world_player_catalog w
               SET raw_data=coalesce(w.raw_data,'{}'::jsonb)||jsonb_build_object(
                     'rpl_roster_current',false,'rpl_roster_season','2026/27'::text
                   ),
                   updated_at=now()
               FROM sm27_club_pool c
               WHERE c.source_id=w.club_source_id AND c.league_code='RUS-L1'"""
        )
        conn.execute(
            """UPDATE sm27_player_baseline_catalog b
               SET raw_data=coalesce(b.raw_data,'{}'::jsonb)||jsonb_build_object(
                     'rpl_roster_current',false,'rpl_roster_season','2026/27'::text
                   )
               FROM sm27_club_pool c
               WHERE c.source_id=b.club_source_id AND c.league_code='RUS-L1'"""
        )
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO world_player_catalog(
                       source_id,club_source_id,name,date_of_birth,nationality,position,
                       market_value_eur,market_value_as_of,source_name,source_url,raw_data,fc27_player_id
                   ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(source_id) DO UPDATE SET
                       club_source_id=EXCLUDED.club_source_id,
                       name=EXCLUDED.name,date_of_birth=EXCLUDED.date_of_birth,
                       nationality=EXCLUDED.nationality,position=EXCLUDED.position,
                       market_value_eur=EXCLUDED.market_value_eur,
                       market_value_as_of=EXCLUDED.market_value_as_of,
                       source_name=EXCLUDED.source_name,source_url=EXCLUDED.source_url,
                       raw_data=coalesce(world_player_catalog.raw_data,'{}'::jsonb)||EXCLUDED.raw_data,
                       fc27_player_id=coalesce(world_player_catalog.fc27_player_id,EXCLUDED.fc27_player_id),
                       updated_at=now()""",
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
                   ON CONFLICT(source_id) DO UPDATE SET
                       club_source_id=EXCLUDED.club_source_id,
                       name=EXCLUDED.name,date_of_birth=EXCLUDED.date_of_birth,
                       nationality=EXCLUDED.nationality,source_position=EXCLUDED.source_position,
                       market_value_eur=EXCLUDED.market_value_eur,
                       market_value_as_of=EXCLUDED.market_value_as_of,
                       source_name=EXCLUDED.source_name,source_url=EXCLUDED.source_url,
                       raw_data=coalesce(sm27_player_baseline_catalog.raw_data,'{}'::jsonb)||EXCLUDED.raw_data,
                       fc27_player_id=coalesce(sm27_player_baseline_catalog.fc27_player_id,EXCLUDED.fc27_player_id),
                       fc27_position=coalesce(sm27_player_baseline_catalog.fc27_position,EXCLUDED.fc27_position),
                       fc27_overall=coalesce(sm27_player_baseline_catalog.fc27_overall,EXCLUDED.fc27_overall),
                       fc27_potential=coalesce(sm27_player_baseline_catalog.fc27_potential,EXCLUDED.fc27_potential),
                       fc27_attributes=CASE
                           WHEN sm27_player_baseline_catalog.fc27_attributes='{}'::jsonb
                           THEN EXCLUDED.fc27_attributes
                           ELSE sm27_player_baseline_catalog.fc27_attributes
                       END,
                       baseline_age=EXCLUDED.baseline_age,baseline_position=EXCLUDED.baseline_position,
                       baseline_overall=EXCLUDED.baseline_overall,baseline_potential=EXCLUDED.baseline_potential,
                       baseline_market_value=EXCLUDED.baseline_market_value,
                       baseline_market_value_as_of=EXCLUDED.baseline_market_value_as_of,
                       baseline_market_value_source=EXCLUDED.baseline_market_value_source,
                       baseline_weekly_wage=EXCLUDED.baseline_weekly_wage,
                       baseline_contract_end=EXCLUDED.baseline_contract_end,
                       baseline_attributes=EXCLUDED.baseline_attributes,
                       baseline_profile_source=EXCLUDED.baseline_profile_source,
                       baseline_source_name=EXCLUDED.baseline_source_name,
                       baseline_source_url=EXCLUDED.baseline_source_url,
                       baseline_research=EXCLUDED.baseline_research,
                       baseline_wage_source=EXCLUDED.baseline_wage_source,
                       baseline_model_version=EXCLUDED.baseline_model_version,
                       baseline_captured_at=now()""",
                baseline_updates,
            )
        conn.execute(
            """WITH squad_ratings AS (
                   SELECT b.club_source_id,count(*)::int AS squad_count,
                          round(avg(b.baseline_overall))::int AS avg_overall
                   FROM sm27_player_baseline_catalog b
                   WHERE b.club_source_id=ANY(%s)
                     AND coalesce((b.raw_data->>'rpl_roster_current')::boolean,false)
                   GROUP BY b.club_source_id
               )
               UPDATE sm27_club_pool p
               SET has_squad=coalesce(s.squad_count,0)>0,
                   squad_count=coalesce(s.squad_count,0),
                   team_strength=coalesce(s.avg_overall,p.team_strength),
                   fifa_stars=CASE WHEN s.avg_overall IS NULL THEN p.fifa_stars
                       ELSE greatest(0.5,least(5.0,round(((s.avg_overall-40)/5.0)::numeric)/2.0)) END,
                   rating_basis=CASE WHEN s.avg_overall IS NULL THEN p.rating_basis
                       ELSE 'Transfermarkt 2026/27 + EA FC 27 / researched / SM27 baseline' END,
                   updated_at=now()
               FROM (SELECT p2.source_id FROM sm27_club_pool p2 WHERE p2.source_id=ANY(%s)) all_clubs
               LEFT JOIN squad_ratings s ON s.club_source_id=all_clubs.source_id
               WHERE p.source_id=all_clubs.source_id""",
            (club_source_ids, club_source_ids),
        )

    return {
        "clubs": len(clubs),
        "players": len(world_rows),
        "players_new_to_catalog": new_players,
        "market_values_from_transfermarkt": market_values,
        "players_without_current_value": len(world_rows) - market_values,
        "transfermarkt_roster_ids": roster_id_count,
        "snapshot_date": date.today().isoformat(),
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    result = import_rpl_transfermarkt()
    LOGGER.info("RPL Transfermarkt import completed: %s", result)
