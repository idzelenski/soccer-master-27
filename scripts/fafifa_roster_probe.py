from __future__ import annotations

import concurrent.futures
import json
import re
import time
import urllib.request
from html import unescape

BASE = "https://fafifa.com"
LEAGUES = {
    "Premier League": "premier-league",
    "Bundesliga": "bundesliga",
    "Serie A": "serie-a",
    "Ligue 1": "ligue-1",
    "La Liga": "la-liga",
}

def get(url: str) -> str:
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "SoccerMaster27/0.1 (player catalog QA; https://github.com/idzelenski/soccer-master-27)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=30) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status} for {url}")
                return response.read().decode("utf-8", "replace")
        except Exception as exc:
            last = exc
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"Could not fetch {url}: {last}")

def jsonld(html: str) -> list[dict]:
    found = []
    for raw in re.findall(r'<script[^>]+type="application/ld\\+json"[^>]*>(.*?)</script>', html, re.I | re.S):
        try:
            value = json.loads(unescape(raw))
            if isinstance(value, dict):
                found.append(value)
            elif isinstance(value, list):
                found.extend(v for v in value if isinstance(v, dict))
        except Exception:
            pass
    return found

def league_teams(route: str) -> list[str]:
    html = get(f"{BASE}/league/{route}")
    links = re.findall(r'<a\\b[^>]*href="(/team/[^"#?]+)"', html, re.I)
    return list(dict.fromkeys(url for url in links if url.count("/") == 2))

def parse_rows(html: str) -> list[dict]:
    rows = []
    for m in re.finditer(r'<div class="sq-row"([^>]*)>(.*?)</div>', html, re.I | re.S):
        attrs_raw, inside = m.groups()
        attrs = dict(re.findall(r'([a-z-]+)="([^"]*)"', attrs_raw, re.I))
        link = re.search(r'<a[^>]+class="sq-nm"[^>]+href="(/player/[^"]+)"[^>]*>(.*?)</a>', inside, re.I | re.S)
        if not link:
            continue
        slug, short_name = link.groups()
        image = re.search(r'/players/27/(\\d+)\\.webp', inside)
        flag = re.search(r'data-flag="([^"]+)"[^>]*title="([^"]+)"', inside)
        pos = re.search(r'class="posb"[^>]*>([^<]+)</span>', inside)
        face = re.findall(r'<span class="sq-st(?: [^"]*)?">([0-9]{1,2})</span>', inside, re.I)
        rows.append({
            "name": unescape(re.sub(r"<[^>]+>", "", short_name)).strip(),
            "slug": slug,
            "ea_id": int(image.group(1)) if image else None,
            "age": int(attrs["data-age"]) if attrs.get("data-age", "").isdigit() else None,
            "ovr": int(attrs["data-med"]) if attrs.get("data-med", "").isdigit() else None,
            "pot": int(attrs["data-pot"]) if attrs.get("data-pot", "").isdigit() else None,
            "value": int(attrs["data-value"]) if attrs.get("data-value", "").isdigit() else None,
            "wage": int(attrs["data-wage"]) if attrs.get("data-wage", "").isdigit() else None,
            "contract_year": int(attrs["data-fin"]) if attrs.get("data-fin", "").isdigit() else None,
            "nationality": flag.group(2) if flag else None,
            "position": pos.group(1).strip() if pos else None,
            "face": [int(v) for v in face[:6]],
        })
    return rows

def fetch_team(url: str):
    html = get(BASE + url)
    meta = next((x for x in jsonld(html) if x.get("@type") == "SportsTeam"), {})
    rows = parse_rows(html)
    return {
        "url": url,
        "club": meta.get("name"),
        "league": (meta.get("memberOf") or {}).get("name"),
        "rows": rows,
        "count": len(rows),
        "header_count": int(re.search(r'<a href="#plantilla">Squad.*?([0-9]+)', html, re.S).group(1)) if re.search(r'<a href="#plantilla">Squad.*?([0-9]+)', html, re.S) else None,
    }

def main():
    jobs = {}
    for league, route in LEAGUES.items():
        teams = league_teams(route)
        print(f"LEAGUE {league}: {len(teams)} teams")
        for team in teams:
            jobs[team] = league
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futures = {pool.submit(fetch_team, url): (url, league) for url, league in jobs.items()}
        for future in concurrent.futures.as_completed(futures):
            url, league = futures[future]
            try:
                result = future.result()
                results.append((league, result))
            except Exception as exc:
                print(f"TEAM_ERROR {league} {url}: {exc}")
    for league in LEAGUES:
        subset = [r for l, r in results if l == league]
        count = sum(x["count"] for x in subset)
        unique = len({row["slug"] for team in subset for row in team["rows"]})
        ids = len({row["ea_id"] for team in subset for row in team["rows"] if row["ea_id"]})
        print(f"SUMMARY {league}: clubs={len(subset)} roster_rows={count} unique_profiles={unique} ea_ids={ids}")
        for team in sorted(subset, key=lambda x: x["club"] or "")[:3]:
            print("TEAM_SAMPLE", league, team["club"], "header_count=", team["header_count"], "rows=", team["count"], "first=", team["rows"][:2])
    total = sum(r["count"] for _, r in results)
    unique = len({row["slug"] for _, team in results for row in team["rows"]})
    print(f"TOTAL clubs={len(results)} roster_rows={total} unique_profiles={unique}")

if __name__ == "__main__":
    main()
