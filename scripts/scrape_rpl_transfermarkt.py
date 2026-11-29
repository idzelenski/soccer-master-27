#!/usr/bin/env python3
"""Read-only collection of the four missing 2026/27 RPL squads from Transfermarkt TMAPI.

This workflow runs from a temporary branch; no production database is changed here.
"""
from __future__ import annotations
import argparse, json, sys, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API = "https://tmapi.transfermarkt.technology"
SEASON = "2026"
CLUBS = {
    "sm27:rus:akron": {"name": "Akron Togliatti", "id": 71985, "slug": "akron-togliatti"},
    "sm27:rus:baltika": {"name": "Baltika Kaliningrad", "id": 2741, "slug": "baltika-kaliningrad"},
    "sm27:rus:dynamo-makhachkala": {"name": "Dynamo Makhachkala", "id": 75231, "slug": "dinamo-makhachkala"},
    "Q240444": {"name": "Akhmat Grozny", "id": 3725, "slug": "akhmat-grozny"},
    "Q17497": {"name": "Dynamo Moscow", "id": 121, "slug": "dinamo-moskau"},
    "Q220854": {"name": "Krasnodar", "id": 16704, "slug": "fc-krasnodar"},
    "Q29115": {"name": "Lokomotiv Moscow", "id": 932, "slug": "lokomotiv-moscow"},
    "Q182930": {"name": "Rostov", "id": 1083, "slug": "fc-rostov"},
    "Q170040": {"name": "Rubin Kazan", "id": 2698, "slug": "rubin-kazan"},
    "Q29112": {"name": "Spartak Moscow", "id": 232, "slug": "spartak-moscow"},
    "Q29108": {"name": "Zenit St. Petersburg", "id": 964, "slug": "zenit-st-petersburg"},
    "sm27:rus:fakel": {"name": "Fakel Voronezh", "id": 1124, "slug": "fakel-voronez"},
    "sm27:rus:orenburg": {"name": "Orenburg", "id": 14589, "slug": "fk-orenburg"},
    "Q176371": {"name": "CSKA Moscow", "id": 2410, "slug": "cska-moscow"},
    "Q274778": {"name": "Krylia Sovetov Samara", "id": 2696, "slug": "krylya-sovetov-samara"},
    "sm27:rus:rodina": {"name": "Rodina Moscow", "id": 59024, "slug": "rodina-moskau"},
}
POSITION_MAP = {
    "goalkeeper": "GK", "centre-back": "CB", "center-back": "CB",
    "left-back": "LB", "right-back": "RB", "left wing-back": "LWB",
    "right wing-back": "RWB", "defensive midfield": "CDM",
    "central midfield": "CM", "attacking midfield": "CAM",
    "left midfield": "LM", "right midfield": "RM", "left winger": "LW",
    "right winger": "RW", "centre-forward": "CF", "center-forward": "CF",
    "second striker": "ST", "striker": "ST",
}

def request_json(path: str, params=None):
    url = API + path + (("?" + urlencode(params)) if params else "")
    req = Request(url, headers={
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.transfermarkt.com/",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    })
    last = None
    for attempt in range(3):
        try:
            with urlopen(req, timeout=35) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict) or not payload.get("success"):
                raise RuntimeError(f"Transfermarkt rejected {path}: {payload!r}")
            return payload.get("data") or {}
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
            last = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Transfermarkt request failed for {path}: {last}") from last

def list_rows(payload, keys):
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in keys:
            if isinstance(payload.get(key), list):
                return [r for r in payload[key] if isinstance(r, dict)]
        if payload and all(isinstance(v, dict) for v in payload.values()):
            return list(payload.values())
    return []

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="data/rpl_transfermarkt_missing_2026_11.json")
    args = parser.parse_args()

    attributes = request_json("/attributes")
    country_rows = attributes.get("countries", []) if isinstance(attributes, dict) else []
    position_rows = attributes.get("positions", []) if isinstance(attributes, dict) else []
    countries = {str(r.get("id")): r for r in country_rows if isinstance(r, dict)}
    positions = {str(r.get("id")): r for r in position_rows if isinstance(r, dict)}

    squads, all_ids = {}, set()
    for club_source_id, club in CLUBS.items():
        data = request_json(f"/club/{club['id']}/squad", [("season", SEASON)])
        rows = list_rows(data, ("squad", "players", "items"))
        ids = {str(r.get("playerId") or r.get("player_id") or r.get("id") or "") for r in rows}
        ids.discard("")
        if not 18 <= len(ids) <= 45:
            raise RuntimeError(f"{club['name']}: implausible squad size {len(ids)}; refusing partial data")
        squads[club_source_id] = rows
        all_ids.update(ids)
        print(f"{club['name']}: {len(ids)} squad IDs", flush=True)

    profiles = {}
    ordered_ids = sorted(all_ids, key=int)
    for offset in range(0, len(ordered_ids), 80):
        batch = ordered_ids[offset:offset + 80]
        data = request_json("/players", [("ids[]", value) for value in batch])
        for profile in list_rows(data, ("players", "items", "results")):
            if profile.get("id") is not None:
                profiles[str(profile["id"])] = profile
        time.sleep(0.25)
    for player_id in sorted(all_ids - set(profiles), key=int):
        profiles[player_id] = request_json(f"/player/{player_id}")
        time.sleep(0.15)

    clubs_out, players_out = [], []
    for club_source_id, club in CLUBS.items():
        seen = set()
        for squad_row in squads[club_source_id]:
            player_id = str(squad_row.get("playerId") or squad_row.get("player_id") or squad_row.get("id") or "")
            if not player_id or player_id in seen:
                continue
            seen.add(player_id)
            profile = profiles.get(player_id)
            if not profile:
                raise RuntimeError(f"{club['name']}: missing player profile {player_id}")
            life = profile.get("lifeDates") or {}
            nat = profile.get("nationalityDetails") or {}
            nationalities = nat.get("nationalities") or {}
            attrs = profile.get("attributes") or {}
            mv = (profile.get("marketValueDetails") or {}).get("current") or {}
            position_id = attrs.get("positionId")
            position_name = (positions.get(str(position_id)) or {}).get("name")
            position = POSITION_MAP.get(str(position_name or "").casefold())
            if not position:
                group = str(attrs.get("positionGroupName") or "").casefold()
                position = "DF" if "def" in group else "MF" if "mid" in group else "FW" if "att" in group else None
            dob = life.get("dateOfBirth")
            nationality = (countries.get(str(nationalities.get("nationalityId"))) or {}).get("name")
            value = mv.get("value")
            if not dob or not nationality or not position:
                raise RuntimeError(
                    f"{club['name']}: incomplete TM identity {profile.get('name') or player_id}: "
                    f"DOB={bool(dob)}, nationality={bool(nationality)}, position={bool(position)}"
                )
            players_out.append({
                "transfermarkt_player_id": int(player_id),
                "club_source_id": club_source_id,
                "club_name": club["name"],
                "name": profile.get("name"),
                "date_of_birth": dob,
                "nationality": nationality,
                "second_nationality": (countries.get(str(nationalities.get("secondNationalityId"))) or {}).get("name"),
                "position": position,
                "position_name": position_name,
                "shirt_number": squad_row.get("shirtNumber") or squad_row.get("shirt_number"),
                "market_value_eur": int(value) if value is not None else None,
                "market_value_as_of": mv.get("determined"),
                "market_value_published": value is not None,
                "contract_until": attrs.get("contractUntil"),
                "source_url": "https://www.transfermarkt.com" + str(profile.get("relativeUrl") or f"/spieler/{player_id}"),
                "club_squad_url": f"https://www.transfermarkt.com/{club['slug']}/kader/verein/{club['id']}/saison_id/{SEASON}",
            })
        if len(seen) < 18:
            raise RuntimeError(f"{club['name']}: fewer than 18 unique current squad players")
        clubs_out.append({
            "source_id": club_source_id, "name": club["name"],
            "transfermarkt_club_id": club["id"], "season": "2026/27",
            "squad_count": len(seen),
            "source_url": f"https://www.transfermarkt.com/{club['slug']}/kader/verein/{club['id']}/saison_id/{SEASON}",
        })

    if len(players_out) != len(all_ids):
        raise RuntimeError("Hydrated player count differs from unique squad ID count")
    snapshot = {
        "source": "Transfermarkt tmapi", "competition": "RU1", "season": "2026/27",
        "club_count": len(clubs_out), "player_count": len(players_out),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "market_value_date_source": "Transfermarkt marketValueDetails.current.determined",
        "clubs": clubs_out, "players": players_out,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(players_out)} verified current Transfermarkt players to {out}", flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"RPL Transfermarkt collection failed: {exc}", file=sys.stderr)
        raise
