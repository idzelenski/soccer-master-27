from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import random
import re
import uuid
import unicodedata
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Connection, errors
from psycopg.types.json import Jsonb

from app.auth import (
    clear_session,
    current_manager,
    hash_password,
    issue_session,
    verify_password,
)
from app.catalog_exclusions import HISTORICAL_ROSTER_EXCLUSIONS, INVALID_DUPLICATE_WORLD_PLAYER_SOURCE_IDS
from app.config import settings
from app.db import close_pool, connection, migrate, startup_lock
from app.engine import (
    INJURY_CATALOG,
    clamp,
    estimate_transfer_value,
    league_schedule_dates,
    morale_overall_modifier,
    overall_from_market_value,
    player_match_fitness_modifier,
    dynamic_overall_modifier,
    overall_from_attribute_delta,
    apply_match_attribute_progress,
    calculate_team_hype_percentage,
    player_market_performance_multiplier,
    calculate_season_development,
    develop_attributes_for_season,
    potential_from_overall,
    round_robin,
    simulate_score,
)
from app.schemas import ContractRenewalIn, CreateSaveIn, IndividualTrainingIn, LoginIn, PositionTrainingIn, RegisterIn, TacticIn, TransferListingIn
from app.researched_profiles import get_researched_profile
from app.player_baselines import backfill_player_baseline_catalog
from app.uefa_draw import build_uefa_pot_draw

STATIC_DIR = Path(__file__).resolve().parent / "static"
LOGGER = logging.getLogger("sm27")
SEARCH_COMBINING_MARKS = "".join(chr(codepoint) for codepoint in range(0x0300, 0x0370))


def normalise_market_search(value: str | None) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    return "".join(char for char in decomposed if not unicodedata.combining(char))




def _json_safe_date(value: Any) -> Any:
    """Convert Python date values to JSON-compatible ISO strings."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _execute_values(
    conn: Connection,
    statement_prefix: str,
    statement_suffix: str,
    rows: list[tuple[Any, ...]],
    *,
    page_size: int = 500,
    casts: tuple[str, ...] | None = None,
) -> int:
    """Execute true multi-row SQL statements in bounded parameter batches.

    Unlike executemany(), each page is one SQL statement/Prisma operation.
    Keep pages below PostgreSQL's bind-parameter limit.
    """
    if not rows:
        return 0
    if page_size < 1:
        raise ValueError("page_size must be positive")
    column_count = len(rows[0])
    if column_count < 1 or any(len(row) != column_count for row in rows):
        raise ValueError("all bulk rows must have the same non-zero column count")
    row_casts = casts or tuple("" for _ in range(column_count))
    if len(row_casts) != column_count:
        raise ValueError("casts must contain one entry per column")
    row_placeholder = "(" + ",".join(
        f"%s{row_casts[index]}" for index in range(column_count)
    ) + ")"
    for offset in range(0, len(rows), page_size):
        page = rows[offset:offset + page_size]
        placeholders = ", ".join(row_placeholder for _ in page)
        params = tuple(value for row in page for value in row)
        conn.execute(statement_prefix + placeholders + statement_suffix, params)
    return len(rows)


def _round_kickoff(anchor: date, game_index: int) -> datetime:
    """Spread fixtures across Fri/Sat/Sun, or Tue/Wed/Thu for a midweek round."""
    slot = game_index % 3
    if anchor.weekday() == 4:
        match_day, hours = anchor + timedelta(days=(0, 1, 2)[slot]), (20, 17, 15)
    elif anchor.weekday() == 5:
        match_day, hours = anchor + timedelta(days=(-1, 0, 1)[slot]), (17, 14, 16)
    elif anchor.weekday() == 6:
        match_day, hours = anchor + timedelta(days=(-2, -1, 0)[slot]), (17, 14, 16)
    else:
        match_day, hours = anchor + timedelta(days=(-1, 0, 1)[slot]), (19, 19, 20)
    return datetime.combine(match_day, datetime.min.time()).replace(tzinfo=timezone.utc) + timedelta(hours=hours[slot])


def repair_legacy_schedules(conn: Connection) -> int:
    """Re-date untouched legacy seasons that put every matchday on the same weekday."""
    legacy = conn.execute(
        """SELECT f.game_state_id,f.tournament_id,f.season,t.name,t.country,
                  count(*) FILTER (WHERE f.status='completed')::int AS completed,
                  count(*) FILTER (WHERE f.status='scheduled')::int AS scheduled,
                  count(DISTINCT extract(dow FROM f.match_date)) FILTER (WHERE f.status='scheduled')::int AS weekdays,
                  count(DISTINCT f.matchday)::int AS rounds,
                  count(DISTINCT f.home_club_id)::int AS teams
           FROM fixtures f
           JOIN game_states gs ON gs.id=f.game_state_id
           JOIN tournaments t ON t.id=f.tournament_id
           WHERE gs.status='active' AND t.tournament_type='league'
           GROUP BY f.game_state_id,f.tournament_id,f.season,t.name,t.country
           HAVING count(*) FILTER (WHERE f.status='completed')=0
              AND count(*) FILTER (WHERE f.status='scheduled')>0
              AND count(DISTINCT extract(dow FROM f.match_date)) FILTER (WHERE f.status='scheduled')=1
              AND count(DISTINCT f.home_club_id)>=6
           ORDER BY f.game_state_id,t.name"""
    ).fetchall()
    updated = 0
    for competition in legacy:
        # The league must still have a complete untouched round-robin schedule.
        round_rows = conn.execute(
            """SELECT matchday,min(match_date)::date AS old_date,
                      array_agg(id ORDER BY home_club_id,away_club_id) AS fixture_ids
               FROM fixtures
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND status='scheduled'
               GROUP BY matchday ORDER BY matchday""",
            (competition["game_state_id"],competition["tournament_id"],competition["season"]),
        ).fetchall()
        if len(round_rows) != int(competition["rounds"]):
            continue
        season_year = int(str(competition["season"])[:4])
        anchors = league_schedule_dates(
            competition["name"],competition["country"] or "",season_year,len(round_rows)
        )
        if len(anchors) != len(round_rows):
            continue
        updates: list[tuple[datetime,str]] = []
        for round_index,(round_row,anchor) in enumerate(zip(round_rows,anchors)):
            fixture_ids = [str(item) for item in round_row["fixture_ids"]]
            for game_index,fixture_id in enumerate(fixture_ids):
                updates.append((_round_kickoff(anchor,game_index),fixture_id))
        if updates:
            with conn.cursor() as cursor:
                cursor.executemany(
                    """UPDATE fixtures SET match_date=%s
                       WHERE id=%s AND game_state_id=%s AND status='scheduled'""",
                    [(kickoff,fixture_id,competition["game_state_id"]) for kickoff,fixture_id in updates],
                )
            updated += len(updates)
            LOGGER.info(
                "Repaired legacy calendar for save %s, competition %s: %s scheduled fixtures",
                competition["game_state_id"],competition["name"],len(updates),
            )
    return updated


def _run_fc27_rating_import() -> None:
    try:
        from scripts.import_fc27_ratings import main as import_ratings
        import_ratings(settings.database_url)
        refreshed_lineups = refresh_ai_lineups()
        with connection() as conn:
            conn.execute(
                """UPDATE fc27_import_state SET status='succeeded',finished_at=now(),error_message=NULL
                   WHERE import_key='ratings'"""
            )
        LOGGER.info(
            "One-time FC 27 rating import completed; refreshed %s AI lineups",
            refreshed_lineups,
        )
    except Exception as error:
        LOGGER.exception("FC 27 rating import failed; the app will keep using labelled SM27 estimates")
        try:
            with connection() as conn:
                conn.execute(
                    """UPDATE fc27_import_state SET status='failed',finished_at=now(),error_message=%s
                       WHERE import_key='ratings'""",
                    (str(error)[:500],),
                )
        except Exception:
            LOGGER.exception("Could not record FC 27 import failure state")


def _run_rpl_transfermarkt_import() -> None:
    try:
        from scripts.import_rpl_transfermarkt_live import import_rpl_transfermarkt
        result = import_rpl_transfermarkt()
        with connection() as conn:
            conn.execute(
                """UPDATE sm27_rpl_transfermarkt_import_state
                   SET status='succeeded',finished_at=now(),error_message=NULL,
                       imported_clubs=%s,imported_players=%s,market_values=%s,source_snapshot=%s
                   WHERE import_key='rpl-2026-27'""",
                (
                    result["clubs"], result["players"],
                    result["market_values_from_transfermarkt"], result["snapshot_date"],
                ),
            )
        LOGGER.info(
            "Live Transfermarkt RPL import completed: clubs=%s players=%s values=%s snapshot=%s",
            result["clubs"], result["players"], result["market_values_from_transfermarkt"],
            result["snapshot_date"],
        )
    except Exception as error:
        LOGGER.exception("Live Transfermarkt RPL import failed; existing catalog was preserved")
        try:
            with connection() as conn:
                conn.execute(
                    """UPDATE sm27_rpl_transfermarkt_import_state
                       SET status='failed',finished_at=now(),error_message=%s
                       WHERE import_key='rpl-2026-27'""",
                    (str(error)[:1000],),
                )
        except Exception:
            LOGGER.exception("Could not record Transfermarkt RPL import failure")


def _run_missing_league_roster_import() -> None:
    try:
        from scripts.import_missing_league_rosters import import_missing_league_rosters
        result = import_missing_league_rosters()
        LOGGER.info(
            "Transfermarkt missing-league roster import completed: candidates=%s clubs=%s players=%s "
            "values=%s EA_matches=%s skipped=%s hydration_errors=%s",
            result.get("candidate_clubs", 0), result.get("imported_clubs", 0),
            result.get("players", 0), result.get("market_values", 0),
            result.get("ea_matches", 0), result.get("skipped_clubs", 0),
            result.get("player_hydration_errors", 0),
        )
        for item in result.get("club_results", []):
            LOGGER.info(
                "Transfermarkt roster result: league=%s club=%s players=%s status=%s",
                item["league"], item["club"], item["players"], item["status"],
            )
    except Exception:
        LOGGER.exception("Transfermarkt missing-league roster import failed; existing career data was preserved")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.database_url:
        start_fc27_import = False
        start_rpl_import = False
        start_missing_roster_import = False
        with connection() as conn:
            with startup_lock(conn):
                migrate(conn)
                repaired_flags = backfill_player_nationality_flags(conn)
                if repaired_flags:
                    LOGGER.info("Backfilled %s missing player nationality flags", repaired_flags)
                repaired_fixtures = repair_legacy_schedules(conn)
                if repaired_fixtures:
                    LOGGER.info("Repaired %s legacy scheduled fixtures", repaired_fixtures)
                state = conn.execute(
                    """SELECT status,(attempted_at < now()-interval '30 minutes') AS retryable
                       FROM fc27_import_state WHERE import_key='ratings'"""
                ).fetchone()
                if not state or (state["status"] != "succeeded" and state["retryable"]):
                    conn.execute(
                        """INSERT INTO fc27_import_state (import_key,status,attempted_at,finished_at,error_message)
                           VALUES ('ratings','running',now(),NULL,NULL)
                           ON CONFLICT (import_key) DO UPDATE SET status='running',
                               attempted_at=now(),finished_at=NULL,error_message=NULL"""
                    )
                    start_fc27_import = True
                if not start_fc27_import:
                    initialized = backfill_player_baseline_catalog(conn)
                    if initialized:
                        LOGGER.info("Initialized %s missing immutable player baseline profiles", initialized)
                rpl_state = conn.execute(
                    """SELECT status,(attempted_at < now()-interval '30 minutes') AS retryable
                       FROM sm27_rpl_transfermarkt_import_state
                       WHERE import_key='rpl-2026-27'"""
                ).fetchone()
                if (
                    not rpl_state
                    or rpl_state["status"] == "failed"
                    or (rpl_state["status"] != "succeeded" and rpl_state["retryable"])
                ):
                    conn.execute(
                        """INSERT INTO sm27_rpl_transfermarkt_import_state
                               (import_key,status,attempted_at,finished_at,error_message)
                           VALUES ('rpl-2026-27','running',now(),NULL,NULL)
                           ON CONFLICT (import_key) DO UPDATE SET status='running',
                               attempted_at=now(),finished_at=NULL,error_message=NULL"""
                    )
                    start_rpl_import = True
                pending_rosters = conn.execute(
                    """SELECT count(*) AS pending
                       FROM sm27_club_pool p
                       JOIN world_club_catalog c ON c.source_id=p.source_id
                       WHERE p.league_code IS NOT NULL AND p.league_code<>'RUS-L1'
                         AND nullif(c.raw_data->>'transfermarkt_id','') IS NOT NULL
                         AND NOT EXISTS (
                             SELECT 1 FROM world_player_catalog w
                             WHERE w.club_source_id=p.source_id
                         )
                         AND (
                             c.raw_data->>'sm27_missing_roster_attempted_at' IS NULL
                             OR c.raw_data->>'sm27_missing_roster_attempted_at'
                                < (current_date-14)::text
                         )"""
                ).fetchone()
                pending_count = int(pending_rosters["pending"] or 0)
                LOGGER.info(
                    "Missing-roster startup audit: FC27 status=%s, eligible empty clubs=%s",
                    state["status"] if state else "missing",
                    pending_count,
                )
                start_missing_roster_import = pending_count > 0
        if start_fc27_import:
            LOGGER.info("FC 27 rating catalog is empty; starting one-time import in the app process")
            asyncio.create_task(asyncio.to_thread(_run_fc27_rating_import))
        if start_rpl_import:
            LOGGER.info("Starting the validated live Transfermarkt 2026/27 RPL catalog refresh")
            asyncio.create_task(asyncio.to_thread(_run_rpl_transfermarkt_import))
        if start_missing_roster_import:
            LOGGER.info("Starting Transfermarkt 2026/27 import for clubs missing player rosters")
            asyncio.create_task(asyncio.to_thread(_run_missing_league_roster_import))
    yield
    close_pool()


app = FastAPI(title="Soccer Master 27 API", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


def db_dep():
    with connection() as conn:
        yield conn


def manager_dep(request: Request, conn: Connection = Depends(db_dep)) -> dict:
    return current_manager(request, conn)


def serialise(row: Any) -> Any:
    if isinstance(row, dict):
        result = {key: serialise(value) for key, value in row.items()}
        if result.get("nationality"):
            canonical = canonical_nationality_name(result["nationality"])
            result["nationality"] = canonical or ""
            if "nationality_flag" in result:
                result["nationality_flag"] = flag_for_nationality(canonical)
        return result
    if isinstance(row, (date, datetime)):
        return row.isoformat()
    if isinstance(row, uuid.UUID):
        return str(row)
    if isinstance(row, list):
        return [serialise(item) for item in row]
    return row




POSITION_CODES = {"GK", "RB", "CB", "LB", "RWB", "LWB", "CDM", "CM", "CAM", "RM", "LM", "RW", "LW", "ST", "CF"}
SECONDARY_POSITIONS = {
    "GK": (), "RB": ("LB", "RWB"), "LB": ("RB", "LWB"),
    "CB": ("CDM",), "RWB": ("RB", "RM"), "LWB": ("LB", "LM"),
    "CDM": ("CM", "CB"), "CM": ("CDM", "CAM"),
    "CAM": ("CM", "CF"), "RM": ("RW", "CM"),
    "LM": ("LW", "CM"), "RW": ("RM", "ST"),
    "LW": ("LM", "ST"), "ST": ("CF", "LW"), "CF": ("ST", "CAM"),
}
FLAG_SPECIAL_CODES = {
    # Localized labels present in the live player catalog (including Turkish source names).
    "almanya": "de", "belçika": "be", "belcika": "be", "italya": "it",
    "jap": "jp", "jpn": "jp", "england": "gb-eng", "engeland": "gb-eng",
    "avusturya": "at", "hollanda": "nl", "güney kore": "kr", "guney kore": "kr",
    "fildişi sahili": "ci", "fildisi sahili": "ci", "nijerya": "ng",
    "romanya": "ro", "sırbistan": "rs", "sirbistan": "rs", "türkiye": "tr",
    "çekya": "cz", "cekya": "cz", "portekiz": "pt", "bosna-hersek": "ba",
    "england": "gb-eng", "eng": "gb-eng", "bul": "bg", "bgr": "bg", "kos": "xk",
    "scotland": "gb-sct", "sco": "gb-sct",
    "wales": "gb-wls", "wal": "gb-wls",
    "northern ireland": "gb-nir", "nir": "gb-nir",
    "kosovo": "xk", "xk": "xk", "ps": "ps", "palestine": "ps",
    "russia": "ru", "turkey": "tr", "south korea": "kr", "holland": "nl", "netherlands": "nl",
    "republic of ireland": "ie", "ireland": "ie", "congo dr": "cd", "dr congo": "cd",
    "democratic republic of the congo": "cd", "republic of korea": "kr", "guinea-bissau": "gw",
    "cape verde": "cv", "new zealand": "nz", "united states": "us", "united states of america": "us",
    "north korea": "kp", "iran": "ir", "ir iran": "ir", "ivory coast": "ci",
    "angleterre":"gb-eng","england":"gb-eng","l angleterre":"gb-eng",
    "czech republic": "cz", "bolivia": "bo", "vietnam": "vn",
    "syria": "sy", "taiwan": "tw",
    "por": "pt", "prt": "pt", "ned": "nl", "nld": "nl", "ger": "de", "deu": "de", "sui": "ch", "che": "ch",
    "rsa": "za", "crc": "cr", "uru": "uy", "ury": "uy", "cro": "hr", "hrv": "hr",
    "gre": "gr", "grc": "gr", "den": "dk", "dnk": "dk", "ksa": "sa", "uae": "ae", "alg": "dz", "gui": "gn", "glp": "gp", "lit": "lt", "ser": "rs", "tog": "tg", "nig": "ne", "nir": "gb-nir", "civ": "ci", "slo": "si", "svn": "si", "rom": "ro", "rou": "ro", "chi": "cl", "par": "py", "ner": "ne", "ang": "ao", "zam": "zm", "hai": "ht", "hon": "hn", "gam": "gm", "ngr": "ng", "swi": "ch", "ire": "ie", "wal": "gb-wls", "sco": "gb-sct", "inglaterra": "gb-eng", "españa": "es", "francia": "fr", "brasil": "br", "turquía": "tr", "uruguay": "uy", "marruecos": "ma", "bélgica": "be", "países bajos": "nl", "ucrania": "ua", "alemania": "de", "costa de marfil": "ci", "portugal": "pt",
    # French, Dutch and other source-language country labels.
    "belgique": "be", "belgië": "be", "vlag van belgië": "be",
    "pays-bas": "nl", "pays bas": "nl", "vlag van nederland": "nl",
    "france": "fr", "vlag van frankrijk": "fr", "drapeau de la france": "fr",
    "allemagne": "de", "vlag van duitsland": "de",
    "espagne": "es", "españa": "es",
    "brésil": "br", "sénégal": "sn", "maroc": "ma", "algérie": "dz",
    "tunisie": "tn", "cameroun": "cm", "guinée": "gn",
    "côte d'ivoire": "ci", "côte d’ivoire": "ci", "vlag van ivoorkust": "ci",
    "italie": "it", "suisse": "ch", "danemark": "dk", "vlag van denemarken": "dk",
    "suède": "se", "vlag van zweden": "se", "norvège": "no",
    "angleterre": "gb-eng", "inglaterra": "gb-eng", "écosse": "gb-sct",
    "pays de galles": "gb-wls", "irlande du nord": "gb-nir",
    "pologne": "pl", "serbie": "rs", "croatie": "hr", "turquie": "tr",
    "ukraine": "ua", "russie": "ru", "roumanie": "ro", "grèce": "gr",
    "autriche": "at", "hongrie": "hu", "bulgarie": "bg", "tchéquie": "cz",
    "slovaquie": "sk", "slovénie": "si", "albanie": "al",
    "macédoine du nord": "mk", "monténégro": "me", "bosnie-herzégovine": "ba",
    "vlag van frankrijk": "fr", "vlag van ghana": "gh",
    "vlag van marokko": "ma", "vlag van japan": "jp",
    "vlag van verenigde staten": "us", "vlag van de verenigde staten": "us",
    "united states": "us", "japon": "jp", "perú": "pe", "türkiye": "tr",
    "brasil": "br", "mali": "ml", "nigeria": "ng", "ghana": "gh",
    "tunisia": "tn", "romania": "ro", "greece": "gr", "poland": "pl",
    "sweden": "se", "denmark": "dk", "norway": "no", "belgium": "be",
    "germany": "de", "spain": "es", "italy": "it", "france": "fr",
    "netherlands": "nl", "portugal": "pt", "croatia": "hr",
    "serbia": "rs", "ukraine": "ua", "morocco": "ma", "algeria": "dz",
    "senegal": "sn", "cameroon": "cm", "ivory coast": "ci",
    "vlag van frankrijk": "fr", "drapeau de la france": "fr",
    "equateur": "ec", "géorgie": "ge", "georgie": "ge", "etats-unis": "us",
    "états-unis": "us", "islande": "is", "algerie": "dz", "algérie": "dz",
    "arabie saoudite": "sa", "centrafrique": "cf", "république centrafricaine": "cf",
    "republique centrafricaine": "cf", "benin": "bj", "bénin": "bj",
    "burkina faso": "bf", "burundi": "bi", "comores": "km", "république du congo": "cg",
    "republique du congo": "cg", "costa rica": "cr", "finlande": "fi",
    "gabon": "ga", "guinée-bissau": "gw", "guinee-bissau": "gw",
    "haïti": "ht", "haiti": "ht", "indonésie": "id", "indonesie": "id",
    "mauritanie": "mr", "nigéria": "ng", "niger": "ne",
    "paraguay": "py", "république démocratique du congo": "cd",
    "republique democratique du congo": "cd", "rd congo": "cd", "rdc": "cd",
    "drapeau de l'angleterre": "gb-eng", "drapeau de la belgique": "be",
    "drapeau de la côte d'ivoire": "ci", "drapeau de la cote d'ivoire": "ci",
    "drapeau de la france": "fr", "drapeau de la mauritanie": "mr",
    "drapeau de la norvège": "no", "drapeau de la norvege": "no",
    "drapeau de la république populaire de chine": "cn",
    "drapeau de la republique populaire de chine": "cn",
    "drapeau de la suisse": "ch", "drapeau de la république du congo": "cg",
    "drapeau de la republique du congo": "cg",
    "drapeau de la république démocratique du congo": "cd",
    "drapeau de la republique democratique du congo": "cd",
    "drapeau du cameroun": "cm", "drapeau du chili": "cl",
    "drapeau du ghana": "gh", "drapeau du maroc": "ma", "drapeau du sénégal": "sn",
    "drapeau du senegal": "sn",
    # FIFA-style abbreviations that are not ISO alpha-3 codes.
    "ban": "bd", "ber": "bm", "bur": "bf", "car": "cf", "cha": "td",
    "cta": "cf", "cur": "cw", "cuw": "cw", "gam": "gm", "grn": "gd",
    "mad": "mg", "mas": "my", "maw": "mw", "mtn": "mr", "ncl": "nc",
    "pur": "pr", "skn": "kn", "sud": "sd", "tan": "tz", "tri": "tt",
    "vie": "vn", "cgo": "cg", "eqg": "gq", "geq": "gq", "spa": "es",
    "gua": "gt", "phi": "ph", "phl": "ph", "ple": "ps", "lat": "lv", "rwa": "rw",
    "som": "so", "tjk": "tj", "tkm": "tm", "uzb": "uz",
}


FIFA_NATIONALITY_CODE_NAMES = {
    "AFG":"Afghanistan","ALB":"Albania","ALG":"Algeria","AND":"Andorra","ANG":"Angola",
    "ARG":"Argentina","ARM":"Armenia","AUS":"Australia","AUT":"Austria","AZE":"Azerbaijan",
    "BAN":"Bangladesh","BDI":"Burundi","BEL":"Belgium","BEN":"Benin","BER":"Bermuda",
    "BFA":"Burkina Faso","BGR":"Bulgaria","BHR":"Bahrain","BIH":"Bosnia and Herzegovina",
    "BLR":"Belarus","BOL":"Bolivia","BRA":"Brazil","BRB":"Barbados","BUL":"Bulgaria",
    "BUR":"Burkina Faso","CAF":"Central African Republic","CAM":"Cameroon","CAN":"Canada",
    "CAR":"Central African Republic","CHA":"Chad","CHI":"Chile","CHL":"Chile","CHN":"China",
    "CIV":"Ivory Coast","CMR":"Cameroon","COD":"DR Congo","COL":"Colombia","COM":"Comoros",
    "CPV":"Cape Verde","CRC":"Costa Rica","CRI":"Costa Rica","CRO":"Croatia","CUB":"Cuba",
    "CUR":"Curaçao","CUW":"Curaçao","CYP":"Cyprus","CZE":"Czechia","DEN":"Denmark",
    "DEU":"Germany","DNK":"Denmark","DOM":"Dominican Republic","DZA":"Algeria","ECU":"Ecuador",
    "EGY":"Egypt","ENG":"England","EQG":"Equatorial Guinea","GEQ":"Equatorial Guinea",
    "ERI":"Eritrea","ESP":"Spain","EST":"Estonia","FIN":"Finland","FRA":"France",
    "FRO":"Faroe Islands","GAB":"Gabon","GAM":"Gambia","GBS":"Guinea-Bissau",
    "GEO":"Georgia","GER":"Germany","GHA":"Ghana","GIB":"Gibraltar","GIN":"Guinea",
    "GNB":"Guinea-Bissau","GUI":"Guinea","GRE":"Greece","GRC":"Greece","GRN":"Grenada",
    "GUA":"Guatemala","GUF":"French Guiana","HAI":"Haiti","HON":"Honduras","HND":"Honduras",
    "HRV":"Croatia","HTI":"Haiti","HUN":"Hungary","IDN":"Indonesia","IRE":"Ireland",
    "IRL":"Ireland","IRN":"IR Iran","IR":"IR Iran","IRQ":"Iraq","ISL":"Iceland","ISR":"Israel",
    "ITA":"Italy","JAM":"Jamaica","JAP":"Japan","JPN":"Japan","JOR":"Jordan","KAZ":"Kazakhstan",
    "KEN":"Kenya","KOR":"South Korea","KOS":"Kosovo","KVX":"Kosovo","KSA":"Saudi Arabia",
    "LAT":"Latvia","LBN":"Lebanon","LBR":"Liberia","LBY":"Libya","LCA":"Saint Lucia",
    "LIE":"Liechtenstein","LIT":"Lithuania","LTU":"Lithuania","LUX":"Luxembourg","LVA":"Latvia",
    "MAD":"Madagascar","MAS":"Malaysia","MAW":"Malawi","MDA":"Moldova","MEX":"Mexico",
    "MKD":"North Macedonia","MLI":"Mali","MLT":"Malta","MNE":"Montenegro","MOZ":"Mozambique",
    "MRT":"Mauritania","MTN":"Mauritania","MTQ":"Martinique","MYS":"Malaysia","NAM":"Namibia",
    "NCL":"New Caledonia","NED":"Netherlands","NGA":"Nigeria","NGR":"Nigeria","NIC":"Nicaragua",
    "NIG":"Niger","NIR":"Northern Ireland","NLD":"Netherlands","NOR":"Norway","NZL":"New Zealand",
    "OMN":"Oman","PAK":"Pakistan","PAN":"Panama","PAR":"Paraguay","PER":"Peru","PHI":"Philippines",
    "PHL":"Philippines","PLE":"Palestine","POL":"Poland","POR":"Portugal","PRT":"Portugal",
    "PUR":"Puerto Rico","QAT":"Qatar","ROM":"Romania","ROU":"Romania","RSA":"South Africa",
    "RUS":"Russia","RWA":"Rwanda","SCO":"Scotland","SDN":"Sudan","SEN":"Senegal","SER":"Serbia",
    "SGP":"Singapore","SLE":"Sierra Leone","SLO":"Slovenia","SLV":"El Salvador","SOM":"Somalia",
    "SPA":"Spain","SRB":"Serbia","SUI":"Switzerland","SUR":"Suriname","SVK":"Slovakia",
    "SVN":"Slovenia","SWE":"Sweden","SWI":"Switzerland","SYR":"Syria","TAN":"Tanzania",
    "TGO":"Togo","TJK":"Tajikistan","TOG":"Togo","TRI":"Trinidad and Tobago","TUN":"Tunisia",
    "TUR":"Türkiye","UAE":"United Arab Emirates","UGA":"Uganda","UKR":"Ukraine","URU":"Uruguay",
    "URY":"Uruguay","USA":"United States","UZB":"Uzbekistan","VEN":"Venezuela","VIE":"Vietnam",
    "WAL":"Wales","ZAN":"Tanzania","ZAF":"South Africa","XK":"Kosovo","GB-ENG":"England",
    "GB-SCT":"Scotland","GB-WLS":"Wales","GB-NIR":"Northern Ireland"
}
NATIONALITY_FLAG_NAMES = {
    "gb-eng":"England","gb-sct":"Scotland","gb-wls":"Wales","gb-nir":"Northern Ireland",
    "xk":"Kosovo","kr":"South Korea","kp":"North Korea","ci":"Ivory Coast","cd":"DR Congo",
    "cg":"Congo","cz":"Czechia","md":"Moldova","mk":"North Macedonia","gb":"United Kingdom",
    "ru":"Russia","va":"Vatican City","ps":"Palestine","ir":"IR Iran","bo":"Bolivia",
    "ba":"Bosnia and Herzegovina","cv":"Cape Verde","gw":"Guinea-Bissau",
    "za":"South Africa","tz":"Tanzania","cf":"Central African Republic","gq":"Equatorial Guinea",
    "cl":"Chile","ne":"Niger","ng":"Nigeria","ao":"Angola","zm":"Zambia","ht":"Haiti",
    "hn":"Honduras","gm":"Gambia","bd":"Bangladesh","dz":"Algeria","eg":"Egypt",
    "lu":"Luxembourg","ie":"Ireland","se":"Sweden","br":"Brazil","fr":"France",
    "de":"Germany","nl":"Netherlands","us":"United States"
}


NATIONALITY_DISPLAY_ALIASES = {
    "zuid africa":"South Africa","zuid afrika":"South Africa",
    "bosnia":"Bosnia and Herzegovina","bosnia herzegovina":"Bosnia and Herzegovina",
    "bosna hersek":"Bosnia and Herzegovina","bosnie herzegovine":"Bosnia and Herzegovina",
    "bosnie en herzegovina":"Bosnia and Herzegovina","bosnie herzégovine":"Bosnia and Herzegovina",
    "belgie":"Belgium","duitsland":"Germany","nederland":"Netherlands","kaapverdie":"Cape Verde",
    "algerije":"Algeria","ivoorkust":"Ivory Coast","ierland":"Ireland",
    "zweden":"Sweden","noorwegen":"Norway","tsjechie":"Czechia","oostenrijk":"Austria",
    "polen":"Poland","griekenland":"Greece","rusland":"Russia","spanje":"Spain",
    "engeland":"England","schotland":"Scotland","zuid afrika":"South Africa",
    "cape verde islands":"Cape Verde","cabo verde":"Cape Verde","cap vert":"Cape Verde",
    "guinee bissau":"Guinea-Bissau","guinea bissau":"Guinea-Bissau",
    "drc":"DR Congo","rd congo":"DR Congo","rdc":"DR Congo","congo dr":"DR Congo",
    "democratic republic of the congo":"DR Congo","democratic republic congo":"DR Congo",
    "republic of the congo":"Congo","republic of congo":"Congo",
    "czech republic":"Czechia","tchequie":"Czechia","rep tcheque":"Czechia",
    "palestine":"Palestine","state of palestine":"Palestine","russian federation": "Russia",
    "russia": "Russia", "brazilie": "Brazil", "republic of ireland":"Ireland",
    "eire":"Ireland","zanzibar":"Tanzania","iran":"IR Iran","islamic republic of iran":"IR Iran",
    "bolivia":"Bolivia","bolivia plurinational state of":"Bolivia",
    "groot brittannie":"United Kingdom","great britain":"United Kingdom",
    "england":"England","scotland":"Scotland","wales":"Wales","northern ireland":"Northern Ireland",
    "gb eng":"England","gb sct":"Scotland","gb wls":"Wales","gb nir":"Northern Ireland",
    "groot brittannie":"United Kingdom","irland":"Ireland","zanzibar":"Tanzania",
    "vlag van algeria":"Algeria","vlag van bosnie herzegovine":"Bosnia and Herzegovina",
    "republique populaire de chine":"China","republique de chine":"Taiwan",
    "china":"China","l angleterre":"England","angleterre":"England",
    "vlag van zuid afrika":"South Africa","vlag van kaapverdie":"Cape Verde",
    "kosova":"Kosovo","kosovo":"Kosovo","vatican":"Vatican City",
    "holland":"Netherlands","the netherlands":"Netherlands","ivory coast":"Ivory Coast",
    "cote d ivoire":"Ivory Coast","brasil":"Brazil","belorussia":"Belarus",
    "belorussie":"Belarus","belorusie":"Belarus","bielorussie":"Belarus",
    "biélorussie":"Belarus","armenie":"Armenia","armenien":"Armenia",
    "afrique du sud":"South Africa","republique tcheque":"Czechia",
    "brasilia":"Brazil","republic of korea":"South Korea","south korea":"South Korea"
}


def _nationality_key(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "").casefold()
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = value.strip()
    for prefix in ("vlag van ", "vlag uit ", "vlag ", "drapeau de ", "drapeau du ",
                   "drapeau des ", "drapeau ", "flag of "):
        if value.startswith(prefix):
            value = value[len(prefix):].strip()
            break
    value = re.sub(r"^(?:l['’]|la |le |les )", "", value).strip()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def _canonical_nationality_name_full(value: str | None) -> str:
    """Map ISO/FIFA codes, Dutch/French names and football-specific nations to one label."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    code = raw.upper().strip()
    if code in FIFA_NATIONALITY_CODE_NAMES:
        return FIFA_NATIONALITY_CODE_NAMES[code]
    key = _nationality_key(raw)
    if not key:
        return ""
    if key in {"turkey", "turkiye"}:
        return "Turkey"
    if key in NATIONALITY_DISPLAY_ALIASES:
        return NATIONALITY_DISPLAY_ALIASES[key]
    ascii_key = unicodedata.normalize("NFKD", key).encode("ascii", "ignore").decode("ascii")
    for candidate in (key, ascii_key):
        special_flag = FLAG_SPECIAL_CODES.get(candidate)
        canonical_flag_name = NATIONALITY_FLAG_NAMES.get(special_flag or "")
        if canonical_flag_name:
            return canonical_flag_name
    # Compare normalized keys as well: source labels can contain accents and Dutch prefixes.
    for source_label, special_flag in FLAG_SPECIAL_CODES.items():
        if _nationality_key(source_label) == key:
            canonical_flag_name = NATIONALITY_FLAG_NAMES.get(special_flag)
            if canonical_flag_name:
                return canonical_flag_name
    aliases = globals().get("NATIONALITY_ENGLISH_OVERRIDES", {})
    for alias, label in aliases.items():
        if _nationality_key(alias) == key:
            translated = str(label)
            normalized = NATIONALITY_DISPLAY_ALIASES.get(_nationality_key(translated))
            return normalized or translated
    try:
        import pycountry
        country = None
        if len(code) == 3 and code.isalpha():
            country = pycountry.countries.get(alpha_3=code)
        elif len(code) == 2 and code.isalpha():
            country = pycountry.countries.get(alpha_2=code)
        if country is None:
            try:
                country = pycountry.countries.lookup(key)
            except LookupError:
                country = pycountry.countries.lookup(raw)
        alpha2 = (country.alpha_2 or "").lower()
        return {
            "ba":"Bosnia and Herzegovina","cv":"Cape Verde","cd":"DR Congo",
            "cg":"Congo","cz":"Czechia","ps":"Palestine","za":"South Africa",
            "xk":"Kosovo","ir":"IR Iran"
        }.get(alpha2, country.name)
    except (ImportError, LookupError, AttributeError):
        return ""


def canonical_nationality_name(value: str | None) -> str:
    """Return one normalized English label without recursive flag lookups."""
    return _canonical_nationality_name_full(value)



def flag_for_nationality(value: str | None) -> str:
    """Resolve canonical country labels and football-specific nations to rectangular flag codes."""
    label = canonical_nationality_name(value)
    key = (label or str(value or "")).strip().casefold()
    raw_key = _nationality_key(str(value or ""))
    if raw_key in {"turkey", "turkiye", "turkish", "tur"} or str(value or "").strip().upper() in {"TR", "TUR"}:
        return "tr"
    if not key:
        return ""
    ascii_key = unicodedata.normalize("NFKD", key).encode("ascii", "ignore").decode("ascii")
    for candidate in (key, ascii_key):
        if candidate in FLAG_SPECIAL_CODES:
            return FLAG_SPECIAL_CODES[candidate]
    aliases = globals().get("NATIONALITY_ENGLISH_OVERRIDES", {})
    lookup_name = aliases.get(key) or aliases.get(ascii_key) or label or ascii_key
    try:
        import pycountry
        country = None
        if len(key) == 3 and key.isalpha():
            country = pycountry.countries.get(alpha_3=key.upper())
        elif len(key) == 2 and key.isalpha():
            country = pycountry.countries.get(alpha_2=key.upper())
        if country is None:
            country = pycountry.countries.lookup(lookup_name)
        return (country.alpha_2 or "").lower()
    except (ImportError, LookupError, AttributeError):
        return ""


def backfill_player_nationality_flags(conn: Connection) -> int:
    """Persist and correct ISO flag codes for existing career players."""
    rows = conn.execute(
        """SELECT id,nationality,nationality_flag FROM players
           WHERE coalesce(nationality,'')<>''"""
    ).fetchall()
    updates = []
    for row in rows:
        flag = flag_for_nationality(row.get("nationality"))
        if flag and flag != (row.get("nationality_flag") or ""):
            updates.append((flag,row["id"],flag))
    if updates:
        with conn.cursor() as cursor:
            cursor.executemany(
                """UPDATE players SET nationality_flag=%s,updated_at=now()
                   WHERE id=%s AND coalesce(nationality_flag,'') IS DISTINCT FROM %s""",
                updates,
            )
    return len(updates)


def player_condition_modifier(player: dict) -> int:
    """Dynamic OVR follows form, morale and match fitness without changing base ability."""
    return dynamic_overall_modifier(player)


def player_available_for_match(player: dict, match_date: date) -> bool:
    """Injured or suspended players cannot be selected until they are eligible again."""
    if isinstance(match_date, datetime):
        match_date = match_date.date()
    until = player.get("injury_until")
    if isinstance(until, datetime):
        until = until.date()
    elif isinstance(until, str) and until:
        try:
            until = date.fromisoformat(until[:10])
        except ValueError:
            return False
    if until and until > match_date:
        return False
    return int(player.get("suspension_matches") or 0) <= 0



def normalise_player_position(position: str | None, source_id: str = "") -> str:
    """Keep exact positions; expand only broad source roles into stable SM27 estimates."""
    value = (position or "").strip().upper()
    if value in POSITION_CODES:
        return value
    if value in {"GK", "GOALKEEPER", "G"}:
        return "GK"
    broad_roles = {
        "DF": ("CB", "CB", "CB", "LB", "RB", "LWB", "RWB"),
        "MF": ("CM", "CM", "CM", "CDM", "CAM", "LM", "RM"),
        "FW": ("ST", "ST", "ST", "CF", "LW", "RW"),
    }
    group = {
        "DEFENDER": "DF", "DEFENCE": "DF", "D": "DF",
        "MIDFIELDER": "MF", "MIDFIELD": "MF", "M": "MF",
        "FORWARD": "FW", "ATTACKER": "FW", "STRIKER": "FW", "F": "FW",
    }.get(value, value)
    choices = broad_roles.get(group)
    if choices:
        key = source_id or value
        seed = int(hashlib.sha1(key.encode("utf-8")).hexdigest()[:8], 16)
        return choices[seed % len(choices)]
    return "CM"


def player_attributes(overall: int, position: str, source_id: str = "") -> dict[str, int]:
    """Deterministic SM27 fallback attributes; matched FC 27 data always takes priority."""
    rating = max(35, min(90, int(overall)))
    if position == "GK":
        offsets = {"DIV": 1, "HAN": 0, "KIC": -3, "REF": 4, "SPE": -2, "POS": 2}
    else:
        group = "DF" if position in {"CB", "RB", "LB", "RWB", "LWB"} else "FW" if position in {"ST", "CF", "RW", "LW"} else "MF"
        offsets = {
            "PAC": 3 if group == "FW" else -1 if group == "DF" else 1,
            "SHO": 6 if group == "FW" else -7 if group == "DF" else -1,
            "PAS": 4 if group == "MF" else 0 if group == "DF" else -3,
            "DRI": 5 if group == "FW" else 2 if group == "MF" else -4,
            "DEF": 7 if group == "DF" else 0 if group == "MF" else -12,
            "PHY": 4 if group == "DF" else 1 if group == "FW" else -1,
        }
    return {key: max(20, min(99, rating + offset)) for key, offset in offsets.items()}


def estimated_market_value(
    overall: int,
    potential: int,
    age: int,
    league: str = "",
    country: str = "",
    attributes: dict[str, Any] | None = None,
) -> int:
    """SM27 transfer-value estimate calibrated by competition, age, OVR and role traits."""
    return estimate_transfer_value(overall, potential, age, league, country, attributes)


def player_baseline_snapshot(
    overall: int,
    potential: int,
    market_value: int,
    attributes: dict[str, Any] | None,
) -> dict[str, Any]:
    """Immutable career-start values used to verify/reset player data."""
    return {
        "overall": int(overall),
        "potential": int(potential),
        "market_value": int(market_value),
        "attributes": dict(attributes or {}),
        "captured_at_creation": True,
    }


INJURY_BY_KEY = {item["key"]: item for item in INJURY_CATALOG}


def tournament_logo_url(name: str | None, country: str | None = None) -> str | None:
    title = (name or "").casefold()
    nation = (country or "").casefold()
    if "russian premier" in title or "российская премьер" in title or "рпл" in title:
        return "https://dezigma.com/files/logos/rpl/icon.svg"
    if "premier league" in title and ("royaume" in nation or "kingdom" in nation or "england" in nation):
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Pl-logo-light.svg"
    if "champions league" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/UEFA%20Champions%20League%20logo.svg"
    if "conference league" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/UEFA%20Conference%20League%20logo.svg"
    if "europa league" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Europa%20League%202021.svg"
    if "la liga" in title or "laliga" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/LaLiga%20logo%202023.svg"
    if "bundesliga" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Bundesliga%20logo.svg"
    if "serie a" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Serie%20A%20logo%202022.svg"
    if "ligue 1" in title:
        return "https://assets.footylogos.com/logos/ligue-1-france-logo-square-footylogos.png"
    if "eredivisie" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Eredivisie%20nieuw%20logo%202017-.svg"
    if "eliteserien" in title:
        return "https://assets.football-logos.cc/logos/norway/700x700/eliteserien--no-text.5ff5cbeb.png"
    if "belgian pro league" in title or ("pro league" in title and "belgium" in nation):
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Belgian%20Pro%20League%20logo%20(2020,%20boxed).svg"
    if "süper lig" in title or "super lig" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Trendyol%20S%C3%BCper%20Lig%20logo%20dikey.svg"
    if "primeira liga" in title or "liga portugal" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Liga%20Portugal%20Betclic%20logo.svg"
    if "major league soccer" in title or title == "mls":
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Major%20League%20Soccer%20Crest%20Logo%20Black%20Transparent%202024.svg"
    if "campeonato brasileiro" in title or "série a" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Campeonato_Brasileiro_S%C3%A9rie_A_logo_%282026%29.svg"
    if "liga profesional" in title or "argentine primera" in title or "primera división" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Liga_Profesional_de_F%C3%BAtbol_%28Argentina%29_wordmark.svg"
    if "championship" in title or "efl championship" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/EFL_Championship_Wordmark.svg"
    if "j1 league" in title or "j league" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/J1_league_logo_2026.svg"
    if "saudi" in title:
        return "https://commons.wikimedia.org/wiki/Special:FilePath/Saudi%20Pro%20League%20Logo.svg"
    return None


FC27_WAGE_OVERRIDES = {
    "cristiano ronaldo": 53_000,
    "iñigo martínez": 245_000,
    "inigo martinez": 245_000,
}


def normalise_player_name(value: str | None) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "").casefold()
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]", "", plain)


def estimated_weekly_wage(
    overall: int,
    age: int = 24,
    reputation: int = 50,
    player_name: str | None = None,
    generated: bool = False,
) -> int:
    """Weekly wage estimate calibrated against FC 27 Career Mode squad data."""
    name_key = normalise_player_name(player_name)
    if name_key.startswith("cristianoronaldo"):
        return 4_007_692
    if name_key.startswith("inigomartinez"):
        return 196_154
    if generated:
        return int(max(250, min(2_500, round((overall * 14 + max(0, 82 - age) * 8) / 50) * 50)))
    base = 600 * math.exp((max(35, min(95, overall)) - 60) * 0.21)
    if age <= 22:
        age_factor = 0.55
    elif age <= 25:
        age_factor = 0.75
    elif age <= 29:
        age_factor = 1.0
    elif age <= 34:
        age_factor = 1.20
    elif age <= 37:
        age_factor = 1.45
    elif age <= 40:
        age_factor = 0.90
    else:
        age_factor = 0.25
    club_factor = 0.70 + max(10, min(100, reputation)) * 0.0175
    return int(max(250, min(1_500_000, round(base * age_factor * club_factor / 100) * 100)))

def estimated_contract_end(age: int, source_id: str) -> date:
    seed = int(hashlib.sha1(source_id.encode()).hexdigest()[:8], 16)
    max_years = 2 if age >= 34 else 3 if age >= 30 else 5
    years = 1 + seed % max_years
    return date(2027 + years, 6, 30)


def lock_manager_for_career(conn: Connection, manager_id: str) -> None:
    """Serialize career mutations against save creation and reset for this manager."""
    conn.execute(
        "SELECT id FROM managers WHERE id=%s FOR UPDATE",
        (manager_id,),
    ).fetchone()


def lock_manager_for_simulation(conn: Connection, manager_id: str) -> None:
    """Fail fast on duplicate same-career advances before they fill the Neon pool."""
    try:
        conn.execute("SELECT id FROM managers WHERE id=%s FOR UPDATE NOWAIT", (manager_id,)).fetchone()
    except errors.LockNotAvailable as exc:
        raise HTTPException(status_code=409, detail="Симуляция уже выполняется. Дождись её завершения и повтори действие.") from exc


def require_save(conn: Connection, manager_id: str) -> dict:
    row = conn.execute(
        """SELECT gs.id, gs.game_date, gs.season, gs.save_name, gs.managed_club_id, gs.game_settings,
                  c.name AS club_name, c.league, c.country, c.logo_url, c.reputation,c.budget,
                  m.manager_name
           FROM game_states gs
           JOIN managers m ON m.id = gs.manager_id
           LEFT JOIN clubs c ON c.id = gs.managed_club_id
           WHERE gs.manager_id = %s AND gs.status = 'active'
           ORDER BY gs.updated_at DESC LIMIT 1""",
        (manager_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Сохранение не найдено. Выберите клуб.")
    result = dict(row)
    profile = (result.get("game_settings") or {}).get("career_profile") or {}
    result["career_profile"] = profile
    result["manager_name"] = profile.get("coach_name") or result["manager_name"]
    return result


def display_club_name(value: str | None) -> str:
    name = (value or "").strip()
    return re.sub(r"\s+F\.C\.$", "", name, flags=re.IGNORECASE).strip()


def _league_country_factor(country: str | None, league_name: str | None) -> float:
    nation=normalise_market_search(country or "").casefold()
    league=normalise_market_search(league_name or "").casefold()
    if nation in {"england","spain","germany","italy","france"}:
        return 1.0
    if nation=="united kingdom":
        if "premier league" in league:
            return 1.0
        if "championship" in league:
            return 0.55
        if "scottish" in league:
            return 0.45
        return 0.28
    if nation in {"portugal","netherlands","turkey","russia"}:
        return 0.68
    if nation in {"belgium","austria","switzerland","denmark","norway","sweden","greece","ukraine","poland","scotland"}:
        return 0.45
    if nation in {"israel","cyprus","malta","bulgaria","croatia","serbia","romania","slovenia"}:
        return 0.28
    return 0.32


def estimate_club_budget(pool_row: dict) -> int:
    reputation=max(10,min(100,int(pool_row.get("team_strength") or round(float(pool_row.get("fifa_stars") or 2.5)*20))))
    factor=_league_country_factor(str(pool_row.get("country") or ""),str(pool_row.get("league_name") or pool_row.get("league") or ""))
    level=max(1,min(5,int(pool_row.get("league_level") or 1)))
    factor*=0.58**(level-1)
    if any(token in normalise_market_search(str(pool_row.get("league_name") or "")).casefold()
           for token in ("segunda","serie b","ligue 2","2. bundesliga")):
        factor*=0.62
    return int(max(350_000,min(220_000_000,round(reputation**2*14_000*factor))))


def league_market_tier(country: str | None, league_name: str | None, division: int = 1) -> int:
    nation=normalise_market_search(country or "").casefold()
    league=normalise_market_search(league_name or "").casefold()
    if nation in {"england","spain","germany","italy","france"}:
        base=1
    elif nation=="united kingdom":
        if "premier league" in league: base=1
        elif "championship" in league or "scottish" in league: base=3
        else: base=5
    elif nation in {"portugal","netherlands","turkey","russia"}:
        base=2
    elif nation in {"belgium","austria","switzerland","denmark","norway","sweden","greece","ukraine","poland","scotland"}:
        base=3
    else:
        base=4
    if any(token in league for token in ("championship","ligue 2","segunda","serie b","2. bundesliga")):
        base=max(base,3)
    return base+max(0,min(5,int(division or 1))-1)*2


def ai_world_destination_allowed(
    overall: int,
    potential: int,
    seller_strength: int,
    seller_country: str | None,
    seller_league: str | None,
    seller_division: int,
    buyer_strength: int,
    buyer_country: str | None,
    buyer_league: str | None,
    buyer_division: int,
) -> bool:
    """Keep elite players at clubs with comparable sporting stature and league standing."""
    seller_tier=league_market_tier(seller_country,seller_league,seller_division)
    buyer_tier=league_market_tier(buyer_country,buyer_league,buyer_division)
    tier_drop=buyer_tier-seller_tier
    quality=max(int(overall or 0),int(potential or 0)-2)
    strength=int(buyer_strength or 0)
    potential_value=int(potential or overall or 0)
    seller_rating=int(seller_strength or 50)
    # High-potential prospects rarely leave an established club for a weaker destination.
    if potential_value>=90 and seller_rating>=78 and (
        strength<seller_rating-8 or (tier_drop>0 and strength<seller_rating-4)
    ):
        return False
    if potential_value>=85 and seller_rating>=74 and (
        strength<seller_rating-12 or (tier_drop>1 and strength<seller_rating-6)
    ):
        return False
    if quality>=90:
        return tier_drop<=1 and strength>=(85 if tier_drop>0 else 80)
    if quality>=85:
        return tier_drop<=1 and strength>=(82 if tier_drop>0 else 76)
    if quality>=80:
        return tier_drop<=2 and strength>=(76 if tier_drop>0 else 70)
    if quality>=75:
        return tier_drop<=2 and strength>=65
    return tier_drop<=3


def negotiation_difficulty_profile(save: dict) -> tuple[float, float]:
    profile = (save.get("game_settings") or {}).get("career_profile") or save.get("career_profile") or {}
    level = max(1,min(5,int(profile.get("negotiation_difficulty") or 3)))
    demand_multiplier = {1:0.88,2:0.94,3:1.0,4:1.10,5:1.22}[level]
    walk_away_chance = {1:0.05,2:0.10,3:0.18,4:0.32,5:0.48}[level]
    return demand_multiplier,walk_away_chance


def cap_negotiation_money(value: object, field_name: str = "Сумма") -> int:
    try:
        amount = int(value or 0)
    except (TypeError,ValueError,OverflowError):
        raise HTTPException(status_code=422,detail=f"{field_name}: введи целое число") from None
    return min(1_000_000_000,max(0,amount))


def ai_transfer_window_budget_share(
    reputation: int, country: str | None, league_name: str | None, division: int = 1
) -> float:
    """Limit total AI transfer spend by club stature, not by a single fee alone."""
    rep=int(reputation or 0)
    tier=league_market_tier(country,league_name,division)
    if rep>=85 and tier<=1:
        return 1.0
    if rep>=82 and tier<=1:
        return 0.82
    if rep>=78 and tier<=2:
        return 0.70
    if rep>=72 and tier<=3:
        return 0.50
    return 0.30


def cap_ai_club_budget(
    conn: Connection, game_state_id: str, club_id: str, managed_club_id: str | None = None
) -> int:
    """Do not let legacy AI budgets exceed the current country's/division's financial model."""
    row=conn.execute(
        """SELECT c.budget,c.reputation,c.country,c.league,
                  coalesce(pool.league_level,1)::int AS league_level
           FROM clubs c
           LEFT JOIN sm27_club_pool pool ON pool.source_id=c.external_id
           WHERE c.id=%s AND c.game_state_id=%s FOR UPDATE OF c""",
        (club_id,game_state_id),
    ).fetchone()
    if not row:
        return 0
    actual=int(row.get("budget") or 0)
    if managed_club_id and str(club_id)==str(managed_club_id):
        return actual
    ceiling=estimate_club_budget({
        "team_strength":row.get("reputation") or 50,
        "country":row.get("country") or "",
        "league_name":row.get("league") or "",
        "league_level":row.get("league_level") or 1,
    })
    adjusted=min(actual,ceiling)
    if adjusted!=actual:
        conn.execute(
            "UPDATE clubs SET budget=%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
            (adjusted,club_id,game_state_id),
        )
    return adjusted


def make_club(conn: Connection, game_state_id: str, pool_row: dict) -> str:
    stars = float(pool_row.get("fifa_stars") or 2.5)
    reputation = max(10, min(100, int(pool_row.get("team_strength") or round(stars * 20))))
    capacity = pool_row.get("stadium_capacity") or 20000
    budget = estimate_club_budget(pool_row)
    logo_url = pool_row.get("logo_url")
    club_token = re.sub(r"[^a-z0-9]+", "", normalise_market_search(str(pool_row.get("club_name") or "")).casefold())
    if club_token in {"liverpool", "liverpoolfc", "liverpoolfootballclub"}:
        logo_url = "https://media.api-sports.io/football/teams/40.png"
    row = conn.execute(
        """INSERT INTO clubs (
             game_state_id, external_id, name, short_name, country, league, original_league,
             continent, star_rating, budget, stadium_name, stadium_capacity, logo_url,
             primary_color, secondary_color, reputation
           ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (game_state_id, external_id) DO UPDATE SET
             name = EXCLUDED.name, logo_url = EXCLUDED.logo_url
           RETURNING id""",
        (
            game_state_id,
            pool_row["source_id"],
            display_club_name(pool_row["club_name"]),
            (display_club_name(pool_row["club_name"]) or "T27")[:20],
            pool_row.get("country") or "—",
            pool_row.get("league_name") or "Лига",
            pool_row.get("league_name") or "Лига",
            pool_row.get("continent") or "UEFA",
            stars,
            budget,
            pool_row.get("stadium"),
            capacity,
            logo_url,
            (pool_row.get("colors_hex") or "").split(" | ")[0] or "#16A36A",
            (pool_row.get("colors_hex") or "").split(" | ")[1] if " | " in (pool_row.get("colors_hex") or "") else "#102B22",
            reputation,
        ),
    ).fetchone()
    return str(row["id"])


def ensure_demo_roster(
    conn: Connection,
    game_state_id: str,
    club_id: str,
    club_name: str,
    reputation: int,
    league: str = "",
    country: str = "",
) -> None:
    existing = conn.execute(
        "SELECT count(*) AS n FROM players WHERE game_state_id=%s AND club_id=%s AND COALESCE(original_data->>'roster_excluded','false') <> 'true'",
        (game_state_id, club_id),
    ).fetchone()["n"]
    positions = ["GK", "GK", "RB", "CB", "CB", "LB", "CB", "RB", "CDM", "CM", "CM", "CAM", "CM", "CM", "RW", "LW", "ST", "CF"]
    if existing >= len(positions):
        return
    for index, position in enumerate(positions[existing:], start=existing + 1):
        source_id = f"generated:{club_id}:{index}"
        age = 18 + (index % 12)
        overall = max(40, min(82, reputation - 8 + (index % 7)))
        potential = min(92, overall + 4 + (index % 7))
        attributes = player_attributes(overall, position, source_id)
        market_value = estimated_market_value(overall, potential, age, league, country, attributes)
        conn.execute(
            """INSERT INTO players (
                   game_state_id,club_id,external_id,name,age,position,secondary_positions,
                   overall,potential,market_value,weekly_wage,contract_end,attributes,
                   original_data,source_name,profile_source,market_value_source,form,morale,sharpness
               ) VALUES (%s,%s,%s,%s,%s,%s,ARRAY[]::text[],%s,%s,%s,%s,%s,%s,%s,
                         'SM27 generated roster','SM27 generated academy player','SM27 estimate',50,70,85)""",
            (
                game_state_id, club_id, source_id, f"Игрок академии {index:02d}", age, position,
                overall, potential, market_value,
                estimated_weekly_wage(overall, age, reputation, generated=True),
                estimated_contract_end(age, source_id),
                Jsonb(attributes),
                Jsonb({
                    "generated": True,
                    "note": "Fictional game placeholder, not a real player",
                    "sm27_baseline": {
                        "overall": overall,
                        "potential": potential,
                        "market_value": market_value,
                        "attributes": attributes,
                        "captured_at_creation": True,
                    },
                    "market_value_source": "SM27 estimate",
                    "market_value_model": "league-age-ovr-potential-attributes-v1",
                }),
            ),
        )


def position_penalty(primary: str, secondary: list[str], target: str) -> int:
    if primary == target or target in secondary:
        return 0
    if primary == "GK" or target == "GK":
        return -40
    close = {
        "RB": {"LB": -2, "RWB": 0, "LWB": -5, "CB": -3, "RM": -5, "CDM": -7},
        "LB": {"RB": -2, "LWB": 0, "RWB": -5, "CB": -3, "LM": -5, "CDM": -7},
        "CB": {"LB": -3, "RB": -3, "CDM": -3, "RWB": -5, "LWB": -5, "CM": -7},
        "CDM": {"CM": -2, "CB": -3, "CAM": -5, "RM": -7, "LM": -7},
        "CM": {"CDM": -2, "CAM": -2, "RM": -3, "LM": -3, "CB": -7, "ST": -10},
        "CAM": {"CM": -2, "CF": -3, "ST": -5, "RM": -5, "LM": -5},
        "RM": {"RW": -2, "CM": -3, "RB": -5, "ST": -7, "LM": -7},
        "LM": {"LW": -2, "CM": -3, "LB": -5, "ST": -7, "RM": -7},
        "RW": {"RM": -2, "ST": -3, "CF": -5, "LW": -7, "RB": -7},
        "LW": {"LM": -2, "ST": -3, "CF": -5, "RW": -7, "LB": -7},
        "ST": {"CF": -2, "CAM": -5, "RW": -7, "LW": -7, "CM": -10},
        "CF": {"ST": -2, "CAM": -3, "RW": -5, "LW": -5, "CM": -7},
        "RWB": {"RB": 0, "RM": -3, "LB": -5, "CB": -5},
        "LWB": {"LB": 0, "LM": -3, "RB": -5, "CB": -5},
    }
    # Unlisted/distant positional conversions are deliberately severe.
    return close.get(primary, {}).get(target, -14)


FORMATION_ROLE_MAP = {
    "3-1-4-2": ["GK","CB","CB","CB","CDM","LM","CM","CM","RM","ST","ST"],
    "3-4-1-2": ["GK","CB","CB","CB","LM","CM","CM","RM","CAM","ST","ST"],
    "3-4-2-1": ["GK","CB","CB","CB","LM","CM","CM","RM","CAM","CAM","ST"],
    "3-4-3": ["GK","CB","CB","CB","LM","CM","CM","RM","LW","ST","RW"],
    "3-5-2": ["GK","CB","CB","CB","LM","CDM","CM","CDM","RM","ST","ST"],
    "4-1-2-1-2": ["GK","LB","CB","CB","RB","CDM","CM","CM","CAM","ST","ST"],
    "4-1-2-1-2 (2)": ["GK","LB","CB","CB","RB","CDM","CM","CM","CAM","ST","ST"],
    "4-1-3-2": ["GK","LB","CB","CB","RB","CDM","LM","CM","RM","ST","ST"],
    "4-1-4-1": ["GK","LB","CB","CB","RB","CDM","LM","CM","CM","RM","ST"],
    "4-2-1-3": ["GK","LB","CB","CB","RB","CDM","CM","CAM","LW","ST","RW"],
    "4-2-2-2": ["GK","LB","CB","CB","RB","CDM","CM","CAM","CAM","ST","ST"],
    "4-2-3-1": ["GK","LB","CB","CB","RB","CDM","CM","LM","CAM","RM","ST"],
    "4-2-3-1 (2)": ["GK","LB","CB","CB","RB","CDM","CDM","LM","CAM","RM","ST"],
    "4-2-4": ["GK","LB","CB","CB","RB","CDM","CM","LW","ST","ST","RW"],
    "4-3-1-2": ["GK","LB","CB","CB","RB","CDM","CM","CM","CAM","ST","ST"],
    "4-3-2-1": ["GK","LB","CB","CB","RB","CM","CDM","CM","CAM","CAM","ST"],
    "4-3-3": ["GK","LB","CB","CB","RB","CDM","CM","CAM","LW","ST","RW"],
    "4-3-3 (2)": ["GK","LB","CB","CB","RB","CM","CDM","CM","LW","ST","RW"],
    "4-3-3 (3)": ["GK","LB","CB","CB","RB","CDM","CM","CDM","LW","ST","RW"],
    "4-3-3 (4)": ["GK","LB","CB","CB","RB","CM","CAM","CM","LW","ST","RW"],
    "4-3-3 Attack": ["GK","LB","CB","CB","RB","CDM","CM","CAM","LW","ST","RW"],
    "4-3-3 Defend": ["GK","LB","CB","CB","RB","CDM","CM","CM","LW","ST","RW"],
    "4-3-3 Flat": ["GK","LB","CB","CB","RB","CM","CM","CM","LW","ST","RW"],
    "4-3-3 Holding": ["GK","LB","CB","CB","RB","CDM","CDM","CM","LW","ST","RW"],
    "4-4-1-1 Midfield": ["GK","LB","CB","CB","RB","LM","CM","CM","RM","CAM","ST"],
    "4-4-2": ["GK","LB","CB","CB","RB","LM","CM","CM","RM","ST","ST"],
    "4-4-2 (2)": ["GK","LB","CB","CB","RB","LM","CDM","CDM","RM","ST","ST"],
    "4-4-2 Flat": ["GK","LB","CB","CB","RB","LM","CM","CM","RM","ST","ST"],
    "4-4-2 Holding": ["GK","LB","CB","CB","RB","LM","CDM","CDM","RM","ST","ST"],
    "4-5-1": ["GK","LB","CB","CB","RB","LM","CM","CDM","CM","RM","ST"],
    "4-5-1 (2)": ["GK","LB","CB","CB","RB","LM","CM","CM","CM","RM","ST"],
    "4-5-1 Attack": ["GK","LB","CB","CB","RB","LM","CM","CDM","CM","RM","ST"],
    "4-5-1 Flat": ["GK","LB","CB","CB","RB","LM","CM","CM","CM","RM","ST"],
    "5-2-1-2": ["GK","LWB","CB","CB","CB","RWB","CM","CM","CAM","ST","ST"],
    "5-2-3": ["GK","LWB","CB","CB","CB","RWB","CM","CM","LW","ST","RW"],
    "5-3-2": ["GK","LWB","CB","CB","CB","RWB","CM","CDM","CM","ST","ST"],
    "5-3-2 Holding": ["GK","LWB","CB","CB","CB","RWB","CDM","CDM","CM","ST","ST"],
    "5-4-1": ["GK","LWB","CB","CB","CB","RWB","LM","CM","CM","RM","ST"],
    "5-4-1 Flat": ["GK","LWB","CB","CB","CB","RWB","LM","CM","CM","RM","ST"],
}


def best_lineup(player_rows: list[dict], formation: str = "4-3-3") -> tuple[list[str], list[str], list[str]]:
    roles = FORMATION_ROLE_MAP.get(formation)
    if roles is None:
        base = re.sub(r" (?:Flat|Attack|Defend|Holding|Narrow|Wide|Midfield)$", "", formation)
        roles = FORMATION_ROLE_MAP.get(base, FORMATION_ROLE_MAP["4-3-3"])
    available = [dict(row) for row in player_rows]
    if len(available) < len(roles):
        raise ValueError(f"Для схемы {formation} нужно минимум {len(roles)} игроков")

    # Rectangular Hungarian assignment: O(players * roles^2), instead of the
    # previous exponential bitmask DP with tuple copies for every reachable state.
    ordered = sorted(available, key=lambda row: str(row["id"]))
    player_count = len(ordered)
    slot_count = len(roles)
    ratings = [
        int(player.get("dynamic_overall") or player.get("overall") or 0)
        for player in ordered
    ]
    scores = [
        [
            ratings[player_index] + position_penalty(
                player.get("position") or "CM",
                list(player.get("secondary_positions") or []),
                role,
            )
            for role in roles
        ]
        for player_index, player in enumerate(ordered)
    ]

    # Hungarian algorithm with roles as rows and players as columns.
    # There are always at least as many players as roles.
    u = [0] * (slot_count + 1)
    v = [0] * (player_count + 1)
    matched_slot = [0] * (player_count + 1)
    previous_player = [0] * (player_count + 1)
    infinity = float("inf")
    for slot_index in range(1, slot_count + 1):
        matched_slot[0] = slot_index
        min_cost = [infinity] * (player_count + 1)
        used = [False] * (player_count + 1)
        current_player = 0
        while True:
            used[current_player] = True
            current_slot = matched_slot[current_player]
            delta = infinity
            next_player = 0
            for candidate_player in range(1, player_count + 1):
                if used[candidate_player]:
                    continue
                cost = -scores[candidate_player - 1][current_slot - 1]
                reduced_cost = cost - u[current_slot] - v[candidate_player]
                if reduced_cost < min_cost[candidate_player]:
                    min_cost[candidate_player] = reduced_cost
                    previous_player[candidate_player] = current_player
                if min_cost[candidate_player] < delta:
                    delta = min_cost[candidate_player]
                    next_player = candidate_player
            for candidate_player in range(player_count + 1):
                if used[candidate_player]:
                    u[matched_slot[candidate_player]] += delta
                    v[candidate_player] -= delta
                else:
                    min_cost[candidate_player] -= delta
            current_player = next_player
            if matched_slot[current_player] == 0:
                break
        while True:
            next_player = previous_player[current_player]
            matched_slot[current_player] = matched_slot[next_player]
            current_player = next_player
            if current_player == 0:
                break

    selected_by_slot: list[str | None] = [None] * slot_count
    for player_index in range(1, player_count + 1):
        slot_index = matched_slot[player_index]
        if slot_index:
            selected_by_slot[slot_index - 1] = str(ordered[player_index - 1]["id"])
    if any(player_id is None for player_id in selected_by_slot):
        raise ValueError(f"Не удалось собрать полный состав по схеме {formation}")

    selected = [str(player_id) for player_id in selected_by_slot]
    selected_set = set(selected)
    remaining = [row for row in available if str(row["id"]) not in selected_set]
    bench_rows = sorted(
        remaining,
        key=lambda row: int(row.get("dynamic_overall") or row.get("overall") or 0),
        reverse=True,
    )[:7]
    return selected, [str(row["id"]) for row in bench_rows], list(roles)


def create_schedule(
    conn: Connection,
    game_state_id: str,
    tournament_id: str,
    teams: list[dict],
    season: str = "2026/27",
    start_date: date | None = None,
) -> None:
    """Create a reproducible but season-specific fixture order."""
    ids = list(dict.fromkeys(str(team["id"]) for team in teams))
    order_seed = int(hashlib.sha256(
        f"{game_state_id}:{tournament_id}:{season}:fixture-order".encode("utf-8")
    ).hexdigest()[:8], 16)
    random.Random(order_seed).shuffle(ids)
    tournament = conn.execute(
        "SELECT code,name,country FROM tournaments WHERE id=%s",
        (tournament_id,),
    ).fetchone()
    league_name = tournament["name"] if tournament else ""
    league_code = tournament["code"] if tournament else ""
    if "ligue 1" in league_name.casefold() and len(ids) != 18:
        raise ValueError(f"Ligue 1 requires 18 unique clubs, got {len(ids)}")
    first_leg_rounds = round_robin(ids)
    leg_split = len(first_leg_rounds) // 2
    rounds = first_leg_rounds

    # MLS has 30 clubs and 34 fixtures per club, not a European home-and-away round robin.
    if "major league soccer" in league_name.casefold() and len(ids) == 30:
        first_leg = first_leg_rounds[:leg_split]
        extra_count = max(0, 34 - len(first_leg))
        repeat_indexes = [
            round(index * (len(first_leg) - 1) / max(1, extra_count - 1))
            for index in range(extra_count)
        ]
        additional = [
            [(away, home) for home, away in first_leg[index]]
            for index in repeat_indexes
        ]
        rounds = first_leg + additional
        leg_split = len(first_leg)

    elif (league_code == "ARG-PD" or "argentine primera" in league_name.casefold()) and len(ids) == 30:
        first_leg = first_leg_rounds[:leg_split]
        additional = [
            [(away, home) for home, away in first_leg[index]]
            for index in (0, 14, 28)
        ]
        rounds = first_leg + additional
        leg_split = len(first_leg)

    season_year = int(str(season)[:4])
    round_dates = league_schedule_dates(league_name, tournament["country"] if tournament else "", season_year, len(rounds))
    if len(round_dates) != len(rounds):
        anchor = start_date or date(season_year, 8, 15)
        round_dates = [anchor + timedelta(days=7 * index) for index in range(len(rounds))]

    rows_to_insert: list[tuple] = []
    for round_index, games in enumerate(rounds):
        anchor = round_dates[round_index]
        for game_index, (home_id, away_id) in enumerate(games):
            kickoff = _round_kickoff(anchor, game_index)
            rows_to_insert.append((
                game_state_id, tournament_id, season, kickoff, round_index + 1,
                "Регулярный чемпионат", 1 if round_index < leg_split else 2,
                home_id, away_id,
            ))
    if rows_to_insert:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO fixtures (
                       game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                       home_club_id,away_club_id,status
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
                   ON CONFLICT (game_state_id,tournament_id,season,match_date,home_club_id,away_club_id)
                   DO NOTHING""",
                rows_to_insert,
            )

    expected_per_club = (
        34 if "major league soccer" in league_name.casefold() and len(ids) == 30
        else 32 if (league_code == "ARG-PD" or "argentine primera" in league_name.casefold()) and len(ids) == 30
        else 2 * (len(ids) - 1)
    )
    counts = conn.execute(
        """SELECT club_id,count(*)::int AS matches
           FROM (
               SELECT home_club_id AS club_id FROM fixtures
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s
               UNION ALL
               SELECT away_club_id AS club_id FROM fixtures
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s
           ) team_fixtures
           GROUP BY club_id""",
        (game_state_id,tournament_id,season,game_state_id,tournament_id,season),
    ).fetchall()
    counts_by_club = {str(row["club_id"]):int(row["matches"] or 0) for row in counts}
    mismatches = {
        club_id:counts_by_club.get(club_id,0)
        for club_id in ids if counts_by_club.get(club_id,0) != expected_per_club
    }
    if mismatches:
        raise ValueError(f"{league_name} schedule must give every club {expected_per_club} matches; mismatches={mismatches}")




NATIONAL_CUP_DEFINITIONS = {
    "ENG-PL": (
        ("SM27-ENG-FA-CUP","FA Cup"),
        ("SM27-ENG-EFL-CUP","EFL Cup"),
    ),
    "ESP-LL": (("SM27-ESP-COPA-DEL-REY","Copa del Rey"),),
    "ITA-SA": (("SM27-ITA-COPPA-ITALIA","Coppa Italia"),),
    "DEU-BL": (("SM27-DEU-DFB-POKAL","DFB-Pokal"),),
    "FRA-L1": (("SM27-FRA-COUPE-DE-FRANCE","Coupe de France"),),
    "PRT-PL": (("SM27-PRT-TACA-PORTUGAL","Taça de Portugal"),),
    "NLD-ED": (("SM27-NLD-KNVB-CUP","KNVB Cup"),),
    "RUS-L1": (("SM27-RUS-CUP","Russian Cup"),),
    "TUR-SL": (("SM27-TUR-CUP","Turkish Cup"),),
    "BEL-PL": (("SM27-BEL-CUP","Belgian Cup"),),
    "GRC-L1": (("SM27-GRC-CUP","Greek Cup"),),
    "UKR-L1": (("SM27-UKR-CUP","Ukrainian Cup"),),
}


def _cup_round_name(team_count: int) -> str:
    if team_count >= 32:
        return "Round of 32"
    if team_count >= 16:
        return "Round of 16"
    if team_count == 8:
        return "Quarter-finals"
    if team_count == 4:
        return "Semi-finals"
    if team_count == 2:
        return "Final"
    return f"Round of {team_count}"


def create_domestic_cup_schedule(
    conn: Connection, game_state_id: str, tournament_id: str, season: str,
    clubs: list[dict], start_date: date,
) -> int:
    """Create a seeded single-leg knockout cup, including preliminary byes."""
    clubs = [dict(item) for item in clubs]
    if len(clubs) < 2:
        return 0
    existing = conn.execute(
        """SELECT count(*)::int AS n FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
        (game_state_id,tournament_id,season),
    ).fetchone()
    if int(existing["n"] or 0):
        return 0

    # Higher-ranked league teams enter later; no artificial teams are added.
    clubs.sort(key=lambda item:(
        -int(item.get("reputation") or 0),
        hashlib.sha256(
            f"{game_state_id}:{season}:{tournament_id}:{item['id']}".encode("utf-8")
        ).hexdigest(),
    ))
    team_count=len(clubs)
    target=1 << (team_count.bit_length()-1)
    preliminary_matches=team_count-target
    bye_count=team_count-2*preliminary_matches
    if preliminary_matches:
        bye_clubs=clubs[:bye_count]
        entrants=clubs[bye_count:]
        stage="Preliminary round"
    else:
        bye_clubs=[]
        entrants=clubs
        stage=_cup_round_name(team_count)

    if bye_clubs:
        conn.execute(
            """UPDATE club_tournaments SET group_name='BYE'
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s
                 AND club_id=ANY(%s)""",
            (game_state_id,tournament_id,season,[item["id"] for item in bye_clubs]),
        )
    tournament_code_row=conn.execute("SELECT code FROM tournaments WHERE id=%s",(tournament_id,)).fetchone()
    tournament_code=str(tournament_code_row["code"]) if tournament_code_row else ""
    kickoff_date=_domestic_cup_stage_date(season,tournament_code,team_count,1)
    rows=[]
    for index in range(0,len(entrants)-1,2):
        home=entrants[index]
        away=entrants[index+1]
        kickoff=_round_kickoff(kickoff_date,index//2)
        rows.append((
            game_state_id,tournament_id,season,kickoff,1,stage,1,
            home["id"],away["id"],
        ))
    if not rows:
        return 0
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO fixtures (
                   game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                   home_club_id,away_club_id,status
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
               ON CONFLICT (game_state_id,tournament_id,season,match_date,home_club_id,away_club_id)
               DO NOTHING""",
            rows,
        )
    return len(rows)


def ensure_secondary_league_from_catalog(
    conn: Connection, game_state_id: str, season: str, start_date: date,
    league_code: str, country: str, tournament_code: str, name: str,
    expected_clubs: int,
) -> list[dict]:
    """Create a complete second-tier schedule, preserving season-specific promoted clubs."""
    pool=conn.execute(
        """SELECT source_id,club_name,country,country_iso,league_name,league_code,league_level,
                  division,stadium,stadium_capacity,colors_hex,logo_url,continent,fifa_stars,
                  team_strength,sort_rank,squad_count
           FROM sm27_club_pool
           WHERE league_code=%s AND country=%s AND has_squad=true AND squad_count>=16
           ORDER BY sort_rank,club_name""",
        (league_code,country),
    ).fetchall()
    if len(pool)!=expected_clubs:
        LOGGER.info(
            "Skipping %s second division: expected %s complete clubs, found %s",
            league_code,expected_clubs,len(pool),
        )
        return []
    tournament=conn.execute(
        """INSERT INTO tournaments
           (code,name,country,continent,tournament_type,tier,format,active,logo_url)
           VALUES (%s,%s,%s,'UEFA','league',2,%s,true,%s)
           ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name,country=EXCLUDED.country,
             continent='UEFA',tournament_type='league',tier=2,format=EXCLUDED.format,
             active=true,logo_url=coalesce(tournaments.logo_url,EXCLUDED.logo_url)
           RETURNING id""",
        (
            tournament_code,name,country,
            Jsonb({"points_win":3,"points_draw":1,"season":season,"calendar_year":False}),
            tournament_logo_url(name,country),
        ),
    ).fetchone()
    existing=conn.execute(
        """SELECT c.id,c.name,c.reputation
           FROM club_tournaments ct JOIN clubs c
             ON c.id=ct.club_id AND c.game_state_id=ct.game_state_id
           WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
           ORDER BY c.name""",
        (game_state_id,tournament["id"],season),
    ).fetchall()
    teams=[dict(row) for row in existing]
    if len(teams)<expected_clubs:
        fixture_count=conn.execute(
            """SELECT count(*)::int AS n FROM fixtures
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
            (game_state_id,tournament["id"],season),
        ).fetchone()
        if int(fixture_count["n"] or 0)>0:
            raise ValueError(
                f"Cannot add missing {tournament_code} entrants after its calendar has started"
            )
        club_ids,_=_ensure_career_world_rosters(
            conn,game_state_id,[dict(row) for row in pool],start_date
        )
        catalog_teams=[
            {"id":club_ids[str(row["source_id"])],"name":row["club_name"],
             "reputation":int(row.get("team_strength") or 50)}
            for row in pool
        ]
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                [(game_state_id,tournament["id"],team["id"],season) for team in catalog_teams],
            )
        teams=conn.execute(
            """SELECT c.id,c.name,c.reputation
               FROM club_tournaments ct JOIN clubs c
                 ON c.id=ct.club_id AND c.game_state_id=ct.game_state_id
               WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
               ORDER BY c.name""",
            (game_state_id,tournament["id"],season),
        ).fetchall()
        teams=[dict(row) for row in teams]
    if len(teams)!=expected_clubs:
        raise ValueError(
            f"{tournament_code} membership is incomplete for {season}: "
            f"expected {expected_clubs}, found {len(teams)}"
        )
    fixture_count=conn.execute(
        """SELECT count(*)::int AS n FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
        (game_state_id,tournament["id"],season),
    ).fetchone()
    if not int(fixture_count["n"] or 0):
        create_schedule(
            conn,game_state_id,str(tournament["id"]),teams,season=season,start_date=start_date
        )
    return teams



def _domestic_cup_first_round_date(season: str) -> date:
    """Start national cup draws on the first Saturday in August."""
    year = int(str(season)[:4])
    anchor = date(year, 8, 1)
    return anchor + timedelta(days=(5 - anchor.weekday()) % 7)


def _domestic_cup_final_date(tournament_code: str, season: str) -> date:
    """Keep the EFL Cup final in late February and other national cup finals in May."""
    final_year = int(str(season)[:4]) + 1
    if str(tournament_code) == "SM27-ENG-EFL-CUP":
        february_end = date(final_year, 3, 1) - timedelta(days=1)
        return february_end - timedelta(days=(february_end.weekday() - 6) % 7)
    may_anchor = date(final_year, 5, 15)
    return may_anchor - timedelta(days=(may_anchor.weekday() - 5) % 7)


def _domestic_cup_total_rounds(team_count: int) -> int:
    """Count the preliminary round (when needed) and every knockout round through the final."""
    count = max(2, int(team_count or 0))
    target = 1 << (count.bit_length() - 1)
    return target.bit_length() - 1 + (1 if count > target else 0)


def _domestic_cup_stage_date(
    season: str, tournament_code: str, team_count: int, stage_number: int,
) -> date:
    """Spread knockout rounds evenly from early August to the competition's final."""
    first_date = _domestic_cup_first_round_date(season)
    final_date = _domestic_cup_final_date(tournament_code, season)
    total_rounds = _domestic_cup_total_rounds(team_count)
    if total_rounds <= 1:
        return final_date
    stage = max(1, min(int(stage_number or 1), total_rounds))
    span = (final_date - first_date).days
    offset = round(span * (stage - 1) / (total_rounds - 1))
    return first_date + timedelta(days=offset)


def reschedule_scheduled_domestic_cup_rounds(
    conn: Connection, game_state_id: str, season: str, current_date: date,
) -> int:
    """Move untouched future cup rounds onto their season-wide calendar without rewriting played ties."""
    cups = conn.execute(
        """SELECT t.id,t.code,count(ct.club_id)::int AS team_count
           FROM tournaments t
           JOIN club_tournaments ct ON ct.tournament_id=t.id
           WHERE ct.game_state_id=%s AND ct.season=%s
             AND t.tournament_type='domestic_cup'
           GROUP BY t.id,t.code""",
        (game_state_id, season),
    ).fetchall()
    updated = 0
    for cup in cups:
        stages = conn.execute(
            """SELECT matchday,min(match_date::date) FILTER (WHERE status='scheduled') AS first_date,
                      bool_or(status='completed') AS has_completed
               FROM fixtures
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s
               GROUP BY matchday ORDER BY matchday""",
            (game_state_id, cup["id"], season),
        ).fetchall()
        for stage in stages:
            if stage["first_date"] is None or stage["has_completed"]:
                continue
            planned_date = _domestic_cup_stage_date(
                season, str(cup["code"]), int(cup["team_count"] or 0),
                int(stage["matchday"] or 1),
            )
            planned_date = max(planned_date, current_date + timedelta(days=3))
            shift_days = (planned_date - stage["first_date"]).days
            if shift_days <= 0:
                continue
            result = conn.execute(
                """UPDATE fixtures
                   SET match_date=match_date+(%s * interval '1 day')
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s
                     AND matchday=%s AND status='scheduled'""",
                (shift_days, game_state_id, cup["id"], season, stage["matchday"]),
            )
            updated += max(0, int(getattr(result, "rowcount", 0) or 0))
    return updated

def ensure_domestic_cups(
    conn: Connection, game_state_id: str, season: str, start_date: date,
) -> int:
    """Create missing national cups for active domestic leagues in this save."""
    league_rows=conn.execute(
        """SELECT t.id AS tournament_id,t.code,t.name,t.country,t.tier,
                  bool_or(coalesce(ct.played,0)>0) AS has_played_matches
           FROM club_tournaments ct JOIN tournaments t ON t.id=ct.tournament_id
           WHERE ct.game_state_id=%s AND ct.season=%s
             AND t.tournament_type='league'
           GROUP BY t.id ORDER BY t.tier,t.name""",
        (game_state_id,season),
    ).fetchall()
    if not league_rows:
        return 0
    created=0
    active_league_codes={str(row["code"]).removeprefix("SM27-") for row in league_rows}
    top_played={
        str(row["code"]).removeprefix("SM27-"):bool(row.get("has_played_matches"))
        for row in league_rows
    }
    english_top="ENG-PL" in active_league_codes
    french_top="FRA-L1" in active_league_codes
    german_top="DEU-BL" in active_league_codes
    italian_top="ITA-SA" in active_league_codes
    secondary_cup_entrants: dict[str,list[dict]]={}

    def lower_division_exists_in_save(tournament_code: str) -> bool:
        row=conn.execute(
            """SELECT count(*)::int AS n FROM club_tournaments ct
               JOIN tournaments t ON t.id=ct.tournament_id
               WHERE ct.game_state_id=%s AND ct.season=%s AND t.code=%s""",
            (game_state_id,season,tournament_code),
        ).fetchone()
        return int(row["n"] or 0)>0

    english_lower_ready=english_top and (
        not top_played.get("ENG-PL",False) or lower_division_exists_in_save("SM27-ENG-CH")
    )
    french_lower_ready=french_top and (
        not top_played.get("FRA-L1",False) or lower_division_exists_in_save("SM27-FRA-L2")
    )
    german_lower_ready=german_top and (
        not top_played.get("DEU-BL",False) or lower_division_exists_in_save("SM27-DEU-B2")
    )
    italian_lower_ready=italian_top and (
        not top_played.get("ITA-SA",False) or lower_division_exists_in_save("SM27-ITA-SB")
    )
    required_codes=set()
    for raw in league_rows:
        league_code=str(raw["code"]).removeprefix("SM27-")
        required_codes.update(code for code,_ in NATIONAL_CUP_DEFINITIONS.get(league_code,()))
    if english_top:
        required_codes.add("SM27-ENG-FA-CUP")
        required_codes.add("SM27-ENG-EFL-CUP")
        championship_count=conn.execute(
            """SELECT count(*)::int AS n FROM sm27_club_pool
               WHERE league_code='ENG-CH' AND has_squad=true AND squad_count>=16"""
        ).fetchone()
        if english_lower_ready and int(championship_count["n"] or 0)==24:
            required_codes.add("SM27-ENG-CH")
    if german_top:
        second_count=conn.execute(
            """SELECT count(*)::int AS n FROM sm27_club_pool
               WHERE league_code='DEU-B2' AND country='Germany'
                 AND has_squad=true AND squad_count>=16"""
        ).fetchone()
        if german_lower_ready and int(second_count["n"] or 0)==18:
            required_codes.add("SM27-DEU-B2")
            secondary_cup_entrants["DEU-BL"]=ensure_secondary_league_from_catalog(
                conn,game_state_id,season,start_date,"DEU-B2","Germany",
                "SM27-DEU-B2","2. Bundesliga",18,
            )
            required_codes.add("SM27-DEU-DFB-POKAL")
    if italian_top:
        second_count=conn.execute(
            """SELECT count(*)::int AS n FROM sm27_club_pool
               WHERE league_code='ITA-SB' AND country='Italy'
                 AND has_squad=true AND squad_count>=16"""
        ).fetchone()
        if italian_lower_ready and int(second_count["n"] or 0)==19:
            required_codes.add("SM27-ITA-SB")
            secondary_cup_entrants["ITA-SA"]=ensure_secondary_league_from_catalog(
                conn,game_state_id,season,start_date,"ITA-SB","Italy",
                "SM27-ITA-SB","Serie B",19,
            )
            required_codes.add("SM27-ITA-COPPA-ITALIA")
    if french_top:
        ligue2_count=conn.execute(
            """SELECT count(*)::int AS n FROM sm27_club_pool
               WHERE league_code='FRA-L2' AND country='France'
                 AND has_squad=true AND squad_count>=16"""
        ).fetchone()
        if french_lower_ready and int(ligue2_count["n"] or 0)==18:
            required_codes.add("SM27-FRA-L2")
            required_codes.add("SM27-FRA-COUPE-DE-FRANCE")
    if not required_codes:
        return 0
    existing_rows=conn.execute(
        """SELECT DISTINCT t.code FROM club_tournaments ct
           JOIN tournaments t ON t.id=ct.tournament_id
           JOIN fixtures f ON f.game_state_id=ct.game_state_id
             AND f.tournament_id=ct.tournament_id AND f.season=ct.season
           WHERE ct.game_state_id=%s AND ct.season=%s AND t.code=ANY(%s)""",
        (game_state_id,season,sorted(required_codes)),
    ).fetchall()
    existing_codes={str(row["code"]) for row in existing_rows}
    # Avoid repeating full world-roster imports and per-cup lookups on every matchday.
    if required_codes.issubset(existing_codes):
        reschedule_scheduled_domestic_cup_rounds(conn,game_state_id,season,start_date)
        return 0

    # Import the complete 24-club Championship where the source has full squads.
    # Without a second-tier schedule we deliberately do not apply EPL relegation.
    if english_lower_ready:
        championship_pool=conn.execute(
            """SELECT source_id,club_name,country,country_iso,league_name,league_code,league_level,
                      division,stadium,stadium_capacity,colors_hex,logo_url,continent,fifa_stars,
                      team_strength,sort_rank,squad_count
               FROM sm27_club_pool
               WHERE league_code='ENG-CH' AND has_squad=true AND squad_count>=16
               ORDER BY sort_rank,club_name"""
        ).fetchall()
        if len(championship_pool)==24:
            championship=conn.execute(
                """INSERT INTO tournaments
                   (code,name,country,continent,tournament_type,tier,format,active,logo_url)
                   VALUES ('SM27-ENG-CH','EFL Championship','England','UEFA','league',2,%s,true,%s)
                   ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name,country=EXCLUDED.country,
                     tournament_type='league',tier=2,format=EXCLUDED.format,active=true
                   RETURNING id""",
                (
                    Jsonb({"points_win":3,"points_draw":1,"season":season,"calendar_year":False}),
                    tournament_logo_url("EFL Championship","England"),
                ),
            ).fetchone()
            existing_championship=conn.execute(
                """SELECT c.id,c.name,c.reputation
                   FROM club_tournaments ct JOIN clubs c
                     ON c.id=ct.club_id AND c.game_state_id=ct.game_state_id
                   WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
                   ORDER BY c.name""",
                (game_state_id,championship["id"],season),
            ).fetchall()
            championship_teams=[dict(row) for row in existing_championship]
            if len(championship_teams)<24:
                existing_fixtures=conn.execute(
                    """SELECT count(*)::int AS n FROM fixtures
                       WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                    (game_state_id,championship["id"],season),
                ).fetchone()
                if int(existing_fixtures["n"] or 0)>0:
                    raise ValueError("Cannot add Championship entrants after its calendar has started")
                championship_club_ids,_=_ensure_career_world_rosters(
                    conn,game_state_id,[dict(row) for row in championship_pool],start_date
                )
                catalog_teams=[
                    {"id":championship_club_ids[str(row["source_id"])],
                     "name":row["club_name"],"reputation":int(row.get("team_strength") or 50)}
                    for row in championship_pool
                ]
                with conn.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season)
                           VALUES (%s,%s,%s,%s)
                           ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                        [(game_state_id,championship["id"],team["id"],season) for team in catalog_teams],
                    )
                championship_teams=conn.execute(
                    """SELECT c.id,c.name,c.reputation
                       FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
                       WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
                       ORDER BY c.name""",
                    (game_state_id,championship["id"],season),
                ).fetchall()
                championship_teams=[dict(row) for row in championship_teams]
            if len(championship_teams)!=24:
                raise ValueError("EFL Championship requires 24 active season entrants")
            championship_fixtures=conn.execute(
                """SELECT count(*)::int AS n FROM fixtures
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                (game_state_id,championship["id"],season),
            ).fetchone()
            if not int(championship_fixtures["n"] or 0):
                create_schedule(
                    conn,game_state_id,str(championship["id"]),championship_teams,
                    season=season,start_date=start_date,
                )
                created+=1

    # Import France's complete 18-club Ligue 2 only when Ligue 1 belongs to this career.
    if french_lower_ready:
        ligue2_pool=conn.execute(
            """SELECT source_id,club_name,country,country_iso,league_name,league_code,league_level,
                      division,stadium,stadium_capacity,colors_hex,logo_url,continent,fifa_stars,
                      team_strength,sort_rank,squad_count
               FROM sm27_club_pool
               WHERE league_code='FRA-L2' AND country='France'
                 AND has_squad=true AND squad_count>=16
               ORDER BY sort_rank,club_name"""
        ).fetchall()
        if len(ligue2_pool)==18:
            ligue2=conn.execute(
                """INSERT INTO tournaments
                   (code,name,country,continent,tournament_type,tier,format,active,logo_url)
                   VALUES ('SM27-FRA-L2','Ligue 2','France','UEFA','league',2,%s,true,%s)
                   ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name,country=EXCLUDED.country,
                     tournament_type='league',tier=2,format=EXCLUDED.format,active=true
                   RETURNING id""",
                (
                    Jsonb({"points_win":3,"points_draw":1,"season":season,"calendar_year":False}),
                    tournament_logo_url("Ligue 2","France"),
                ),
            ).fetchone()
            existing_ligue2=conn.execute(
                """SELECT c.id,c.name,c.reputation
                   FROM club_tournaments ct JOIN clubs c
                     ON c.id=ct.club_id AND c.game_state_id=ct.game_state_id
                   WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
                   ORDER BY c.name""",
                (game_state_id,ligue2["id"],season),
            ).fetchall()
            ligue2_teams=[dict(row) for row in existing_ligue2]
            if len(ligue2_teams)<18:
                existing_fixtures=conn.execute(
                    """SELECT count(*)::int AS n FROM fixtures
                       WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                    (game_state_id,ligue2["id"],season),
                ).fetchone()
                if int(existing_fixtures["n"] or 0)>0:
                    raise ValueError("Cannot add Ligue 2 entrants after its calendar has started")
                ligue2_ids,_=_ensure_career_world_rosters(
                    conn,game_state_id,[dict(row) for row in ligue2_pool],start_date
                )
                catalog_teams=[
                    {"id":ligue2_ids[str(row["source_id"])],"name":row["club_name"],
                     "reputation":int(row.get("team_strength") or 50)}
                    for row in ligue2_pool
                ]
                with conn.cursor() as cursor:
                    cursor.executemany(
                        """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season)
                           VALUES (%s,%s,%s,%s)
                           ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                        [(game_state_id,ligue2["id"],team["id"],season) for team in catalog_teams],
                    )
                ligue2_teams=conn.execute(
                    """SELECT c.id,c.name,c.reputation
                       FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
                       WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
                       ORDER BY c.name""",
                    (game_state_id,ligue2["id"],season),
                ).fetchall()
                ligue2_teams=[dict(row) for row in ligue2_teams]
            if len(ligue2_teams)!=18:
                raise ValueError("Ligue 2 requires 18 active season entrants")
            ligue2_fixtures=conn.execute(
                """SELECT count(*)::int AS n FROM fixtures
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                (game_state_id,ligue2["id"],season),
            ).fetchone()
            if not int(ligue2_fixtures["n"] or 0):
                create_schedule(
                    conn,game_state_id,str(ligue2["id"]),ligue2_teams,
                    season=season,start_date=start_date,
                )
                created+=1

    for raw in league_rows:
        league=dict(raw)
        league_code=str(league["code"]).removeprefix("SM27-")
        definitions=NATIONAL_CUP_DEFINITIONS.get(league_code,())
        if not definitions:
            continue
        clubs=conn.execute(
            """SELECT c.id,c.name,c.reputation
               FROM clubs c JOIN club_tournaments ct
                 ON ct.game_state_id=c.game_state_id AND ct.club_id=c.id
               WHERE ct.game_state_id=%s AND ct.season=%s AND ct.tournament_id=%s
               ORDER BY c.reputation DESC,c.name""",
            (game_state_id,season,league["tournament_id"]),
        ).fetchall()
        club_by_id={str(item["id"]):dict(item) for item in clubs}
        secondary_rows=[]
        if league_code in {"ENG-PL","FRA-L1"}:
            secondary_code="SM27-ENG-CH" if league_code=="ENG-PL" else "SM27-FRA-L2"
            secondary=conn.execute(
                "SELECT id FROM tournaments WHERE code=%s",(secondary_code,)
            ).fetchone()
            if secondary:
                secondary_rows=conn.execute(
                    """SELECT c.id,c.name,c.reputation
                       FROM clubs c JOIN club_tournaments ct
                         ON ct.game_state_id=c.game_state_id AND ct.club_id=c.id
                       WHERE ct.game_state_id=%s AND ct.season=%s AND ct.tournament_id=%s
                       ORDER BY c.reputation DESC,c.name""",
                    (game_state_id,season,secondary["id"]),
                ).fetchall()
        elif league_code in secondary_cup_entrants:
            secondary_rows=secondary_cup_entrants[league_code]
        for cup_code,cup_name in definitions:
            existing_cup=conn.execute(
                "SELECT id FROM tournaments WHERE code=%s",(cup_code,)
            ).fetchone()
            has_existing_fixtures=False
            if existing_cup:
                existing_fixture_count=conn.execute(
                    """SELECT count(*)::int AS n FROM fixtures
                       WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                    (game_state_id,existing_cup["id"],season),
                ).fetchone()
                has_existing_fixtures=int(existing_fixture_count["n"] or 0)>0
            current_clubs=dict(club_by_id)
            # Include the available professional second tier before a cup draw begins.
            # Never change entrants after the first cup fixture has been played/scheduled.
            if league_code in {"ENG-PL","FRA-L1","DEU-BL","ITA-SA"} and not has_existing_fixtures:
                current_clubs.update({str(item["id"]):dict(item) for item in secondary_rows})
            club_list=sorted(
                current_clubs.values(),
                key=lambda item:(-int(item.get("reputation") or 0),str(item.get("name") or "")),
            )
            if len(club_list)<2:
                continue
            cup=conn.execute(
                """INSERT INTO tournaments
                   (code,name,country,continent,tournament_type,tier,format,active,logo_url)
                   VALUES (%s,%s,%s,'UEFA','domestic_cup',%s,%s,true,%s)
                   ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name,country=EXCLUDED.country,
                     tournament_type='domestic_cup',tier=EXCLUDED.tier,format=EXCLUDED.format,active=true,
                     logo_url=coalesce(tournaments.logo_url,EXCLUDED.logo_url)
                   RETURNING id""",
                (
                    cup_code,cup_name,league["country"],league["tier"],
                    Jsonb({"competition_format":"knockout","teams":len(club_list),
                           "one_leg":True,"season":season,"qualification":"domestic_cup_winner"}),
                    tournament_logo_url(cup_name,league["country"]),
                ),
            ).fetchone()
            if not has_existing_fixtures:
                eligible_ids=[item["id"] for item in club_list]
                conn.execute(
                    """DELETE FROM club_tournaments
                       WHERE game_state_id=%s AND tournament_id=%s AND season=%s
                         AND NOT (club_id=ANY(%s))""",
                    (game_state_id,cup["id"],season,eligible_ids),
                )
            if not has_existing_fixtures:
                eligible_ids=[item["id"] for item in club_list]
                conn.execute(
                    """DELETE FROM club_tournaments
                       WHERE game_state_id=%s AND tournament_id=%s AND season=%s
                         AND NOT (club_id=ANY(%s))""",
                    (game_state_id,cup["id"],season,eligible_ids),
                )
            with conn.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season,group_name)
                       VALUES (%s,%s,%s,%s,NULL)
                       ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                    [(game_state_id,cup["id"],item["id"],season) for item in club_list],
                )
            fixture_count=conn.execute(
                """SELECT count(*)::int AS n FROM fixtures
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                (game_state_id,cup["id"],season),
            ).fetchone()
            if not int(fixture_count["n"] or 0) and cup_code not in existing_codes:
                created+=create_domestic_cup_schedule(
                    conn,game_state_id,str(cup["id"]),season,club_list,start_date
                )
    reschedule_scheduled_domestic_cup_rounds(conn,game_state_id,season,start_date)
    return created


def advance_domestic_cup_bracket(
    conn: Connection, game_state_id: str, tournament_id: str, season: str,
) -> dict:
    """Create the next single-leg cup round or return the completed cup winner."""
    last=conn.execute(
        """SELECT max(matchday)::int AS matchday,max(match_date)::date AS last_date
           FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND status='completed'""",
        (game_state_id,tournament_id,season),
    ).fetchone()
    if not last or last["matchday"] is None:
        return {}
    cup_meta=conn.execute(
        """SELECT t.code,count(ct.club_id)::int AS team_count
           FROM tournaments t JOIN club_tournaments ct ON ct.tournament_id=t.id
           WHERE t.id=%s AND ct.game_state_id=%s AND ct.season=%s
           GROUP BY t.id,t.code""",
        (tournament_id,game_state_id,season),
    ).fetchone()
    if not cup_meta:
        return {}
    round_rows=conn.execute(
        """SELECT id,home_club_id,away_club_id,home_score,away_score,
                  home_penalties,away_penalties
           FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s
             AND matchday=%s AND status='completed'
           ORDER BY id""",
        (game_state_id,tournament_id,season,last["matchday"]),
    ).fetchall()
    winners=[]
    for raw in round_rows:
        fixture=dict(raw)
        home=str(fixture["home_club_id"])
        away=str(fixture["away_club_id"])
        home_score=int(fixture["home_score"] or 0)
        away_score=int(fixture["away_score"] or 0)
        if home_score==away_score:
            hp=fixture.get("home_penalties")
            ap=fixture.get("away_penalties")
            if hp is None or ap is None or hp==ap:
                seed=int(hashlib.sha256(
                    f"{game_state_id}:{tournament_id}:{season}:{fixture['id']}:cup-penalties".encode("utf-8")
                ).hexdigest()[:8],16)
                rng=random.Random(seed)
                hp=4+rng.randint(0,3)
                ap=3+rng.randint(0,2)
                if hp==ap:
                    hp+=1
                conn.execute(
                    "UPDATE fixtures SET home_penalties=%s,away_penalties=%s WHERE id=%s",
                    (hp,ap,fixture["id"]),
                )
            winner=home if int(hp)>int(ap) else away
        else:
            winner=home if home_score>away_score else away
        winners.append(winner)

    byes=conn.execute(
        """SELECT club_id FROM club_tournaments
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND group_name='BYE'
           ORDER BY club_id""",
        (game_state_id,tournament_id,season),
    ).fetchall()
    winners.extend(str(row["club_id"]) for row in byes)
    if byes:
        conn.execute(
            """UPDATE club_tournaments SET group_name=NULL
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND group_name='BYE'""",
            (game_state_id,tournament_id,season),
        )
    if len(winners)<=1:
        if not winners:
            return {}
        champion=conn.execute(
            "SELECT id,name FROM clubs WHERE id=%s AND game_state_id=%s",
            (winners[0],game_state_id),
        ).fetchone()
        return {"winner":dict(champion) if champion else None,"created":False}

    if len(winners)%2:
        seed=int(hashlib.sha256(
            f"{game_state_id}:{tournament_id}:{season}:{last['matchday']}:cup-bye".encode("utf-8")
        ).hexdigest()[:8],16)
        random.Random(seed).shuffle(winners)
        bye=winners.pop()
        conn.execute(
            """UPDATE club_tournaments SET group_name='BYE'
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND club_id=%s""",
            (game_state_id,tournament_id,season,bye),
        )
    seed=int(hashlib.sha256(
        f"{game_state_id}:{tournament_id}:{season}:{last['matchday']}:cup-draw".encode("utf-8")
    ).hexdigest()[:8],16)
    random.Random(seed).shuffle(winners)
    next_round_size=len(winners)
    stage=_cup_round_name(next_round_size)
    next_round=int(last["matchday"])+1
    planned_date=_domestic_cup_stage_date(season,str(cup_meta["code"]),int(cup_meta["team_count"] or 0),next_round)
    next_date=max(planned_date,(last["last_date"] or date.today())+timedelta(days=14))
    rows=[]
    for index in range(0,len(winners),2):
        home_id,away_id=winners[index],winners[index+1]
        kickoff=_round_kickoff(next_date,index//2)
        rows.append((
            game_state_id,tournament_id,season,kickoff,next_round,
            stage,1,home_id,away_id,
        ))
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO fixtures (
                   game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                   home_club_id,away_club_id,status
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
               ON CONFLICT (game_state_id,tournament_id,season,match_date,home_club_id,away_club_id)
               DO NOTHING""",
            rows,
        )
    return {"created":True,"round":int(last["matchday"])+1,"fixtures_created":len(rows)}


CORE_EUROPEAN_LEAGUES = (
    "ENG-PL", "ESP-LL", "ITA-SA", "DEU-BL", "FRA-L1",
    "PRT-PL", "TUR-SL", "NLD-ED", "BEL-PL", "RUS-L1",
    "GRC-L1", "UKR-L1",
)
EXPECTED_CLUBS_BY_LEAGUE = {
    "ENG-PL": 20, "ESP-LL": 20, "ITA-SA": 20, "DEU-BL": 18,
    "FRA-L1": 18, "PRT-PL": 18, "TUR-SL": 18, "NLD-ED": 18,
    "BEL-PL": 18, "RUS-L1": 16, "GRC-L1": 8, "UKR-L1": 6,
}
UEFA_COMPETITIONS = (
    ("SM27-UCL", "UEFA Champions League", 8),
    ("SM27-UEL", "UEFA Europa League", 8),
    ("SM27-UECL", "UEFA Conference League", 6),
)

UEFA_2026_SOURCE_IDS = {
    "SM27-UCL": (
        "Q201584","Q9617","Q18711","Q8701","Q7156","Q15789","Q478167","Q41420",
        "Q190916","Q1120838","Q6601875","Q134241","Q495299","Q631","Q392310","Q702455",
        "Q191843","Q19516","Q1130849","Q50602","Q18656","Q2641","Q483020","Q128446",
        "Q11938","Q8723","Q8682","Q2739","Q43082535","Q172969","Q194393","Q192253",
        "Q75729","Q4512","Q211177","Q12297",
    ),
    "SM27-UEL": (
        "Q187528","Q39056364","Q191264","Q131499","Q172567","Q19568","Q31533","Q8749",
        "Q19593","Q19467","Q208396","Q172803","Q986529","Q22707","Q189170","Q1422",
        "Q52942","Q104761","Q144190","Q214374","Q704","Q132885","Q1543","Q318348",
        "Q931704","Q19628","Q240783","Q10315","Q19509","Q994811","Q193481","Q124007617",
        "Q18739","Q1853273","Q196160","Q206838",
    ),
    "SM27-UECL": (
        "Q301431","Q81888","Q1886","Q128897","Q75684","Q205685","Q19453","Q188430",
        "Q173009","Q136433","Q1302027","Q106394","Q18232","Q8806","Q181216","Q202093",
        "Q16374651","Q729512","Q425599","Q420594","Q12654411","Q382324","Q3241301","Q633521",
        "Q618520","Q749138","Q180305","Q210025","Q17442894","Q4122219","Q19963391","Q138248",
        "Q464775","Q192641","Q19603","Q16838020",
    ),
}
UEFA_QUALIFICATION_RULES = {
    # UCL, UEL, UECL, relegation play-off, relegation
    "ENG-PL": (4,2,1,0,3), "ESP-LL": (4,2,1,0,3), "ITA-SA": (4,2,1,0,3),
    "DEU-BL": (4,2,1,1,2), "FRA-L1": (3,2,1,1,2), "PRT-PL": (2,2,1,1,2),
    "NLD-ED": (1,2,1,1,2), "RUS-L1": (2,2,2,1,2), "TUR-SL": (1,1,2,0,3),
    "UKR-L1": (1,1,1,2,2), "BEL-PL": (1,1,2,0,2), "GRC-L1": (1,1,2,0,0),
}


def _future_uefa_participant_ids(
    conn: Connection, game_state_id: str, previous_season: str, next_season: str,
) -> dict[str,list[str]]:
    """Use previous-season league positions plus varied, country-balanced wildcards."""
    participants: dict[str,list[str]] = {code:[] for code,_,_ in UEFA_COMPETITIONS}
    already_selected: set[str] = set()
    for league_code,slots in UEFA_QUALIFICATION_RULES.items():
        league_tournament = conn.execute(
            "SELECT id FROM tournaments WHERE code=%s",
            ("SM27-"+league_code,),
        ).fetchone()
        if league_tournament:
            league_rows = conn.execute(
                """SELECT c.external_id,ct.points,ct.goal_difference,ct.goals_for
                   FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
                   WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
                   ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,
                            ct.goals_for DESC,c.name""",
                (game_state_id,league_tournament["id"],previous_season),
            ).fetchall()
            source_ids=[str(row["external_id"]) for row in league_rows if row.get("external_id")]
        else:
            source_ids=[]
        if not source_ids:
            source_rows=conn.execute(
                """SELECT source_id FROM sm27_club_pool
                   WHERE league_code=%s AND has_squad=true AND squad_count>=16
                   ORDER BY team_strength DESC,sort_rank,club_name""",
                (league_code,),
            ).fetchall()
            source_ids=[str(row["source_id"]) for row in source_rows]
        ucl,uel,uecl,_,_=slots
        for competition_code,count in (
            ("SM27-UCL",ucl),("SM27-UEL",uel),("SM27-UECL",uecl)
        ):
            for source_id in source_ids:
                if count <= 0:
                    break
                if source_id in already_selected:
                    continue
                participants[competition_code].append(source_id)
                already_selected.add(source_id)
                count -= 1

    wildcard_rows=conn.execute(
        """SELECT source_id,country,coalesce(team_strength,0)::int AS team_strength,
                  coalesce(fifa_stars,0)::float AS fifa_stars,league_code
           FROM sm27_club_pool
           WHERE continent='UEFA' AND has_squad=true AND squad_count>=16
             AND league_code<>ALL(%s)
           ORDER BY country,club_name""",
        [list(UEFA_QUALIFICATION_RULES)],
    ).fetchall()
    wildcard_by_code: dict[str,list[str]]={code:[] for code,_,_ in UEFA_COMPETITIONS}
    for competition_code,_,_ in UEFA_COMPETITIONS:
        country_counts: dict[str,int]={}
        pool=[]
        for raw in wildcard_rows:
            item=dict(raw)
            source_id=str(item["source_id"])
            if source_id in already_selected:
                continue
            country=str(item.get("country") or "")
            digest=hashlib.sha256(
                f"{game_state_id}:{next_season}:{competition_code}:{source_id}:wildcard".encode("utf-8")
            ).hexdigest()
            variation=(int(digest[:8],16)%1000)/1000*4.0
            score=int(item.get("team_strength") or 0)+variation
            pool.append((score,country,source_id))
        pool.sort(key=lambda item:(item[0],item[2]),reverse=True)
        for _,country,source_id in pool:
            if country_counts.get(country,0)>=2:
                continue
            wildcard_by_code[competition_code].append(source_id)
            country_counts[country]=country_counts.get(country,0)+1
            already_selected.add(source_id)
            if len(participants[competition_code])+len(wildcard_by_code[competition_code])>=36:
                break
        participants[competition_code].extend(wildcard_by_code[competition_code])
        if len(participants[competition_code])!=36:
            raise ValueError(
                f"Не удалось сформировать 36 участников {competition_code} для сезона {next_season}: "
                f"{len(participants[competition_code])}"
            )

    # Any eligible national cup winner replaces the lowest UEL wildcard, including winners from top leagues.
    cup_winners=conn.execute(
        """SELECT DISTINCT ON (t.id) winner.external_id AS source_id
           FROM tournaments t
           JOIN fixtures f ON f.tournament_id=t.id AND f.game_state_id=%s AND f.season=%s
           JOIN clubs winner ON winner.id=CASE
             WHEN coalesce(f.home_score,0)>coalesce(f.away_score,0) THEN f.home_club_id
             WHEN coalesce(f.away_score,0)>coalesce(f.home_score,0) THEN f.away_club_id
             WHEN coalesce(f.home_penalties,0)>coalesce(f.away_penalties,0) THEN f.home_club_id
             ELSE f.away_club_id END
           WHERE t.tournament_type='domestic_cup' AND f.status='completed'
             AND f.matchday=(
                 SELECT max(last_fixture.matchday) FROM fixtures last_fixture
                 WHERE last_fixture.game_state_id=f.game_state_id
                   AND last_fixture.tournament_id=f.tournament_id AND last_fixture.season=f.season
             )
           ORDER BY t.id,f.match_date DESC""",
        (game_state_id,previous_season),
    ).fetchall()
    for raw in cup_winners:
        source_id=str(raw.get("source_id") or "")
        if not source_id or source_id in already_selected:
            continue
        eligible=conn.execute(
            """SELECT 1 FROM sm27_club_pool
               WHERE source_id=%s AND continent='UEFA' AND has_squad=true AND squad_count>=16""",
            (source_id,),
        ).fetchone()
        if not eligible or not wildcard_by_code["SM27-UEL"]:
            continue
        dropped=wildcard_by_code["SM27-UEL"].pop()
        participants["SM27-UEL"].remove(dropped)
        already_selected.discard(dropped)
        participants["SM27-UEL"].append(source_id)
        already_selected.add(source_id)
    return participants




def uefa_league_phase_start_date(season: str, season_start: date) -> date:
    """Keep European matchdays inside the stated career season."""
    return max(season_start,date(int(str(season)[:4]),9,15))


def has_scheduled_fixture_rest_violations(
    conn: Connection, game_state_id: str, season: str, current_date: date | None = None,
) -> bool:
    """Detect overdue matches and future fixtures scheduled less than three days apart."""
    row=conn.execute(
        """WITH club_events AS (
               SELECT home_club_id AS club_id,match_date,status
               FROM fixtures WHERE game_state_id=%s AND season=%s
               UNION ALL
               SELECT away_club_id AS club_id,match_date,status
               FROM fixtures WHERE game_state_id=%s AND season=%s
           ),
           sequenced AS (
               SELECT club_id,status,match_date::date AS match_day,
                      lag(match_date::date) OVER (
                        PARTITION BY club_id ORDER BY match_date
                      ) AS previous_day
               FROM club_events
           )
           SELECT EXISTS(
               SELECT 1 FROM sequenced
               WHERE status='scheduled' AND (
                   (%s::date IS NOT NULL AND match_day<%s::date)
                   OR (previous_day IS NOT NULL AND match_day-previous_day<3)
               )
           ) AS has_violations""",
        (game_state_id,season,game_state_id,season,current_date,current_date),
    ).fetchone()
    return bool(row and row["has_violations"])


def reschedule_fixtures_with_rest(
    conn: Connection, game_state_id: str, start_date: date, season: str | None = None,
) -> int:
    """Enforce three calendar days between every club's fixtures across all competitions."""
    completed = conn.execute(
        """SELECT club_id,max(match_date::date) AS last_date
           FROM (
               SELECT home_club_id AS club_id,match_date
               FROM fixtures WHERE game_state_id=%s AND status='completed'
               UNION ALL
               SELECT away_club_id AS club_id,match_date
               FROM fixtures WHERE game_state_id=%s AND status='completed'
           ) played
           GROUP BY club_id""",
        (game_state_id,game_state_id),
    ).fetchall()
    last_by_club = {str(row["club_id"]):row["last_date"] for row in completed}
    params: list = [game_state_id]
    season_filter = ""
    if season:
        season_filter = " AND f.season=%s"
        params.append(season)
    fixtures = conn.execute(
        """SELECT f.id,f.match_date,f.home_club_id,f.away_club_id,f.season,
                  coalesce(t.tier,99)::int AS tournament_tier
           FROM fixtures f LEFT JOIN tournaments t ON t.id=f.tournament_id
           WHERE f.game_state_id=%s AND f.status='scheduled'"""+season_filter+"""
           ORDER BY f.match_date,tournament_tier,f.matchday,f.id""",
        params,
    ).fetchall()
    updates=[]
    for raw in fixtures:
        fixture=dict(raw)
        home=str(fixture["home_club_id"])
        away=str(fixture["away_club_id"])
        old_dt=fixture["match_date"]
        old_day=old_dt.date() if isinstance(old_dt,datetime) else old_dt
        proposed_day=max(old_day,start_date)
        home_last=last_by_club.get(home)
        away_last=last_by_club.get(away)
        earliest_day=proposed_day
        if home_last:
            earliest_day=max(earliest_day,home_last+timedelta(days=3))
        if away_last:
            earliest_day=max(earliest_day,away_last+timedelta(days=3))
        actual_day=earliest_day
        if actual_day!=old_day:
            kickoff=old_dt.timetz().replace(tzinfo=None) if isinstance(old_dt,datetime) else datetime.min.time()
            new_dt=datetime.combine(actual_day,kickoff).replace(tzinfo=timezone.utc)
            updates.append((new_dt,fixture["id"],game_state_id))
        last_by_club[home]=actual_day
        last_by_club[away]=actual_day
    if updates:
        with conn.cursor() as cursor:
            cursor.executemany(
                """UPDATE fixtures SET match_date=%s
                   WHERE id=%s AND game_state_id=%s AND status='scheduled'""",
                updates,
            )
    return len(updates)



def create_uefa_league_phase_schedule(
    conn: Connection, game_state_id: str, tournament_id: str, season: str,
    start_date: date, matches_per_team: int,
) -> int:
    """Create a country-safe UEFA league phase from strength-ranked pots."""
    memberships = conn.execute(
        """SELECT ct.club_id,coalesce(c.reputation,0)::int AS team_strength,c.name,
                  coalesce(p.country,c.country,'') AS country,
                  coalesce(p.league_code,'') AS league_code
           FROM club_tournaments ct
           JOIN clubs c ON c.id=ct.club_id AND c.game_state_id=ct.game_state_id
           LEFT JOIN sm27_club_pool p ON p.source_id=c.external_id
           WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
           ORDER BY coalesce(c.reputation,0) DESC,c.name,ct.club_id""",
        (game_state_id,tournament_id,season),
    ).fetchall()
    ranked_teams = [dict(row) for row in memberships]
    team_ids = [str(row["club_id"]) for row in ranked_teams]
    if len(team_ids) != 36:
        raise ValueError(f"UEFA league phase requires 36 clubs, got {len(team_ids)}")
    if int(matches_per_team) not in (6, 8):
        raise ValueError("UEFA league phase supports six or eight matches per club")
    existing = conn.execute(
        """SELECT count(*)::int AS n FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
        (game_state_id,tournament_id,season),
    ).fetchone()
    if int(existing["n"] or 0):
        return 0

    seed = int(hashlib.sha256(
        f"{game_state_id}:{tournament_id}:{season}:uefa-pots-{matches_per_team}".encode("utf-8")
    ).hexdigest()[:8],16)
    pot_size = 6 if int(matches_per_team) == 6 else 9
    pot_count = 6 if int(matches_per_team) == 6 else 4
    pots = [team_ids[pot_index*pot_size:(pot_index+1)*pot_size] for pot_index in range(pot_count)]
    country_by_club = {}
    for row in ranked_teams:
        country = str(row.get("country") or "").strip()
        league_code = str(row.get("league_code") or "")
        if country.casefold() in {"united kingdom", "uk", "great britain"}:
            country = {
                "ENG": "England", "SCO": "Scotland", "WAL": "Wales",
                "NIR": "Northern Ireland",
            }.get(league_code.split("-", 1)[0], country)
        country_by_club[str(row["club_id"])] = country
    rounds = build_uefa_pot_draw(pots,seed,country_by_club)
    rows=[]
    first_date=uefa_league_phase_start_date(season,start_date)
    for round_index,games in enumerate(rounds):
        match_date=first_date+timedelta(days=18*round_index)
        for game_index,(home_id,away_id) in enumerate(games):
            kickoff=datetime.combine(match_date,datetime.min.time()).replace(tzinfo=timezone.utc)+timedelta(hours=17+(game_index%3))
            rows.append((
                game_state_id,tournament_id,season,kickoff,round_index+1,
                "League phase",1,home_id,away_id,
            ))
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO fixtures (
                   game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                   home_club_id,away_club_id,status
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
               ON CONFLICT (game_state_id,tournament_id,season,match_date,home_club_id,away_club_id)
               DO NOTHING""",
            rows,
        )
    return len(rows)


def _ensure_career_world_rosters(
    conn: Connection, game_state_id: str, pool_rows: list[dict], game_date: date,
) -> tuple[dict[str,str],int]:
    """Ensure club identities and import any missing real source players in one batch."""
    club_ids: dict[str,str]={}
    pool_by_source={str(row["source_id"]):dict(row) for row in pool_rows}
    for source_id,pool_row in pool_by_source.items():
        club_ids[source_id]=make_club(conn,game_state_id,pool_row)

    source_ids=list(pool_by_source)
    if not source_ids:
        return club_ids,0
    rows=conn.execute(
        """SELECT b.source_id,b.club_source_id,b.name,b.nationality,b.date_of_birth,
                  b.source_position,b.market_value_eur,b.market_value_as_of,b.source_name,b.source_url,
                  b.fc27_player_id,b.fc27_position,b.fc27_overall,b.fc27_potential,b.fc27_attributes,
                  b.baseline_age,b.baseline_position,b.baseline_overall,b.baseline_potential,
                  b.baseline_market_value,b.baseline_market_value_as_of,b.baseline_market_value_source,
                  b.baseline_weekly_wage,b.baseline_contract_end,b.baseline_attributes,
                  b.baseline_profile_source,b.baseline_source_name,b.baseline_source_url,
                  b.baseline_wage_source
           FROM sm27_player_baseline_catalog b
           WHERE b.club_source_id=ANY(%s)
             AND NOT EXISTS (
                 SELECT 1 FROM players p
                 WHERE p.game_state_id=%s AND p.external_id=b.source_id
             )
           ORDER BY b.club_source_id,b.name""",
        (source_ids,game_state_id),
    ).fetchall()
    inserts=[]
    for raw in rows:
        player=dict(raw)
        pool=pool_by_source[str(player["club_source_id"])]
        club_id=club_ids[str(player["club_source_id"])]
        dob=player.get("date_of_birth")
        age=int(player.get("baseline_age") or (
            max(16,min(43,int((game_date-dob).days/365.2425))) if dob else 24
        ))
        position=normalise_player_position(
            player.get("baseline_position") or player.get("fc27_position")
            or player.get("source_position") or "CM",
            str(player["source_id"]),
        )
        overall=int(player.get("baseline_overall") or player.get("fc27_overall") or overall_from_market_value(
            int(player.get("market_value_eur") or 0),age,int(pool.get("team_strength") or 50),
            int(hashlib.sha1(str(player["source_id"]).encode()).hexdigest()[:8],16),
        ))
        potential=int(player.get("baseline_potential") or player.get("fc27_potential") or max(
            overall,potential_from_overall(overall,age,int(hashlib.sha1(str(player["source_id"]).encode()).hexdigest()[:8],16))
        ))
        attributes=dict(player.get("baseline_attributes") or player.get("fc27_attributes") or {})
        if not attributes:
            attributes=player_attributes(overall,position,str(player["source_id"]))
        market_value=int(player.get("baseline_market_value") or player.get("market_value_eur") or 0)
        market_source=player.get("baseline_market_value_source") or (
            "Transfermarkt" if int(player.get("market_value_eur") or 0)>0 else "SM27 estimate"
        )
        if market_value<=0:
            market_value=estimated_market_value(
                overall,potential,age,pool.get("league_name") or "",pool.get("country") or "",attributes
            )
        wage=int(player.get("baseline_weekly_wage") or estimated_weekly_wage(
            overall,age,int(pool.get("team_strength") or 50),str(player["name"])
        ))
        contract_end=player.get("baseline_contract_end") or estimated_contract_end(age,str(player["source_id"]))
        active_club_id=None if contract_end<game_date else club_id
        profile_source=player.get("baseline_profile_source") or (
            "EA SPORTS FC 27 official ratings database" if player.get("fc27_player_id")
            else "SM27 estimate — player not matched in FC 27 ratings database"
        )
        source_name=player.get("baseline_source_name") or player.get("source_name") or "OpenFootballBase"
        source_url=player.get("baseline_source_url") or player.get("source_url")
        wage_source=player.get("baseline_wage_source") or "SM27 career wage model"
        original_data={
            "sm27_baseline":player_baseline_snapshot(overall,potential,market_value,attributes),
            "market_value_source":market_source,
            "market_value_as_of":_json_safe_date(player.get("baseline_market_value_as_of") or player.get("market_value_as_of")),
            "market_value_model":"league-age-ovr-potential-attributes-v1" if market_source=="SM27 estimate" else None,
            "game_rating_type":"EA SPORTS FC 27" if player.get("fc27_player_id") else "SM27 estimate",
            "wage_source":wage_source,
        }
        inserts.append((
            game_state_id,active_club_id,str(player["source_id"]),player["name"],player.get("nationality"),
            dob,age,position,overall,potential,market_value,wage,contract_end,
            Jsonb(attributes),Jsonb(original_data),source_name,source_url,
            flag_for_nationality(player.get("nationality")),profile_source,player.get("fc27_player_id"),
            market_source,
        ))
    if inserts:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO players (
                       game_state_id,club_id,external_id,name,nationality,birth_date,age,position,
                       secondary_positions,overall,potential,market_value,weekly_wage,contract_end,
                       attributes,original_data,source_name,source_url,form,morale,sharpness,
                       nationality_flag,profile_source,fc27_player_id,market_value_source
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,ARRAY[]::text[],%s,%s,%s,%s,%s,%s,%s,%s,%s,
                             50,70,85,%s,%s,%s,%s)
                   ON CONFLICT (game_state_id,external_id) DO NOTHING""",
                inserts,
            )
    return club_ids,len(inserts)


def ensure_world_career_competitions(
    conn: Connection, game_state_id: str, season: str, start_date: date,
    selected_league_code: str | None = None, create_schedules: bool = True,
) -> dict:
    """Add verified top divisions from ten European countries and three UEFA competitions."""
    game_date=start_date
    league_rows=conn.execute(
        """SELECT source_id,club_name,country,country_iso,league_name,league_code,league_level,
                  division,stadium,stadium_capacity,colors_hex,logo_url,continent,fifa_stars,team_strength
           FROM sm27_club_pool
           WHERE league_code=ANY(%s) AND has_squad=true AND squad_count>=16
           ORDER BY league_code,sort_rank,club_name""",
        [list(CORE_EUROPEAN_LEAGUES)],
    ).fetchall()
    pool_rows=[dict(row) for row in league_rows]
    leagues_by_code: dict[str,list[dict]]={}
    for row in pool_rows:
        leagues_by_code.setdefault(str(row["league_code"]),[]).append(row)
    for code in CORE_EUROPEAN_LEAGUES:
        if code==selected_league_code:
            continue
        rows=leagues_by_code.get(code,[])
        expected_clubs = EXPECTED_CLUBS_BY_LEAGUE.get(code)
        if expected_clubs is None or len(rows) != expected_clubs:
            LOGGER.warning(
                "Skipping incomplete career league %s: expected %s clubs, found %s",
                code,expected_clubs,len(rows),
            )
            continue
        league=rows[0]
        tournament=conn.execute(
            """INSERT INTO tournaments (code,name,country,continent,tournament_type,tier,format,active,logo_url)
               VALUES (%s,%s,%s,'UEFA','league',%s,%s,true,%s)
               ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name,country=EXCLUDED.country,
                 continent='UEFA',tournament_type='league',tier=EXCLUDED.tier,format=EXCLUDED.format,
                 active=true,logo_url=coalesce(tournaments.logo_url,EXCLUDED.logo_url)
               RETURNING id""",
            (
                "SM27-"+code,league["league_name"],league["country"],league["league_level"] or 1,
                Jsonb({"points_win":3,"points_draw":1,"season":season,"calendar_year":False}),
                tournament_logo_url(league["league_name"],league["country"]),
            ),
        ).fetchone()
        club_ids,_=_ensure_career_world_rosters(conn,game_state_id,rows,game_date)
        teams=[]
        for row in rows:
            source_id=str(row["source_id"])
            teams.append({
                "id":club_ids[source_id],"name":row["club_name"],
                "reputation":int(row.get("team_strength") or round(float(row.get("fifa_stars") or 2.5)*20)),
            })
        # A season rollover may already contain promoted/relegated club memberships.
        # Preserve those save-specific entrants instead of re-adding the catalog's old top division.
        active_memberships=conn.execute(
            """SELECT c.id,c.name,c.reputation
               FROM club_tournaments ct JOIN clubs c
                 ON c.id=ct.club_id AND c.game_state_id=ct.game_state_id
               WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
               ORDER BY c.name""",
            (game_state_id,tournament["id"],season),
        ).fetchall()
        if active_memberships:
            teams=[dict(item) for item in active_memberships]
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season)
                   VALUES (%s,%s,%s,%s) ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                [(game_state_id,tournament["id"],team["id"],season) for team in teams],
            )
        existing=conn.execute(
            """SELECT count(*)::int AS n FROM fixtures
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
            (game_state_id,tournament["id"],season),
        ).fetchone()
        if create_schedules and int(existing["n"] or 0)==0:
            create_schedule(conn,game_state_id,str(tournament["id"]),teams,season=season,start_date=start_date)

    if str(season) == "2026/27":
        participant_source_ids = {
            code:list(source_ids) for code,source_ids in UEFA_2026_SOURCE_IDS.items()
        }
    else:
        previous_season = f"{int(str(season)[:4])-1}/{int(str(season)[:4])%100:02d}"
        participant_source_ids = _future_uefa_participant_ids(
            conn,game_state_id,previous_season,season
        )
    all_participant_ids = list(dict.fromkeys(
        source_id for code,_,_ in UEFA_COMPETITIONS
        for source_id in participant_source_ids.get(code,[])
    ))
    if len(all_participant_ids) != 108:
        raise ValueError(
            f"UEFA entries must be 108 distinct club identities, got {len(all_participant_ids)}"
        )
    participant_rows = conn.execute(
        """SELECT source_id,club_name,country,country_iso,league_name,league_code,league_level,
                  division,stadium,stadium_capacity,colors_hex,logo_url,continent,fifa_stars,
                  team_strength,sort_rank,squad_count
           FROM sm27_club_pool
           WHERE source_id=ANY(%s) AND has_squad=true AND squad_count>=16""",
        (all_participant_ids,),
    ).fetchall()
    pool_by_id={str(row["source_id"]):dict(row) for row in participant_rows}
    missing=[source_id for source_id in all_participant_ids if source_id not in pool_by_id]
    if missing:
        raise ValueError("Missing real UEFA club records in catalog: "+", ".join(missing))
    club_ids,_=_ensure_career_world_rosters(
        conn,game_state_id,[pool_by_id[source_id] for source_id in all_participant_ids],game_date
    )
    for index,(code,name,matches_per_team) in enumerate(UEFA_COMPETITIONS):
        tournament=conn.execute(
            """INSERT INTO tournaments (code,name,country,continent,tournament_type,tier,format,active,logo_url)
               VALUES (%s,%s,'Europe','UEFA','league',%s,%s,true,%s)
               ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name,continent='UEFA',
                 tournament_type='league',tier=EXCLUDED.tier,format=EXCLUDED.format,
                 active=true,logo_url=coalesce(tournaments.logo_url,EXCLUDED.logo_url)
               RETURNING id""",
            (
                code,name,index+1,
                Jsonb({"competition_format":"uefa_swiss","matches_per_team":matches_per_team,
                       "teams":36,"pots":6 if matches_per_team==6 else 4,"season":season,
                       "draw_model":"six-pots-country-safe" if matches_per_team==6 else "four-pots-country-safe"}),
                tournament_logo_url(name,"Europe"),
            ),
        ).fetchone()
        tranche=[pool_by_id[source_id] for source_id in participant_source_ids[code]]
        if len(tranche)!=36 or len(set(participant_source_ids[code]))!=36:
            raise ValueError(f"{code} must contain 36 unique real clubs for {season}")
        existing_uefa_fixtures=conn.execute(
            """SELECT count(*)::int AS n FROM fixtures
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
            (game_state_id,tournament["id"],season),
        ).fetchone()
        if not int(existing_uefa_fixtures["n"] or 0):
            # The previous season's UEFA entries must not leak into the new access list.
            conn.execute(
                """DELETE FROM club_tournaments
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                (game_state_id,tournament["id"],season),
            )
            with conn.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season,group_name)
                       VALUES (%s,%s,%s,%s,%s)
                       ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                    [
                        (game_state_id,tournament["id"],club_ids[str(row["source_id"])],season,
                         "Seed "+str(seed+1))
                        for seed,row in enumerate(tranche)
                    ],
                )
        if create_schedules:
            create_uefa_league_phase_schedule(
                conn,game_state_id,str(tournament["id"]),season,start_date,matches_per_team
            )
    return {
        "domestic_competitions":sum(
            1 for code in CORE_EUROPEAN_LEAGUES
            if code!=selected_league_code
            and len(leagues_by_code.get(code,[]))==EXPECTED_CLUBS_BY_LEAGUE[code]
        ),
        "uefa_competitions":3,
        "uefa_clubs":108,
    }


def _resolve_uefa_tie(
    conn: Connection, game_state_id: str, tournament_id: str, season: str, tie_key: str,
) -> tuple[str,str] | None:
    fixtures=conn.execute(
        """SELECT id,home_club_id,away_club_id,home_score,away_score,
                  home_penalties,away_penalties,match_date
           FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND tie_key=%s
             AND status='completed'
           ORDER BY match_date,id""",
        (game_state_id,tournament_id,season,tie_key),
    ).fetchall()
    if not fixtures:
        return None
    goals: dict[str,int]={}
    for fixture in fixtures:
        home=str(fixture["home_club_id"])
        away=str(fixture["away_club_id"])
        goals[home]=goals.get(home,0)+int(fixture["home_score"] or 0)
        goals[away]=goals.get(away,0)+int(fixture["away_score"] or 0)
    ranked=sorted(goals.items(),key=lambda item:item[1],reverse=True)
    if len(ranked)<2:
        return None
    if ranked[0][1]!=ranked[1][1]:
        return ranked[0][0],ranked[1][0]
    latest=dict(fixtures[-1])
    home=str(latest["home_club_id"])
    away=str(latest["away_club_id"])
    hp=latest.get("home_penalties")
    ap=latest.get("away_penalties")
    if hp is None or ap is None or hp==ap:
        seed=int(hashlib.sha256(f"{tie_key}:penalties".encode()).hexdigest()[:8],16)
        rng=random.Random(seed)
        hp=4+rng.randint(0,3)
        ap=3+rng.randint(0,2)
        if hp==ap:
            hp+=1
        conn.execute(
            """UPDATE fixtures SET home_penalties=%s,away_penalties=%s,
                      went_to_penalties=true,extra_time=true
               WHERE id=%s AND game_state_id=%s""",
            (hp,ap,latest["id"],game_state_id),
        )
    winner,loser=(home,away) if int(hp)>int(ap) else (away,home)
    return winner,loser


def _create_uefa_ties(
    conn: Connection, game_state_id: str, tournament_id: str, season: str,
    stage: str, pairs: list[tuple[str,str]], start_date: date, matchday_base: int,
    single_leg: bool=False,
) -> int:
    rows=[]
    for index,(higher_seed,lower_seed) in enumerate(pairs,1):
        tie_key=f"{season}:{stage}:{index}"
        if single_leg:
            rows.append((game_state_id,tournament_id,season,
                datetime.combine(start_date,datetime.min.time()).replace(tzinfo=timezone.utc)+timedelta(hours=19),
                matchday_base+1,stage,1,higher_seed,lower_seed,tie_key))
        else:
            first=start_date+timedelta(days=(index-1)%2)
            second=start_date+timedelta(days=7+(index-1)%2)
            rows.append((game_state_id,tournament_id,season,
                datetime.combine(first,datetime.min.time()).replace(tzinfo=timezone.utc)+timedelta(hours=19),
                matchday_base+1,stage,1,lower_seed,higher_seed,tie_key))
            rows.append((game_state_id,tournament_id,season,
                datetime.combine(second,datetime.min.time()).replace(tzinfo=timezone.utc)+timedelta(hours=19),
                matchday_base+2,stage,2,higher_seed,lower_seed,tie_key))
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO fixtures (
                   game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                   home_club_id,away_club_id,tie_key,status
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
               ON CONFLICT(game_state_id,tournament_id,season,match_date,home_club_id,away_club_id)
               DO NOTHING""",
            rows,
        )
    return len(rows)


def advance_uefa_bracket_stage(
    conn: Connection, game_state_id: str, tournament_id: str, season: str,
) -> dict:
    """Advance a completed Swiss table into two-leg play-offs and UEFA-style knockouts."""
    ranked_rows=conn.execute(
        """SELECT ct.club_id,c.name,ct.points,ct.goal_difference,ct.goals_for
           FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
           WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
           ORDER BY ct.points DESC,ct.goal_difference DESC,ct.goals_for DESC,c.name""",
        (game_state_id,tournament_id,season),
    ).fetchall()
    ranked=[dict(row) for row in ranked_rows]
    if len(ranked)!=36:
        return {"created":False,"winner":None}
    stage_rows=conn.execute(
        """SELECT DISTINCT stage FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
        (game_state_id,tournament_id,season),
    ).fetchall()
    stages={str(row["stage"] or "") for row in stage_rows}
    latest=conn.execute(
        """SELECT coalesce(max(match_date::date),%s::date) AS last_date
           FROM fixtures WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
        (date(int(season[:4])+1,1,1),game_state_id,tournament_id,season),
    ).fetchone()
    next_date=latest["last_date"]+timedelta(days=14)

    if "Play-off" not in stages:
        pairs=[(str(ranked[8+i]["club_id"]),str(ranked[23-i]["club_id"])) for i in range(8)]
        return {"created":_create_uefa_ties(
            conn,game_state_id,tournament_id,season,"Play-off",pairs,next_date,8
        )>0,"winner":None}

    if "Round of 16" not in stages:
        pairs=[]
        for index in range(8):
            higher=str(ranked[index]["club_id"])
            seed_a=16-index
            seed_b=17+index
            resolved=_resolve_uefa_tie(
                conn,game_state_id,tournament_id,season,f"{season}:Play-off:{index+1}"
            )
            if not resolved:
                return {"created":False,"winner":None}
            # UEFA's seeded R16 bracket matches each top-eight club to one play-off winner.
            pairs.append((higher,resolved[0]))
        return {"created":_create_uefa_ties(
            conn,game_state_id,tournament_id,season,"Round of 16",pairs,next_date,10
        )>0,"winner":None}

    if "Quarter-final" not in stages:
        winners=[]
        for index in range(8):
            resolved=_resolve_uefa_tie(
                conn,game_state_id,tournament_id,season,f"{season}:Round of 16:{index+1}"
            )
            if not resolved:
                return {"created":False,"winner":None}
            winners.append(resolved[0])
        pairs=[(winners[i],winners[i+1]) for i in range(0,8,2)]
        return {"created":_create_uefa_ties(
            conn,game_state_id,tournament_id,season,"Quarter-final",pairs,next_date,12
        )>0,"winner":None}

    if "Semi-final" not in stages:
        winners=[]
        for index in range(4):
            resolved=_resolve_uefa_tie(
                conn,game_state_id,tournament_id,season,f"{season}:Quarter-final:{index+1}"
            )
            if not resolved:
                return {"created":False,"winner":None}
            winners.append(resolved[0])
        pairs=[(winners[0],winners[1]),(winners[2],winners[3])]
        return {"created":_create_uefa_ties(
            conn,game_state_id,tournament_id,season,"Semi-final",pairs,next_date,14
        )>0,"winner":None}

    if "Final" not in stages:
        winners=[]
        for index in range(2):
            resolved=_resolve_uefa_tie(
                conn,game_state_id,tournament_id,season,f"{season}:Semi-final:{index+1}"
            )
            if not resolved:
                return {"created":False,"winner":None}
            winners.append(resolved[0])
        return {"created":_create_uefa_ties(
            conn,game_state_id,tournament_id,season,"Final",[(winners[0],winners[1])],next_date,16,True
        )>0,"winner":None}

    final_winner=_resolve_uefa_tie(
        conn,game_state_id,tournament_id,season,f"{season}:Final:1"
    )
    if not final_winner:
        return {"created":False,"winner":None}
    winner=conn.execute(
        "SELECT id,name FROM clubs WHERE id=%s AND game_state_id=%s",
        (final_winner[0],game_state_id),
    ).fetchone()
    return {"created":False,"winner":dict(winner) if winner else None}



def refresh_ai_lineups() -> int:
    """Rebuild AI club XIs after official player matches change; preserve each manager's XI."""
    refreshed = 0
    with connection() as conn:
        saves = conn.execute(
            """SELECT id,managed_club_id
               FROM game_states
               WHERE status='active' AND managed_club_id IS NOT NULL"""
        ).fetchall()
        for save in saves:
            rows = conn.execute(
                """SELECT c.id AS club_id,p.id,p.position,p.secondary_positions,p.overall,
                          GREATEST(40,LEAST(100,p.overall
                            + GREATEST(-2,LEAST(2,ROUND((coalesce(p.form,50)-50)*0.04)::int))
                            + GREATEST(-4,LEAST(2,ROUND((coalesce(p.morale,70)-70)*0.06)::int))
                            + GREATEST(-3,LEAST(0,ROUND((coalesce(p.sharpness,85)-85)*0.02-coalesce(p.fatigue,0)*0.015)::int))
                          )) AS dynamic_overall,
                          t.formation,t.mentality,t.style
                   FROM clubs c
                   JOIN players p ON p.game_state_id=c.game_state_id AND p.club_id=c.id
                   LEFT JOIN tactics t ON t.game_state_id=c.game_state_id AND t.club_id=c.id
                   WHERE c.game_state_id=%s AND c.id<>%s
                     AND COALESCE(p.original_data->>'roster_excluded','false') <> 'true'
                   ORDER BY c.id,p.overall DESC,p.id""",
                (save["id"], save["managed_club_id"]),
            ).fetchall()
            grouped: dict[str, list[dict]] = {}
            for row in rows:
                player = dict(row)
                grouped.setdefault(str(player["club_id"]), []).append(player)
            for club_id, players in grouped.items():
                if len(players) < 11:
                    continue
                tactic = players[0]
                formation = tactic.get("formation") or "4-3-3"
                mentality = tactic.get("mentality") or "balanced"
                style = dict(tactic.get("style") or {})
                starters, bench, roles = best_lineup(players, formation)
                selected = set(starters) | set(bench)
                style["slot_roles"] = [
                    {"player_id": player_id, "role": role}
                    for player_id, role in zip(starters, roles)
                ]
                style["reserve_order"] = [
                    str(player["id"]) for player in players
                    if str(player["id"]) not in selected
                ]
                conn.execute(
                    """INSERT INTO tactics (
                           game_state_id,club_id,formation,mentality,style,starting_xi,bench
                       ) VALUES (%s,%s,%s,%s,%s,%s::uuid[],%s::uuid[])
                       ON CONFLICT (game_state_id,club_id) DO UPDATE SET
                           formation=EXCLUDED.formation,
                           mentality=EXCLUDED.mentality,
                           style=EXCLUDED.style,
                           starting_xi=EXCLUDED.starting_xi,
                           bench=EXCLUDED.bench,
                           updated_at=now()""",
                    (
                        save["id"], club_id, formation, mentality, Jsonb(style),
                        starters, bench,
                    ),
                )
                refreshed += 1
    return refreshed


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    LOGGER.exception("Unhandled SM27 request error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Сервис временно не смог выполнить действие. Данные карьеры сохранены; повтори попытку."},
    )


@app.get("/")
def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/api/health", response_model=None)
def health() -> dict | JSONResponse:
    if not settings.database_url:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "not_configured", "app": "Soccer Master 27"},
        )
    try:
        with connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return {"status": "ok", "database": "connected", "app": "Soccer Master 27"}
    except Exception as exc:  # pragma: no cover - platform health response
        LOGGER.warning("Health check could not reach Neon: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "unavailable", "detail": type(exc).__name__},
        )


@app.get("/api/catalog/nationalities")
def catalog_nationalities() -> dict:
    """Return all English country names and football-specific national teams."""
    names = {str(value).strip() for value in FIFA_NATIONALITY_CODE_NAMES.values() if str(value).strip()}
    names.update(str(value).strip() for value in NATIONALITY_FLAG_NAMES.values() if str(value).strip())
    try:
        import pycountry
        for country in pycountry.countries:
            names.add(canonical_nationality_name(country.alpha_2) or country.name)
    except ImportError:
        pass
    names.update({
        "England", "Scotland", "Wales", "Northern Ireland", "Kosovo",
        "Curaçao", "Faroe Islands", "Hong Kong", "Macao", "Taiwan",
        "Palestine", "Puerto Rico", "New Caledonia", "French Guiana", "Martinique",
    })
    return {"items": sorted((name for name in names if name), key=str.casefold)}


@app.post("/api/auth/register")
def register(body: RegisterIn, response: Response, conn: Connection = Depends(db_dep)) -> dict:
    if len(body.password) < 8 or not re.search(r"[A-Za-zА-Яа-я]", body.password) or not re.search(r"\d", body.password):
        raise HTTPException(status_code=422, detail="Пароль должен содержать буквы и хотя бы одну цифру")
    try:
        manager = conn.execute(
            """INSERT INTO managers (manager_name, auth_subject, password_hash)
               VALUES (%s,%s,%s) RETURNING id, manager_name, auth_subject""",
            (body.name.strip(), f"sm27:{body.email}", hash_password(body.password)),
        ).fetchone()
    except errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="Аккаунт с таким email уже существует") from None
    issue_session(conn, str(manager["id"]), response)
    return {"manager": {"id": str(manager["id"]), "name": manager["manager_name"], "email": body.email}}


@app.post("/api/auth/login")
def login(body: LoginIn, response: Response, conn: Connection = Depends(db_dep)) -> dict:
    manager = conn.execute(
        "SELECT id, manager_name, auth_subject, password_hash FROM managers WHERE auth_subject=%s",
        (f"sm27:{body.email}",),
    ).fetchone()
    if not manager or not verify_password(body.password, manager.get("password_hash")):
        raise HTTPException(status_code=401, detail="Неверный email или пароль")
    issue_session(conn, str(manager["id"]), response)
    return {"manager": {"id": str(manager["id"]), "name": manager["manager_name"], "email": body.email}}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, conn: Connection = Depends(db_dep)) -> dict:
    clear_session(conn, request, response)
    return {"ok": True}


@app.get("/api/me")
def me(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save = conn.execute(
        """SELECT gs.id,gs.save_name,gs.season,gs.game_date,gs.game_settings,
                  c.name AS club_name,c.league,c.country,c.logo_url
           FROM game_states gs
           LEFT JOIN clubs c ON c.id=gs.managed_club_id AND c.game_state_id=gs.id
           WHERE gs.manager_id=%s AND gs.status='active'
           ORDER BY gs.updated_at DESC LIMIT 1""",
        (manager["id"],),
    ).fetchone()
    profile = (dict(save).get("game_settings") or {}).get("career_profile") or {} if save else {}
    return {
        "manager": {
            "id": str(manager["id"]),
            "name": profile.get("coach_name") or manager["manager_name"],
            "email": manager["auth_subject"].removeprefix("sm27:"),
            "age": profile.get("coach_age"),
            "nationality": profile.get("coach_nationality"),
        },
        "save": serialise(dict(save)) if save else None,
    }


@app.get("/api/catalog/summary")
def catalog_summary(conn: Connection = Depends(db_dep)) -> dict:
    counts = conn.execute(
        """SELECT (SELECT count(*) FROM sm27_club_pool) AS clubs,
                  (SELECT count(*) FROM world_player_catalog) AS players,
                  (SELECT count(DISTINCT league_code) FROM sm27_club_pool) AS leagues,
                  (SELECT max(source_snapshot) FROM sm27_club_pool) AS snapshot"""
    ).fetchone()
    return serialise(dict(counts))


@app.get("/api/catalog/leagues")
def catalog_leagues(conn: Connection = Depends(db_dep)) -> list:
    rows = conn.execute(
        """SELECT league_code AS code, league_name AS name, min(country) AS country, league_level,
                  count(*)::int AS clubs, count(*) FILTER (WHERE has_squad)::int AS clubs_with_squads
           FROM sm27_club_pool GROUP BY league_code, league_name, league_level
           ORDER BY league_level, league_name"""
    ).fetchall()
    return serialise([dict(row) for row in rows])


@app.get("/api/catalog/clubs")
def catalog_clubs(
    q: str = "", league: str | None = None, country: str | None = None,
    limit: int = 100, offset: int = 0, conn: Connection = Depends(db_dep)
) -> dict:
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    clauses = ["TRUE"]
    params: list[Any] = []
    if q.strip():
        clauses.append("(club_name ILIKE %s OR country ILIKE %s OR league_name ILIKE %s)")
        term = f"%{q.strip()}%"
        params.extend([term, term, term])
    if league:
        clauses.append("league_code=%s")
        params.append(league)
    if country:
        clauses.append("country_iso=%s")
        params.append(country.upper())
    where = " AND ".join(clauses)
    rows = conn.execute(
        f"""SELECT source_id, regexp_replace(club_name, '[[:space:]]+F[.]C[.]$', '', 'i') AS club_name, country, country_iso, league_name, league_code,
                   league_level, division, city, stadium, stadium_capacity, colors_hex,
                   logo_url, logo_license, has_squad, squad_count, sort_rank, fifa_stars, team_strength
            FROM sm27_club_pool WHERE {where}
            ORDER BY lower(club_name), club_name LIMIT %s OFFSET %s""",
        (*params, limit, offset),
    ).fetchall()
    total = conn.execute(f"SELECT count(*) AS n FROM sm27_club_pool WHERE {where}", params).fetchone()["n"]
    items = [dict(row) for row in rows]
    russian_stars = {
        "krasnodar": 4.0, "zenit": 4.0,
        "spartak": 3.5, "dynamo moscow": 3.5, "dinamo moscow": 3.5,
        "cska": 3.5, "baltika": 3.5, "lokomotiv": 3.5,
        "rostov": 3.0, "rubin": 3.0, "krylia sovetov": 3.0,
    }
    for item in items:
        if str(item.get("country") or "").casefold() in {"russia","россия","russian federation"}:
            club_key = normalise_market_search(str(item.get("club_name") or "")).casefold()
            item["fifa_stars"] = next((rating for key,rating in russian_stars.items() if key in club_key),2.5)
    return {"items": serialise(items), "total": total, "limit": limit, "offset": offset}



@app.get("/api/market/options")
def market_options(
    conn: Connection = Depends(db_dep),
    manager: dict = Depends(manager_dep),
) -> dict:
    """Small, reusable option catalogue for the scouting filter comboboxes."""
    require_save(conn, str(manager["id"]))
    nationality_rows = conn.execute(
        """SELECT DISTINCT nationality
           FROM world_player_catalog
           WHERE nullif(trim(nationality),'') IS NOT NULL
           ORDER BY nationality"""
    ).fetchall()
    club_rows = conn.execute(
        """SELECT source_id AS value,club_name AS label,country,logo_url
           FROM sm27_club_pool
           ORDER BY lower(club_name),club_name"""
    ).fetchall()
    league_rows = conn.execute(
        """SELECT c.league_code AS value,c.league_name AS label,
                  min(c.country) AS country,max(t.logo_url) AS logo_url,
                  count(*)::int AS clubs
           FROM sm27_club_pool c
           LEFT JOIN tournaments t ON lower(t.name)=lower(c.league_name)
           GROUP BY c.league_code,c.league_name
           ORDER BY lower(c.league_name),c.league_name"""
    ).fetchall()
    # Resolve aliases by ISO flag first. This also merges source labels such as
    # "Russia" and "Russian Federation", even if pycountry returns a different
    # official spelling for one of them.
    nationality_by_identity: dict[str, dict] = {}
    for row in nationality_rows:
        raw = str(row["nationality"] or "").strip()
        label = canonical_nationality_name(raw)
        if not label:
            continue
        flag = flag_for_nationality(raw)
        if flag:
            label = NATIONALITY_FLAG_NAMES.get(flag, label)
            identity = f"flag:{flag}"
        else:
            identity = f"name:{label.casefold()}"
        current = nationality_by_identity.get(identity)
        if current is None or (not current.get("flag") and flag):
            nationality_by_identity[identity] = {
                "value": label, "label": label, "flag": flag,
            }
    nationalities = sorted(
        nationality_by_identity.values(),
        key=lambda item: item["label"].casefold(),
    )
    leagues = []
    for row in league_rows:
        league = dict(row)
        league["logo_url"] = tournament_logo_url(
            league.get("label"), league.get("country")
        ) or league.get("logo_url")
        leagues.append(league)
    return {
        "nationalities": nationalities,
        "clubs": serialise([dict(row) for row in club_rows]),
        "leagues": serialise(leagues),
    }


@app.get("/api/market/players")
def market_players(
    q: str = "",
    nationality: str = "",
    club: str = "",
    league: str = "",
    position: str = "",
    age_min: int = 16,
    age_max: int = 50,
    value_min: int = 0,
    value_max: int = 1_000_000_000,
    overall_min: int = 40,
    overall_max: int = 99,
    potential_min: int = 40,
    potential_max: int = 99,
    contract_year: int = 0,
    free_agents: bool = False,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    """Return no more than 20 best-rated players that satisfy the applied filter."""
    save = require_save(conn, str(manager["id"]))
    age_min, age_max = sorted((max(16, min(50, age_min)), max(16, min(50, age_max))))
    value_min, value_max = sorted((max(0, min(1_000_000_000, value_min)), max(0, min(1_000_000_000, value_max))))
    overall_min, overall_max = sorted((max(40, min(99, overall_min)), max(40, min(99, overall_max))))
    potential_min, potential_max = sorted((max(40, min(99, potential_min)), max(40, min(99, potential_max))))
    clauses = ["b.baseline_overall IS NOT NULL", "NOT (w.source_id = ANY(%s))"]
    params: list[Any] = [sorted(INVALID_DUPLICATE_WORLD_PLAYER_SOURCE_IDS)]
    if q.strip():
        clauses.append("translate(normalize(lower(w.name), NFD), %s, '') ILIKE %s")
        params.extend([SEARCH_COMBINING_MARKS, f"%{normalise_market_search(q).casefold()}%"])
    if nationality.strip():
        selected_flag = flag_for_nationality(nationality.strip())
        if selected_flag:
            nationality_values = conn.execute(
                """SELECT DISTINCT nationality FROM world_player_catalog
                   WHERE nullif(trim(nationality),'') IS NOT NULL"""
            ).fetchall()
            matching_values = [
                row["nationality"] for row in nationality_values
                if flag_for_nationality(row["nationality"]) == selected_flag
            ]
            if matching_values:
                clauses.append("w.nationality=ANY(%s)")
                params.append(matching_values)
            else:
                clauses.append("w.nationality ILIKE %s")
                params.append(f"%{nationality.strip()}%")
        else:
            clauses.append("w.nationality ILIKE %s")
            params.append(f"%{nationality.strip()}%")
    if club.strip():
        clauses.append(
            """(
                CASE WHEN cp.id IS NOT NULL THEN career_club.external_id ELSE w.club_source_id END=%s
                OR CASE WHEN cp.id IS NOT NULL THEN career_club.name ELSE c.club_name END ILIKE %s
            )"""
        )
        params.extend([club.strip(), f"%{club.strip()}%"])
    if league.strip():
        clauses.append(
            """(
                CASE WHEN cp.id IS NOT NULL THEN career_pool.league_code ELSE c.league_code END=%s
                OR CASE WHEN cp.id IS NOT NULL THEN coalesce(career_pool.league_name,career_club.league)
                        ELSE c.league_name END ILIKE %s
            )"""
        )
        params.extend([league.strip(), f"%{league.strip()}%"])
    position_code = position.strip().upper()
    if position_code in POSITION_CODES:
        clauses.append(
            """(
                coalesce(cp.position,b.baseline_position,w.position)=%s
                OR %s=ANY(coalesce(fc.alternate_positions,ARRAY[]::text[]))
                OR %s=ANY(coalesce(cp.secondary_positions,ARRAY[]::text[]))
            )"""
        )
        params.extend([position_code, position_code, position_code])
    if contract_year:
        clauses.append("extract(year FROM coalesce(cp.contract_end,b.baseline_contract_end))=%s")
        params.append(max(2026, min(2040, int(contract_year))))
    if free_agents:
        clauses.append(
            """(
                (cp.id IS NOT NULL AND cp.club_id IS NULL)
                OR (cp.id IS NULL AND w.club_source_id IS NULL)
                OR (
                    coalesce(cp.contract_end,b.baseline_contract_end) IS NOT NULL
                    AND coalesce(cp.contract_end,b.baseline_contract_end)<%s
                )
            )"""
        )
        params.append(save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"])
    clauses.extend([
        "coalesce(cp.age,b.baseline_age,24) BETWEEN %s AND %s",
        "coalesce(cp.market_value,b.baseline_market_value,w.market_value_eur,0) BETWEEN %s AND %s",
        "coalesce(cp.overall,b.baseline_overall) BETWEEN %s AND %s",
        "coalesce(cp.potential,b.baseline_potential,b.baseline_overall) BETWEEN %s AND %s",
    ])
    params.extend([
        age_min, age_max, value_min, value_max,
        overall_min, overall_max, potential_min, potential_max,
    ])
    where = " AND ".join(clauses)
    joins = """FROM world_player_catalog w
               JOIN sm27_player_baseline_catalog b ON b.source_id=w.source_id
               LEFT JOIN sm27_club_pool c ON c.source_id=w.club_source_id
               LEFT JOIN fc27_player_catalog fc ON fc.ea_player_id=b.fc27_player_id
               LEFT JOIN players cp ON cp.game_state_id=%s AND cp.external_id=w.source_id
               LEFT JOIN clubs career_club ON career_club.id=cp.club_id
                    AND career_club.game_state_id=cp.game_state_id
               LEFT JOIN sm27_club_pool career_pool ON career_pool.source_id=career_club.external_id"""
    rows = conn.execute(
        f"""SELECT w.source_id,w.name,w.nationality,
                   coalesce(cp.position,b.baseline_position,w.position) AS position,
                   coalesce(fc.alternate_positions,ARRAY[]::text[]) AS ea_secondary_positions,
                   coalesce(cp.secondary_positions,ARRAY[]::text[]) AS career_secondary_positions,
                   coalesce(cp.age,b.baseline_age,24)::int AS age,
                   coalesce(cp.overall,b.baseline_overall)::int AS overall,
                   coalesce(cp.potential,b.baseline_potential,b.baseline_overall)::int AS potential,
                   coalesce(cp.market_value,b.baseline_market_value,w.market_value_eur,0)::bigint AS market_value,
                   coalesce(cp.market_value_source,b.baseline_market_value_source,
                            CASE WHEN coalesce(w.market_value_eur,0)>0 THEN 'Transfermarkt' ELSE 'SM27 estimate' END) AS market_value_source,
                   CASE WHEN cp.id IS NOT NULL THEN career_club.external_id ELSE w.club_source_id END AS club_source_id,
                   CASE WHEN cp.id IS NOT NULL THEN career_club.name ELSE c.club_name END AS club_name,
                   CASE WHEN cp.id IS NOT NULL THEN career_club.country ELSE c.country END AS country,
                   CASE WHEN cp.id IS NOT NULL THEN coalesce(career_pool.league_name,career_club.league) ELSE c.league_name END AS league_name,
                   CASE WHEN cp.id IS NOT NULL THEN career_pool.league_code ELSE c.league_code END AS league_code,
                   CASE WHEN cp.id IS NOT NULL THEN career_club.logo_url ELSE c.logo_url END AS logo_url,
                   t.logo_url AS league_logo_url
            {joins}
            LEFT JOIN tournaments t ON lower(t.name)=lower(
                CASE WHEN cp.id IS NOT NULL THEN coalesce(career_pool.league_name,career_club.league)
                     ELSE c.league_name END
            )
            WHERE {where}
            ORDER BY coalesce(cp.overall,b.baseline_overall) DESC,w.name
            LIMIT 20""",
        (save["id"], *params),
    ).fetchall()
    total = conn.execute(
        f"SELECT count(*) AS n {joins} LEFT JOIN tournaments t ON lower(t.name)=lower(c.league_name) WHERE {where}",
        (save["id"], *params),
    ).fetchone()["n"]
    items = []
    for row in rows:
        player = dict(row)
        player["secondary_positions"] = sorted(set(
            list(player.pop("ea_secondary_positions") or [])
            + list(player.pop("career_secondary_positions") or [])
        ) - {player["position"]})
        player["nationality_flag"] = flag_for_nationality(player.get("nationality"))
        player["league_logo_url"] = tournament_logo_url(
            player.get("league_name"), player.get("country")
        ) or player.get("league_logo_url")
        items.append(player)
    return {"items": serialise(items), "total": int(total), "limit": 20}


def _market_player_exists(conn: Connection, source_id: str) -> dict:
    if source_id in INVALID_DUPLICATE_WORLD_PLAYER_SOURCE_IDS:
        raise HTTPException(status_code=404, detail="Игрок исключён из каталога из-за подтверждённой дублирующей записи")
    row = conn.execute(
        """SELECT w.source_id,w.name
           FROM world_player_catalog w
           JOIN sm27_player_baseline_catalog b ON b.source_id=w.source_id
           WHERE w.source_id=%s""",
        (source_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Игрок не найден в глобальном каталоге")
    return dict(row)


def _ensure_market_club_identity_in_save(
    conn: Connection, save: dict, club_source_id: str
) -> str:
    """Create only the external club identity; AI bidding must not import a whole new squad."""
    pool_row = conn.execute(
        """SELECT source_id,club_name,country,league_name,continent,fifa_stars,
                  team_strength,stadium_capacity,stadium,logo_url,colors_hex
           FROM sm27_club_pool WHERE source_id=%s""",
        (club_source_id,),
    ).fetchone()
    if not pool_row:
        raise HTTPException(status_code=409, detail="Клуб отсутствует в мировом каталоге")
    return make_club(conn,str(save["id"]),dict(pool_row))


def _ensure_market_club_roster_in_save(
    conn: Connection, save: dict, club_source_id: str
) -> str:
    """Import one external club and its real catalog squad only when a negotiation needs it."""
    pool_row = conn.execute(
        """SELECT source_id,club_name,country,league_name,continent,fifa_stars,
                  team_strength,stadium_capacity,stadium,logo_url,colors_hex
           FROM sm27_club_pool WHERE source_id=%s""",
        (club_source_id,),
    ).fetchone()
    if not pool_row:
        raise HTTPException(status_code=409, detail="Клуб игрока отсутствует в мировом каталоге")
    club_id = make_club(conn, str(save["id"]), dict(pool_row))
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    source_rows = conn.execute(
        """SELECT w.source_id,w.name,w.nationality,w.date_of_birth,w.position,
                  w.market_value_eur,w.source_name,w.source_url,
                  b.baseline_age,b.baseline_position,b.baseline_overall,b.baseline_potential,
                  b.baseline_market_value,b.baseline_weekly_wage,b.baseline_contract_end,
                  b.baseline_attributes,b.baseline_market_value_source,b.baseline_profile_source,
                  b.baseline_source_name,b.baseline_source_url,b.fc27_player_id,
                  b.fc27_position,b.fc27_overall,b.fc27_potential,b.fc27_attributes
           FROM world_player_catalog w
           JOIN sm27_player_baseline_catalog b ON b.source_id=w.source_id
           WHERE w.club_source_id=%s
           ORDER BY w.name""",
        (club_source_id,),
    ).fetchall()
    inserts = []
    for source in source_rows:
        age = int(source.get("baseline_age") or (
            max(15, min(60, int((game_date - source["date_of_birth"]).days / 365.2425)))
            if source.get("date_of_birth") else 24
        ))
        position = normalise_player_position(
            source.get("baseline_position") or source.get("fc27_position")
            or source.get("position") or "CM",
            source["source_id"],
        )
        overall = max(1, min(99, int(source.get("baseline_overall") or source.get("fc27_overall") or 50)))
        potential = max(1, min(99, int(source.get("baseline_potential") or source.get("fc27_potential") or overall + 5)))
        attributes = dict(
            source.get("baseline_attributes") or source.get("fc27_attributes")
            or player_attributes(overall, position, source["source_id"])
        )
        market_value = int(source.get("baseline_market_value") or source.get("market_value_eur") or 0)
        if market_value <= 0:
            market_value = estimated_market_value(
                overall, potential, age, pool_row.get("league_name") or "",
                pool_row.get("country") or "", attributes,
            )
        weekly_wage = int(source.get("baseline_weekly_wage") or estimated_weekly_wage(
            overall, age, int(pool_row.get("team_strength") or 50), source["name"]
        ))
        contract_end = source.get("baseline_contract_end") or estimated_contract_end(age, source["source_id"])
        player_club_id = None if contract_end < game_date else club_id
        market_source = source.get("baseline_market_value_source") or (
            "Transfermarkt" if int(source.get("market_value_eur") or 0) > 0 else "SM27 estimate"
        )
        original_data = {
            "sm27_baseline": player_baseline_snapshot(overall, potential, market_value, attributes),
            "market_value_source": market_source,
            "market_value_model": "career-lazy-import-baseline-v1",
        }
        inserts.append((
            save["id"], player_club_id, source["source_id"], source["name"], source.get("nationality"),
            source.get("date_of_birth"), age, position, overall, potential, market_value,
            weekly_wage, contract_end, Jsonb(attributes), Jsonb(original_data),
            source.get("baseline_source_name") or source.get("source_name") or "SM27 world player catalog",
            source.get("baseline_source_url") or source.get("source_url"),
            flag_for_nationality(source.get("nationality")),
            source.get("baseline_profile_source") or "SM27 career market baseline",
            source.get("fc27_player_id"), market_source,
        ))
    if inserts:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO players (
                       game_state_id,club_id,external_id,name,nationality,birth_date,age,position,
                       secondary_positions,overall,potential,market_value,weekly_wage,contract_end,
                       attributes,original_data,source_name,source_url,form,morale,sharpness,
                       nationality_flag,profile_source,fc27_player_id,market_value_source
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,ARRAY[]::text[],%s,%s,%s,%s,%s,%s,%s,%s,%s,
                             50,70,85,%s,%s,%s,%s)
                   ON CONFLICT (game_state_id,external_id) DO NOTHING""",
                inserts,
            )
    return club_id


def _ensure_market_player_in_save(conn: Connection, save: dict, source_id: str) -> dict:
    """Lazily add only a player from a club in this career, or a genuine free agent."""
    existing = conn.execute(
        "SELECT id FROM players WHERE game_state_id=%s AND external_id=%s LIMIT 1",
        (save["id"], source_id),
    ).fetchone()
    if existing:
        row = conn.execute(
            """SELECT id,club_id,market_value,weekly_wage,overall,contract_end,
                      loan_until,last_transfer_date,release_clause
               FROM players WHERE game_state_id=%s AND external_id=%s""",
            (save["id"], source_id),
        ).fetchone()
        return dict(row)

    source = conn.execute(
        """SELECT w.source_id,w.name,w.nationality,w.position,w.club_source_id,w.market_value_eur,
                  b.date_of_birth,b.baseline_age,b.baseline_position,b.baseline_overall,
                  b.baseline_potential,b.baseline_market_value,b.baseline_weekly_wage,
                  b.baseline_contract_end,b.baseline_attributes,b.baseline_market_value_source,
                  b.baseline_profile_source,b.baseline_source_name,b.baseline_source_url,
                  b.fc27_player_id,b.fc27_position,b.fc27_overall,b.fc27_potential,b.fc27_attributes,
                  career_club.id AS career_club_id,career_club.reputation,
                  career_club.league,career_club.country
           FROM world_player_catalog w
           JOIN sm27_player_baseline_catalog b ON b.source_id=w.source_id
           LEFT JOIN clubs career_club
             ON career_club.game_state_id=%s AND career_club.external_id=w.club_source_id
           WHERE w.source_id=%s""",
        (save["id"], source_id),
    ).fetchone()
    if not source:
        raise HTTPException(status_code=404, detail="Игрок не найден в глобальном каталоге")

    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    contract_end = source.get("baseline_contract_end")
    is_expired = bool(contract_end and contract_end < game_date)
    club_id = source.get("career_club_id")
    is_free_agent = club_id is None and (source.get("club_source_id") is None or is_expired)
    if club_id is None and source.get("club_source_id") and not is_expired:
        club_id = _ensure_market_club_roster_in_save(conn, save, source["club_source_id"])
        imported = conn.execute(
            """SELECT id,club_id,market_value,weekly_wage,overall,contract_end,
                      loan_until,last_transfer_date,release_clause
               FROM players WHERE game_state_id=%s AND external_id=%s""",
            (save["id"], source_id),
        ).fetchone()
        if imported:
            return dict(imported)
    if club_id is None and not is_free_agent:
        raise HTTPException(
            status_code=409,
            detail="Не удалось добавить клуб игрока в текущую карьеру.",
        )

    age = int(source.get("baseline_age") or 24)
    if not source.get("baseline_age") and source.get("date_of_birth"):
        age = max(16, min(43, int((game_date - source["date_of_birth"]).days / 365.2425)))
    position = normalise_player_position(
        source.get("baseline_position") or source.get("fc27_position") or source.get("position") or "CM",
        source_id,
    )
    overall = max(1, min(99, int(source.get("baseline_overall") or source.get("fc27_overall") or 50)))
    potential = max(1, min(99, int(source.get("baseline_potential") or source.get("fc27_potential") or overall + 5)))
    attributes = dict(source.get("baseline_attributes") or source.get("fc27_attributes") or player_attributes(overall, position, source_id))
    league = source.get("league") or ""
    country = source.get("country") or ""
    market_value = int(source.get("baseline_market_value") or source.get("market_value_eur") or estimated_market_value(
        overall, potential, age, league, country, attributes
    ))
    weekly_wage = int(source.get("baseline_weekly_wage") or estimated_weekly_wage(
        overall, age, int(source.get("reputation") or 50), source["name"]
    ))
    contract_end = contract_end or estimated_contract_end(age, source_id)
    market_source = source.get("baseline_market_value_source") or (
        "Transfermarkt" if int(source.get("market_value_eur") or 0) > 0 else "SM27 estimate"
    )
    original_data = {
        "sm27_baseline": player_baseline_snapshot(overall, potential, market_value, attributes),
        "market_value_source": market_source,
        "market_value_model": "career-lazy-import-baseline-v1",
    }
    conn.execute(
        """INSERT INTO players (
               game_state_id,club_id,external_id,name,nationality,birth_date,age,position,
               secondary_positions,overall,potential,market_value,weekly_wage,contract_end,
               attributes,original_data,source_name,source_url,form,morale,sharpness,
               nationality_flag,profile_source,fc27_player_id,market_value_source
           ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,ARRAY[]::text[],%s,%s,%s,%s,%s,%s,%s,%s,%s,
                     50,70,85,%s,%s,%s,%s)
           ON CONFLICT (game_state_id,external_id) DO NOTHING""",
        (
            save["id"], club_id, source_id, source["name"], source.get("nationality"),
            source.get("date_of_birth"), age, position, overall, potential, market_value,
            weekly_wage, contract_end, Jsonb(attributes), Jsonb(original_data),
            source.get("baseline_source_name") or "SM27 world player catalog",
            source.get("baseline_source_url"), flag_for_nationality(source.get("nationality")),
            source.get("baseline_profile_source") or "SM27 career market baseline",
            source.get("fc27_player_id"), market_source,
        ),
    )
    created = conn.execute(
        """SELECT id,club_id,market_value,weekly_wage,overall,contract_end,
                  loan_until,last_transfer_date,release_clause
           FROM players WHERE game_state_id=%s AND external_id=%s""",
        (save["id"], source_id),
    ).fetchone()
    if not created:
        raise HTTPException(status_code=409, detail="Не удалось подготовить игрока для трансферных переговоров")
    return dict(created)


@app.get("/api/market/players/{source_id}")
def market_player_details(
    source_id: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    _market_player_exists(conn, source_id)
    save = require_save(conn, str(manager["id"]))
    player = conn.execute(
        """SELECT w.source_id,w.name,w.nationality,
                  coalesce(cp.position,b.baseline_position,w.position) AS position,
                  coalesce(fc.alternate_positions,ARRAY[]::text[]) AS ea_secondary_positions,
                  coalesce(cp.secondary_positions,ARRAY[]::text[]) AS career_secondary_positions,
                  coalesce(cp.age,b.baseline_age,24)::int AS age,
                  coalesce(cp.overall,b.baseline_overall)::int AS overall,
                  coalesce(cp.potential,b.baseline_potential,b.baseline_overall)::int AS potential,
                  coalesce(cp.market_value,b.baseline_market_value,w.market_value_eur,0)::bigint AS market_value,
                  coalesce(cp.market_value_source,b.baseline_market_value_source,'SM27 estimate') AS market_value_source,
                  coalesce(cp.weekly_wage,b.baseline_weekly_wage) AS weekly_wage,
                  coalesce(cp.contract_end,b.baseline_contract_end) AS contract_end,
                  CASE WHEN cp.id IS NOT NULL THEN career_club.name ELSE c.club_name END AS club_name,
                  CASE WHEN cp.id IS NOT NULL THEN career_club.logo_url ELSE c.logo_url END AS logo_url,
                  CASE WHEN cp.id IS NOT NULL THEN career_club.country ELSE c.country END AS country,
                  CASE WHEN cp.id IS NOT NULL THEN coalesce(career_pool.league_name,career_club.league) ELSE c.league_name END AS league_name,
                  CASE WHEN cp.id IS NOT NULL THEN career_pool.league_code ELSE c.league_code END AS league_code,
                  t.logo_url AS league_logo_url,manager_club.budget AS club_budget,
                  manager_club.reputation AS buyer_reputation,
                  career_club.reputation AS career_seller_reputation,
                  c.team_strength AS baseline_seller_reputation,
                  w.club_source_id AS baseline_club_source_id,
                  career_club.id AS current_club_id,
                  cp.id AS career_player_id,cp.form,cp.morale,cp.sharpness,cp.fatigue,
                  cp.release_clause,cp.last_transfer_date,cp.loan_until,
                  cp.injury_type,cp.injury_until,cp.suspension_matches,
                  cp.suspension_reason,cp.suspension_return_date,
                  fc.attributes AS ea_attributes,b.baseline_attributes
           FROM world_player_catalog w
           JOIN sm27_player_baseline_catalog b ON b.source_id=w.source_id
           LEFT JOIN sm27_club_pool c ON c.source_id=w.club_source_id
           LEFT JOIN fc27_player_catalog fc ON fc.ea_player_id=b.fc27_player_id
           LEFT JOIN clubs manager_club ON manager_club.id=%s AND manager_club.game_state_id=%s
           LEFT JOIN players cp ON cp.game_state_id=%s AND cp.external_id=w.source_id
           LEFT JOIN clubs career_club ON career_club.id=cp.club_id
                AND career_club.game_state_id=cp.game_state_id
           LEFT JOIN sm27_club_pool career_pool ON career_pool.source_id=career_club.external_id
           LEFT JOIN tournaments t ON lower(t.name)=lower(
               CASE WHEN cp.id IS NOT NULL THEN coalesce(career_pool.league_name,career_club.league)
                    ELSE c.league_name END
           )
           WHERE w.source_id=%s""",
        (save["managed_club_id"],save["id"],save["id"],source_id),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=404, detail="Игрок не найден в глобальном каталоге")
    result = dict(player)
    result["nationality_flag"] = flag_for_nationality(result.get("nationality"))
    result["league_logo_url"] = tournament_logo_url(
        result.get("league_name"), result.get("country")
    ) or result.get("league_logo_url")
    result["secondary_positions"] = sorted(set(
        list(result.pop("ea_secondary_positions") or [])
        + list(result.pop("career_secondary_positions") or [])
    ) - {result["position"]})
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    injury_until = result.get("injury_until")
    if isinstance(injury_until, datetime):
        injury_until = injury_until.date()
    injury = INJURY_BY_KEY.get(result.get("injury_type"))
    result["injury_name"] = injury["name"] if injury else result.get("injury_type")
    result["injury_days_remaining"] = max(0, (injury_until - game_date).days) if injury_until and game_date else 0
    suspension_return = result.get("suspension_return_date")
    if isinstance(suspension_return, datetime):
        suspension_return = suspension_return.date()
    result["suspension_days_remaining"] = max(0, (suspension_return - game_date).days) if suspension_return and game_date else None
    result["has_career_data"] = result.get("career_player_id") is not None
    result["game_date"] = game_date
    action = conn.execute(
        """SELECT interest_declared_on FROM sm27_market_actions
           WHERE game_state_id=%s AND player_source_id=%s""",
        (save["id"], source_id),
    ).fetchone()
    result["interest_declared_on"] = action["interest_declared_on"] if action else None
    latest_deal = conn.execute(
        """SELECT stage,deal_type,transfer_fee,arrival_on,last_message,loan_months
           FROM sm27_transfer_deals
           WHERE game_state_id=%s AND player_source_id=%s
           ORDER BY created_at DESC LIMIT 1""",
        (save["id"], source_id),
    ).fetchone()
    if latest_deal:
        result.update({
            "negotiation_stage": latest_deal["stage"],
            "negotiation_status": latest_deal["stage"],
            "negotiation_message": latest_deal["last_message"],
            "pending_arrival_on": latest_deal["arrival_on"],
            "pending_deal_type": latest_deal["deal_type"],
        })
    else:
        result.update({"negotiation_stage": "none", "negotiation_status": "none"})
    last_transfer = result.get("last_transfer_date")
    result["permanent_move_blocked"] = bool(
        last_transfer and (game_date - last_transfer).days < 180
    )
    result["club_refused_permanently"] = bool(conn.execute(
        """SELECT 1 FROM sm27_transfer_deals WHERE game_state_id=%s AND player_source_id=%s
             AND selling_club_id IS NOT NULL AND stage='rejected'
             AND last_message LIKE 'Клуб окончательно отказался%%' LIMIT 1""",
        (save["id"],source_id),
    ).fetchone())
    result["player_refused_this_window"] = bool(conn.execute(
        """SELECT 1 FROM sm27_transfer_deals
           WHERE game_state_id=%s AND player_source_id=%s AND stage='rejected'
             AND rejected_on >= %s
             AND last_message LIKE 'Игрок отказался от предложения по зарплате%%'
           LIMIT 1""",
        (save["id"],source_id,transfer_negotiation_period_start(game_date)),
    ).fetchone())
    result["days_since_transfer"] = (game_date - last_transfer).days if last_transfer else None
    result["is_free_agent"] = bool(
        (
            result.get("career_player_id") is not None
            and result.get("current_club_id") is None
        )
        or (
            result.get("career_player_id") is None
            and result.get("baseline_club_source_id") is None
        )
        or (
            result.get("contract_end") is not None
            and result.get("contract_end") < game_date
        )
    )
    available_club = None
    available_pool_club = None
    if result.get("career_player_id") is None and result.get("baseline_club_source_id"):
        available_club = conn.execute(
            "SELECT id FROM clubs WHERE game_state_id=%s AND external_id=%s LIMIT 1",
            (save["id"], result["baseline_club_source_id"]),
        ).fetchone()
        if not available_club:
            available_pool_club = conn.execute(
                "SELECT source_id FROM sm27_club_pool WHERE source_id=%s",
                (result["baseline_club_source_id"],),
            ).fetchone()
    result["market_deal_available"] = bool(
        result.get("is_free_agent")
        or (
            result.get("career_player_id") is not None
            and str(result.get("current_club_id")) != str(save["managed_club_id"])
        )
        or (
            (available_club and str(available_club["id"]) != str(save["managed_club_id"]))
            or available_pool_club
        )
    )
    seller_reputation=int(result.get("career_seller_reputation") or result.get("baseline_seller_reputation") or 50)
    buyer_reputation=int(result.get("buyer_reputation") or 50)
    minimum_ratio=max(0.78,0.72+max(0,seller_reputation-buyer_reputation)/400)
    if clubs_are_historic_rivals(result.get("club_name"),save.get("club_name")):
        minimum_ratio=max(minimum_ratio,1.35)
    result["minimum_acceptable_offer"]=int(math.ceil(max(0,int(result.get("market_value") or 0))*minimum_ratio))
    result.pop("career_seller_reputation",None)
    result.pop("baseline_seller_reputation",None)
    result.pop("buyer_reputation",None)
    result["market_deal_unavailable_reason"] = (
        "Игрок уже выступает за твой клуб. Его переход возможен только по твоему решению."
        if result.get("career_player_id") is not None
        and str(result.get("current_club_id")) == str(save["managed_club_id"])
        else "Игрок не входит в клубы текущей карьеры и не является свободным агентом."
    ) if not result["market_deal_available"] else None
    result["watchlisted"] = bool(conn.execute(
        """SELECT 1 FROM sm27_transfer_watchlist
           WHERE game_state_id=%s AND player_source_id=%s""",
        (save["id"], source_id),
    ).fetchone())
    agent_rows = conn.execute(
        """SELECT id,sent_on,returns_on
           FROM sm27_scouting_agents
           WHERE game_state_id=%s AND player_source_id=%s
           ORDER BY sent_on DESC,created_at DESC LIMIT 5""",
        (save["id"], source_id),
    ).fetchall()
    active_agents = conn.execute(
        """SELECT count(*) AS n FROM sm27_scouting_agents
           WHERE game_state_id=%s AND returns_on>%s""",
        (save["id"], game_date),
    ).fetchone()["n"]
    result["active_agent_count"] = int(active_agents)
    latest_agent = dict(agent_rows[0]) if agent_rows else None
    result["agent"] = latest_agent
    result["agent_report_ready"] = bool(latest_agent and latest_agent["returns_on"] <= game_date)
    result["report_attributes"] = (
        result.get("ea_attributes") or result.get("baseline_attributes")
        if result["agent_report_ready"] else None
    )
    result.pop("ea_attributes", None)
    result.pop("baseline_attributes", None)
    interested_clubs = []
    if result.get("career_player_id"):
        interested_clubs = conn.execute(
            """SELECT DISTINCT c.id,c.name,c.logo_url,o.status
               FROM transfer_offers o
               JOIN clubs c ON c.id=o.buying_club_id
               WHERE o.game_state_id=%s AND o.player_id=%s
                 AND o.status IN ('pending','accepted','negotiating')
               ORDER BY c.name""",
            (save["id"], result["career_player_id"]),
        ).fetchall()
    world_interest_rows = conn.execute(
        """SELECT DISTINCT c.source_id AS id,c.club_name AS name,c.logo_url,
                  CASE WHEN d.stage='pending_arrival' THEN 'Переход согласован · в пути'
                       ELSE 'Трансфер состоялся' END AS status
           FROM sm27_world_transfer_deals d
           JOIN sm27_club_pool c ON c.source_id=d.to_club_source_id
           WHERE d.game_state_id=%s AND d.player_source_id=%s
             AND d.stage IN ('pending_arrival','completed')
           ORDER BY c.club_name""",
        (save["id"],source_id),
    ).fetchall()
    known_interested={str(item.get("id")) for item in interested_clubs}
    interested_clubs.extend(
        dict(row) for row in world_interest_rows if str(row["id"]) not in known_interested
    )
    result["interested_clubs"] = serialise([dict(row) for row in interested_clubs])
    return serialise(result)


@app.post("/api/market/players/{source_id}/watchlist")
def add_market_watchlist(
    source_id: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    _market_player_exists(conn, source_id)
    conn.execute(
        """INSERT INTO sm27_transfer_watchlist (game_state_id,player_source_id)
           VALUES (%s,%s) ON CONFLICT (game_state_id,player_source_id) DO NOTHING""",
        (save["id"], source_id),
    )
    return {"ok": True, "watchlisted": True}


@app.delete("/api/market/players/{source_id}/watchlist")
def remove_market_watchlist(
    source_id: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    conn.execute(
        "DELETE FROM sm27_transfer_watchlist WHERE game_state_id=%s AND player_source_id=%s",
        (save["id"], source_id),
    )
    return {"ok": True, "watchlisted": False}


@app.post("/api/market/players/{source_id}/agent")
def send_market_scouting_agent(
    source_id: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    _market_player_exists(conn, source_id)
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    conn.execute("SELECT id FROM game_states WHERE id=%s FOR UPDATE", (save["id"],)).fetchone()
    pending = conn.execute(
        """SELECT id,returns_on FROM sm27_scouting_agents
           WHERE game_state_id=%s AND player_source_id=%s AND returns_on>%s
           ORDER BY returns_on DESC LIMIT 1""",
        (save["id"], source_id, game_date),
    ).fetchone()
    if pending:
        raise HTTPException(status_code=409, detail="Агент уже изучает этого игрока")
    active = conn.execute(
        """SELECT count(*) AS n FROM sm27_scouting_agents
           WHERE game_state_id=%s AND returns_on>%s""",
        (save["id"], game_date),
    ).fetchone()["n"]
    if int(active) >= 5:
        raise HTTPException(status_code=409, detail="Одновременно можно отправить не более пяти агентов")
    days = random.randint(2, 7)
    returns_on = game_date + timedelta(days=days)
    conn.execute(
        """INSERT INTO sm27_scouting_agents (game_state_id,player_source_id,sent_on,returns_on)
           VALUES (%s,%s,%s,%s)""",
        (save["id"], source_id, game_date, returns_on),
    )
    return {"ok": True, "days": days, "returns_on": returns_on, "active_agents": int(active) + 1}


@app.post("/api/market/players/{source_id}/interest")
def declare_market_interest(
    source_id: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    player = _market_player_exists(conn, source_id)
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    conn.execute(
        """INSERT INTO sm27_market_actions (game_state_id,player_source_id,interest_declared_on)
           VALUES (%s,%s,%s)
           ON CONFLICT (game_state_id,player_source_id)
           DO UPDATE SET interest_declared_on=coalesce(sm27_market_actions.interest_declared_on,EXCLUDED.interest_declared_on),
                         updated_at=now()""",
        (save["id"], source_id, game_date),
    )
    conn.execute(
        """INSERT INTO sm27_news_items (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
           VALUES (%s,%s,'club',%s,%s,%s,%s)
           ON CONFLICT (game_state_id,event_key) DO NOTHING""",
        (
            save["id"], "interest:" + source_id,
            (save.get("club_name") or "Твой клуб") + " проявил интерес к " + player["name"],
            (save.get("club_name") or "Твой клуб") + " публично сообщил об интересе к футболисту. Переговоры и переход не подтверждены.",
            game_date, source_id,
        ),
    )
    return {"ok": True, "interest_declared_on": game_date}


@app.post("/api/market/players/{source_id}/negotiations")
def start_market_negotiations(
    source_id: str,
    body: dict,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    _market_player_exists(conn, source_id)
    _ensure_market_player_in_save(conn, save, source_id)
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    action = str(body.get("action") or "club_offer")
    player = conn.execute(
        """SELECT p.id,p.name,p.club_id,p.age,p.overall,p.potential,p.market_value,p.weekly_wage,
                  p.position,p.contract_end,p.release_clause,p.last_transfer_date,p.loan_until,
                  seller.name AS seller_name,seller.reputation AS seller_reputation,
                  seller.budget AS seller_budget,
                  buyer.id AS buyer_id,buyer.name AS buyer_name,
                  buyer.reputation AS buyer_reputation,buyer.budget AS buyer_budget,
                  (SELECT count(*) FROM players seller_squad
                   WHERE seller_squad.game_state_id=p.game_state_id
                     AND seller_squad.club_id=p.club_id
                     AND coalesce(seller_squad.original_data->>'roster_excluded','false')<>'true') AS seller_squad_size,
                  (SELECT count(*) FROM players buyer_squad
                   WHERE buyer_squad.game_state_id=p.game_state_id
                     AND buyer_squad.club_id=buyer.id
                     AND coalesce(buyer_squad.original_data->>'roster_excluded','false')<>'true') AS buyer_squad_size
           FROM players p
           LEFT JOIN clubs seller ON seller.id=p.club_id AND seller.game_state_id=p.game_state_id
           JOIN clubs buyer ON buyer.id=%s AND buyer.game_state_id=p.game_state_id
           WHERE p.game_state_id=%s AND p.external_id=%s
           LIMIT 1""",
        (save["managed_club_id"], save["id"], source_id),
    ).fetchone()
    if not player:
        raise HTTPException(
            status_code=409,
            detail="Игрок не входит в составы клубов текущей карьеры. Переговоры доступны с футболистами игрового мира.",
        )
    if str(player["club_id"]) == str(save["managed_club_id"]):
        raise HTTPException(status_code=409, detail="Игрок уже выступает за твой клуб")
    window_open = (game_date.month in (6, 7, 8)) or game_date.month == 1
    free_agent_now = player["club_id"] is None or (
        player["contract_end"] is not None and player["contract_end"] < game_date
    )
    if not window_open and not free_agent_now:
        raise HTTPException(status_code=409, detail="Трансферное окно закрыто. Свободных агентов можно подписывать круглый год.")
    if player["loan_until"] and player["loan_until"] > game_date:
        raise HTTPException(status_code=409, detail="Игрок находится в аренде и пока недоступен для перехода")
    rejected_before=conn.execute(
        """SELECT 1 FROM sm27_transfer_deals WHERE game_state_id=%s AND player_source_id=%s
             AND selling_club_id IS NOT NULL AND stage='rejected'
             AND last_message LIKE 'Клуб окончательно отказался%%' LIMIT 1""",
        (save["id"],source_id),
    ).fetchone()
    if rejected_before:
        raise HTTPException(status_code=409,detail="Клуб окончательно отказался от переговоров по этому игроку. Новые предложения, включая аренду, недоступны.")
    player_refused_this_period=conn.execute(
        """SELECT 1 FROM sm27_transfer_deals
           WHERE game_state_id=%s AND player_source_id=%s AND stage='rejected'
             AND rejected_on >= %s
             AND last_message LIKE 'Игрок отказался от предложения по зарплате%%'
           LIMIT 1""",
        (save["id"],source_id,transfer_negotiation_period_start(game_date)),
    ).fetchone()
    if player_refused_this_period:
        raise HTTPException(
            status_code=409,
            detail="Игрок уже прервал переговоры. Вернуться к нему можно будет после окончания текущего трансферного периода.",
        )
    current_deal = conn.execute(
        """SELECT * FROM sm27_transfer_deals
           WHERE game_state_id=%s AND player_source_id=%s
             AND stage IN ('club','player','pending_arrival')
           ORDER BY created_at DESC LIMIT 1 FOR UPDATE""",
        (save["id"], source_id),
    ).fetchone()

    exchange_player_ids: list[str] = []
    exchange_players: list[dict] = []
    target_free_agent=player["club_id"] is None or (
        player["contract_end"] is not None and player["contract_end"]<game_date
    )
    exchange_cash_from_seller=cap_negotiation_money(body.get("exchange_cash_from_seller"),"Доплата с их стороны")
    if action=="club_offer":
        raw_ids=body.get("exchange_player_ids")
        if raw_ids is None: raw_ids=[body.get("exchange_player_id")] if body.get("exchange_player_id") else []
        if not isinstance(raw_ids,list): raise HTTPException(status_code=422,detail="Некорректный список игроков для обмена")
        try: exchange_player_ids=list(dict.fromkeys(str(uuid.UUID(str(v))) for v in raw_ids if v))
        except (ValueError,TypeError,AttributeError): raise HTTPException(status_code=422,detail="Некорректный игрок для обмена")
        if len(exchange_player_ids)>5: raise HTTPException(status_code=422,detail="В одном обмене можно предложить не более пяти игроков")
        if exchange_cash_from_seller and not exchange_player_ids:
            raise HTTPException(status_code=422,detail="Доплата с их стороны доступна только при обмене игроками")
        if str(player["id"]) in exchange_player_ids: raise HTTPException(status_code=422,detail="Нельзя обменять игрока на самого себя")
        if exchange_player_ids:
            if target_free_agent: raise HTTPException(status_code=409,detail="Свободному агенту нельзя предложить обмен")
            exchange_players=[dict(row) for row in conn.execute(
                """SELECT id,name,position,market_value,loan_until,contract_end
                   FROM players WHERE id=ANY(%s::uuid[]) AND game_state_id=%s AND club_id=%s
                     AND coalesce(original_data->>'roster_excluded','false')<>'true'
                   FOR UPDATE""",
                ([uuid.UUID(v) for v in exchange_player_ids],save["id"],save["managed_club_id"])
            ).fetchall()]
            if len(exchange_players)!=len(exchange_player_ids): raise HTTPException(status_code=409,detail="Один из игроков для обмена уже не входит в твой состав")
            if any(row.get("loan_until") and row["loan_until"]>game_date for row in exchange_players): raise HTTPException(status_code=409,detail="Игрок в аренде не может входить в обмен")
            if any(row.get("contract_end") and row["contract_end"]<game_date for row in exchange_players): raise HTTPException(status_code=409,detail="Свободный агент не может входить в обмен")
            active=conn.execute(
                """SELECT 1 FROM sm27_transfer_deals WHERE game_state_id=%s AND player_id=ANY(%s::uuid[])
                   AND stage IN ('club','player','pending_arrival') LIMIT 1""",
                (save["id"],[uuid.UUID(v) for v in exchange_player_ids])
            ).fetchone()
            if active: raise HTTPException(status_code=409,detail="По одному из игроков для обмена уже идут переговоры")
    if action=="club_offer":
        outgoing_gks=sum(1 for row in exchange_players if str(row.get("position") or "").upper()=="GK")
        buyer_after=int(player["buyer_squad_size"] or 0)+1-len(exchange_players)
        seller_after=int(player["seller_squad_size"] or 0)-1+len(exchange_players)
        if buyer_after>36: raise HTTPException(status_code=409,detail="После трансфера в составе будет более 36 футболистов")
        if buyer_after<16: raise HTTPException(status_code=409,detail="После обмена должно остаться минимум 16 футболистов")
        if not target_free_agent and seller_after<16: raise HTTPException(status_code=409,detail="Продающий клуб должен сохранить минимум 16 футболистов")
        buyer_gks=conn.execute(
            """SELECT count(*)::int AS n FROM players WHERE game_state_id=%s AND club_id=%s
                 AND position='GK' AND coalesce(original_data->>'roster_excluded','false')<>'true'""",
            (save["id"],save["managed_club_id"])
        ).fetchone()
        incoming_gk=str(player.get("position") or "").upper()=="GK"
        if int(buyer_gks["n"] or 0)-outgoing_gks+(1 if incoming_gk else 0)<1:
            raise HTTPException(status_code=409,detail="После обмена у твоего клуба должен остаться хотя бы один вратарь")
    if action == "player_offer":
        if not current_deal or current_deal["stage"] != "player":
            raise HTTPException(status_code=409, detail="Сначала добейся согласия клуба на переход")
        weekly_wage = cap_negotiation_money(body.get("weekly_wage_offer"),"Недельная зарплата")
        years = max(1, min(5, int(body.get("contract_years") or 3)))
        player_age = max(16, min(45, int(player.get("age") or 24)))
        max_contract_years = contract_year_limit_for_age(player_age)
        extension_requested = bool(body.get("contract_extension_option"))
        extension_accepted = contract_extension_option_accepted(player_age, extension_requested)
        if years > max_contract_years or extension_requested != extension_accepted:
            counter_years = min(years, max_contract_years)
            return {
                "ok": True, "stage": "player",
                "counter_years": counter_years,
                "counter_extension_option": extension_accepted,
                "message": (
                    f"Игрок не принимает такой срок. Он согласен максимум на {counter_years} лет"
                    + (" и опцию продления." if extension_accepted else " без опции продления.")
                ),
            }
        expected_wage = max(500, int(player["weekly_wage"] or 500) * (
            1.08 + max(0, int(player["seller_reputation"] or 50) - int(player["buyer_reputation"] or 50)) / 250
        ))
        wage_ratio = weekly_wage / expected_wage
        accepted = wage_ratio >= 1.0 or (wage_ratio >= 0.88 and random.random() < 0.65)
        if not accepted and wage_ratio < 0.76 and random.random() < 0.65:
            refusal = "Игрок отказался от предложения по зарплате"
            conn.execute(
                """UPDATE sm27_transfer_deals
                   SET stage='rejected',rejected_on=%s,last_message=%s,updated_at=now()
                   WHERE id=%s""",
                (game_date,refusal,current_deal["id"]),
            )
            conn.execute(
                """UPDATE sm27_market_actions SET negotiation_stage='none',
                       negotiation_status='player_rejected',updated_at=now()
                   WHERE game_state_id=%s AND player_source_id=%s""",
                (save["id"], source_id),
            )
            return {"ok": True, "stage": "rejected", "message": refusal}
        if not accepted:
            counter = int(expected_wage * 1.05)
            conn.execute(
                """UPDATE sm27_transfer_deals SET last_message=%s,updated_at=now()
                   WHERE id=%s""",
                ("Игрок просит $" + f"{counter:,}".replace(",", " ") + " в неделю", current_deal["id"]),
            )
            return {
                "ok": True, "stage": "player", "counter_wage": counter,
                "message": "Игрок не принял зарплату и выдвинул встречное требование: $" +
                           f"{counter:,}".replace(",", " ") + " в неделю.",
            }
        fee = int(current_deal["transfer_fee"] or 0)
        seller_cash = int(current_deal.get("exchange_cash_from_seller") or 0)
        net_cash = fee-seller_cash
        installments = max(1, min(6, int(current_deal["installments"] or 1)))
        first_installment = (abs(net_cash) + installments - 1) // installments
        signing_bonus = cap_negotiation_money(body.get("signing_bonus"),"Подписной бонус")
        appearance_bonus = cap_negotiation_money(body.get("appearance_bonus"),"Бонус за матч")
        goal_bonus = 0 if str(player.get("position") or "").upper()=="GK" else cap_negotiation_money(body.get("goal_bonus"),"Бонус за гол")
        clean_sheet_bonus = cap_negotiation_money(body.get("clean_sheet_bonus"),"Бонус за сухой матч") if str(player.get("position") or "").upper()=="GK" else 0
        release_clause_offer = cap_negotiation_money(body.get("release_clause_offer"),"Отступные")
        appearance_bonus_threshold = max(0, int(body.get("appearance_bonus_threshold") or 0))
        goal_bonus_threshold = 0 if str(player.get("position") or "").upper()=="GK" else max(0, int(body.get("goal_bonus_threshold") or 0))
        clean_sheet_bonus_threshold = max(0, int(body.get("clean_sheet_bonus_threshold") or 0)) if str(player.get("position") or "").upper()=="GK" else 0
        if (appearance_bonus and appearance_bonus_threshold < 1) or (goal_bonus and goal_bonus_threshold < 1) or (clean_sheet_bonus and clean_sheet_bonus_threshold < 1):
            raise HTTPException(status_code=422, detail="Для каждого бонуса укажи порог матчей, голов или сухих матчей.")
        if net_cash>=0 and int(player["buyer_budget"] or 0) < first_installment + signing_bonus:
            raise HTTPException(status_code=409, detail="Недостаточно средств для первого платежа и подписного бонуса")
        if net_cash<0 and int(player.get("seller_budget") or 0) < first_installment:
            raise HTTPException(status_code=409, detail="У продающего клуба недостаточно средств для встречной доплаты")
        arrival_on = game_date + timedelta(days=random.randint(2, 3))
        conn.execute(
            """UPDATE sm27_transfer_deals
               SET stage='pending_arrival',weekly_wage_offer=%s,contract_years=%s,
                   contract_extension_option=%s,
                   signing_bonus=%s,appearance_bonus=%s,goal_bonus=%s,clean_sheet_bonus=%s,
                   appearance_bonus_threshold=%s,goal_bonus_threshold=%s,clean_sheet_bonus_threshold=%s,
                   release_clause_offer=%s,accepted_on=%s,arrival_on=%s,visible_on=%s,
                   last_message=%s,updated_at=now()
               WHERE id=%s""",
            (weekly_wage,years,extension_requested,signing_bonus,appearance_bonus,goal_bonus,clean_sheet_bonus,
             appearance_bonus_threshold,goal_bonus_threshold,clean_sheet_bonus_threshold,
             release_clause_offer or None,game_date,arrival_on,arrival_on,
             "Личный контракт согласован. Прибытие ожидается "+arrival_on.isoformat(),
             current_deal["id"]),
        )
        conn.execute(
            "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
            (signing_bonus, player["buyer_id"], save["id"]),
        )
        if net_cash and current_deal["selling_club_id"]:
            payment_payer = player["buyer_id"] if net_cash>0 else current_deal["selling_club_id"]
            payment_receiver = current_deal["selling_club_id"] if net_cash>0 else player["buyer_id"]
            base_payment, remainder = divmod(abs(net_cash), installments)
            schedule = [
                (
                    save["id"], current_deal["id"], payment_payer,
                    payment_receiver,
                    arrival_on + timedelta(days=30 * installment_index),
                    base_payment + (1 if installment_index < remainder else 0),
                )
                for installment_index in range(installments)
            ]
            with conn.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO sm27_transfer_payments
                       (game_state_id,deal_id,buyer_club_id,seller_club_id,due_on,amount)
                       VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (deal_id,due_on) DO NOTHING""",
                    schedule,
                )
        conn.execute(
            """UPDATE sm27_market_actions SET negotiation_stage='completed',
                   negotiation_status='pending_arrival',updated_at=now()
               WHERE game_state_id=%s AND player_source_id=%s""",
            (save["id"], source_id),
        )
        return {
            "ok": True, "stage": "pending_arrival", "arrival_on": arrival_on,
            "message": "Игрок согласовал контракт. Прибытие в клуб через 2–3 игровых дня.",
        }

    if action != "club_offer":
        raise HTTPException(status_code=422, detail="Неизвестный этап переговоров")
    difficulty_multiplier,walk_away_chance=negotiation_difficulty_profile(save)
    last_transfer = player["last_transfer_date"]
    if last_transfer and (game_date - last_transfer).days < 180:
        raise HTTPException(status_code=409, detail="Игрок только недавно перешёл в новый клуб. Сейчас возможна только аренда.")
    if current_deal and current_deal["stage"] == "pending_arrival":
        raise HTTPException(status_code=409, detail="Игрок уже согласовал переход и скоро прибудет")
    release_clause = int(player["release_clause"] or 0)
    pay_release_clause = bool(body.get("pay_release_clause")) and release_clause > 0
    free_agent = (
        player["club_id"] is None
        or (player["contract_end"] is not None and player["contract_end"] < game_date)
    )
    amount = release_clause if pay_release_clause else cap_negotiation_money(body.get("offer_amount"),"Трансферное предложение")
    # Club talks cover the transfer fee, installments and exchange only.
    bonus = 0
    installments = max(1, min(6, int(body.get("installments") or 1)))
    market_value = max(1, int(player["market_value"] or 1))
    if free_agent and not pay_release_clause:
        amount = 0
    if amount <= 0 and not free_agent and not exchange_players:
        raise HTTPException(status_code=422,detail="Укажи денежную доплату или игроков для обмена")
    exchange_value=sum(int(row.get("market_value") or 0) for row in exchange_players)
    effective_offer_value=amount+exchange_value-exchange_cash_from_seller
    if exchange_cash_from_seller and (free_agent or pay_release_clause):
        raise HTTPException(status_code=422,detail="Доплата с их стороны недоступна свободному агенту или при выплате отступных")
    if exchange_cash_from_seller>int(player.get("seller_budget") or 0):
        raise HTTPException(status_code=409,detail="У продающего клуба недостаточно бюджета для такой доплаты")
    if free_agent or pay_release_clause:
        accepted_by_club = True
        counter_amount = amount
    else:
        historic_rivalry = clubs_are_historic_rivals(player["seller_name"], player["buyer_name"])
        minimum_ratio = max(
            max(0.78, 0.72 + max(0, int(player["seller_reputation"] or 50) - int(player["buyer_reputation"] or 50)) / 400),
            1.35 if historic_rivalry else 0.0,
        ) * difficulty_multiplier
        minimum_acceptable = market_value * minimum_ratio
        ratio = effective_offer_value / market_value
        accepted_by_club = ratio >= minimum_ratio or (
            not historic_rivalry and ratio >= 0.88 and random.random() < 0.65
        )
        if ratio < 0.78*difficulty_multiplier:
            accepted_by_club = False
        if ratio < 0.68*difficulty_multiplier and random.random() < walk_away_chance:
            if current_deal:
                conn.execute(
                    """UPDATE sm27_transfer_deals SET stage='rejected',
                           last_message='Клуб окончательно отказался от переговоров',updated_at=now()
                       WHERE id=%s""",
                    (current_deal["id"],),
                )
            else:
                conn.execute(
                    """INSERT INTO sm27_transfer_deals
                       (game_state_id,player_id,player_source_id,selling_club_id,buying_club_id,
                        deal_type,stage,transfer_fee,signing_bonus,installments,proposed_on,last_message)
                       VALUES (%s,%s,%s,%s,%s,'permanent','rejected',%s,%s,%s,%s,%s)""",
                    (save["id"], player["id"], source_id, player["club_id"], player["buyer_id"],
                     amount, bonus, installments, game_date, "Клуб окончательно отказался от переговоров"),
                )
            conn.execute(
                """UPDATE sm27_market_actions SET negotiation_stage='none',
                       negotiation_status='club_rejected',updated_at=now()
                   WHERE game_state_id=%s AND player_source_id=%s""",
                (save["id"], source_id),
            )
            return {"ok": True, "stage": "rejected", "message": "Клуб окончательно отказался от переговоров."}
        counter_floor = max(minimum_acceptable, market_value * (1.45 if historic_rivalry else 0.98) * difficulty_multiplier)
        counter_amount = max(0, int(counter_floor) - exchange_value + exchange_cash_from_seller)
    next_stage = "player" if accepted_by_club else "club"
    message = (
        "Клуб согласился. Теперь согласуй зарплату и срок личного контракта."
        if accepted_by_club else
        "Клуб не принял предложение и требует $" + f"{counter_amount:,}".replace(",", " ")
    )
    if current_deal:
        conn.execute(
            """UPDATE sm27_transfer_deals SET transfer_fee=%s,signing_bonus=%s,
                   installments=%s,exchange_player_id=%s,exchange_player_ids=%s::uuid[],
                   exchange_cash_from_seller=%s,stage=%s,last_message=%s,updated_at=now()
               WHERE id=%s""",
            (amount,bonus,installments,uuid.UUID(exchange_player_ids[0]) if exchange_player_ids else None,
             [uuid.UUID(v) for v in exchange_player_ids],exchange_cash_from_seller,next_stage,message,current_deal["id"]),
        )
    else:
        conn.execute(
            """INSERT INTO sm27_transfer_deals
                   (game_state_id,player_id,player_source_id,selling_club_id,buying_club_id,
                    deal_type,stage,transfer_fee,signing_bonus,installments,exchange_player_id,exchange_player_ids,
                    exchange_cash_from_seller,proposed_on,last_message)
               VALUES (%s,%s,%s,%s,%s,'permanent',%s,%s,%s,%s,%s,%s::uuid[],%s,%s,%s)""",
            (save["id"],player["id"],source_id,player["club_id"],player["buyer_id"],
             next_stage,amount,bonus,installments,uuid.UUID(exchange_player_ids[0]) if exchange_player_ids else None,
             [uuid.UUID(v) for v in exchange_player_ids],exchange_cash_from_seller,game_date,message),
        )
    conn.execute(
        """INSERT INTO sm27_market_actions
               (game_state_id,player_source_id,negotiation_stage,negotiation_status)
           VALUES (%s,%s,%s,%s)
           ON CONFLICT (game_state_id,player_source_id) DO UPDATE SET
               negotiation_stage=EXCLUDED.negotiation_stage,
               negotiation_status=EXCLUDED.negotiation_status,updated_at=now()""",
        (save["id"], source_id, next_stage, "club_accepted" if accepted_by_club else "counter_offer"),
    )
    return {
        "ok": True, "stage": next_stage, "club_accepted": accepted_by_club,
        "counter_offer": counter_amount, "release_clause": release_clause or None,
        "message": message,
    }


@app.post("/api/market/players/{source_id}/loan")
def offer_market_player_loan(
    source_id: str,
    body: dict,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    _market_player_exists(conn, source_id)
    _ensure_market_player_in_save(conn, save, source_id)
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    if not ((game_date.month in (6, 7, 8)) or game_date.month == 1):
        raise HTTPException(status_code=409, detail="Аренда доступна только в трансферные окна: июнь–август и январь.")
    player = conn.execute(
        """SELECT p.id,p.name,p.club_id,p.market_value,p.weekly_wage,p.overall,p.last_transfer_date,
                  p.contract_end,p.loan_until,seller.name AS seller_name,seller.reputation AS seller_reputation,
                  (SELECT count(*) FROM players squad WHERE squad.game_state_id=p.game_state_id
                     AND squad.club_id=p.club_id
                     AND coalesce(squad.original_data->>'roster_excluded','false')<>'true') AS seller_squad_size,
                  buyer.id AS buyer_id,buyer.name AS buyer_name,buyer.budget,
                  (SELECT count(*) FROM players squad WHERE squad.game_state_id=buyer.game_state_id
                     AND squad.club_id=buyer.id
                     AND coalesce(squad.original_data->>'roster_excluded','false')<>'true') AS buyer_squad_size
           FROM players p
           LEFT JOIN clubs seller ON seller.id=p.club_id AND seller.game_state_id=p.game_state_id
           JOIN clubs buyer ON buyer.id=%s AND buyer.game_state_id=p.game_state_id
           WHERE p.game_state_id=%s AND p.external_id=%s AND p.club_id IS DISTINCT FROM buyer.id
           LIMIT 1""",
        (save["managed_club_id"], save["id"], source_id),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=409, detail="Игрок не входит в составы клубов текущей карьеры")
    if player["club_id"] is None or (
        player["contract_end"] is not None and player["contract_end"] < game_date
    ):
        raise HTTPException(status_code=409, detail="Свободный агент подписывается постоянным контрактом, а не берётся в аренду")
    if player["loan_until"] and player["loan_until"] > game_date:
        raise HTTPException(status_code=409, detail="Игрок уже находится в аренде")
    if player["seller_squad_size"] is not None and int(player["seller_squad_size"]) <= 16:
        raise HTTPException(status_code=409, detail="Клуб не может отпустить игрока: в составе должно остаться не менее 16 футболистов")
    if int(player["buyer_squad_size"] or 0) >= 36:
        raise HTTPException(status_code=409, detail="В составе твоего клуба уже 36 игроков — сначала освободи место")
    rejected_before=conn.execute(
        """SELECT 1 FROM sm27_transfer_deals WHERE game_state_id=%s AND player_source_id=%s
             AND selling_club_id IS NOT NULL AND stage='rejected'
             AND last_message LIKE 'Клуб окончательно отказался%%' LIMIT 1""",
        (save["id"],source_id),
    ).fetchone()
    if rejected_before:
        raise HTTPException(status_code=409,detail="Клуб окончательно отказался от переговоров по этому игроку. Аренда недоступна.")
    active = conn.execute(
        """SELECT id FROM sm27_transfer_deals WHERE game_state_id=%s AND player_source_id=%s
           AND stage IN ('club','player','pending_arrival') LIMIT 1""",
        (save["id"], source_id),
    ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="По этому игроку уже идут переговоры")
    months = max(1, min(24, int(body.get("loan_months") or 12)))
    wage_offer = cap_negotiation_money(body.get("weekly_wage_offer"),"Недельная зарплата")
    fee = cap_negotiation_money(body.get("loan_fee"),"Плата за аренду")
    if int(player["budget"] or 0) < fee:
        raise HTTPException(status_code=409, detail="Недостаточно средств для аренды")
    market_value = max(100_000, int(player["market_value"] or 0))
    importance_factor = 1.0 + max(0, int(player["overall"] or 0) - 75) * 0.05
    if int(player["seller_squad_size"] or 16) <= 20:
        importance_factor *= 1.5
    difficulty_multiplier,walk_away_chance=negotiation_difficulty_profile(save)
    minimum_loan_fee = max(50_000, int(market_value * 0.025 * months / 12 * importance_factor * difficulty_multiplier))
    fee_ratio = fee / minimum_loan_fee
    extra_depth = max(0, int(player["seller_squad_size"] or 16) - 18)
    club_accepts = fee >= minimum_loan_fee
    required_wage = int(player["weekly_wage"] or 0)
    player_accepts = wage_offer >= int(required_wage * 0.90)
    if not club_accepts:
        if random.random() < walk_away_chance:
            raise HTTPException(status_code=409,detail="Клуб завершил переговоры по аренде: предложение слишком низкое.")
        raise HTTPException(
            status_code=409,
            detail="Клуб отклонил аренду: минимальная плата за выбранный срок — $"+f"{minimum_loan_fee:,}".replace(",", " ")+".",
        )
    if not player_accepts:
        raise HTTPException(
            status_code=409,
            detail="Игрок отклонил зарплату. Предложи не менее 90% текущей недельной зарплаты: $"+f"{int(required_wage*0.90):,}".replace(",", " ")+".",
        )
    arrival_on = game_date + timedelta(days=random.randint(2, 3))
    conn.execute(
        """INSERT INTO sm27_transfer_deals
           (game_state_id,player_id,player_source_id,selling_club_id,buying_club_id,
            deal_type,stage,transfer_fee,weekly_wage_offer,loan_months,proposed_on,
            accepted_on,arrival_on,visible_on,last_message)
           VALUES (%s,%s,%s,%s,%s,'loan','pending_arrival',%s,%s,%s,%s,%s,%s,%s,%s)""",
        (save["id"], player["id"], source_id, player["club_id"], player["buyer_id"],
         fee, wage_offer, months, game_date, game_date, arrival_on, arrival_on,
         f"Аренда согласована на {months} мес. Прибытие {arrival_on.isoformat()}"),
    )
    conn.execute(
        "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
        (fee, player["buyer_id"], save["id"]),
    )
    return {
        "ok": True, "stage": "pending_arrival", "arrival_on": arrival_on,
        "message": f"Аренда согласована на {months} мес. Игрок прибудет через 2–3 игровых дня.",
    }


@app.get("/api/market/watchlist")
def market_watchlist(
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> list:
    save = require_save(conn, str(manager["id"]))
    rows = conn.execute(
        """SELECT w.source_id,w.name,w.nationality,
                  coalesce(cp.position,b.baseline_position,w.position) AS position,
                  coalesce(cp.age,b.baseline_age,24)::int AS age,
                  coalesce(cp.overall,b.baseline_overall)::int AS overall,
                  coalesce(cp.potential,b.baseline_potential,b.baseline_overall)::int AS potential,
                  coalesce(cp.market_value,b.baseline_market_value,w.market_value_eur,0)::bigint AS market_value,
                  cp.contract_end,c.club_name,c.logo_url,c.country,
                  c.league_name,t.logo_url AS league_logo_url,
                  sw.created_at
           FROM sm27_transfer_watchlist sw
           JOIN world_player_catalog w ON w.source_id=sw.player_source_id
           JOIN sm27_player_baseline_catalog b ON b.source_id=w.source_id
           LEFT JOIN sm27_club_pool c ON c.source_id=w.club_source_id
           LEFT JOIN tournaments t ON lower(t.name)=lower(c.league_name)
           LEFT JOIN players cp ON cp.game_state_id=sw.game_state_id AND cp.external_id=w.source_id
           WHERE sw.game_state_id=%s
           ORDER BY sw.created_at DESC,w.name""",
        (save["id"],),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["nationality_flag"] = flag_for_nationality(item.get("nationality"))
        item["league_logo_url"] = item.get("league_logo_url") or tournament_logo_url(
            item.get("league_name"), item.get("country")
        )
        result.append(item)
    return serialise(result)


# Keep global-market initialization explicit: the history GET route stays read-only.
@app.post("/api/market/world-transfers/process")
def process_world_transfers_for_current_save(
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    """Process the current in-game day's world and career markets exactly once."""
    save = require_save(conn, str(manager["id"]))
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    process_career_transfer_market(
        conn,str(save["id"]),game_date,str(save["managed_club_id"])
    )
    window = _transfer_window_name(game_date)
    if not window:
        return {"ok": True, "window": None, "transfers_generated": 0}
    run = conn.execute(
        """SELECT transfers_generated
           FROM sm27_world_transfer_window_runs
           WHERE game_state_id=%s AND window_year=%s AND window_name=%s""",
        (save["id"], game_date.year, window),
    ).fetchone()
    return {
        "ok": True,
        "window": window,
        "transfers_generated": int(run["transfers_generated"] or 0) if run else 0,
    }


@app.get("/api/market/transfers")
def market_transfer_history(
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    rows = conn.execute(
        """SELECT d.player_source_id AS source_id,p.name,p.nationality,p.overall,p.contract_end,
                  d.proposed_on,d.stage,coalesce(d.transfer_fee,0)::bigint AS transfer_fee,d.exchange_cash_from_seller,d.deal_type,d.loan_months,d.arrival_on AS transferred_at,
                  seller.name AS from_club,seller.logo_url AS from_logo,seller.league AS from_league,
                  buyer.name AS to_club,buyer.logo_url AS to_logo,buyer.league AS to_league
           FROM sm27_transfer_deals d
           JOIN players p ON p.id=d.player_id
           LEFT JOIN clubs seller ON seller.id=d.selling_club_id
           LEFT JOIN clubs buyer ON buyer.id=d.buying_club_id
           WHERE d.game_state_id=%s AND d.stage IN ('pending_arrival','completed')
             AND (d.selling_club_id=%s OR d.buying_club_id=%s)
             AND (d.stage='pending_arrival' OR d.visible_on<=%s)
           ORDER BY d.arrival_on DESC,d.transfer_fee DESC LIMIT 500""",
        (save["id"],save["managed_club_id"],save["managed_club_id"],game_date),
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["nationality_flag"] = flag_for_nationality(item.get("nationality"))
        items.append(item)
    exchange_rows = conn.execute(
        """SELECT coalesce(ep.external_id,ep.id::text) AS source_id,ep.name,ep.nationality,
                  ep.overall,ep.contract_end,d.proposed_on,d.stage,coalesce(d.exchange_cash_from_seller,0)::bigint AS transfer_fee,
                  'permanent'::text AS deal_type,0::int AS loan_months,d.arrival_on AS transferred_at,
                  buyer.name AS from_club,buyer.logo_url AS from_logo,buyer.league AS from_league,
                  seller.name AS to_club,seller.logo_url AS to_logo,seller.league AS to_league
           FROM sm27_transfer_deals d
           CROSS JOIN LATERAL unnest(
               coalesce(nullif(d.exchange_player_ids,'{}'::uuid[]),ARRAY[d.exchange_player_id])
           ) AS exchange(player_id)
           JOIN players ep ON ep.id=exchange.player_id AND ep.game_state_id=d.game_state_id
           LEFT JOIN clubs buyer ON buyer.id=d.buying_club_id
           LEFT JOIN clubs seller ON seller.id=d.selling_club_id
           WHERE d.game_state_id=%s AND d.stage IN ('pending_arrival','completed')
             AND (d.selling_club_id=%s OR d.buying_club_id=%s)
             AND (d.stage='pending_arrival' OR d.visible_on<=%s)
           ORDER BY d.arrival_on DESC,ep.name""",
        (save["id"],save["managed_club_id"],save["managed_club_id"],game_date),
    ).fetchall()
    for row in exchange_rows:
        item=dict(row)
        item["nationality_flag"]=flag_for_nationality(item.get("nationality"))
        item["is_exchange"]=True
        items.append(item)
    world_rows = conn.execute(
        """SELECT d.player_source_id AS source_id,w.name,w.nationality,
                  coalesce(b.baseline_overall,b.fc27_overall,0)::int AS overall,
                  d.contract_end,
                  coalesce(d.transfer_fee,0)::bigint AS transfer_fee,d.deal_type,d.loan_months,d.stage,
                  d.arrival_on AS transferred_at,d.arrival_on,
                  seller.club_name AS from_club,seller.logo_url AS from_logo,
                  seller.league_name AS from_league,seller.country AS from_country,
                  buyer.club_name AS to_club,buyer.logo_url AS to_logo,
                  buyer.league_name AS to_league,buyer.country AS to_country
           FROM sm27_world_transfer_deals d
           JOIN world_player_catalog w ON w.source_id=d.player_source_id
           LEFT JOIN sm27_player_baseline_catalog b ON b.source_id=d.player_source_id
           JOIN sm27_club_pool seller ON seller.source_id=d.from_club_source_id
           JOIN sm27_club_pool buyer ON buyer.source_id=d.to_club_source_id
           WHERE d.game_state_id=%s AND d.arrival_on=%s
             AND d.stage IN ('pending_arrival','completed')
           ORDER BY overall DESC,d.transfer_fee DESC""",
        (save["id"],game_date),
    ).fetchall()
    world_items = []
    for row in world_rows:
        item = dict(row)
        item["nationality_flag"] = flag_for_nationality(item.get("nationality"))
        item["scope"] = "world"
        world_items.append(item)

    local_today_rows = conn.execute(
        """SELECT d.player_source_id AS source_id,p.name,p.nationality,p.overall,p.contract_end,
                  d.proposed_on,d.stage,coalesce(d.transfer_fee,0)::bigint AS transfer_fee,d.deal_type,d.loan_months,
                  d.arrival_on AS transferred_at,d.arrival_on,
                  seller.name AS from_club,seller.logo_url AS from_logo,seller.league AS from_league,
                  buyer.name AS to_club,buyer.logo_url AS to_logo,buyer.league AS to_league
           FROM sm27_transfer_deals d
           JOIN players p ON p.id=d.player_id
           LEFT JOIN clubs seller ON seller.id=d.selling_club_id
           LEFT JOIN clubs buyer ON buyer.id=d.buying_club_id
           WHERE d.game_state_id=%s AND d.arrival_on=%s
             AND d.stage IN ('pending_arrival','completed')
           ORDER BY d.transfer_fee DESC""",
        (save["id"],game_date),
    ).fetchall()
    for row in local_today_rows:
        item = dict(row)
        item["nationality_flag"] = flag_for_nationality(item.get("nationality"))
        item["scope"] = "career"
        world_items.append(item)

    upcoming_rows = conn.execute(
        """SELECT * FROM (
               SELECT d.player_source_id AS source_id,w.name,w.nationality,
                      coalesce(b.baseline_overall,b.fc27_overall,0)::int AS overall,
                      d.contract_end,coalesce(d.transfer_fee,0)::bigint AS transfer_fee,d.deal_type,d.loan_months,d.stage,
                      d.arrival_on AS transferred_at,d.arrival_on,
                      seller.club_name AS from_club,seller.logo_url AS from_logo,
                      seller.league_name AS from_league,
                      buyer.club_name AS to_club,buyer.logo_url AS to_logo,
                      buyer.league_name AS to_league,'world'::text AS scope
               FROM sm27_world_transfer_deals d
               JOIN world_player_catalog w ON w.source_id=d.player_source_id
               LEFT JOIN sm27_player_baseline_catalog b ON b.source_id=d.player_source_id
               JOIN sm27_club_pool seller ON seller.source_id=d.from_club_source_id
               JOIN sm27_club_pool buyer ON buyer.source_id=d.to_club_source_id
               WHERE d.game_state_id=%s AND d.stage='pending_arrival' AND d.arrival_on>%s
               UNION ALL
               SELECT p.external_id AS source_id,p.name,p.nationality,p.overall::int AS overall,
                      p.contract_end,coalesce(d.transfer_fee,0)::bigint AS transfer_fee,d.deal_type,d.loan_months,d.stage,
                      d.arrival_on AS transferred_at,d.arrival_on,
                      seller.name AS from_club,seller.logo_url AS from_logo,seller.league AS from_league,
                      buyer.name AS to_club,buyer.logo_url AS to_logo,buyer.league AS to_league,
                      'career'::text AS scope
               FROM sm27_transfer_deals d
               JOIN players p ON p.id=d.player_id
               LEFT JOIN clubs seller ON seller.id=d.selling_club_id
               LEFT JOIN clubs buyer ON buyer.id=d.buying_club_id
               WHERE d.game_state_id=%s AND d.stage='pending_arrival' AND d.arrival_on>%s
           ) upcoming
           ORDER BY arrival_on,overall DESC,transfer_fee DESC
           LIMIT 100""",
        (save["id"],game_date,save["id"],game_date),
    ).fetchall()
    upcoming_items = []
    for row in upcoming_rows:
        item = dict(row)
        item["nationality_flag"] = flag_for_nationality(item.get("nationality"))
        upcoming_items.append(item)

    incoming_rows = conn.execute(
        """SELECT o.id AS offer_id,o.offer_amount,o.offered_at,o.expires_at,o.expires_on,
                  p.external_id AS source_id,p.name AS player_name,p.overall,p.position,p.contract_end,
                  buyer.id AS buyer_club_id,buyer.name AS buyer_name,buyer.logo_url AS buyer_logo,buyer.league AS buyer_league
           FROM transfer_offers o
           JOIN players p ON p.id=o.player_id
           JOIN clubs buyer ON buyer.id=o.buying_club_id
           WHERE o.game_state_id=%s AND o.selling_club_id=%s
             AND o.status='pending' AND (o.expires_on IS NULL OR o.expires_on>=%s)
           ORDER BY o.offer_amount DESC,o.offered_at DESC LIMIT 20""",
        (save["id"], save["managed_club_id"], game_date),
    ).fetchall()
    incoming = [dict(row) for row in incoming_rows]
    return {
        "game_date": serialise(game_date),
        "items": serialise(items),
        "world_items": serialise(world_items),
        "total": len(items),
        "world_total": len(world_items),
        "upcoming_items": serialise(upcoming_items),
        "incoming": serialise(incoming),
    }


def player_accepts_destination(
    overall: int, morale: int, seller_reputation: int, buyer_reputation: int,
    potential: int | None = None,
) -> bool:
    reputation_gap = max(-60, min(60, int(buyer_reputation) - int(seller_reputation)))
    player_potential = max(int(overall or 0),int(potential if potential is not None else overall or 0))
    chance = 0.64 + reputation_gap * 0.008 + (max(0, min(100, morale)) - 70) * 0.0025
    if overall >= 85 and reputation_gap <= -20:
        chance -= 0.24
    if overall >= 90 and reputation_gap <= -35:
        chance -= 0.20
    if player_potential >= 90 and int(seller_reputation or 50) >= 78 and reputation_gap <= -8:
        chance -= 0.18
    elif player_potential >= 85 and int(seller_reputation or 50) >= 74 and reputation_gap <= -14:
        chance -= 0.12
    return random.random() < max(0.03, min(0.96, chance))


@app.patch("/api/market/incoming-offers/{offer_id}")
def negotiate_incoming_offer(
    offer_id: str,
    body: dict,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    """Apply the manager's counter-offer and keep the deal awaiting a final decision."""
    save = require_save(conn, str(manager["id"]))
    amount = cap_negotiation_money(body.get("offer_amount"),"Встречное предложение")
    offer = conn.execute(
        """SELECT o.id,o.offer_amount,o.status,o.player_id,o.buying_club_id,
                  p.name AS player_name,p.market_value,
                  buyer.name AS buyer_name,buyer.budget AS buyer_budget,
                  buyer.reputation AS buyer_reputation,seller.reputation AS seller_reputation
           FROM transfer_offers o
           JOIN players p ON p.id=o.player_id AND p.game_state_id=o.game_state_id
           JOIN clubs buyer ON buyer.id=o.buying_club_id AND buyer.game_state_id=o.game_state_id
           JOIN clubs seller ON seller.id=o.selling_club_id AND seller.game_state_id=o.game_state_id
           WHERE o.id=%s AND o.game_state_id=%s AND o.selling_club_id=%s
           FOR UPDATE OF o""",
        (offer_id,save["id"],save["managed_club_id"]),
    ).fetchone()
    if not offer or offer["status"] not in ("pending","negotiating"):
        raise HTTPException(status_code=404,detail="Предложение больше не активно")
    game_date = save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"]
    if offer.get("buyer_budget") is not None and amount > cap_ai_club_budget(
        conn,str(save["id"]),str(offer["buying_club_id"]),str(save["managed_club_id"])
    ):
        raise HTTPException(status_code=409,detail="У клуба-покупателя нет такого бюджета")
    market_value=max(1,int(offer.get("market_value") or 1))
    reputation_gap=int(offer.get("seller_reputation") or 50)-int(offer.get("buyer_reputation") or 50)
    seller_floor=int(market_value*max(0.82,0.76+max(0,reputation_gap)/500))
    buyer_ceiling=min(
        cap_ai_club_budget(conn,str(save["id"]),str(offer["buying_club_id"]),str(save["managed_club_id"])),
        int(market_value*(1.18+max(0,int(offer.get("buyer_reputation") or 50)-50)/180)),
    )
    terms=dict(offer.get("terms") or {})
    if amount <= buyer_ceiling:
        terms["manager_counter_offer"]=amount
        terms["manager_counter_on"]=game_date.isoformat()
        conn.execute(
            """UPDATE transfer_offers SET offer_amount=%s,status='pending',terms=%s WHERE id=%s AND game_state_id=%s""",
            (amount,Jsonb(terms),offer_id,save["id"]),
        )
        return {
            "ok":True,"status":"countered","offer_amount":amount,
            "message":"Сумма предложения изменена. Клуб принял встречную сумму. Теперь нажми «Принять», чтобы подтвердить переход.",
        }
    counter=max(int(offer["offer_amount"] or 0),buyer_ceiling)
    terms["buyer_counter_offer"]=counter
    terms["buyer_counter_on"]=game_date.isoformat()
    conn.execute(
        """UPDATE transfer_offers SET offer_amount=%s,status='pending',terms=%s WHERE id=%s AND game_state_id=%s""",
        (counter,Jsonb(terms),offer_id,save["id"]),
    )
    return {
        "ok":True,"status":"countered","offer_amount":counter,
        "message":"Клуб не может заплатить столько. Его максимальное встречное предложение: "+f"${counter:,}".replace(",", " ")+".",
    }


@app.post("/api/market/incoming-offers/{offer_id}")
def respond_to_incoming_offer(
    offer_id: str,
    decision: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    decision = (decision or "").strip().casefold()
    if decision not in {"accept", "reject"}:
        raise HTTPException(status_code=422, detail="Решение должно быть accept или reject")
    offer = conn.execute(
        """SELECT o.*,p.name AS player_name,p.external_id,p.club_id,p.market_value,p.overall,p.morale,p.potential,
                  buyer.name AS buyer_name,buyer.budget AS buyer_budget,buyer.reputation AS buyer_reputation,
                  seller.reputation AS seller_reputation
           FROM transfer_offers o
           JOIN players p ON p.id=o.player_id
           JOIN clubs buyer ON buyer.id=o.buying_club_id
           JOIN clubs seller ON seller.id=o.selling_club_id
           WHERE o.id=%s AND o.game_state_id=%s AND o.selling_club_id=%s
           FOR UPDATE OF o""",
        (offer_id, save["id"], save["managed_club_id"]),
    ).fetchone()
    if not offer or offer["status"] != "pending":
        raise HTTPException(status_code=404, detail="Предложение больше не активно")
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    if offer.get("expires_on") and offer["expires_on"] < game_date:
        conn.execute(
            "UPDATE transfer_offers SET status='withdrawn' WHERE id=%s AND game_state_id=%s AND status='pending'",
            (offer_id, save["id"]),
        )
        return {"ok": True, "status": "withdrawn", "message": "Срок ответа на предложение истёк. Сделка отменена."}
    if decision == "reject":
        conn.execute(
            "UPDATE transfer_offers SET status='rejected' WHERE id=%s AND game_state_id=%s",
            (offer_id, save["id"]),
        )
        return {"ok": True, "status": "rejected", "message": "Предложение отклонено."}

    if _transfer_window_name(game_date) is None:
        raise HTTPException(status_code=409, detail="Трансферное окно закрыто. Принять предложение можно только с 1 июня по 31 августа и с 1 по 31 января.")
    if str(offer["club_id"]) != str(save["managed_club_id"]):
        raise HTTPException(status_code=409, detail="Игрок больше не принадлежит твоему клубу")
    ensure_player_can_leave_club(conn,str(save["id"]),str(save["managed_club_id"]),str(offer["player_id"]))
    active = conn.execute(
        """SELECT id FROM sm27_transfer_deals
           WHERE game_state_id=%s AND player_source_id=%s
             AND stage IN ('club','player','pending_arrival') LIMIT 1""",
        (save["id"], offer["external_id"]),
    ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="По этому футболисту уже идёт другой трансфер")
    fee = int(offer["offer_amount"] or 0)
    buyer_budget=cap_ai_club_budget(conn,str(save["id"]),str(offer["buying_club_id"]),str(save["managed_club_id"]))
    if buyer_budget < fee:
        raise HTTPException(status_code=409, detail="У клуба-покупателя недостаточно реалистичного бюджета для этой сделки")
    if not player_accepts_destination(
        int(offer.get("overall") or 60), int(offer.get("morale") or 70),
        int(offer.get("seller_reputation") or 50), int(offer.get("buyer_reputation") or 50),
        int(offer.get("potential") or offer.get("overall") or 0),
    ):
        terms = dict(offer.get("terms") or {})
        terms["player_decision"] = "rejected"
        terms["player_decision_on"] = game_date.isoformat()
        conn.execute(
            "UPDATE transfer_offers SET status='rejected',terms=coalesce(terms,'{}'::jsonb)||%s WHERE id=%s AND game_state_id=%s",
            (Jsonb(terms), offer_id, save["id"]),
        )
        return {
            "ok": True, "status": "player_rejected",
            "message": "Клубы договорились, но игрок не хочет переходить в " + offer["buyer_name"] + ". Сделка отменена.",
        }
    arrival_on = game_date + timedelta(days=random.randint(2, 3))
    conn.execute(
        """INSERT INTO sm27_transfer_deals
           (game_state_id,player_id,player_source_id,selling_club_id,buying_club_id,
            deal_type,stage,transfer_fee,weekly_wage_offer,proposed_on,accepted_on,
            arrival_on,visible_on,last_message,is_ai)
           VALUES (%s,%s,%s,%s,%s,'permanent','pending_arrival',%s,0,%s,%s,%s,%s,%s,true)""",
        (save["id"], offer["player_id"], offer["external_id"], save["managed_club_id"],
         offer["buying_club_id"], fee, game_date, game_date, arrival_on, arrival_on,
         offer["player_name"] + " согласовал переход в " + offer["buyer_name"]),
    )
    conn.execute(
        "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
        (fee, offer["buying_club_id"], save["id"]),
    )
    conn.execute(
        "UPDATE transfer_offers SET status='accepted' WHERE id=%s AND game_state_id=%s",
        (offer_id, save["id"]),
    )
    conn.execute(
        """INSERT INTO sm27_news_items
           (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
           VALUES (%s,%s,'transfer',%s,%s,%s,%s)
           ON CONFLICT (game_state_id,event_key) DO NOTHING""",
        (save["id"], "incoming-accepted:" + str(offer_id),
         save.get("club_name", "Твой клуб") + " принял предложение " + offer["buyer_name"] + " по " + offer["player_name"],
         "Клубы согласовали трансфер за $" + f"{fee:,}".replace(",", " ") +
         ". Игрок прибудет в новый клуб через 2–3 игровых дня.",
         game_date, offer["external_id"]),
    )
    return {
        "ok": True, "status": "accepted", "arrival_on": arrival_on,
        "message": "Предложение принято. Игрок покинет клуб через 2–3 игровых дня.",
    }


@app.patch("/api/market/incoming-offers/{offer_id}")
def amend_incoming_offer(offer_id: str, body: dict, manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save = require_save(conn, str(manager["id"]))
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    if _transfer_window_name(game_date) is None:
        raise HTTPException(status_code=409, detail="Изменять предложения можно только во время трансферного окна")
    offer = conn.execute(
        """SELECT o.*,buyer.id AS buyer_id,buyer.name AS buyer_name,buyer.budget AS buyer_budget,
                  buyer.reputation AS buyer_reputation,p.id AS player_id,p.name AS player_name,
                  p.external_id,p.overall,p.morale,p.potential,p.club_id,seller.reputation AS seller_reputation
           FROM transfer_offers o
           JOIN clubs buyer ON buyer.id=o.buying_club_id
           JOIN players p ON p.id=o.player_id
           JOIN clubs seller ON seller.id=o.selling_club_id
           WHERE o.id=%s AND o.game_state_id=%s AND o.selling_club_id=%s
           FOR UPDATE OF o""",
        (offer_id, save["id"], save["managed_club_id"]),
    ).fetchone()
    if not offer or offer["status"] != "pending":
        raise HTTPException(status_code=404, detail="Предложение больше не активно")
    if offer.get("expires_on") and offer["expires_on"] < game_date:
        conn.execute(
            "UPDATE transfer_offers SET status='withdrawn' WHERE id=%s AND game_state_id=%s AND status='pending'",
            (offer_id, save["id"]),
        )
        raise HTTPException(status_code=409, detail="Срок ответа на предложение истёк")
    amount = cap_negotiation_money(body.get("offer_amount"),"Встречное предложение")
    if amount <= 0:
        raise HTTPException(status_code=422, detail="Сумма предложения должна быть больше нуля")
    buyer_budget=cap_ai_club_budget(conn,str(save["id"]),str(offer["buyer_id"]),str(save["managed_club_id"]))
    if amount > buyer_budget:
        raise HTTPException(status_code=409, detail="У клуба-покупателя недостаточно бюджета для этой суммы")
    original = max(1, int(offer.get("offer_amount") or 1))
    ratio = amount / original
    difficulty_multiplier,_walk_away=negotiation_difficulty_profile(save)
    decision_ratio=ratio*difficulty_multiplier
    terms = dict(offer.get("terms") or {})
    terms.setdefault("original_offer_amount", original)
    terms["counter_amount"] = amount
    terms["countered_on"] = game_date.isoformat()
    terms["countered_by_manager"] = True

    if decision_ratio > 1.30:
        buyer_decision = "reject" if random.random() < 0.68 else "counter"
    elif decision_ratio > 1.12:
        roll = random.random()
        buyer_decision = "accept" if roll < 0.18 else "counter" if roll < 0.74 else "reject"
    elif decision_ratio > 1.0:
        buyer_decision = "accept" if random.random() < 0.72 else "counter"
    elif decision_ratio < 0.82:
        buyer_decision = "accept" if random.random() < 0.90 else "counter"
    else:
        buyer_decision = "accept" if random.random() < 0.96 else "counter"

    if buyer_decision == "reject":
        terms["buyer_decision"] = "rejected"
        conn.execute(
            "UPDATE transfer_offers SET status='rejected',terms=coalesce(terms,'{}'::jsonb)||%s WHERE id=%s AND game_state_id=%s",
            (Jsonb(terms), offer_id, save["id"]),
        )
        return {"ok": True, "status": "rejected",
                "message": offer["buyer_name"] + " отклонил встречное предложение."}

    if buyer_decision == "counter":
        buyer_amount = min(
            int(offer["buyer_budget"] or 0),
            max(original, int(round(amount * random.uniform(0.91, 0.97) / 100_000) * 100_000)),
        )
        terms["buyer_decision"] = "countered"
        terms["buyer_counter_amount"] = buyer_amount
        conn.execute(
            """UPDATE transfer_offers SET offer_amount=%s,terms=coalesce(terms,'{}'::jsonb)||%s
               WHERE id=%s AND game_state_id=%s AND status='pending'""",
            (buyer_amount, Jsonb(terms), offer_id, save["id"]),
        )
        return {
            "ok": True, "status": "countered", "offer_amount": buyer_amount,
            "message": offer["buyer_name"] + " выдвинул встречную сумму: $" +
                       f"{buyer_amount:,}".replace(",", " ") + ".",
        }

    if str(offer["club_id"]) != str(save["managed_club_id"]):
        raise HTTPException(status_code=409, detail="Игрок больше не принадлежит твоему клубу")
    ensure_player_can_leave_club(conn,str(save["id"]),str(save["managed_club_id"]),str(offer["player_id"]))
    active = conn.execute(
        """SELECT id FROM sm27_transfer_deals
           WHERE game_state_id=%s AND player_source_id=%s
             AND stage IN ('club','player','pending_arrival') LIMIT 1""",
        (save["id"], offer["external_id"]),
    ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="По этому футболисту уже идёт другой трансфер")
    if not player_accepts_destination(
        int(offer.get("overall") or 60), int(offer.get("morale") or 70),
        int(offer.get("seller_reputation") or 50), int(offer.get("buyer_reputation") or 50),
        int(offer.get("potential") or offer.get("overall") or 0),
    ):
        terms["buyer_decision"] = "accepted"
        terms["player_decision"] = "rejected"
        conn.execute(
            "UPDATE transfer_offers SET status='rejected',terms=coalesce(terms,'{}'::jsonb)||%s WHERE id=%s AND game_state_id=%s",
            (Jsonb(terms), offer_id, save["id"]),
        )
        return {"ok": True, "status": "player_rejected",
                "message": "Клуб принял сумму, но игрок отказался переходить в " + offer["buyer_name"] + "."}

    arrival_on = game_date + timedelta(days=random.randint(2, 3))
    terms["buyer_decision"] = "accepted"
    terms["player_decision"] = "accepted"
    conn.execute(
        """INSERT INTO sm27_transfer_deals
           (game_state_id,player_id,player_source_id,selling_club_id,buying_club_id,
            deal_type,stage,transfer_fee,weekly_wage_offer,proposed_on,accepted_on,
            arrival_on,visible_on,last_message,is_ai)
           VALUES (%s,%s,%s,%s,%s,'permanent','pending_arrival',%s,0,%s,%s,%s,%s,%s,true)""",
        (save["id"], offer["player_id"], offer["external_id"], save["managed_club_id"],
         offer["buyer_id"], amount, game_date, game_date, arrival_on, arrival_on,
         offer["player_name"] + " согласовал переход в " + offer["buyer_name"]),
    )
    conn.execute(
        "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
        (amount, offer["buyer_id"], save["id"]),
    )
    conn.execute(
        """UPDATE transfer_offers SET offer_amount=%s,status='accepted',
                  terms=coalesce(terms,'{}'::jsonb)||%s
           WHERE id=%s AND game_state_id=%s""",
        (amount, Jsonb(terms), offer_id, save["id"]),
    )
    conn.execute(
        """INSERT INTO sm27_news_items(game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
           VALUES (%s,%s,'transfer',%s,%s,%s,%s)
           ON CONFLICT (game_state_id,event_key) DO NOTHING""",
        (save["id"], "incoming-counter-accepted:" + str(offer_id),
         offer["buyer_name"] + " и " + save.get("club_name", "твой клуб") + " согласовали трансфер " + offer["player_name"],
         "Покупатель принял встречную сумму, игрок согласился. Сделка завершена за $" +
         f"{amount:,}".replace(",", " ") + "; второго подтверждения не требуется.",
         game_date, offer["external_id"]),
    )
    return {"ok": True, "status": "accepted", "arrival_on": arrival_on,
            "message": "Сумма предложения изменена и принята клубом-покупателем; игрок согласился. Повторное подтверждение не требуется."}


@app.get("/api/news")
def market_news(
    limit: int = 30,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> list:
    save = require_save(conn, str(manager["id"]))
    limit = max(1, min(int(limit or 30), 50))
    press_rows = conn.execute(
        """SELECT n.id,n.event_key,n.category,n.headline,n.body,n.occurred_on AS news_date,
                  n.player_source_id,w.name AS player_name
           FROM sm27_news_items n
           LEFT JOIN world_player_catalog w ON w.source_id=n.player_source_id
           WHERE n.game_state_id=%s
           ORDER BY n.occurred_on DESC,n.created_at DESC LIMIT %s""",
        (save["id"], limit),
    ).fetchall()
    fixture_rows = conn.execute(
        """SELECT f.id AS fixture_id,f.id,f.match_date::date AS news_date,f.stage,f.home_score,f.away_score,
                  h.name AS home_name,h.logo_url AS home_logo,
                  a.name AS away_name,a.logo_url AS away_logo,
                  t.name AS tournament_name,t.logo_url AS tournament_logo,
                  (f.home_club_id=%s OR f.away_club_id=%s) AS is_managed_club
           FROM fixtures f
           JOIN clubs h ON h.id=f.home_club_id
           JOIN clubs a ON a.id=f.away_club_id
           LEFT JOIN tournaments t ON t.id=f.tournament_id
           WHERE f.game_state_id=%s AND f.status='completed'
           ORDER BY f.match_date DESC LIMIT %s""",
        (save["managed_club_id"],save["managed_club_id"],save["id"],limit),
    ).fetchall()
    news = [dict(row) for row in press_rows]
    for match in fixture_rows:
        row = dict(match)
        home_score = int(row["home_score"] or 0)
        away_score = int(row["away_score"] or 0)
        total_goals = home_score + away_score
        stage = (row.get("stage") or "").casefold()
        row["category"] = "club" if row.get("is_managed_club") else "tournament" if "final" in stage else "world"
        if home_score == away_score:
            outcome = "Ничья"
        elif home_score > away_score:
            outcome = row["home_name"] + " одержал победу"
        else:
            outcome = row["away_name"] + " одержал победу"
        if "final" in stage:
            tournament_name = row.get("tournament_name") or "турнир"
            original_home, original_away = row["home_name"], row["away_name"]
            if home_score > away_score:
                winner_name, winner_logo, runner_up = original_home, row.get("home_logo"), original_away
            elif away_score > home_score:
                winner_name, winner_logo, runner_up = original_away, row.get("away_logo"), original_home
            else:
                winner_name, winner_logo, runner_up = None, None, None
            if winner_name:
                row["winner_name"] = winner_name
                row["headline"] = winner_name + " выиграл " + tournament_name + "!"
                row["body"] = (
                    winner_name + " победил " + runner_up + " в финале со счётом "
                    + str(home_score) + ":" + str(away_score)
                    + " и стал победителем турнира. Итог официально определён после завершения финального матча."
                )
                row["home_name"], row["home_logo"] = winner_name, winner_logo
            else:
                row["headline"] = "Финал: " + original_home + " — " + original_away + " " + str(home_score) + ":" + str(away_score)
                row["body"] = "Финал завершился вничью. Победитель будет объявлен после определения результата турнира."
        elif row.get("is_managed_club"):
            row["headline"] = outcome + " — " + str(home_score) + ":" + str(away_score)
        elif total_goals >= 5:
            row["headline"] = "Результативный матч: " + row["home_name"] + " " + str(home_score) + ":" + str(away_score) + " " + row["away_name"]
        else:
            row["headline"] = (row.get("tournament_name") or "Футбол") + ": " + row["home_name"] + " " + str(home_score) + ":" + str(away_score) + " " + row["away_name"]
        row.setdefault("body", (row.get("tournament_name") or "Турнир") + ". Результат смоделирован в текущей карьере Soccer Master 27.")
        news.append(row)
    news.sort(key=lambda item: item.get("news_date") or date.min, reverse=True)
    return serialise(news[:limit])


@app.post("/api/saves")
def create_save(body: CreateSaveIn, manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    started_at = time.perf_counter()
    stage_started = started_at

    def log_stage(stage: str) -> None:
        nonlocal stage_started
        now = time.perf_counter()
        LOGGER.info(
            "Career creation stage=%s duration=%.3fs total=%.3fs",
            stage, now - stage_started, now - started_at,
        )
        stage_started = now

    # Serialize career creation for this manager to prevent duplicate save slots.
    lock_manager_for_career(conn, str(manager["id"]))
    active = conn.execute(
        "SELECT id FROM game_states WHERE manager_id=%s AND status='active' LIMIT 1", (manager["id"],)
    ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="У вас уже есть активное сохранение. Завершите его перед созданием нового.")

    selected_row = conn.execute(
        "SELECT * FROM sm27_club_pool WHERE source_id=%s", (body.club_source_id,)
    ).fetchone()
    if not selected_row:
        raise HTTPException(status_code=404, detail="Клуб не найден в игровом каталоге")
    selected = dict(selected_row)
    league_code = selected["league_code"]
    teams_rows = conn.execute(
        "SELECT * FROM sm27_club_pool WHERE league_code=%s ORDER BY sort_rank, club_name",
        (league_code,),
    ).fetchall()
    teams = [dict(row) for row in teams_rows]
    if len(teams) < 6:
        teams_rows = conn.execute(
            "SELECT * FROM sm27_club_pool WHERE country_iso=%s AND league_level=%s ORDER BY sort_rank, club_name",
            (selected.get("country_iso"), selected.get("league_level")),
        ).fetchall()
        teams = [dict(row) for row in teams_rows]
    if selected["source_id"] not in {team["source_id"] for team in teams}:
        teams.append(selected)
    league_name = selected.get("league_name") or "Soccer Master League"
    seen = set()
    unique_teams = []
    for team in teams:
        key = (normalise_market_search(str(team.get("country") or "")).casefold(),
               re.sub(r"[^a-z0-9]+", "", normalise_market_search(str(team.get("club_name") or "")).casefold()))
        if key in seen:
            continue
        seen.add(key)
        unique_teams.append(team)
    teams = unique_teams
    if "ligue 1" in league_name.casefold() and len(teams) != 18:
        raise HTTPException(status_code=409, detail=f"Для Лиги 1 нужны 18 уникальных клубов, найдено {len(teams)}.")
    log_stage(f"catalogue clubs={len(teams)}")
    calendar_year_season = league_code in {"USA-MLS", "BRA-SA", "ARG-PD"}
    season_label = "2026" if calendar_year_season else "2026/27"
    career_start_date = (
        date(2026, 2, 1) if league_code == "USA-MLS"
        else date(2026, 1, 1) if calendar_year_season
        else date(2026, 7, 1)
    )
    age_reference_date = career_start_date
    tournament_code = f"SM27-{league_code}"[:64]
    tournament = conn.execute(
        """INSERT INTO tournaments (
               code,name,country,continent,tournament_type,tier,format,active,logo_url
           )
           VALUES (%s,%s,%s,%s,'league',%s,%s,true,%s)
           ON CONFLICT(code) DO UPDATE SET
             name=EXCLUDED.name,country=EXCLUDED.country,continent=EXCLUDED.continent,
             tier=EXCLUDED.tier,format=EXCLUDED.format,
             logo_url=coalesce(tournaments.logo_url,EXCLUDED.logo_url)
           RETURNING id""",
        (
            tournament_code, league_name, selected.get("country"),
            selected.get("continent") or "UEFA", selected.get("league_level") or 1,
            Jsonb({"points_win": 3, "points_draw": 1, "season": season_label, "calendar_year": calendar_year_season}),
            tournament_logo_url(league_name, selected.get("country")),
        ),
    ).fetchone()
    game_state = conn.execute(
        """INSERT INTO game_states (manager_id,save_slot,game_date,season,difficulty,status,save_name,game_settings)
           VALUES (%s,(SELECT coalesce(max(save_slot),0)+1 FROM game_states WHERE manager_id=%s),
                   %s,%s,'normal','active',%s,%s)
           RETURNING id""",
        (
            manager["id"], manager["id"], career_start_date, season_label, body.save_name.strip(),
            Jsonb({
                "source_snapshot": selected["source_snapshot"].isoformat(),
                "calendar_year_season": calendar_year_season,
                "calendar_start_date": career_start_date.isoformat(),
                "calendar_league_code": league_code,
                "career_profile": {
                    "coach_name": body.coach_name.strip(),
                    "coach_age": int(body.coach_age),
                    "coach_nationality": body.coach_nationality.strip(),
                    "additional_budget": int(body.additional_budget),
                    "negotiation_difficulty": int(body.negotiation_difficulty),
                },
            }),
        ),
    ).fetchone()
    game_state_id = str(game_state["id"])

    # Create all clubs in one round trip rather than inserting each club individually.
    club_insert_rows: list[tuple] = []
    for pool_row in teams:
        stars = float(pool_row.get("fifa_stars") or 2.5)
        reputation = max(10, min(100, int(
            pool_row.get("team_strength") or round(stars * 20)
        )))
        capacity = pool_row.get("stadium_capacity") or 20000
        budget = estimate_club_budget(pool_row)
        colors = (pool_row.get("colors_hex") or "").split(" | ")
        display_name = display_club_name(pool_row["club_name"])
        club_insert_rows.append((
            game_state_id, str(pool_row["source_id"]), display_name,
            (display_name or "T27")[:20], pool_row.get("country") or "—",
            pool_row.get("league_name") or "Лига", pool_row.get("league_name") or "Лига",
            pool_row.get("continent") or "UEFA", stars, budget, pool_row.get("stadium"),
            capacity, pool_row.get("logo_url"), colors[0] or "#16A36A",
            colors[1] if len(colors) > 1 else "#102B22", reputation,
        ))
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO clubs (
                 game_state_id,external_id,name,short_name,country,league,original_league,
                 continent,star_rating,budget,stadium_name,stadium_capacity,logo_url,
                 primary_color,secondary_color,reputation
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (game_state_id,external_id) DO UPDATE SET name=EXCLUDED.name""",
            club_insert_rows,
        )
    log_stage("clubs inserted")
    source_ids = [str(team["source_id"]) for team in teams]
    club_rows = conn.execute(
        """SELECT id,external_id FROM clubs
           WHERE game_state_id=%s AND external_id=ANY(%s)""",
        (game_state_id, source_ids),
    ).fetchall()
    club_id_by_source = {str(row["external_id"]): str(row["id"]) for row in club_rows}

    team_records: list[dict] = []
    for pool_row in teams:
        source_id = str(pool_row["source_id"])
        reputation = int(
            pool_row.get("team_strength")
            or round(float(pool_row.get("fifa_stars") or 2.5) * 20)
        )
        team_records.append({
            "id": club_id_by_source[source_id],
            "source_id": source_id,
            "name": pool_row["club_name"],
            "country": pool_row.get("country"),
            "league": pool_row.get("league_name") or league_name,
            "reputation": reputation,
        })

    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO club_tournaments (game_state_id,tournament_id,club_id,season)
               VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            [(game_state_id, tournament["id"], team["id"], season_label) for team in team_records],
        )

    # One catalogue query replaces a separate player SELECT per club.
    source_ids = [str(team["source_id"]) for team in team_records]
    player_rows = conn.execute(
        """SELECT b.club_source_id,b.source_id,b.name,b.date_of_birth,b.nationality,
                  b.source_position AS position,b.market_value_eur,b.market_value_as_of,
                  b.source_url,b.raw_data,b.fc27_player_id,b.fc27_position,
                  b.fc27_overall,b.fc27_potential,b.fc27_attributes,
                  b.baseline_age,b.baseline_position,b.baseline_overall,b.baseline_potential,
                  b.baseline_market_value,b.baseline_market_value_as_of,
                  b.baseline_market_value_source,b.baseline_weekly_wage,b.baseline_contract_end,
                  b.baseline_attributes,b.baseline_profile_source,b.baseline_source_name,
                  b.baseline_source_url,b.baseline_research,b.baseline_wage_source
           FROM sm27_player_baseline_catalog b
           WHERE b.club_source_id=ANY(%s)
             AND (
                 b.club_source_id NOT IN (
                     SELECT source_id FROM sm27_club_pool WHERE league_code='RUS-L1'
                 )
                 OR coalesce((b.raw_data->>'rpl_roster_current')::boolean,true)
             )
             AND NOT (b.club_source_id=%s AND b.source_id=ANY(%s))
           ORDER BY b.club_source_id,b.market_value_eur DESC,b.name""",
        (source_ids, "Q8823", list(HISTORICAL_ROSTER_EXCLUSIONS.get("Q8823", ()))),
    ).fetchall()
    players_by_source: dict[str, list[dict]] = {}
    for row in player_rows:
        players_by_source.setdefault(str(row["club_source_id"]), []).append(dict(row))
    log_stage(f"player catalogue rows={len(player_rows)}")

    player_insert_sql = """INSERT INTO players (
           game_state_id,club_id,external_id,name,nationality,birth_date,age,position,
           secondary_positions,overall,potential,market_value,weekly_wage,contract_end,
           attributes,original_data,source_name,source_url,data_verified_at,
           form,morale,sharpness,nationality_flag,profile_source,fc27_player_id,
           market_value_source
       ) VALUES (
           %s,%s,%s,%s,%s,%s,%s,%s,ARRAY[]::text[],%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
           50,70,85,%s,%s,%s,%s
       )
       ON CONFLICT (game_state_id,external_id) DO NOTHING"""
    player_inserts: list[tuple] = []
    teams_by_source = {str(team["source_id"]): team for team in team_records}

    baseline_updates: list[tuple] = []
    for source_id, players_for_club in players_by_source.items():
        team = teams_by_source[source_id]
        for player in players_for_club:
            dob = player["date_of_birth"]
            age = (
                max(16, min(43, int((age_reference_date - dob).days / 365.2425)))
                if dob else 24
            )
            external_id = str(player["source_id"])
            player_name = "Fabián Ruiz" if external_id == "Q18637930" and team["name"] == "Paris Saint-Germain" else player["name"]
            fc27_id = player.get("fc27_player_id")
            researched = get_researched_profile(player_name, team["name"]) if not fc27_id else None
            research_data = player.get("baseline_research") or (researched["research"] if researched else None)
            source_market_value = int(player.get("market_value_eur") or 0)
            cached_baseline = player.get("baseline_overall") is not None

            if cached_baseline:
                age = int(player.get("baseline_age") or age)
                position = player.get("baseline_position") or normalise_player_position(
                    player.get("fc27_position") or player["position"], external_id
                )
                overall = int(player["baseline_overall"])
                potential = int(
                    player["baseline_potential"]
                    if player.get("baseline_potential") is not None
                    else player.get("fc27_potential")
                    if player.get("fc27_potential") is not None
                    else max(overall, potential_from_overall(
                        overall, age, int(hashlib.sha1(external_id.encode()).hexdigest()[:8], 16)
                    ))
                )
                attributes = dict(player.get("baseline_attributes") or player.get("fc27_attributes") or {})
                if not attributes:
                    attributes = player_attributes(overall, position, external_id)
                market_value = int(
                    player["baseline_market_value"]
                    if player.get("baseline_market_value") is not None
                    else estimated_market_value(
                        overall, potential, age, team.get("league") or league_name,
                        team.get("country") or selected.get("country"), attributes,
                    )
                )
                market_value_source = player.get("baseline_market_value_source") or (
                    "Transfermarkt" if source_market_value > 0 else "SM27 estimate"
                )
                market_value_as_of = player.get("baseline_market_value_as_of") or player.get("market_value_as_of")
                profile_source = player.get("baseline_profile_source") or (
                    "EA SPORTS FC 27 official ratings database" if fc27_id
                    else researched["profile_source"] if researched
                    else "SM27 estimate — player not matched in FC 27 ratings database"
                )
                source_name = player.get("baseline_source_name") or (
                    "EA FC 27" if fc27_id else "FotMob research / OpenFootballBase" if researched else "OpenFootballBase"
                )
                source_url = player.get("baseline_source_url") or (
                    researched["source_url"] if researched else player.get("source_url")
                )
                weekly_wage = int(
                    player["baseline_weekly_wage"]
                    if player.get("baseline_weekly_wage") is not None
                    else estimated_weekly_wage(overall, age, int(team["reputation"]), player_name)
                )
                contract_end = player.get("baseline_contract_end") or estimated_contract_end(age, external_id)
                wage_source = player.get("baseline_wage_source") or (
                    "Capology 2026/27 estimate"
                    if normalise_player_name(player["name"]).startswith(("cristianoronaldo", "inigomartinez"))
                    else "SM27 career wage model"
                )
            else:
                position = researched["position"] if researched else normalise_player_position(
                    player.get("fc27_position") or player["position"], external_id
                )
                if player.get("fc27_overall") is not None:
                    overall = int(player["fc27_overall"])
                elif researched:
                    overall = int(researched["overall"])
                else:
                    overall = overall_from_market_value(
                        source_market_value, age, int(team["reputation"]),
                        int(hashlib.sha1(external_id.encode()).hexdigest()[:8], 16)
                    )
                if player.get("fc27_potential") is not None:
                    potential = int(player["fc27_potential"])
                elif researched:
                    potential = int(researched["potential"])
                else:
                    potential = max(
                        overall,
                        potential_from_overall(
                            overall, age, int(hashlib.sha1(external_id.encode()).hexdigest()[:8], 16)
                        ),
                    )
                attributes = dict(player["fc27_attributes"] or {}) if fc27_id else {}
                if researched:
                    attributes = dict(researched["attributes"])
                if not attributes:
                    attributes = player_attributes(overall, position, external_id)
                if fc27_id:
                    profile_source = "EA SPORTS FC 27 official ratings database"
                elif researched:
                    profile_source = researched["profile_source"]
                else:
                    profile_source = "SM27 estimate — player not matched in FC 27 ratings database"

                researched_value = int(researched["market_value"]) if researched and researched.get("market_value") else 0
                if researched_value > 0:
                    market_value = researched_value
                    market_value_source = "SofaScore"
                    market_value_as_of = researched.get("market_value_as_of")
                elif source_market_value > 0:
                    market_value = source_market_value
                    market_value_source = "Transfermarkt"
                    market_value_as_of = player.get("market_value_as_of")
                else:
                    market_value = estimated_market_value(
                        overall, potential, age, team.get("league") or league_name,
                        team.get("country") or selected.get("country"), attributes,
                    )
                    market_value_source = "SM27 estimate"
                    market_value_as_of = None

                source_name = "EA FC 27" if fc27_id else "FotMob research / OpenFootballBase" if researched else "OpenFootballBase"
                source_url = researched["source_url"] if researched else player.get("source_url")
                weekly_wage = estimated_weekly_wage(overall, age, int(team["reputation"]), player_name)
                contract_end = estimated_contract_end(age, external_id)
                wage_source = (
                    "Capology 2026/27 estimate"
                    if normalise_player_name(player["name"]).startswith(("cristianoronaldo", "inigomartinez"))
                    else "SM27 career wage model"
                )

            baseline_updates.append((
                age, position, overall, potential, market_value, market_value_as_of,
                market_value_source, weekly_wage, contract_end, Jsonb(attributes),
                profile_source, source_name, source_url,
                Jsonb(research_data) if research_data else None, wage_source,
                "sm27-player-baseline-v1", external_id,
            ))

            raw = dict(player["raw_data"] or {})
            raw.update({
                "sm27_baseline": player_baseline_snapshot(
                    overall, potential, market_value, attributes
                ),
                "market_value_source": market_value_source,
                "market_value_as_of": _json_safe_date(market_value_as_of),
                "market_value_model": "league-age-ovr-potential-attributes-v1" if market_value_source == "SM27 estimate" else None,
                "game_rating_type": "EA SPORTS FC 27" if fc27_id else "SM27 researched estimate" if research_data else "SM27 estimate",
                "contract_source": "SM27 estimate",
                "wage_source": wage_source,
                "research": research_data,
                "generated": False,
            })
            player_inserts.append((
                game_state_id, team["id"], external_id, player_name, player["nationality"],
                dob, age, position, overall, potential, market_value, weekly_wage, contract_end,
                Jsonb(attributes), Jsonb(raw), source_name, source_url, market_value_as_of,
                flag_for_nationality(player["nationality"]), profile_source, fc27_id,
                market_value_source,
            ))

    if baseline_updates:
        with conn.cursor() as cursor:
            cursor.executemany(
                """UPDATE sm27_player_baseline_catalog SET
                       baseline_age=coalesce(baseline_age,%s),
                       baseline_position=coalesce(baseline_position,%s),
                       baseline_overall=coalesce(baseline_overall,%s),
                       baseline_potential=coalesce(baseline_potential,%s),
                       baseline_market_value=coalesce(baseline_market_value,%s),
                       baseline_market_value_as_of=coalesce(baseline_market_value_as_of,%s),
                       baseline_market_value_source=coalesce(baseline_market_value_source,%s),
                       baseline_weekly_wage=coalesce(baseline_weekly_wage,%s),
                       baseline_contract_end=coalesce(baseline_contract_end,%s),
                       baseline_attributes=coalesce(baseline_attributes,%s),
                       baseline_profile_source=coalesce(baseline_profile_source,%s),
                       baseline_source_name=coalesce(baseline_source_name,%s),
                       baseline_source_url=coalesce(baseline_source_url,%s),
                       baseline_research=coalesce(baseline_research,%s),
                       baseline_wage_source=coalesce(baseline_wage_source,%s),
                       baseline_model_version=coalesce(baseline_model_version,%s),
                       baseline_captured_at=coalesce(baseline_captured_at,now())
                   WHERE source_id=%s""",
                baseline_updates,
            )
    if player_inserts:
        with conn.cursor() as cursor:
            cursor.executemany(player_insert_sql, player_inserts)
    log_stage(f"real players inserted={len(player_inserts)}")

    # Add any missing academy placeholders in one batch.
    positions = ["GK", "GK", "RB", "CB", "CB", "LB", "CB", "RB", "CDM", "CM", "CM", "CAM", "CM", "CM", "RW", "LW", "ST", "CF"]
    club_ids = [team["id"] for team in team_records]
    existing_counts = conn.execute(
        """SELECT club_id,count(*)::int AS player_count
           FROM players WHERE game_state_id=%s AND club_id=ANY(%s)
             AND COALESCE(original_data->>'roster_excluded','false') <> 'true'
           GROUP BY club_id""",
        (game_state_id, club_ids),
    ).fetchall()
    player_count_by_club = {str(row["club_id"]): int(row["player_count"]) for row in existing_counts}
    generated_rows: list[tuple] = []
    for team in team_records:
        existing = player_count_by_club.get(team["id"], 0)
        for index, position in enumerate(positions[existing:], start=existing + 1):
            source_id = f"generated:{team['source_id']}:{index}"
            age = 18 + (index % 12)
            overall = max(40, min(82, team["reputation"] - 8 + (index % 7)))
            potential = min(92, overall + 4 + (index % 7))
            attributes = player_attributes(overall, position, source_id)
            value = estimated_market_value(
                overall, potential, age, team.get("league") or league_name,
                team.get("country") or selected.get("country") or "", attributes,
            )
            generated_rows.append((
                game_state_id, team["id"], source_id, f"Игрок академии {index:02d}", age,
                position, overall, potential, value,
                estimated_weekly_wage(overall, age, team["reputation"], generated=True),
                estimated_contract_end(age, source_id), Jsonb(attributes),
                Jsonb({
                    "generated": True,
                    "note": "Fictional game placeholder, not a real player",
                    "sm27_baseline": player_baseline_snapshot(
                        overall, potential, value, attributes
                    ),
                    "market_value_source": "SM27 estimate",
                    "market_value_model": "league-age-ovr-potential-attributes-v1",
                }),
            ))
    if generated_rows:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO players (
                       game_state_id,club_id,external_id,name,age,position,secondary_positions,
                       overall,potential,market_value,weekly_wage,contract_end,attributes,
                       original_data,source_name,profile_source,market_value_source,form,morale,sharpness
                   ) VALUES (%s,%s,%s,%s,%s,%s,ARRAY[]::text[],%s,%s,%s,%s,%s,%s,%s,
                             'SM27 generated roster','SM27 generated academy player','SM27 estimate',50,70,85)""",
                generated_rows,
            )
    log_stage(f"academy players inserted={len(generated_rows)}")

    # Fetch every squad once, then calculate all starting XIs and persist all tactics in a batch.
    all_player_rows = conn.execute(
        """SELECT id,club_id,position,secondary_positions,overall
           FROM players
           WHERE game_state_id=%s AND club_id=ANY(%s)
             AND COALESCE(original_data->>'roster_excluded','false') <> 'true'
           ORDER BY club_id,overall DESC,name""",
        (game_state_id, club_ids),
    ).fetchall()
    players_by_club: dict[str, list[dict]] = {}
    for row in all_player_rows:
        player = dict(row)
        players_by_club.setdefault(str(player["club_id"]), []).append(player)

    tactic_rows: list[tuple] = []
    for team in team_records:
        starters, bench, roles = best_lineup(players_by_club.get(team["id"], []), "4-3-3")
        tactic_rows.append((
            game_state_id, team["id"],
            Jsonb({"slot_roles": [
                {"player_id": player_id, "role": role}
                for player_id, role in zip(starters, roles)
            ]}),
            [uuid.UUID(player_id) for player_id in starters],
            [uuid.UUID(player_id) for player_id in bench],
        ))
    if tactic_rows:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO tactics (game_state_id,club_id,formation,mentality,style,starting_xi,bench)
                   VALUES (%s,%s,'4-3-3','balanced',%s,%s,%s)
                   ON CONFLICT (game_state_id,club_id) DO NOTHING""",
                tactic_rows,
            )
    log_stage(f"AI lineups prepared={len(tactic_rows)}")

    selected_game_club = next(
        row["id"] for row in team_records if str(row["source_id"]) == str(selected["source_id"])
    )
    conn.execute("UPDATE game_states SET managed_club_id=%s WHERE id=%s", (selected_game_club, game_state_id))
    if int(body.additional_budget):
        conn.execute(
            "UPDATE clubs SET budget=budget+%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
            (int(body.additional_budget),selected_game_club,game_state_id),
        )
    create_schedule(conn, game_state_id, str(tournament["id"]), team_records, season=season_label, start_date=career_start_date)
    log_stage(f"primary league schedule created clubs={len(team_records)}")
    world_competitions = ensure_world_career_competitions(
        conn,game_state_id,season_label,career_start_date,selected_league_code=league_code,create_schedules=True,
    )
    log_stage(
        "world competitions created domestic=%s UEFA=%s UEFA clubs=%s"
        % (world_competitions["domestic_competitions"],world_competitions["uefa_competitions"],world_competitions["uefa_clubs"])
    )
    ensure_domestic_cups(conn,game_state_id,season_label,career_start_date)
    reschedule_fixtures_with_rest(conn,game_state_id,career_start_date,season_label)
    LOGGER.info("Career creation completed total=%.3fs", time.perf_counter() - started_at)
    return {
        "ok": True,
        "save_id": game_state_id,
        "club": selected["club_name"],
        "league": league_name,
        "teams": len(team_records),
        "players_imported": len(player_inserts),
    }


@app.post("/api/saves/restart")
def restart_save(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    """Delete all career-scoped data for this manager so a new save starts from the immutable baseline."""
    # Keep reset and creation mutually exclusive for the same manager.
    lock_manager_for_career(conn, str(manager["id"]))
    result = conn.execute(
        "DELETE FROM game_states WHERE manager_id=%s RETURNING id",
        (manager["id"],),
    ).fetchall()
    return {"ok": True, "reset_careers": len(result)}


@app.get("/api/dashboard")
def dashboard(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save = require_save(conn, str(manager["id"]))
    game_state_id = str(save["id"])
    club_id = str(save["managed_club_id"])
    next_match = conn.execute(
        """SELECT f.id,f.match_date,f.matchday,f.status,h.name AS home_name,a.name AS away_name,h.logo_url AS home_logo,a.logo_url AS away_logo,
                  f.home_score,f.away_score,(f.home_club_id=%s) AS is_home
           FROM fixtures f
           JOIN tournaments t ON t.id=f.tournament_id AND t.tournament_type='league'
           JOIN clubs h ON h.id=f.home_club_id
           JOIN clubs a ON a.id=f.away_club_id
           WHERE f.game_state_id=%s AND f.status='scheduled'
             AND (f.home_club_id=%s OR f.away_club_id=%s)
             AND f.tournament_id=(
               SELECT own_ct.tournament_id
               FROM club_tournaments own_ct
               JOIN tournaments own_t ON own_t.id=own_ct.tournament_id
               WHERE own_ct.game_state_id=%s AND own_ct.season=%s AND own_ct.club_id=%s
                 AND own_t.tournament_type='league'
               ORDER BY own_t.tier,own_t.name LIMIT 1
             )
           ORDER BY f.match_date LIMIT 1""",
        (club_id, game_state_id, club_id, club_id, game_state_id, save["season"], club_id),
    ).fetchone()
    standings = conn.execute(
        """SELECT c.id,c.name,c.logo_url,ct.played,ct.won,ct.drawn,ct.lost,ct.goals_for,
                  ct.goals_against,ct.goal_difference,ct.points
           FROM club_tournaments ct
           JOIN clubs c ON c.id=ct.club_id
           JOIN tournaments t ON t.id=ct.tournament_id AND t.tournament_type='league'
           WHERE ct.game_state_id=%s AND ct.season=%s AND ct.tournament_id=(
             SELECT own_ct.tournament_id
             FROM club_tournaments own_ct
             JOIN tournaments own_t ON own_t.id=own_ct.tournament_id
             WHERE own_ct.game_state_id=%s AND own_ct.season=%s AND own_ct.club_id=%s
               AND own_t.tournament_type='league'
             ORDER BY own_t.tier,own_t.name
             LIMIT 1
           )
           ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,ct.goals_for DESC,c.name""",
        (game_state_id, save["season"], game_state_id, save["season"], club_id),
    ).fetchall()
    squad = conn.execute(
        "SELECT count(*) AS players, coalesce(round(avg(overall)),0)::int AS avg_overall, coalesce(sum(market_value),0)::bigint AS squad_value, coalesce(sum(weekly_wage),0)::bigint AS weekly_payroll FROM players WHERE game_state_id=%s AND club_id=%s AND COALESCE(original_data->>'roster_excluded','false') <> 'true'",
        (game_state_id, club_id),
    ).fetchone()
    my_position = next((index + 1 for index, row in enumerate(standings) if str(row["id"]) == club_id), None)
    return serialise({
        "save": save,
        "next_match": dict(next_match) if next_match else None,
        "standings": [dict(row) for row in standings],
        "my_position": my_position,
        "squad": dict(squad),
    })


@app.get("/api/squad")
def squad(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> list:
    save = require_save(conn, str(manager["id"]))
    rows = conn.execute(
        """SELECT p.id,p.name,p.nationality,p.birth_date,p.age,p.position,p.secondary_positions,
                  p.nationality_flag,
                  p.overall,GREATEST(40,LEAST(100,p.overall
                            + GREATEST(-2,LEAST(2,ROUND((coalesce(p.form,50)-50)*0.04)::int))
                            + GREATEST(-4,LEAST(2,ROUND((coalesce(p.morale,70)-70)*0.06)::int))
                            + GREATEST(-3,LEAST(0,ROUND((coalesce(p.sharpness,85)-85)*0.02-coalesce(p.fatigue,0)*0.015)::int))
                          )) AS dynamic_overall,
                  p.potential,p.market_value,p.market_value_source,p.weekly_wage,p.contract_end,
                  (SELECT c.budget FROM clubs c WHERE c.id=p.club_id AND c.game_state_id=p.game_state_id) AS club_budget,
                  (SELECT count(*)::int FROM players roster
                   WHERE roster.game_state_id=p.game_state_id AND roster.club_id=p.club_id
                     AND coalesce(roster.original_data->>'roster_excluded','false')<>'true') AS club_squad_size,
                  (SELECT count(*)::int FROM players roster
                   WHERE roster.game_state_id=p.game_state_id AND roster.club_id=p.club_id
                     AND roster.position='GK'
                     AND coalesce(roster.original_data->>'roster_excluded','false')<>'true') AS club_goalkeeper_count,
                  (SELECT count(*)::int FROM sm27_transfer_deals d
                   JOIN players pending ON pending.game_state_id=d.game_state_id
                     AND pending.external_id=d.player_source_id AND pending.club_id=d.selling_club_id
                   WHERE d.game_state_id=p.game_state_id AND d.selling_club_id=p.club_id
                     AND d.stage='pending_arrival') AS club_pending_departures,
                  (SELECT count(*)::int FROM sm27_transfer_deals d
                   JOIN players pending ON pending.game_state_id=d.game_state_id
                     AND pending.external_id=d.player_source_id AND pending.club_id=d.selling_club_id
                   WHERE d.game_state_id=p.game_state_id AND d.selling_club_id=p.club_id
                     AND pending.position='GK' AND d.stage='pending_arrival') AS club_pending_goalkeeper_departures,
                  p.contract_signing_bonus,p.appearance_bonus,p.appearance_bonus_threshold,p.goal_bonus,p.goal_bonus_threshold,
                   p.clean_sheet_bonus,p.clean_sheet_bonus_threshold,p.contract_extension_option,p.release_clause,
                  p.transfer_listed,p.transfer_list_min_fee,p.transfer_listed_at,p.loan_parent_club_id,
                  p.fatigue,p.form,p.morale,p.sharpness,p.position_training_target,
                  p.position_training_progress,p.training_focus,p.training_progress,
                  p.fc27_player_id,p.injury_type,p.injury_until,
                  p.suspension_matches,p.suspension_reason,
                  coalesce(season_stats.appearances,0)::int AS appearances,
                  coalesce(season_stats.goals,0)::int AS season_goals,
                  coalesce(season_stats.assists,0)::int AS season_assists,
                  coalesce(season_stats.shots,0)::int AS season_shots,
                  coalesce(season_stats.tackles,0)::int AS season_tackles,
                  coalesce(season_stats.interceptions,0)::int AS season_interceptions,
                  coalesce(season_stats.saves,0)::int AS season_saves,
                  coalesce(season_stats.clean_sheets,0)::int AS season_clean_sheets,
                  season_stats.average_rating AS season_average_rating,
                  coalesce(recent_stats.recent_minutes,0)::int AS recent_minutes,
                  recent_stats.recent_average_rating,
                  COALESCE(
                    p.suspension_return_date,
                    (
                      SELECT f.match_date::date
                      FROM fixtures f
                      WHERE f.game_state_id=p.game_state_id
                        AND f.status='scheduled'
                        AND f.match_date::date>=%s
                        AND (f.home_club_id=p.club_id OR f.away_club_id=p.club_id)
                      ORDER BY f.match_date
                      OFFSET p.suspension_matches
                      LIMIT 1
                    )
                  ) AS suspension_return_date,
                  p.attributes,p.original_data,p.profile_source,p.source_url,
                  fc.source_url AS fc27_source_url
           FROM players p
           LEFT JOIN fc27_player_catalog fc ON fc.ea_player_id=p.fc27_player_id
           LEFT JOIN LATERAL (
             SELECT count(*) FILTER (WHERE s.minutes_played>0)::int AS appearances,
                    coalesce(sum(s.goals),0)::int AS goals,
                    coalesce(sum(s.assists),0)::int AS assists,
                    coalesce(sum(s.shots),0)::int AS shots,
                    coalesce(sum(s.tackles),0)::int AS tackles,
                    coalesce(sum(s.interceptions),0)::int AS interceptions,
                    coalesce(sum(s.saves),0)::int AS saves,
                    count(*) FILTER (WHERE s.clean_sheet)::int AS clean_sheets,
                    avg(s.rating)::float AS average_rating
             FROM fixture_player_stats s
             JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id
             WHERE s.player_id=p.id AND s.game_state_id=p.game_state_id
               AND f.season=%s AND f.status='completed'
           ) season_stats ON true
           LEFT JOIN LATERAL (
             SELECT coalesce(sum(last_five.minutes_played),0)::int AS recent_minutes,
                    avg(last_five.rating)::float AS recent_average_rating
             FROM (
               SELECT s.minutes_played,s.rating
               FROM fixture_player_stats s
               JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id
               WHERE s.player_id=p.id AND s.game_state_id=p.game_state_id
                 AND f.season=%s AND f.status='completed' AND s.minutes_played>0
               ORDER BY f.match_date DESC,f.id DESC
               LIMIT 5
             ) last_five
           ) recent_stats ON true
           WHERE p.game_state_id=%s AND p.club_id=%s
             AND COALESCE(p.original_data->>'roster_excluded','false') <> 'true'
           ORDER BY CASE p.position WHEN 'GK' THEN 0
                     WHEN 'CB' THEN 1 WHEN 'RB' THEN 1 WHEN 'LB' THEN 1 WHEN 'RWB' THEN 1 WHEN 'LWB' THEN 1
                     WHEN 'CDM' THEN 2 WHEN 'CM' THEN 2 WHEN 'CAM' THEN 2
                     WHEN 'RM' THEN 3 WHEN 'LM' THEN 3 WHEN 'RW' THEN 4 WHEN 'LW' THEN 4 ELSE 5 END,
                    p.overall DESC, p.name""",
        (save["game_date"], save["season"], save["season"], save["id"], save["managed_club_id"]),
    ).fetchall()
    result = []
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    for row in rows:
        player = dict(row)
        player["nationality_flag"] = flag_for_nationality(player.get("nationality"))
        player["market_value_trend"] = (player.get("original_data") or {}).get("sm27_market_value_trend")
        player["secondary_positions"] = list(player.get("secondary_positions") or [])
        injury_until = player.get("injury_until")
        if isinstance(injury_until, datetime):
            injury_until = injury_until.date()
        player["injury_days_remaining"] = max(0, (injury_until - game_date).days) if injury_until and game_date else 0
        injury = INJURY_BY_KEY.get(player.get("injury_type"))
        player["injury_name"] = injury["name"] if injury else player.get("injury_type")
        player["injury_return_date"] = injury_until.isoformat() if injury_until else None
        player["suspension_matches"] = int(player.get("suspension_matches") or 0)
        player["form_modifier"] = int(round(max(-2, min(2, (float(player.get("form") or 50) - 50) * 0.04))))
        player["morale_modifier"] = morale_overall_modifier(player.get("morale"))
        player["fitness_modifier"] = player_match_fitness_modifier(player)
        player["condition_modifier"] = player_condition_modifier(player)
        player["dynamic_overall"] = max(40, min(100, int(player.get("overall") or 40) + player["condition_modifier"]))
        player["match_fitness"] = max(0, min(100, int(round(
            float(player.get("sharpness") or 85) - float(player.get("fatigue") or 0) * 0.65
            - (10 if int(player.get("injury_days_remaining") or 0) > 0 else 0)
        ))))
        player["termination_cost"] = remaining_contract_salary(int(player.get("weekly_wage") or 0),player.get("contract_end"),game_date)
        player["annual_wage"] = int(player.get("weekly_wage") or 0)*52
        result.append(player)
    return serialise(result)


def contract_year_limit_for_age(age: int) -> int:
    if age <= 23: return 5
    if age <= 28: return 4
    if age <= 31: return 3
    if age <= 34: return 2
    return 1


def contract_extension_option_accepted(age: int, requested: bool) -> bool:
    if not requested: return False
    if age >= 33: return False
    if age >= 30: return random.random() < 0.55
    return True


def _add_contract_years(start_date: date, years: int) -> date:
    try:
        return start_date.replace(year=start_date.year + years)
    except ValueError:
        return start_date.replace(year=start_date.year + years, month=2, day=28)


def format_eur_compact(amount: int) -> str:
    value=max(0,int(amount))
    if value>=1_000_000:
        return "$"+f"{value/1_000_000:.1f}".replace(".",",")+" млн"
    if value>=1_000:
        return "$"+f"{value/1_000:.0f}"+" тыс."
    return "$"+f"{value:,}".replace(","," ")


def remaining_contract_salary(weekly_wage: int, contract_end: date | None, game_date: date) -> int:
    if not contract_end or contract_end <= game_date or weekly_wage <= 0:
        return 0
    remaining_days = (contract_end - game_date).days
    return int(round(int(weekly_wage) * 52 * remaining_days / 365.25))


@app.put("/api/players/{player_id}/contract")
def renew_player_contract(player_id: str, body: ContractRenewalIn, manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save = require_save(conn, str(manager["id"]))
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    player = conn.execute(
        """SELECT p.id,p.name,p.age,p.weekly_wage,p.contract_end,p.loan_parent_club_id,p.position,
                  p.overall,p.morale,c.budget
           FROM players p JOIN clubs c ON c.id=p.club_id AND c.game_state_id=p.game_state_id
           WHERE p.id=%s AND p.game_state_id=%s AND p.club_id=%s
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
           FOR UPDATE OF p,c""",
        (player_id, save["id"], save["managed_club_id"]),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=404, detail="Игрок не найден в твоём составе")
    if player.get("loan_parent_club_id"):
        raise HTTPException(status_code=409, detail="Нельзя переподписать игрока, находящегося в аренде")
    contract_end = player.get("contract_end")
    if not contract_end or contract_end < game_date or contract_end > game_date + timedelta(days=183):
        raise HTTPException(status_code=409, detail="Переподписать контракт можно только в последние 6 месяцев действия контракта")

    age=int(player.get("age") or 24)
    max_contract_years=contract_year_limit_for_age(age)
    if body.accept_counter and (
        int(body.contract_years)>max_contract_years
        or (bool(body.contract_extension_option) and age>=33)
    ):
        raise HTTPException(status_code=409,detail="Встречное предложение превышает допустимый срок контракта для возраста игрока")
    if not body.accept_counter:
        allowed_years=min(int(body.contract_years),max_contract_years)
        allowed_extension=contract_extension_option_accepted(age,bool(body.contract_extension_option))
        if allowed_years!=int(body.contract_years) or allowed_extension!=bool(body.contract_extension_option):
            terms={
                "weekly_wage":int(body.weekly_wage),"contract_years":allowed_years,
                "signing_bonus":int(body.signing_bonus),"appearance_bonus":int(body.appearance_bonus),
                "appearance_bonus_threshold":int(body.appearance_bonus_threshold),
                "goal_bonus":int(body.goal_bonus),"goal_bonus_threshold":int(body.goal_bonus_threshold),
                "clean_sheet_bonus":int(body.clean_sheet_bonus),
                "clean_sheet_bonus_threshold":int(body.clean_sheet_bonus_threshold),
                "contract_extension_option":allowed_extension,"release_clause":int(body.release_clause),
            }
            return {"ok":True,"stage":"counter","counter_terms":terms,
                    "message":f"Игроку не подходят срок или опция продления. Он согласен на {allowed_years} лет и "+
                              ("опцию продления." if allowed_extension else "без опции продления.")}
        if (body.appearance_bonus>0 and body.appearance_bonus_threshold<1) or (body.goal_bonus>0 and body.goal_bonus_threshold<1) or (body.clean_sheet_bonus>0 and body.clean_sheet_bonus_threshold<1):
            raise HTTPException(status_code=422,detail="Для каждого бонуса укажи порог матчей, голов или сухих матчей.")
        _difficulty_multiplier,walk_away_chance=negotiation_difficulty_profile(save)
        refusal_chance = 0.06 + walk_away_chance*0.55
        if int(player.get("morale") or 70) < 45:
            refusal_chance += 0.16
        if int(player.get("overall") or 0) >= 85:
            refusal_chance += 0.06
        if random.random() < min(0.42, refusal_chance):
            return {"ok": True, "stage": "rejected", "message": "Игрок не хочет переподписывать контракт"}
        current_wage = max(500, int(player.get("weekly_wage") or 500))
        expected_wage = int(round(current_wage * (
            1.08 + max(0, int(player.get("overall") or 60) - 70) * 0.004
        ) / 100) * 100)
        if int(body.weekly_wage) < expected_wage:
            if int(body.weekly_wage) < expected_wage * 0.82 and random.random() < 0.68:
                return {"ok": True, "stage": "rejected", "message": "Игрок не хочет переподписывать контракт"}
            counter_terms = {
                "weekly_wage": expected_wage,
                "contract_years": int(body.contract_years),
                "signing_bonus": max(int(body.signing_bonus), current_wage * 4),
                "appearance_bonus": int(body.appearance_bonus),
                "appearance_bonus_threshold": int(body.appearance_bonus_threshold),
                "goal_bonus": 0 if player["position"] == "GK" else int(body.goal_bonus),
                "goal_bonus_threshold": 0 if player["position"] == "GK" else int(body.goal_bonus_threshold),
                "clean_sheet_bonus": int(body.clean_sheet_bonus) if player["position"] == "GK" else 0,
                "clean_sheet_bonus_threshold": int(body.clean_sheet_bonus_threshold) if player["position"] == "GK" else 0,
                "contract_extension_option": bool(body.contract_extension_option),
                "release_clause": int(body.release_clause),
            }
            return {"ok": True, "stage": "counter", "counter_terms": counter_terms,
                    "message": "Игрок не принял условия и предлагает новые условия."}

    terms = {
        "weekly_wage": int(body.weekly_wage),
        "contract_years": int(body.contract_years),
        "signing_bonus": int(body.signing_bonus),
        "appearance_bonus": int(body.appearance_bonus),
        "appearance_bonus_threshold": int(body.appearance_bonus_threshold),
        "goal_bonus": 0 if player["position"] == "GK" else int(body.goal_bonus),
        "goal_bonus_threshold": 0 if player["position"] == "GK" else int(body.goal_bonus_threshold),
        "clean_sheet_bonus": int(body.clean_sheet_bonus) if player["position"] == "GK" else 0,
        "clean_sheet_bonus_threshold": int(body.clean_sheet_bonus_threshold) if player["position"] == "GK" else 0,
        "contract_extension_option": bool(body.contract_extension_option),
        "release_clause": int(body.release_clause),
    }
    signing_bonus = terms["signing_bonus"]
    if int(player["budget"] or 0) < signing_bonus:
        raise HTTPException(status_code=409, detail="Недостаточно средств клуба для подписного бонуса")
    new_end = _add_contract_years(game_date, terms["contract_years"])
    old_wage = int(player["weekly_wage"] or 0)
    old_end = contract_end
    conn.execute(
        """UPDATE players SET weekly_wage=%s,contract_end=%s,contract_signing_bonus=%s,
               appearance_bonus=%s,appearance_bonus_threshold=%s,appearance_bonus_paid=false,
               goal_bonus=%s,goal_bonus_threshold=%s,goal_bonus_paid=false,
               clean_sheet_bonus=%s,clean_sheet_bonus_threshold=%s,clean_sheet_bonus_paid=false,
               contract_extension_option=%s,contract_terms_start=%s,release_clause=%s,
               transfer_listed=false,transfer_list_min_fee=NULL,transfer_listed_at=NULL,updated_at=now()
           WHERE id=%s AND game_state_id=%s AND club_id=%s""",
        (terms["weekly_wage"],new_end,signing_bonus,
         terms["appearance_bonus"],terms["appearance_bonus_threshold"],
         terms["goal_bonus"],terms["goal_bonus_threshold"],
         terms["clean_sheet_bonus"],terms["clean_sheet_bonus_threshold"],
         terms["contract_extension_option"],game_date,terms["release_clause"],
         player_id,save["id"],save["managed_club_id"]),
    )
    if signing_bonus:
        conn.execute(
            "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
            (signing_bonus, save["managed_club_id"], save["id"]),
        )
    conn.execute(
        """INSERT INTO sm27_contract_events
           (game_state_id,player_id,club_id,action,occurred_on,amount_paid,previous_weekly_wage,
            new_weekly_wage,previous_contract_end,new_contract_end,details)
           VALUES (%s,%s,%s,'renewal',%s,%s,%s,%s,%s,%s,%s)""",
        (save["id"], player_id, save["managed_club_id"], game_date, signing_bonus,
         old_wage, terms["weekly_wage"], old_end, new_end, Jsonb(terms)),
    )
    conn.execute(
        """INSERT INTO sm27_news_items(game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
           VALUES (%s,%s,'club',%s,%s,%s,(SELECT external_id FROM players WHERE id=%s))
           ON CONFLICT (game_state_id,event_key) DO NOTHING""",
        (save["id"], "contract-renewal:" + str(uuid.uuid4()), player["name"] + " подписал новый контракт",
         "Новый срок: до " + new_end.isoformat() + ". Зарплата: $" +
         f"{terms['weekly_wage']:,}".replace(",", " ") +
         " в неделю. Подписной бонус: $" + f"{signing_bonus:,}".replace(",", " ") + ".",
         game_date, player_id),
    )
    return {
        "ok": True, "stage": "accepted", "contract_end": new_end,
        "weekly_wage": terms["weekly_wage"], "annual_wage": terms["weekly_wage"] * 52,
        "signing_bonus": signing_bonus, "release_clause": terms["release_clause"],
        "message": "Новый контракт подписан. Подписной бонус выплачен.",
    }


@app.put("/api/players/{player_id}/transfer-list")
def update_player_transfer_listing(player_id: str, body: TransferListingIn, manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save = require_save(conn, str(manager["id"]))
    game_date = save["game_date"].date() if isinstance(save["game_date"], datetime) else save["game_date"]
    player = conn.execute(
        """SELECT id,name,external_id FROM players WHERE id=%s AND game_state_id=%s AND club_id=%s
             AND coalesce(original_data->>'roster_excluded','false')<>'true' FOR UPDATE""",
        (player_id, save["id"], save["managed_club_id"]),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=404, detail="Игрок не найден в твоём составе")
    listed = bool(body.listed)
    conn.execute(
        """UPDATE players SET transfer_listed=%s,transfer_list_min_fee=NULL,
               transfer_listed_at=CASE WHEN %s THEN %s ELSE NULL END,updated_at=now()
           WHERE id=%s AND game_state_id=%s AND club_id=%s""",
        (listed, listed, game_date, player_id, save["id"], save["managed_club_id"]),
    )
    conn.execute(
        """INSERT INTO sm27_contract_events(game_state_id,player_id,club_id,action,occurred_on,details)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (save["id"], player_id, save["managed_club_id"], "listed" if listed else "unlisted",
         game_date, Jsonb({"minimum_fee": None})),
    )
    headline = player["name"] + (" выставлен на трансфер" if listed else " снят с трансфера")
    body_text = (
        "Клуб объявил о готовности рассмотреть предложения. Фиксированная цена не установлена."
        if listed else "Клуб снял футболиста с трансферного списка."
    )
    conn.execute(
        """INSERT INTO sm27_news_items(game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
           VALUES (%s,%s,'transfer',%s,%s,%s,%s)
           ON CONFLICT (game_state_id,event_key) DO NOTHING""",
        (save["id"], "transfer-list:" + str(uuid.uuid4()), headline, body_text, game_date, player["external_id"]),
    )
    return {
        "ok": True, "listed": listed, "minimum_fee": None,
        "message": "Клуб объявил о готовности продать игрока" if listed else "Игрок снят с трансфера",
    }


def ensure_player_can_leave_club(
    conn: Connection, game_state_id: str, club_id: str, player_id: str,
    incoming_player_position: str | None = None,
) -> None:
    """Keep 16 active squad places and one goalkeeper after pending departures."""
    player = conn.execute(
        """SELECT position FROM players
           WHERE id=%s AND game_state_id=%s AND club_id=%s
             AND coalesce(original_data->>'roster_excluded','false')<>'true'
           FOR UPDATE""",
        (player_id, game_state_id, club_id),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=409, detail="Игрок больше не принадлежит этому клубу")
    counts = conn.execute(
        """SELECT count(*)::int AS squad_size,
                  count(*) FILTER (WHERE p.position='GK')::int AS goalkeeper_count,
                  count(*) FILTER (WHERE EXISTS (
                      SELECT 1 FROM sm27_transfer_deals d
                      WHERE d.game_state_id=p.game_state_id AND d.player_source_id=p.external_id
                        AND d.selling_club_id=p.club_id AND d.stage='pending_arrival'
                  ))::int AS pending_departures,
                  count(*) FILTER (WHERE p.position='GK' AND EXISTS (
                      SELECT 1 FROM sm27_transfer_deals d
                      WHERE d.game_state_id=p.game_state_id AND d.player_source_id=p.external_id
                        AND d.selling_club_id=p.club_id AND d.stage='pending_arrival'
                  ))::int AS pending_goalkeeper_departures
           FROM players p
           WHERE p.game_state_id=%s AND p.club_id=%s
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'""",
        (game_state_id, club_id),
    ).fetchone()
    incoming_count = 1 if incoming_player_position else 0
    remaining = (
        int(counts["squad_size"] or 0)-int(counts["pending_departures"] or 0)-1
        +incoming_count
    )
    remaining_gk = (
        int(counts["goalkeeper_count"] or 0)
        -int(counts["pending_goalkeeper_departures"] or 0)
        -(1 if player["position"] == "GK" else 0)
        +(1 if str(incoming_player_position or "").upper()=="GK" else 0)
    )
    if remaining < 16:
        raise HTTPException(
            status_code=409,
            detail="Нельзя отпустить игрока: после согласованных уходов в клубе должно остаться минимум 16 футболистов.",
        )
    if remaining_gk < 1:
        raise HTTPException(
            status_code=409,
            detail="Нельзя отпустить последнего вратаря. В клубе должен остаться хотя бы один GK.",
        )


@app.post("/api/players/{player_id}/terminate-contract")
def terminate_player_contract(player_id: str, manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save=require_save(conn,str(manager["id"]))
    game_date=save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"]
    player=conn.execute(
        """SELECT p.id,p.name,p.external_id,p.weekly_wage,p.contract_end,p.loan_parent_club_id,
                  c.name AS club_name,c.budget AS club_budget FROM players p JOIN clubs c ON c.id=p.club_id AND c.game_state_id=p.game_state_id
           WHERE p.id=%s AND p.game_state_id=%s AND p.club_id=%s
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
           FOR UPDATE OF p,c""",
        (player_id,save["id"],save["managed_club_id"]),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=404,detail="Игрок не найден в твоём составе")
    if player.get("loan_parent_club_id"):
        raise HTTPException(status_code=409,detail="Игрок находится в аренде: расторгнуть контракт нельзя")
    ensure_player_can_leave_club(conn,str(save["id"]),str(save["managed_club_id"]),str(player_id))
    old_wage=int(player["weekly_wage"] or 0)
    old_end=player.get("contract_end")
    payout=remaining_contract_salary(old_wage,old_end,game_date)
    club_budget=conn.execute("SELECT budget FROM clubs WHERE id=%s AND game_state_id=%s FOR UPDATE",(save["managed_club_id"],save["id"])).fetchone()
    if int(club_budget["budget"] or 0)<payout:
        available=int(club_budget["budget"] or 0)
        raise HTTPException(
            status_code=409,
            detail=("Недостаточно средств для расторжения: нужно "
                    +format_eur_compact(payout)+", доступно "+format_eur_compact(available)
                    +", не хватает "+format_eur_compact(payout-available)+"."),
        )
    conn.execute("UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
                 (payout,save["managed_club_id"],save["id"]))
    conn.execute(
        """UPDATE players SET club_id=NULL,weekly_wage=0,contract_end=%s,
               contract_signing_bonus=0,appearance_bonus=0,goal_bonus=0,
               transfer_listed=false,transfer_list_min_fee=NULL,transfer_listed_at=NULL,updated_at=now()
           WHERE id=%s AND game_state_id=%s AND club_id=%s""",
        (game_date-timedelta(days=1),player_id,save["id"],save["managed_club_id"]),
    )
    conn.execute("UPDATE transfer_offers SET status='withdrawn' WHERE game_state_id=%s AND player_id=%s AND status='pending'",
                 (save["id"],player_id))
    conn.execute(
        """UPDATE tactics SET starting_xi=array_remove(starting_xi,%s::uuid),bench=array_remove(bench,%s::uuid),
               updated_at=now() WHERE game_state_id=%s AND club_id=%s""",
        (player_id,player_id,save["id"],save["managed_club_id"]),
    )
    conn.execute(
        """INSERT INTO sm27_contract_events
           (game_state_id,player_id,club_id,action,occurred_on,amount_paid,previous_weekly_wage,previous_contract_end,details)
           VALUES (%s,%s,%s,'terminated',%s,%s,%s,%s,%s)""",
        (save["id"],player_id,save["managed_club_id"],game_date,payout,old_wage,old_end,
         Jsonb({"remaining_salary_compensation":payout})),
    )
    conn.execute(
        """INSERT INTO sm27_news_items(game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
           VALUES (%s,%s,'club',%s,%s,%s,%s) ON CONFLICT (game_state_id,event_key) DO NOTHING""",
        (save["id"],"contract-termination:"+str(uuid.uuid4()),"Контракт с "+player["name"]+" расторгнут",
         player["club_name"]+" выплатил футболисту $"+f"{payout:,}".replace(","," ")+
         " компенсации за оставшуюся часть контракта. Игрок стал свободным агентом.",game_date,player["external_id"]),
    )
    return {"ok":True,"compensation":payout,
            "message":"Контракт расторгнут. Выплачено $"+f"{payout:,}".replace(","," ")+". Игрок стал свободным агентом."}


@app.put("/api/players/{player_id}/individual-training")
def set_individual_training(
    player_id: str,
    body: IndividualTrainingIn,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    player = conn.execute(
        """SELECT id,position,training_focus,training_progress
           FROM players WHERE id=%s AND game_state_id=%s AND club_id=%s
             AND coalesce(original_data->>'roster_excluded','false')<>'true'
           FOR UPDATE""",
        (player_id, save["id"], save["managed_club_id"]),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=404, detail="Игрок не найден в твоём составе")
    focus = body.focus
    if focus == "none":
        conn.execute(
            """UPDATE players SET training_focus=NULL,training_progress=0,training_last_date=NULL,updated_at=now()
               WHERE id=%s AND game_state_id=%s""",
            (player_id, save["id"]),
        )
        return {"ok": True, "focus": None, "progress": 0, "message": "Индивидуальная тренировка остановлена"}
    is_keeper = str(player["position"] or "").upper() == "GK"
    valid_focus = (
        {"diving", "handling", "kicking", "reflexes", "positioning"}
        if is_keeper else {"pace", "shooting", "passing", "dribbling", "defending", "physical"}
    )
    if focus not in valid_focus:
        raise HTTPException(status_code=422, detail="Эта характеристика не подходит для тренировки выбранной позиции")
    progress = int(player.get("training_progress") or 0) if player.get("training_focus") == focus else 0
    conn.execute(
        """UPDATE players SET training_focus=%s,training_progress=%s,training_last_date=%s,updated_at=now()
           WHERE id=%s AND game_state_id=%s AND club_id=%s""",
        (focus, progress, save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"],
         player_id, save["id"], save["managed_club_id"]),
    )
    return {"ok": True, "focus": focus, "progress": progress, "message": "Индивидуальная тренировка назначена"}


@app.post("/api/players/{player_id}/position-training")
def start_position_training(
    player_id: str,
    body: PositionTrainingIn,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    player = conn.execute(
        """SELECT id,position,secondary_positions,position_training_target
           FROM players WHERE id=%s AND game_state_id=%s AND club_id=%s
             AND COALESCE(original_data->>'roster_excluded','false') <> 'true'""",
        (player_id, save["id"], save["managed_club_id"]),
    ).fetchone()
    if not player:
        raise HTTPException(status_code=404, detail="Игрок не найден в вашем составе")
    target = body.position.strip().upper()
    if target not in SECONDARY_POSITIONS.get(player["position"], ()):
        raise HTTPException(status_code=422, detail="Эту позицию нельзя прокачать для выбранной основной позиции")
    if target in list(player["secondary_positions"] or []):
        raise HTTPException(status_code=409, detail="Эта дополнительная позиция уже освоена")
    if player["position_training_target"]:
        raise HTTPException(status_code=409, detail="Игрок уже прокачивает другую позицию")
    conn.execute(
        """UPDATE players
           SET position_training_target=%s,position_training_progress=0,updated_at=now()
           WHERE id=%s""",
        (target, player_id),
    )
    return {"ok": True, "position": target, "progress": 0}


@app.get("/api/tactics")
def get_tactics(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save = require_save(conn, str(manager["id"]))
    tactic = conn.execute(
        "SELECT formation,mentality,style,starting_xi,bench FROM tactics WHERE game_state_id=%s AND club_id=%s",
        (save["id"], save["managed_club_id"]),
    ).fetchone()
    if tactic:
        return serialise(dict(tactic))
    squad = conn.execute(
        """SELECT id,position,secondary_positions,
                  GREATEST(40,LEAST(100,overall
                    + GREATEST(-2,LEAST(2,ROUND((coalesce(form,50)-50)*0.04)::int))
                    + GREATEST(-4,LEAST(2,ROUND((coalesce(morale,70)-70)*0.06)::int))
                    + GREATEST(-3,LEAST(0,ROUND((coalesce(sharpness,85)-85)*0.02-coalesce(fatigue,0)*0.015)::int))
                  )) AS overall
           FROM players WHERE game_state_id=%s AND club_id=%s
              AND COALESCE(original_data->>'roster_excluded','false') <> 'true'
            ORDER BY overall DESC""",
        (save["id"], save["managed_club_id"]),
    ).fetchall()
    starters, bench, roles = best_lineup([dict(row) for row in squad], "4-3-3")
    return {
        "formation": "4-3-3", "mentality": "balanced",
        "style": {"build_up": "balanced", "chance_creation": "balanced", "defensive_approach": "balanced",
                  "width": 50, "depth": 55, "pressing": "on_mistake", "focus": "balanced",
                  "slot_roles": roles},
        "starting_xi": starters, "bench": bench,
    }


@app.put("/api/tactics")
def update_tactics(body: TacticIn, manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    save = require_save(conn, str(manager["id"]))
    valid_ids = {
        str(row["id"]) for row in conn.execute(
            "SELECT id FROM players WHERE game_state_id=%s AND club_id=%s AND COALESCE(original_data->>'roster_excluded','false') <> 'true'", (save["id"], save["managed_club_id"])
        ).fetchall()
    }
    if len(body.starting_xi) != 11:
        raise HTTPException(status_code=422, detail="В стартовом составе должно быть ровно 11 игроков")
    if not 5 <= len(body.bench) <= 9:
        raise HTTPException(status_code=422, detail="В запасе должно быть от 5 до 9 игроков")
    combined = body.starting_xi + body.bench
    if len(set(combined)) != len(combined):
        raise HTTPException(status_code=422, detail="Один игрок не может одновременно находиться в стартовом составе и запасе")
    if any(player_id not in valid_ids for player_id in combined):
        raise HTTPException(status_code=422, detail="В тактике можно выбрать только игроков своего клуба")
    set_piece_roles = body.style.get("set_piece_roles") or {}
    if not isinstance(set_piece_roles, dict):
        raise HTTPException(status_code=422, detail="Роли стандартов заданы некорректно")
    if any(str(player_id) not in body.starting_xi for player_id in set_piece_roles.values() if player_id):
        raise HTTPException(status_code=422, detail="Исполнители стандартов должны входить в стартовый состав")
    conn.execute(
        """INSERT INTO tactics (game_state_id,club_id,formation,mentality,style,starting_xi,bench)
           VALUES (%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (game_state_id,club_id) DO UPDATE SET formation=EXCLUDED.formation,
             mentality=EXCLUDED.mentality,style=EXCLUDED.style,starting_xi=EXCLUDED.starting_xi,
             bench=EXCLUDED.bench,updated_at=now()""",
        (save["id"], save["managed_club_id"], body.formation, body.mentality, Jsonb(body.style),
         [uuid.UUID(player_id) for player_id in body.starting_xi], [uuid.UUID(player_id) for player_id in body.bench]),
    )
    return {"ok": True}


@app.get("/api/fixtures")
def fixtures(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep), limit: int = 400) -> list:
    save = require_save(conn, str(manager["id"]))
    limit = max(1, min(limit, 400))
    managed_club_id = save["managed_club_id"]
    rows = conn.execute(
        """SELECT f.id,f.match_date,f.matchday,f.stage,f.status,f.home_score,f.away_score,
                  h.name AS home_name,a.name AS away_name,h.logo_url AS home_logo,a.logo_url AS away_logo,
                  f.tournament_id,t.logo_url AS tournament_logo,coalesce(t.name,%s) AS tournament_name,
                  CASE WHEN f.stage IS NOT NULL AND btrim(f.stage)<>'' THEN f.stage
                       WHEN f.matchday IS NOT NULL THEN 'ТУР '||f.matchday::text
                       ELSE 'МАТЧ' END AS stage_label,
                  (f.home_club_id=%s) AS is_home,
                  CASE WHEN f.home_club_id=%s THEN a.name ELSE h.name END AS opponent_name,
                  CASE WHEN f.home_club_id=%s THEN a.logo_url ELSE h.logo_url END AS opponent_logo,
                  goal_events.home_scorers,goal_events.away_scorers,
                  CASE WHEN f.status<>'completed' THEN NULL
                       WHEN f.home_score=f.away_score THEN 'draw'
                       WHEN (f.home_club_id=%s AND f.home_score>f.away_score)
                         OR (f.away_club_id=%s AND f.away_score>f.home_score) THEN 'win'
                       ELSE 'loss' END AS result
           FROM fixtures f
           JOIN clubs h ON h.id=f.home_club_id
           JOIN clubs a ON a.id=f.away_club_id
           LEFT JOIN tournaments t ON t.id=f.tournament_id
           LEFT JOIN LATERAL (
               SELECT
                   coalesce(json_agg(json_build_object('name',p.name,'assist_name',assister.name)
                       ORDER BY e.minute,e.added_time,e.id)
                       FILTER (WHERE e.club_id=f.home_club_id),'[]'::json) AS home_scorers,
                   coalesce(json_agg(json_build_object('name',p.name,'assist_name',assister.name)
                       ORDER BY e.minute,e.added_time,e.id)
                       FILTER (WHERE e.club_id=f.away_club_id),'[]'::json) AS away_scorers
               FROM match_events e
               JOIN players p ON p.id=e.player_id
               LEFT JOIN players assister ON assister.id=e.assist_player_id
               WHERE e.fixture_id=f.id AND e.event_type IN ('goal','penalty_goal','own_goal')
           ) goal_events ON true
           WHERE f.game_state_id=%s AND (f.home_club_id=%s OR f.away_club_id=%s)
           ORDER BY f.match_date ASC LIMIT %s""",
        (save["league"], managed_club_id, managed_club_id, managed_club_id,
         managed_club_id, managed_club_id, save["id"], managed_club_id, managed_club_id, limit),
    ).fetchall()
    return serialise([dict(row) for row in rows])


def update_table(conn: Connection, fixture: dict) -> None:
    home_score, away_score = fixture["home_score"], fixture["away_score"]
    for club_id, scored, conceded in [
        (fixture["home_club_id"], home_score, away_score),
        (fixture["away_club_id"], away_score, home_score),
    ]:
        won = int(scored > conceded)
        drawn = int(scored == conceded)
        lost = int(scored < conceded)
        points = won * 3 + drawn
        conn.execute(
            """UPDATE club_tournaments SET played=played+1,won=won+%s,drawn=drawn+%s,lost=lost+%s,
                       goals_for=goals_for+%s,goals_against=goals_against+%s
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND club_id=%s""",
            (won, drawn, lost, scored, conceded, fixture["game_state_id"],fixture["tournament_id"],fixture["season"],club_id),
        )
        conn.execute(
            "UPDATE club_tournaments SET points=points+%s WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND club_id=%s",
            (points, fixture["game_state_id"],fixture["tournament_id"],fixture["season"],club_id),
        )



def update_matchday_tables(conn: Connection, fixtures: list[dict]) -> None:
    """Rebuild affected league tables from completed fixtures, including clubs with zero appearances."""
    affected = sorted({
        (str(fixture["game_state_id"]), str(fixture["tournament_id"]), str(fixture["season"]))
        for fixture in fixtures
        if fixture.get("tournament_id")
        and str(fixture.get("tournament_type") or "") == "league"
        and (
            dict(fixture.get("tournament_format") or {}).get("competition_format") != "uefa_swiss"
            or str(fixture.get("stage") or "") == "League phase"
        )
    })
    if not affected:
        return
    placeholders = ", ".join(["(%s::uuid,%s::uuid,%s)"] * len(affected))
    params = [value for row in affected for value in row]
    conn.execute(
        """WITH affected_comp(game_state_id,tournament_id,season) AS (
               VALUES """ + placeholders + """
           ),
           affected AS (
               SELECT ct.game_state_id,ct.tournament_id,ct.season,ct.club_id
               FROM club_tournaments ct
               JOIN affected_comp ac
                 ON ac.game_state_id=ct.game_state_id
                AND ac.tournament_id=ct.tournament_id
                AND ac.season=ct.season
           ),
           sides AS (
               SELECT f.game_state_id,f.tournament_id,f.season,
                      f.home_club_id AS club_id,f.home_score AS scored,f.away_score AS conceded
               FROM fixtures f JOIN affected_comp ac
                 ON ac.game_state_id=f.game_state_id
                AND ac.tournament_id=f.tournament_id AND ac.season=f.season
               WHERE f.status='completed'
               UNION ALL
               SELECT f.game_state_id,f.tournament_id,f.season,
                      f.away_club_id AS club_id,f.away_score AS scored,f.home_score AS conceded
               FROM fixtures f JOIN affected_comp ac
                 ON ac.game_state_id=f.game_state_id
                AND ac.tournament_id=f.tournament_id AND ac.season=f.season
               WHERE f.status='completed'
           ),
           stats AS (
               SELECT game_state_id,tournament_id,season,club_id,
                      count(*)::int AS played,
                      count(*) FILTER (WHERE scored>conceded)::int AS won,
                      count(*) FILTER (WHERE scored=conceded)::int AS drawn,
                      count(*) FILTER (WHERE scored<conceded)::int AS lost,
                      coalesce(sum(scored),0)::int AS goals_for,
                      coalesce(sum(conceded),0)::int AS goals_against
               FROM sides
               GROUP BY game_state_id,tournament_id,season,club_id
           )
           UPDATE club_tournaments ct
           SET played=coalesce(stats.played,0),
               won=coalesce(stats.won,0),
               drawn=coalesce(stats.drawn,0),
               lost=coalesce(stats.lost,0),
               goals_for=coalesce(stats.goals_for,0),
               goals_against=coalesce(stats.goals_against,0),
               points=coalesce(stats.won,0)*3+coalesce(stats.drawn,0)
           FROM affected a
           LEFT JOIN stats
             ON stats.game_state_id=a.game_state_id
            AND stats.tournament_id=a.tournament_id
            AND stats.season=a.season
            AND stats.club_id=a.club_id
           WHERE ct.game_state_id=a.game_state_id
             AND ct.tournament_id=a.tournament_id
             AND ct.season=a.season
             AND ct.club_id=a.club_id""",
        params,
    )



def update_player_conditions_for_matchday(
    conn: Connection, game_state_id: str, fixture_ids: list[uuid.UUID], club_ids: list[str],
) -> None:
    """Apply player condition with gradual recovery and small positive team-result feedback."""
    if not fixture_ids or not club_ids:
        return
    conn.execute(
        """WITH club_games AS (
               SELECT club_id,count(*)::int AS games,
                      count(*) FILTER (WHERE points=3)::int AS wins
               FROM (
                   SELECT home_club_id AS club_id,id AS fixture_id,
                          CASE WHEN home_score>away_score THEN 3
                               WHEN home_score=away_score THEN 1 ELSE 0 END AS points
                   FROM fixtures
                   WHERE game_state_id=%s AND id=ANY(%s)
                   UNION ALL
                   SELECT away_club_id AS club_id,id AS fixture_id,
                          CASE WHEN away_score>home_score THEN 3
                               WHEN away_score=home_score THEN 1 ELSE 0 END AS points
                   FROM fixtures
                   WHERE game_state_id=%s AND id=ANY(%s)
               ) games_by_club
               GROUP BY club_id
           ),
           player_matches AS (
               SELECT s.player_id,s.club_id,
                      count(*) FILTER (WHERE s.minutes_played>0)::int AS appearances,
                      count(*) FILTER (WHERE s.minutes_played>=60)::int AS long_apps,
                      count(*) FILTER (WHERE s.minutes_played>=30 AND s.minutes_played<60)::int AS medium_apps,
                      count(*) FILTER (WHERE s.minutes_played>0 AND s.minutes_played<30)::int AS short_apps,
                      sum(CASE WHEN s.minutes_played>=60 THEN CASE
                           WHEN s.rating>=8.0 THEN 4 WHEN s.rating>=7.4 THEN 3
                           WHEN s.rating>=6.8 THEN 1 WHEN s.rating<6.0 THEN -2 ELSE 0 END
                           WHEN s.minutes_played>=30 THEN CASE
                           WHEN s.rating>=7.4 THEN 1 WHEN s.rating>=6.8 THEN 1
                           WHEN s.rating<6.0 THEN -1 ELSE 0 END
                           ELSE -1 END)::int AS form_delta,
                      sum(CASE WHEN s.minutes_played>=60 THEN CASE
                           WHEN s.rating>=8.0 THEN 2 WHEN s.rating>=7.2 THEN 1
                           WHEN s.rating<=5.8 THEN -2 WHEN s.rating<=6.3 THEN -1 ELSE 0 END
                           WHEN s.minutes_played>=30 THEN CASE
                           WHEN s.rating>=7.2 THEN 1 WHEN s.rating<=6.3 THEN -1 ELSE 0 END
                           WHEN s.minutes_played>0 THEN -1 ELSE -2 END)::int AS morale_delta
               FROM fixture_player_stats s
               WHERE s.game_state_id=%s AND s.fixture_id=ANY(%s)
               GROUP BY s.player_id,s.club_id
           ),
           participation AS (
               SELECT p.id,coalesce(cg.games,0)::int AS games,
                      coalesce(cg.wins,0)::int AS wins,
                      coalesce(pm.appearances,0)::int AS appearances,
                      coalesce(pm.long_apps,0)::int AS long_apps,
                      coalesce(pm.medium_apps,0)::int AS medium_apps,
                      coalesce(pm.short_apps,0)::int AS short_apps,
                      coalesce(pm.form_delta,0)::int+coalesce(cg.wins,0)::int AS form_delta,
                      coalesce(pm.morale_delta,0)::int
                        -(cg.games-coalesce(pm.appearances,0))
                        +coalesce(cg.wins,0)::int AS morale_delta
               FROM players p
               JOIN club_games cg ON cg.club_id=p.club_id
               LEFT JOIN player_matches pm ON pm.player_id=p.id AND pm.club_id=p.club_id
               WHERE p.game_state_id=%s
                 AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
           )
           UPDATE players p SET
             fatigue=GREATEST(0,LEAST(100,p.fatigue
                + participation.long_apps*2-participation.medium_apps*2
                - participation.short_apps*5
                -(participation.games-participation.appearances)*8
                - participation.games)),
             sharpness=GREATEST(0,LEAST(100,p.sharpness
                + participation.long_apps-(participation.games-participation.appearances))),
             form=GREATEST(0,LEAST(100,p.form+participation.form_delta)),
             morale=GREATEST(0,LEAST(100,p.morale+participation.morale_delta)),
             updated_at=now()
           FROM participation
           WHERE p.id=participation.id""",
        (
            game_state_id,fixture_ids,game_state_id,fixture_ids,
            game_state_id,fixture_ids,game_state_id,
        ),
    )



def update_player_condition(
    conn: Connection, game_state_id: str, club_id: str, fixture_id: str, _result: str
) -> None:
    """Update condition from each player's individual rating and minutes, never team result."""
    conn.execute(
        """WITH played AS (
               SELECT player_id,
                      max(minutes_played)::int AS minutes_played,
                      avg(rating)::float AS average_rating
               FROM fixture_player_stats
               WHERE fixture_id=%s
               GROUP BY player_id
           )
           UPDATE players p SET
             fatigue=CASE
               WHEN coalesce(participation.minutes_played,0)>=60 THEN LEAST(100,p.fatigue+1)
               WHEN coalesce(participation.minutes_played,0)>=30 THEN GREATEST(0,p.fatigue-2)
               WHEN coalesce(participation.minutes_played,0)>0 THEN GREATEST(0,p.fatigue-5)
               ELSE GREATEST(0,p.fatigue-8) END,
             sharpness=CASE
               WHEN coalesce(participation.minutes_played,0)>=60 THEN LEAST(100,p.sharpness+1)
               WHEN coalesce(participation.minutes_played,0)>=30 THEN p.sharpness
               WHEN coalesce(participation.minutes_played,0)>0 THEN p.sharpness
               ELSE GREATEST(0,p.sharpness-1) END,
             form=CASE
               WHEN coalesce(participation.minutes_played,0)>=60 THEN GREATEST(0,LEAST(100,p.form+CASE
                    WHEN participation.average_rating>=8.0 THEN 4
                    WHEN participation.average_rating>=7.4 THEN 3
                    WHEN participation.average_rating>=6.8 THEN 1
                    WHEN participation.average_rating<6.0 THEN -2
                    ELSE 0 END))
               WHEN coalesce(participation.minutes_played,0)>=30 THEN GREATEST(0,LEAST(100,p.form+CASE
                    WHEN participation.average_rating>=8.0 THEN 2
                    WHEN participation.average_rating>=7.4 THEN 1
                    WHEN participation.average_rating>=6.8 THEN 1
                    WHEN participation.average_rating<6.0 THEN -1
                    ELSE 0 END))
               ELSE p.form END,
             morale=CASE
               WHEN coalesce(participation.minutes_played,0)>=60 THEN GREATEST(0,LEAST(100,p.morale+CASE
                    WHEN participation.average_rating>=8.0 THEN 2
                    WHEN participation.average_rating>=7.2 THEN 1
                    WHEN participation.average_rating<=5.8 THEN -2
                    WHEN participation.average_rating<=6.3 THEN -1
                    ELSE 0 END))
               WHEN coalesce(participation.minutes_played,0)>=30 THEN GREATEST(0,LEAST(100,p.morale+CASE
                    WHEN participation.average_rating>=8.0 THEN 1
                    WHEN participation.average_rating>=7.2 THEN 1
                    WHEN participation.average_rating<=5.8 THEN -1
                    WHEN participation.average_rating<=6.3 THEN -1
                    ELSE 0 END))
               WHEN coalesce(participation.minutes_played,0)>0 THEN GREATEST(0,p.morale-1)
               ELSE GREATEST(0,p.morale-1) END,
             updated_at=now()
           FROM (
             SELECT p2.id,
                    coalesce(played.minutes_played,0) AS minutes_played,
                    coalesce(played.average_rating,6.5) AS average_rating
             FROM players p2
             LEFT JOIN played ON played.player_id=p2.id
             WHERE p2.game_state_id=%s AND p2.club_id=%s
               AND COALESCE(p2.original_data->>'roster_excluded','false') <> 'true'
           ) participation
           WHERE p.id=participation.id""",
        (fixture_id, game_state_id, club_id),
    )


def _training_focus_attributes(position: str, focus: str) -> tuple[str, str] | None:
    """Return two position-relevant attributes improved by one weekly session."""
    position = str(position or "CM").upper()
    field_focus = {
        "pace": ("PAC", "PHY"),
        "shooting": ("SHO", "DRI"),
        "passing": ("PAS", "DRI"),
        "dribbling": ("DRI", "PAC"),
        "defending": ("DEF", "PHY"),
        "physical": ("PHY", "PAC"),
    }
    keeper_focus = {
        "diving": ("DIV", "REF"),
        "handling": ("HAN", "POS"),
        "kicking": ("KIC", "HAN"),
        "reflexes": ("REF", "DIV"),
        "positioning": ("POS", "HAN"),
    }
    return (keeper_focus if position == "GK" else field_focus).get(str(focus or ""))


def _training_position_choices(position: str) -> tuple[str, ...]:
    choices = {
        "GK": (),
        "RB": ("LB", "RWB"), "LB": ("RB", "LWB"), "CB": ("CDM",),
        "RWB": ("RB", "RM"), "LWB": ("LB", "LM"), "CDM": ("CM", "CB"),
        "CM": ("CDM", "CAM"), "CAM": ("CM", "CF"), "RM": ("RW", "CM"),
        "LM": ("LW", "CM"), "RW": ("RM", "ST"), "LW": ("LM", "ST"),
        "ST": ("CF", "LW"), "CF": ("ST", "CAM"),
    }
    return choices.get(str(position or "CM").upper(), ())


def advance_individual_training(
    conn: Connection, game_state_id: str, club_id: str | None, training_date: date,
    managed_club_id: str | None = None,
) -> int:
    """Advance all individual training in a single batched write, including AI squads."""
    rows = conn.execute(
        """SELECT id,club_id,external_id,position,secondary_positions,overall,potential,age,
                  attributes,market_value,original_data,training_focus,training_progress,
                  training_last_date
           FROM players p
           WHERE p.game_state_id=%s AND (%s::uuid IS NULL OR p.club_id=%s)
             AND (
                 (
                     p.training_focus IS NOT NULL
                     AND (p.training_last_date IS NULL
                          OR p.training_last_date<=%s::date-interval '28 days')
                 )
                 OR (
                     p.club_id IS NOT NULL AND %s::uuid IS NOT NULL
                     AND p.club_id<>%s::uuid AND p.training_focus IS NULL
                 )
             )
             AND (
                 %s::uuid IS NULL
                 OR p.club_id=%s::uuid
                 OR EXISTS (
                     SELECT 1 FROM fixtures f
                     WHERE f.game_state_id=p.game_state_id AND f.status='completed'
                       AND (f.home_club_id=p.club_id OR f.away_club_id=p.club_id)
                       AND f.match_date::date>coalesce(
                           p.training_last_date,%s::date-interval '7 days'
                       )
                       AND f.match_date::date<=%s::date
                 )
             )
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
           ORDER BY p.club_id,p.id""",
        (
            game_state_id,club_id,club_id,training_date,managed_club_id,managed_club_id,
            managed_club_id,managed_club_id,training_date,training_date,
        ),
    ).fetchall()
    updates: list[tuple] = []
    field_focuses = ("pace","shooting","passing","dribbling","defending","physical")
    keeper_focuses = ("diving","handling","kicking","reflexes","positioning")

    for raw in rows:
        player = dict(raw)
        player_id = str(player["id"])
        position = str(player.get("position") or "CM").upper()
        last_date = player.get("training_last_date")
        if isinstance(last_date, datetime):
            last_date = last_date.date()
        focus = str(player.get("training_focus") or "")
        is_ai_player = bool(
            managed_club_id and player.get("club_id")
            and str(player.get("club_id")) != str(managed_club_id)
        )
        if not focus and is_ai_player:
            choices = keeper_focuses if position == "GK" else (
                ("defending","physical","pace","passing")
                if position in {"CB","LB","RB","LWB","RWB"}
                else ("shooting","dribbling","pace","physical")
                if position in {"ST","CF","LW","RW"}
                else ("passing","dribbling","physical","defending","shooting")
            )
            seed = int(hashlib.sha256(
                f"{game_state_id}:{player.get('external_id') or player_id}:ai-training".encode("utf-8")
            ).hexdigest()[:8],16)
            focus = choices[seed % len(choices)]
        codes = _training_focus_attributes(position,focus)
        if not codes:
            continue

        attributes = dict(player.get("attributes") or {})
        secondary_positions = list(player.get("secondary_positions") or [])
        original_data = dict(player.get("original_data") or {})
        overall = max(40,min(99,int(player.get("overall") or 50)))
        potential = max(overall,min(99,int(player.get("potential") or overall)))
        market_value = max(0,int(player.get("market_value") or 0))
        progress = max(0,int(player.get("training_progress") or 0))
        training_ovr_bonus = max(0,int(original_data.get("sm27_training_ovr_bonus") or 0))

        if last_date is None:
            # Assigning a focus starts the clock; it never grants an immediate free session.
            if is_ai_player:
                original_data["sm27_ai_training"] = {
                    "focus":focus,"assigned_on":training_date.isoformat(),
                }
            updates.append((
                focus,Jsonb(attributes),overall,market_value,secondary_positions,
                progress,training_date,Jsonb(original_data),player["id"],game_state_id,
            ))
            continue

        sessions = max(0,(training_date-last_date).days//28)
        if sessions <= 0:
            continue

        old_attributes = dict(attributes)
        added_positions: list[str] = []
        first_session_date = last_date + timedelta(days=28)
        for session_index in range(sessions):
            session_date = first_session_date + timedelta(days=28*session_index)
            seed_text = f"{game_state_id}:{player_id}:{focus}:{session_date.isoformat()}"
            digest = hashlib.sha256(seed_text.encode("utf-8")).hexdigest()
            rng = random.Random(int(digest[:16],16))

            # A monthly session gives one focused point; the secondary skill
            # improves only once every three sessions.
            primary, secondary = codes
            attributes[primary] = min(99,int(attributes.get(primary) or overall)+1)
            if session_index % 3 == 2:
                attributes[secondary] = min(99,int(attributes.get(secondary) or overall)+1)

            # Hidden OVR bonuses are rare so training cannot inflate whole squads.
            if rng.random() < 0.06:
                training_ovr_bonus = min(99-overall,training_ovr_bonus+1)

            available_positions = [
                candidate for candidate in _training_position_choices(position)
                if candidate not in secondary_positions and candidate not in added_positions
            ]
            if available_positions and rng.random() < 0.005:
                learned = available_positions[rng.randrange(len(available_positions))]
                secondary_positions.append(learned)
                added_positions.append(learned)

            progress = (progress+8) % 100

        new_overall = min(99,overall+training_ovr_bonus-
            max(0,int(original_data.get("sm27_training_ovr_bonus") or 0)))
        # Attribute growth can itself change the position-weighted OVR.
        attribute_overall = overall_from_attribute_delta(
            position,overall,old_attributes,attributes
        )
        new_overall = max(overall,min(99,attribute_overall + (
            training_ovr_bonus-max(0,int(original_data.get("sm27_training_ovr_bonus") or 0))
        )))
        if market_value > 0:
            old_estimate = estimated_market_value(
                overall,potential,int(player.get("age") or 24),"","",old_attributes
            )
            new_estimate = estimated_market_value(
                new_overall,potential,int(player.get("age") or 24),"","",attributes
            )
            market_value = int(max(10_000,min(200_000_000,round(
                market_value*new_estimate/max(1,old_estimate)
            ))))
        applied_through = last_date + timedelta(days=28*sessions)
        original_data["sm27_training_ovr_bonus"] = training_ovr_bonus
        original_data["sm27_individual_training"] = {
            "focus":focus,"attributes":list(codes),
            "last_session":applied_through.isoformat(),"sessions":sessions,
            "progress":progress,"attributes_before":old_attributes,
            "attributes_after":attributes,"extra_positions":added_positions,
        }
        updates.append((
            focus,Jsonb(attributes),new_overall,market_value,secondary_positions,
            progress,applied_through,Jsonb(original_data),player["id"],game_state_id,
        ))

    if updates:
        _execute_values(
            conn,
            """UPDATE players p
               SET training_focus=v.training_focus,attributes=v.attributes,overall=v.overall,
                   market_value=v.market_value,secondary_positions=v.secondary_positions,
                   training_progress=v.training_progress,training_last_date=v.training_last_date,
                   original_data=v.original_data,updated_at=now()
               FROM (VALUES """,
            """) AS v(training_focus,attributes,overall,market_value,secondary_positions,
                      training_progress,training_last_date,original_data,player_id,game_state_id)
               WHERE p.id=v.player_id::uuid AND p.game_state_id=v.game_state_id::uuid""",
            updates,
            page_size=500,
            casts=("", "::jsonb", "", "", "", "", "", "::jsonb", "", ""),
        )
    return len(updates)


def advance_position_training(conn: Connection, game_state_id: str, club_id: str) -> None:
    conn.execute(
        """UPDATE players
           SET secondary_positions=CASE
                 WHEN position_training_progress+5>=100
                   AND position_training_target IS NOT NULL
                   AND NOT (position_training_target=ANY(secondary_positions))
                 THEN array_append(secondary_positions,position_training_target)
                 ELSE secondary_positions
               END,
               position_training_progress=CASE
                 WHEN position_training_progress+5>=100 THEN 0
                 ELSE LEAST(100,position_training_progress+5)
               END,
               position_training_target=CASE
                 WHEN position_training_progress+5>=100 THEN NULL
                 ELSE position_training_target
               END,
               updated_at=now()
           WHERE game_state_id=%s AND club_id=%s AND position_training_target IS NOT NULL
              AND COALESCE(original_data->>'roster_excluded','false') <> 'true'""",
        (game_state_id,club_id),
    )


def generate_season_awards(
    conn: Connection, game_state_id: str, season: str, award_date: date
) -> list[dict]:
    """Choose and record the individual winners for a completed season."""
    rows = conn.execute(
        """SELECT p.id,p.name,p.position,p.age,p.club_id,c.name AS club_name,
                  coalesce(sum(s.goals),0)::int AS goals,
                  coalesce(sum(s.assists),0)::int AS assists,
                  coalesce(sum(s.saves),0)::int AS saves,
                  count(*) FILTER (WHERE coalesce(s.clean_sheet,false))::int AS clean_sheets,
                  coalesce(sum(s.minutes_played),0)::int AS minutes_played,
                  avg(s.rating)::float AS average_rating
           FROM fixture_player_stats s
           JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id
           JOIN players p ON p.id=s.player_id AND p.game_state_id=s.game_state_id
           LEFT JOIN clubs c ON c.id=p.club_id AND c.game_state_id=p.game_state_id
           WHERE s.game_state_id=%s AND f.season=%s AND f.status='completed'
           GROUP BY p.id,p.name,p.position,p.age,p.club_id,c.name
           HAVING coalesce(sum(s.minutes_played),0)>=450
           ORDER BY p.id""",
        (game_state_id, season),
    ).fetchall()
    players = [dict(row) for row in rows]
    if not players:
        return []
    candidates = [
        ("player_of_season", "Игрок сезона", [p for p in players if int(p["minutes_played"]) >= 900],
         lambda p: float(p.get("average_rating") or 0) + min(0.6, int(p["goals"]) * 0.015 + int(p["assists"]) * 0.01)),
        ("golden_boot", "Лучший бомбардир", players, lambda p: float(p["goals"])),
        ("top_assists", "Лучший ассистент", players, lambda p: float(p["assists"])),
        ("goalkeeper_of_season", "Лучший вратарь", [p for p in players if str(p.get("position") or "").upper() == "GK"],
         lambda p: int(p["clean_sheets"]) * 1.4 + int(p["saves"]) * 0.012 + float(p.get("average_rating") or 0)),
        ("young_player", "Лучший молодой игрок", [p for p in players if int(p.get("age") or 99) <= 21 and int(p["minutes_played"]) >= 900],
         lambda p: float(p.get("average_rating") or 0) + min(0.4, int(p["goals"]) * 0.01 + int(p["assists"]) * 0.008)),
    ]
    winners = []
    for code, title, pool, scorer in candidates:
        if not pool:
            continue
        winner = max(pool, key=lambda p: (scorer(p), int(p["minutes_played"]), str(p["name"])))
        score = float(scorer(winner))
        details = {
            "award_title": title, "name": winner["name"], "club_name": winner.get("club_name"),
            "position": winner["position"], "goals": int(winner["goals"]),
            "assists": int(winner["assists"]), "clean_sheets": int(winner["clean_sheets"]),
            "saves": int(winner["saves"]), "minutes_played": int(winner["minutes_played"]),
            "average_rating": round(float(winner.get("average_rating") or 0), 3),
        }
        conn.execute(
            """INSERT INTO sm27_season_awards
               (game_state_id,season,player_id,club_id,award_code,score,details)
               VALUES (%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (game_state_id,season,award_code) DO NOTHING""",
            (game_state_id, season, winner["id"], winner.get("club_id"), code, score, Jsonb(details)),
        )
        conn.execute(
            """INSERT INTO sm27_news_items(game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
               VALUES (%s,%s,'club',%s,%s,%s,
                       (SELECT external_id FROM players WHERE id=%s))
               ON CONFLICT (game_state_id,event_key) DO NOTHING""",
            (game_state_id, f"season-award:{season}:{code}",
             f"Награда «{title}» — {winner['name']}",
             f"{winner['name']} ({winner.get('club_name') or 'Без клуба'}) получил награду «{title}» сезона {season}.",
             award_date, winner["id"]),
        )
        winners.append({"award_code": code, **details, "score": round(score, 4)})
    return winners


def update_player_season_development(
    conn: Connection, game_state_id: str, season: str
) -> dict[str, int]:
    """Apply one end-of-season OVR/POT update with a protected bench-only decline."""
    rows = conn.execute(
        """WITH season_stats AS (
               SELECT s.player_id,
                      coalesce(sum(s.minutes_played),0)::int AS minutes_played,
                      avg(s.rating)::float AS average_rating
               FROM fixture_player_stats s
               JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id
               WHERE s.game_state_id=%s AND f.season=%s AND f.status='completed'
               GROUP BY s.player_id
           ),
           team_matches AS (
               SELECT club_id,count(*)::int AS team_matches
               FROM (
                   SELECT f.home_club_id AS club_id
                   FROM fixtures f
                   WHERE f.game_state_id=%s AND f.season=%s AND f.status='completed'
                   UNION ALL
                   SELECT f.away_club_id AS club_id
                   FROM fixtures f
                   WHERE f.game_state_id=%s AND f.season=%s AND f.status='completed'
               ) played_clubs
               GROUP BY club_id
           )
           SELECT p.id,p.overall,p.potential,p.age,p.position,p.attributes,p.market_value,
                  p.market_value_source,p.original_data,p.form,p.morale,p.growth_progress,
                  c.league,c.country,
                  coalesce(ss.minutes_played,0)::int AS minutes_played,
                  ss.average_rating,
                  coalesce(tm.team_matches,0)::int AS team_matches
           FROM players p
           JOIN clubs c ON c.id=p.club_id AND c.game_state_id=p.game_state_id
           LEFT JOIN season_stats ss ON ss.player_id=p.id
           LEFT JOIN team_matches tm ON tm.club_id=p.club_id
           WHERE p.game_state_id=%s
             AND COALESCE(p.original_data->>'roster_excluded','false') <> 'true'
           ORDER BY p.id""",
        (game_state_id, season, game_state_id, season, game_state_id, season, game_state_id),
    ).fetchall()

    updates = []
    potential_change_total = 0
    overall_change_total = 0
    for row in rows:
        player = dict(row)
        matches = int(player.get("team_matches") or 0)
        if matches <= 0:
            continue
        original_data = dict(player.get("original_data") or {})
        if original_data.get("sm27_last_progressed_season") == season:
            continue

        age = max(16, min(45, int(player.get("age") or 24)))
        overall = max(40, min(100, int(player.get("overall") or 40)))
        potential = max(40, min(100, int(player.get("potential") or overall)))
        minutes = int(player.get("minutes_played") or 0)
        minutes_ratio = max(0.0, min(1.0, minutes / max(90, matches * 90)))
        average_rating = player.get("average_rating")
        potential_delta = 0

        if average_rating is not None:
            rating = float(average_rating)
            if rating >= 7.30 and minutes_ratio >= 0.45 and age <= 30:
                potential_delta = 1
            elif rating <= 5.95 and minutes_ratio < 0.50 and age <= 34:
                potential_delta = -1
        elif minutes_ratio < 0.10 and age <= 23:
            potential_delta = -1

        luck_seed = hashlib.sha256(f"{game_state_id}:{player['id']}:{season}".encode("utf-8")).hexdigest()
        luck = int(luck_seed[:8], 16) % 100
        if potential_delta > 0 and luck < 8 and age <= 25:
            potential_delta += 1
        elif potential_delta < 0 and luck < 18:
            potential_delta -= 1
        new_potential = int(max(40, min(100, potential + potential_delta)))

        overall_delta, next_growth_progress = calculate_season_development(
            overall=overall,
            potential=new_potential,
            age=age,
            minutes_played=minutes,
            team_matches=matches,
            average_rating=float(average_rating) if average_rating is not None else None,
            form=player.get("form"),
            morale=player.get("morale"),
            growth_progress=player.get("growth_progress"),
        )
        new_overall = max(40, min(100, overall + overall_delta))
        attributes = dict(player.get("attributes") or {})
        new_attributes = develop_attributes_for_season(
            str(player.get("position") or "CM"), attributes, overall_delta, season
        )
        new_age = min(45, age + 1)

        current_value = max(0, int(player.get("market_value") or 0))
        old_model_value = estimated_market_value(
            overall, potential, age, player.get("league") or "",
            player.get("country") or "", attributes,
        )
        new_model_value = estimated_market_value(
            new_overall, new_potential, new_age, player.get("league") or "",
            player.get("country") or "", new_attributes,
        )
        adjusted_value = (
            int(max(10_000, min(200_000_000, round(current_value * new_model_value / max(1, old_model_value)))))
            if current_value > 0 else new_model_value
        )
        value_source = str(player.get("market_value_source") or "SM27 estimate")
        next_value_source = (
            f"{value_source} + SM27 season adjustment"
            if value_source in {"Transfermarkt", "SofaScore"}
            else "SM27 live estimate"
        )
        original_data["sm27_season_development"] = {
            "season": season,
            "overall_before": overall,
            "overall_after": new_overall,
            "overall_delta": overall_delta,
            "potential_before": potential,
            "potential_after": new_potential,
            "minutes_played": minutes,
            "team_matches": matches,
            "average_rating": round(float(average_rating), 2) if average_rating is not None else None,
            "bench_only_decline_cap": 4,
        }
        original_data["sm27_last_progressed_season"] = season
        updates.append((
            new_age, new_potential, new_overall, Jsonb(new_attributes),
            adjusted_value, next_value_source, next_growth_progress,
            Jsonb(original_data), player["id"], game_state_id,
        ))
        potential_change_total += potential_delta
        overall_change_total += overall_delta

    if updates:
        _execute_values(
            conn,
            """UPDATE players p
               SET age=v.age,potential=v.potential,overall=v.overall,attributes=v.attributes,
                   market_value=v.market_value,market_value_source=v.market_value_source,
                   growth_progress=v.growth_progress,original_data=v.original_data,updated_at=now()
               FROM (VALUES """,
            """) AS v(age,potential,overall,attributes,market_value,market_value_source,
                      growth_progress,original_data,player_id,game_state_id)
               WHERE p.id=v.player_id::uuid AND p.game_state_id=v.game_state_id::uuid""",
            updates,
            page_size=500,
            casts=("", "", "", "::jsonb", "", "", "", "::jsonb", "", ""),
        )
    return {
        "players": len(updates),
        "overall_change": overall_change_total,
        "potential_change": potential_change_total,
    }

def _allocate_integer(total: int, weights: list[float]) -> list[int]:
    if not weights:
        return []
    safe = [max(0.05, float(value)) for value in weights]
    weight_sum = sum(safe)
    exact = [max(0, int(total)) * value / weight_sum for value in safe]
    result = [int(value) for value in exact]
    remainder = max(0, int(total)) - sum(result)
    order = sorted(range(len(exact)), key=lambda index: exact[index] - result[index], reverse=True)
    for index in order[:remainder]:
        result[index] += 1
    return result


def _allocate_bounded(total: int, capacities: list[int], weights: list[float], rng: random.Random) -> list[int]:
    result = [0 for _ in capacities]
    remaining = min(max(0, int(total)), sum(max(0, cap) for cap in capacities))
    while remaining:
        candidates = [index for index, cap in enumerate(capacities) if result[index] < max(0, cap)]
        if not candidates:
            break
        chosen = rng.choices(candidates, weights=[max(0.05, weights[index]) for index in candidates], k=1)[0]
        result[chosen] += 1
        remaining -= 1
    return result


def _position_weight(position: str, group: str) -> float:
    position = (position or "CM").upper()
    if group == "shots":
        return 0.15 if position == "GK" else 2.0 if position in {"ST", "CF"} else 1.55 if position in {"LW", "RW", "CAM"} else 0.95 if position in {"CM", "RM", "LM"} else 0.5
    if group == "passes":
        return 0.75 if position == "GK" else 1.35 if position in {"CB", "LB", "RB", "LWB", "RWB"} else 1.5 if position in {"CDM", "CM", "CAM"} else 1.0 if position in {"RM", "LM", "LW", "RW"} else 0.72
    if group == "tackles":
        return 0.5 if position == "GK" else 1.65 if position in {"CB", "LB", "RB", "LWB", "RWB", "CDM"} else 1.0
    if group == "key_passes":
        return 0.1 if position == "GK" else 1.7 if position in {"CAM", "CM", "RM", "LM", "LW", "RW"} else 1.05 if position in {"ST", "CF"} else 0.45
    return 1.0


POSITION_MATCH_ATTRIBUTE_WEIGHTS: dict[str, dict[str, float]] = {
    "GK": {"DIV":0.22,"HAN":0.16,"KIC":0.10,"REF":0.24,"SPE":0.08,"POS":0.20},
    "CB": {"PAC":0.08,"SHO":0.05,"PAS":0.12,"DRI":0.08,"DEF":0.38,"PHY":0.29},
    "RB": {"PAC":0.18,"SHO":0.08,"PAS":0.13,"DRI":0.16,"DEF":0.27,"PHY":0.18},
    "LB": {"PAC":0.18,"SHO":0.08,"PAS":0.13,"DRI":0.16,"DEF":0.27,"PHY":0.18},
    "RWB":{"PAC":0.20,"SHO":0.08,"PAS":0.14,"DRI":0.18,"DEF":0.23,"PHY":0.17},
    "LWB":{"PAC":0.20,"SHO":0.08,"PAS":0.14,"DRI":0.18,"DEF":0.23,"PHY":0.17},
    "CDM":{"PAC":0.08,"SHO":0.07,"PAS":0.22,"DRI":0.13,"DEF":0.28,"PHY":0.22},
    "CM": {"PAC":0.11,"SHO":0.13,"PAS":0.23,"DRI":0.18,"DEF":0.17,"PHY":0.18},
    "CAM":{"PAC":0.14,"SHO":0.20,"PAS":0.20,"DRI":0.22,"DEF":0.08,"PHY":0.16},
    "RM": {"PAC":0.20,"SHO":0.16,"PAS":0.15,"DRI":0.22,"DEF":0.09,"PHY":0.18},
    "LM": {"PAC":0.20,"SHO":0.16,"PAS":0.15,"DRI":0.22,"DEF":0.09,"PHY":0.18},
    "RW": {"PAC":0.21,"SHO":0.19,"PAS":0.13,"DRI":0.23,"DEF":0.06,"PHY":0.17},
    "LW": {"PAC":0.21,"SHO":0.19,"PAS":0.13,"DRI":0.23,"DEF":0.06,"PHY":0.17},
    "ST": {"PAC":0.18,"SHO":0.26,"PAS":0.10,"DRI":0.18,"DEF":0.06,"PHY":0.24},
    "CF": {"PAC":0.14,"SHO":0.24,"PAS":0.16,"DRI":0.20,"DEF":0.08,"PHY":0.20},
}


def _player_role_attribute_score(player: dict, target_position: str) -> float:
    attributes = {str(k).upper():v for k,v in (player.get("attributes") or {}).items()}
    weights = POSITION_MATCH_ATTRIBUTE_WEIGHTS.get(target_position, POSITION_MATCH_ATTRIBUTE_WEIGHTS["CM"])
    values = []
    for key, weight in weights.items():
        try:
            value = float(attributes[key])
        except (KeyError,TypeError,ValueError):
            continue
        values.append((value,weight))
    if not values:
        return float(player.get("overall") or 50)
    return sum(value*weight for value,weight in values)/sum(weight for _,weight in values)


def _player_role_fit_score(player: dict, target_position: str) -> float:
    base = float(player.get("overall") or 40)
    condition = player_condition_modifier(player)
    mismatch = position_penalty(
        str(player.get("position") or "CM"),
        list(player.get("secondary_positions") or []),
        target_position,
    )
    attribute_score = _player_role_attribute_score(player,target_position)
    return base + condition + mismatch + (attribute_score-base)*0.18


def lineup_match_strength(players: list[dict]) -> float:
    """Strength of the real starting XI, not an abstract club reputation."""
    if not players:
        return 40.0
    ratings = []
    roles = []
    keepers = []
    for player in players:
        role = str(player.get("target_position") or player.get("position") or "CM").upper()
        base = float(player.get("effective_overall") or player.get("overall") or 40)
        attribute_score = _player_role_attribute_score(player,role)
        ratings.append(base*0.82 + attribute_score*0.18)
        roles.append(role)
        if str(player.get("position") or "").upper()=="GK" and role=="GK":
            keepers.append(ratings[-1])
    strength = sum(ratings)/len(ratings)
    if keepers:
        strength += max(-5.0,min(5.0,(max(keepers)-strength)*0.20))
    else:
        strength -= 16.0
    defenders = sum(role in {"CB","LB","RB","LWB","RWB"} for role in roles)
    midfielders = sum(role in {"CDM","CM","CAM","LM","RM"} for role in roles)
    attackers = sum(role in {"ST","CF","LW","RW"} for role in roles)
    strength -= max(0,3-defenders)*2.4
    strength -= max(0,2-midfielders)*1.5
    strength -= max(0,1-attackers)*1.5
    strength -= max(0,11-len(players))*2.6
    return max(40.0,min(100.0,strength))


def _select_match_lineups(rows: list[dict],home_club_id: str,away_club_id: str,match_date: date) -> tuple[dict[str,list[dict]],list[str]]:
    by_club: dict[str, list[dict]] = {str(home_club_id): [], str(away_club_id): []}
    suspended_ids: list[str] = []
    for row in rows:
        player = dict(row)
        club_id = str(player["club_id"])
        player["id"] = str(player["id"])
        player["starting_xi"] = [str(item) for item in (player.get("starting_xi") or [])]
        player["set_piece_roles"] = dict(player.get("set_piece_roles") or {})
        if int(player.get("suspension_matches") or 0) > 0:
            suspended_ids.append(player["id"])
        by_club.setdefault(club_id, []).append(player)

    selected: dict[str, list[dict]] = {}
    for club_id, squad in by_club.items():
        available = [player for player in squad if player_available_for_match(player,match_date)]
        if not available:
            selected[club_id] = []
            continue
        formation = next((str(p.get("formation") or "") for p in squad if p.get("formation")), "4-3-3")
        roles = FORMATION_ROLE_MAP.get(formation,FORMATION_ROLE_MAP["4-3-3"])
        xi_ids = next((p["starting_xi"] for p in squad if p["starting_xi"]),[])
        by_id = {p["id"]:p for p in available}
        used: set[str] = set()
        starters: list[dict] = []

        # Keep the manager's chosen XI by slot, replacing unavailable players with
        # the best fit for the missing role rather than the highest raw OVR.
        for slot_index,role in enumerate(roles[:11]):
            preferred_id = xi_ids[slot_index] if slot_index<len(xi_ids) else None
            preferred = by_id.get(preferred_id) if preferred_id else None
            if preferred and preferred["id"] not in used:
                chosen = preferred
            else:
                candidates = [p for p in available if p["id"] not in used]
                if not candidates:
                    break
                chosen = max(candidates,key=lambda p:_player_role_fit_score(p,role))
            used.add(chosen["id"])
            starters.append(chosen)

        # A team may not field an outfield player in goal simply because the saved XI
        # omitted its goalkeeper.
        keeper = max(
            (p for p in available if str(p.get("position") or "").upper()=="GK"),
            key=lambda p:_player_role_fit_score(p,"GK"),
            default=None,
        )
        if keeper and not any(str(p.get("position") or "").upper()=="GK" for p in starters):
            if len(starters)>=11:
                weakest = min(
                    range(len(starters)),
                    key=lambda i:_player_role_fit_score(
                        starters[i],str(starters[i].get("manual_target_position") or roles[i])
                    ),
                )
                removed=starters.pop(weakest)
                used.discard(removed["id"])
            if keeper["id"] not in used:
                starters.insert(0,keeper)
                used.add(keeper["id"])
        elif keeper:
            keeper_index=next(i for i,p in enumerate(starters) if str(p.get("position") or "").upper()=="GK")
            if keeper_index:
                starters.insert(0,starters.pop(keeper_index))

        for index,player in enumerate(starters[:11]):
            # Assign the real tactical slot after the keeper has been put in goal.
            # This prevents one goalkeeper swap from leaving two players marked as GK.
            if str(player.get("position") or "").upper()=="GK":
                target="GK"
            else:
                target=str(roles[index] if index<len(roles) else player.get("position") or "CM")
            player["target_position"]=target
            condition_delta=player_condition_modifier(player)
            role_delta=position_penalty(
                str(player.get("position") or "CM"),
                list(player.get("secondary_positions") or []),
                target,
            )
            player["effective_overall"]=max(35,min(100,int(player.get("overall") or 40)+condition_delta+role_delta))
        selected[club_id]=starters[:11]
    return selected, suspended_ids



def _match_lineups(conn: Connection,game_state_id: str,home_club_id: str,away_club_id: str,match_date: date,tournament_id: str | None=None,season: str | None=None) -> tuple[dict[str,list[dict]],list[str]]:
    rows = conn.execute(
        """SELECT p.id,p.club_id,p.name,p.position,p.secondary_positions,p.overall,p.attributes,
                  p.injury_until,p.injury_type,
                  GREATEST(coalesce(d.suspension_matches,0),coalesce(p.suspension_matches,0)) AS suspension_matches,
                  p.form,p.morale,p.sharpness,p.fatigue,
                  coalesce(t.starting_xi,ARRAY[]::uuid[]) AS starting_xi,
                  coalesce(t.formation,'4-3-3') AS formation,
                  coalesce(t.style->'set_piece_roles','{}'::jsonb) AS set_piece_roles,
                  role.target_position AS manual_target_position
           FROM players p
           LEFT JOIN tactics t ON t.game_state_id=p.game_state_id AND t.club_id=p.club_id
           LEFT JOIN player_competition_discipline d
             ON d.game_state_id=p.game_state_id AND d.player_id=p.id
            AND d.tournament_id=%s AND d.season=%s
           LEFT JOIN LATERAL (
             SELECT item->>'role' AS target_position
             FROM jsonb_array_elements(coalesce(t.style->'slot_roles','[]'::jsonb)) item
             WHERE item->>'player_id'=p.id::text
             LIMIT 1
           ) role ON true
           WHERE p.game_state_id=%s AND p.club_id IN (%s,%s)
             AND COALESCE(p.original_data->>'roster_excluded','false') <> 'true'
           ORDER BY p.club_id,p.overall DESC,p.name""",
        (tournament_id, season, game_state_id, home_club_id, away_club_id),
    ).fetchall()
    return _select_match_lineups(rows,home_club_id,away_club_id,match_date)


def _match_lineups_for_fixtures(conn: Connection,game_state_id: str,fixtures: list[dict]) -> dict[str,tuple[dict[str,list[dict]],list[str]]]:
    if not fixtures:return {}
    fixture_ids=[f["id"] for f in fixtures]
    rows=conn.execute(
        """SELECT f.id AS fixture_id,p.id,p.club_id,p.name,p.position,p.secondary_positions,p.overall,p.attributes,
                  p.injury_until,p.injury_type,
                  GREATEST(coalesce(d.suspension_matches,0),coalesce(p.suspension_matches,0)) AS suspension_matches,
                  p.form,p.morale,p.sharpness,p.fatigue,
                  coalesce(t.starting_xi,ARRAY[]::uuid[]) AS starting_xi,
                  coalesce(t.formation,'4-3-3') AS formation,
                  coalesce(t.style->'set_piece_roles','{}'::jsonb) AS set_piece_roles,
                  role.target_position AS manual_target_position
           FROM fixtures f JOIN players p ON p.game_state_id=f.game_state_id AND p.club_id IN (f.home_club_id,f.away_club_id)
           LEFT JOIN tactics t ON t.game_state_id=p.game_state_id AND t.club_id=p.club_id
           LEFT JOIN player_competition_discipline d ON d.game_state_id=p.game_state_id AND d.player_id=p.id
             AND d.tournament_id=f.tournament_id AND d.season=f.season
           LEFT JOIN LATERAL (
             SELECT item->>'role' AS target_position FROM jsonb_array_elements(coalesce(t.style->'slot_roles','[]'::jsonb)) item
             WHERE item->>'player_id'=p.id::text LIMIT 1
           ) role ON true
           WHERE f.game_state_id=%s AND f.id=ANY(%s)
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
           ORDER BY f.id,p.club_id,p.overall DESC,p.name""",
        (game_state_id,fixture_ids),
    ).fetchall()
    grouped={}
    for row in rows:grouped.setdefault(str(row["fixture_id"]),[]).append(row)
    result={}
    for fixture in fixtures:
        d=fixture["match_date"].date() if isinstance(fixture["match_date"],datetime) else fixture["match_date"]
        fid=str(fixture["id"])
        result[fid]=_select_match_lineups(grouped.get(fid,[]),str(fixture["home_club_id"]),str(fixture["away_club_id"]),d)
    return result


def _record_match_detail(
    conn: Connection,
    save: dict,
    fixture: dict,
    result: dict,
    lineups: dict[str, list[dict]],
    suspended_at_start: list[str],
    match_date: date,
    rng: random.Random,
    write_batch: dict | None = None,
) -> dict:
    home_id, away_id = str(fixture["home_club_id"]), str(fixture["away_club_id"])
    player_records: dict[str, dict] = {}
    event_rows: list[tuple] = []
    injury_updates: list[tuple] = []
    yellow_by_player: dict[str, int] = {}
    red_by_player: dict[str, int] = {}
    red_reason_by_player: dict[str, str] = {}
    team_details: dict[str, dict] = {}
    team_cards: dict[str, dict[str, int]] = {
        home_id: {"yellow": 0, "red": 0},
        away_id: {"yellow": 0, "red": 0},
    }
    goal_events: list[dict] = []

    for club_id, opponents_id, prefix in ((home_id, away_id, "home"), (away_id, home_id, "away")):
        starters = lineups.get(club_id, [])
        shots = int(result[f"{prefix}_shots"])
        shots_on_target = int(result[f"{prefix}_shots_on_target"])
        possession = int(result[f"{prefix}_possession"])
        goals = int(result[f"{prefix}_score"])
        positions = [str(player.get("position") or "CM") for player in starters]
        shot_weights = [_position_weight(position, "shots") for position in positions]
        shot_alloc = _allocate_integer(shots, shot_weights)
        sot_alloc = _allocate_bounded(
            shots_on_target, shot_alloc, [value + 0.15 for value in shot_alloc], rng
        )
        pass_total = max(260, min(720, int(345 + possession * 2.5 + rng.randint(-38, 48))))
        pass_alloc = _allocate_integer(
            pass_total,
            [_position_weight(position, "passes") * rng.uniform(0.88, 1.12) for position in positions],
        )
        tackle_total = rng.randint(9, 23)
        tackle_alloc = _allocate_integer(
            tackle_total, [_position_weight(position, "tackles") for position in positions]
        )
        interception_total = rng.randint(5, 16)
        interception_alloc = _allocate_integer(
            interception_total,
            [0.3 if position == "GK" else 1.5 if position in {"CB", "LB", "RB", "CDM"} else 0.8 for position in positions],
        )
        key_total = rng.randint(4, 13)
        key_alloc = _allocate_integer(
            key_total, [_position_weight(position, "key_passes") for position in positions]
        )
        records: list[dict] = []
        for index, player in enumerate(starters):
            passes = pass_alloc[index] if index < len(pass_alloc) else 0
            pass_accuracy = rng.uniform(0.74, 0.94)
            records.append({
                "game_state_id": str(save["id"]),
                "fixture_id": str(fixture["id"]),
                "tournament_id": str(fixture["tournament_id"]) if fixture.get("tournament_id") else None,
                "club_id": club_id,
                "player_id": player["id"],
                "name": player["name"],
                "position": player["position"],
                "minutes_played": 90,
                "rating": (
                    6.55 + rng.uniform(-0.18, 0.18)
                    + min(0.30, (key_alloc[index] if index < len(key_alloc) else 0) * 0.04)
                    + min(0.25, (tackle_alloc[index] if index < len(tackle_alloc) else 0) * 0.025)
                    + min(0.25, (interception_alloc[index] if index < len(interception_alloc) else 0) * 0.035)
                    + min(0.20, (sot_alloc[index] if index < len(sot_alloc) else 0) * 0.04)
                    + (pass_accuracy - 0.82) * 0.75
                ),
                "goals": 0,
                "assists": 0,
                "shots": shot_alloc[index] if index < len(shot_alloc) else 0,
                "shots_on_target": sot_alloc[index] if index < len(sot_alloc) else 0,
                "passes": passes,
                "accurate_passes": int(round(passes * pass_accuracy)),
                "tackles": tackle_alloc[index] if index < len(tackle_alloc) else 0,
                "interceptions": interception_alloc[index] if index < len(interception_alloc) else 0,
                "key_passes": key_alloc[index] if index < len(key_alloc) else 0,
                "yellow_cards": 0,
                "red_cards": 0,
                "saves": 0,
                "clean_sheet": False,
                "is_mvp": False,
            })
        record_by_id = {record["player_id"]: record for record in records}
        field_players = [player for player in starters if player.get("position") != "GK"] or starters
        set_piece_roles = dict(starters[0].get("set_piece_roles") or {}) if starters else {}
        role_players = {
            role: next((player for player in starters if str(player["id"]) == str(set_piece_roles.get(role))), None)
            for role in ("captain", "penalty", "free_kick", "left_corner", "right_corner")
        }
        captain = role_players.get("captain")
        if captain and captain["id"] in record_by_id:
            record_by_id[captain["id"]]["rating"] += 0.08
        penalty_taker = next(
            (player for player in field_players if role_players.get("penalty") and player["id"] == role_players["penalty"]["id"]),
            None,
        )
        scorer_weights = [_position_weight(str(player.get("position") or "CM"), "shots") for player in field_players]
        for _ in range(goals):
            if not field_players:
                break
            penalty_goal = bool(penalty_taker and rng.random() < 0.10)
            scorer = penalty_taker if penalty_goal else rng.choices(field_players, weights=scorer_weights, k=1)[0]
            scorer_record = record_by_id[scorer["id"]]
            scorer_record["goals"] += 1
            scorer_record["rating"] += 0.82
            assist_player = None
            if not penalty_goal and len(field_players) > 1 and rng.random() < 0.76:
                assist_options = [player for player in field_players if player["id"] != scorer["id"]]
                set_piece_assist = next(
                    (role_players[key] for key in rng.sample(("free_kick", "left_corner", "right_corner"), 3)
                     if role_players.get(key) and role_players[key]["id"] != scorer["id"]
                     and role_players[key]["id"] in record_by_id),
                    None,
                )
                if set_piece_assist and rng.random() < 0.18:
                    assist_player = set_piece_assist
                else:
                    assist_player = rng.choice(assist_options)
                assist_record = record_by_id[assist_player["id"]]
                assist_record["assists"] += 1
                assist_record["rating"] += 0.42
            minute = rng.randint(3, 90)
            event_type = "penalty_goal" if penalty_goal else "goal"
            goal_events.append({
                "club_id": club_id,
                "player_id": scorer["id"],
                "assist_player_id": assist_player["id"] if assist_player else None,
                "minute": minute,
                "event_type": event_type,
            })
            event_rows.append((
                fixture["id"], minute, event_type, club_id, scorer["id"],
                assist_player["id"] if assist_player else None,
                Jsonb({"simulated": True, "penalty": penalty_goal, "assist": assist_player["name"] if assist_player else None}),
            ))
        if penalty_taker and rng.random() < 0.035:
            minute = rng.randint(10, 88)
            event_rows.append((
                fixture["id"], minute, "penalty_miss", club_id, penalty_taker["id"], None,
                Jsonb({"simulated": True, "reason": "Удар с пенальти не достиг цели"}),
            ))
            record_by_id[penalty_taker["id"]]["shots"] += 1

        yellow_count = rng.choices([0, 1, 2, 3], weights=[0.08, 0.38, 0.40, 0.14], k=1)[0]
        card_candidates = [player for player in field_players]
        rng.shuffle(card_candidates)
        for player in card_candidates[:yellow_count]:
            record = record_by_id[player["id"]]
            record["yellow_cards"] += 1
            record["rating"] -= 0.22
            team_cards[club_id]["yellow"] += 1
            yellow_by_player[player["id"]] = yellow_by_player.get(player["id"], 0) + 1
            minute = rng.randint(12, 88)
            event_rows.append((
                fixture["id"], minute, "yellow_card", club_id, player["id"], None,
                Jsonb({"simulated": True, "reason": rng.choice(["Тактический фол", "Срыв атаки", "Жёсткий подкат", "Спор с арбитром"])}),
            ))

        if field_players and rng.random() < 0.018:
            red_player = rng.choice(field_players)
            record = record_by_id[red_player["id"]]
            record["red_cards"] += 1
            record["rating"] -= 1.1
            team_cards[club_id]["red"] += 1
            second_yellow = red_player["id"] in yellow_by_player
            if second_yellow:
                # The dismissal includes the player's first caution, a second
                # yellow event, and then the red card in the correct timeline order.
                first_yellow_index = next(
                    index for index,event in enumerate(event_rows)
                    if event[2] == "yellow_card" and str(event[4]) == str(red_player["id"])
                )
                red_minute = max(rng.randint(22, 89), int(event_rows[first_yellow_index][1]) + 2)
                if red_minute > 90:
                    red_minute = 90
                second_yellow_minute = red_minute - 1
                if int(event_rows[first_yellow_index][1]) >= second_yellow_minute:
                    first_event = event_rows[first_yellow_index]
                    event_rows[first_yellow_index] = (
                        first_event[0],second_yellow_minute-1,*first_event[2:]
                    )
                record["yellow_cards"] += 1
                record["rating"] -= 0.22
                team_cards[club_id]["yellow"] += 1
                yellow_by_player[red_player["id"]] += 1
                event_rows.append((
                    fixture["id"],second_yellow_minute,"yellow_card",club_id,red_player["id"],None,
                    Jsonb({"simulated":True,"reason":"Вторая жёлтая карточка"}),
                ))
            ban_matches = 1 if second_yellow else (2 if rng.random() < 0.22 else 1)
            red_by_player[red_player["id"]] = ban_matches
            red_reason_by_player[red_player["id"]] = (
                "Вторая жёлтая карточка" if second_yellow
                else "Прямая красная карточка за грубое нарушение" if ban_matches == 2
                else "Прямая красная карточка"
            )
            minute = red_minute if second_yellow else rng.randint(22, 89)
            event_rows.append((
                fixture["id"], minute, "red_card", club_id, red_player["id"], None,
                Jsonb({"simulated": True, "reason": red_reason_by_player[red_player["id"]]}),
            ))

        # About two to four time-loss injuries per club across a 30–38 match season.
        for player in starters:
            if rng.random() >= 0.008:
                continue
            injury = rng.choice(INJURY_CATALOG)
            days_out = rng.randint(int(injury["min_days"]), int(injury["max_days"]))
            return_date = match_date + timedelta(days=days_out)
            minute = rng.randint(8, 86)
            injury_updates.append((injury["key"], return_date, player["id"]))
            event_rows.append((
                fixture["id"], minute, "injury", club_id, player["id"], None,
                Jsonb({"simulated": True, "injury": injury["key"], "name": injury["name"], "days_out": days_out, "return_date": return_date.isoformat(), "reason": "Повреждение во время матча"}),
            ))
            record_by_id[player["id"]]["minutes_played"] = minute
            break

        for player in starters:
            record = record_by_id[player["id"]]
            if player.get("position") == "GK":
                opponent_score = int(result[f"{'away' if prefix == 'home' else 'home'}_score"])
                record["saves"] = max(0, int(result[f"{'away' if prefix == 'home' else 'home'}_shots_on_target"]) - opponent_score)
                record["clean_sheet"] = opponent_score == 0
                if record["clean_sheet"]:
                    record["rating"] += 0.42
                record["rating"] += min(0.55, record["saves"] * 0.08)
            record["rating"] = round(max(4.0, min(9.9, record["rating"])), 1)
            player_records[player["id"]] = record

        passes = sum(record["passes"] for record in records)
        accurate = sum(record["accurate_passes"] for record in records)
        team_details[club_id] = {
            "goals": goals,
            "shots": shots,
            "shots_on_target": shots_on_target,
            "passes": passes,
            "accurate_passes": accurate,
            "pass_accuracy": round(accurate * 100 / passes, 1) if passes else 0,
            "xg": float(result[f"{prefix}_xg"]),
            "possession": possession,
            "yellow_cards": team_cards[club_id]["yellow"],
            "red_cards": team_cards[club_id]["red"],
            "offsides": rng.randint(0, 4),
            "corners": rng.randint(2, 10),
            "fouls": rng.randint(8, 18),
        }

    if suspended_at_start:
        conn.execute(
            """UPDATE players SET suspension_matches=GREATEST(0,suspension_matches-1),
               suspension_reason=CASE WHEN suspension_matches<=1 THEN NULL ELSE suspension_reason END,
               suspension_return_date=CASE WHEN suspension_matches<=1 THEN NULL ELSE suspension_return_date END,
               updated_at=now() WHERE id=ANY(%s)""",
            (suspended_at_start,),
        )
        if fixture.get("tournament_id"):
            conn.execute(
                """UPDATE player_competition_discipline
                   SET suspension_matches=GREATEST(0,suspension_matches-1),
                       suspension_reason=CASE WHEN suspension_matches<=1 THEN NULL ELSE suspension_reason END,
                       suspension_return_date=CASE WHEN suspension_matches<=1 THEN NULL ELSE suspension_return_date END,
                       updated_at=now()
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s AND player_id=ANY(%s)""",
                (save["id"], fixture["tournament_id"], fixture["season"], suspended_at_start),
            )
            conn.execute(
                """UPDATE player_competition_discipline d
                   SET suspension_return_date=(
                       SELECT f.match_date::date
                       FROM fixtures f JOIN players p ON p.id=d.player_id
                       WHERE f.game_state_id=d.game_state_id AND f.tournament_id=d.tournament_id
                         AND f.season=d.season AND f.status='scheduled'
                         AND f.match_date::date>%s
                         AND (f.home_club_id=p.club_id OR f.away_club_id=p.club_id)
                       ORDER BY f.match_date OFFSET d.suspension_matches LIMIT 1
                   )
                   WHERE d.game_state_id=%s AND d.tournament_id=%s AND d.season=%s
                     AND d.player_id=ANY(%s) AND d.suspension_matches>0""",
                (match_date,save["id"],fixture["tournament_id"],fixture["season"],suspended_at_start),
            )
            conn.execute(
                """UPDATE players p SET suspension_reason=active.suspension_reason,
                           suspension_return_date=active.suspension_return_date
                   FROM (
                       SELECT DISTINCT ON (game_state_id,player_id) game_state_id,player_id,
                              suspension_reason,suspension_return_date
                       FROM player_competition_discipline
                       WHERE game_state_id=%s AND player_id=ANY(%s) AND suspension_matches>0
                       ORDER BY game_state_id,player_id,updated_at DESC
                   ) active
                   WHERE p.game_state_id=active.game_state_id AND p.id=active.player_id""",
                (save["id"],suspended_at_start),
            )
            conn.execute(
                """UPDATE players p SET suspension_reason=NULL,suspension_return_date=NULL
                   WHERE p.game_state_id=%s AND p.id=ANY(%s)
                     AND NOT EXISTS (
                       SELECT 1 FROM player_competition_discipline d
                       WHERE d.game_state_id=p.game_state_id AND d.player_id=p.id AND d.suspension_matches>0
                     )""",
                (save["id"],suspended_at_start),
            )

    # Accumulate cards with one batched read, avoiding per-player database round trips.
    discipline_changes: dict[str, dict[str, int]] = {}
    disciplined_ids = sorted(set(yellow_by_player) | set(red_by_player))
    existing_discipline: dict[str, dict] = {}
    if disciplined_ids and fixture.get("tournament_id"):
        existing_rows = conn.execute(
            """SELECT player_id,yellow_cards,red_cards,suspension_matches
               FROM player_competition_discipline
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s
                 AND player_id=ANY(%s)""",
            (save["id"], fixture["tournament_id"], fixture["season"], disciplined_ids),
        ).fetchall()
        existing_discipline = {str(row["player_id"]): dict(row) for row in existing_rows}
    return_offsets: dict[str, int] = {}
    for player_id in disciplined_ids:
        current = existing_discipline.get(player_id)
        old_yellows = int(current["yellow_cards"]) if current else 0
        old_reds = int(current["red_cards"]) if current else 0
        old_suspensions = int(current["suspension_matches"]) if current else 0
        added_yellows = yellow_by_player.get(player_id, 0)
        added_reds = 1 if player_id in red_by_player else 0
        added_ban = max(0, (old_yellows + added_yellows) // 5 - old_yellows // 5) + red_by_player.get(player_id, 0)
        ban_reason = (
            red_reason_by_player.get(player_id) if player_id in red_by_player
            else "Пятая жёлтая карточка в турнире" if added_ban else None
        )
        if added_ban:
            return_offsets[player_id] = old_suspensions + added_ban
        discipline_changes[player_id] = {
            "yellow_cards": old_yellows + added_yellows,
            "red_cards": old_reds + added_reds,
            "suspension_matches": old_suspensions + added_ban,
            "added_ban": added_ban,
            "suspension_reason": ban_reason,
            "suspension_return_date": None,
        }
    # Resolve all new suspension return dates with one database round trip.
    if return_offsets and fixture.get("tournament_id"):
        values_sql = ", ".join(["(%s::uuid,%s::int)"] * len(return_offsets))
        values_params = [
            value
            for player_id, offset in return_offsets.items()
            for value in (player_id, offset)
        ]
        return_sql = (
            """SELECT affected.player_id,
                      (
                        SELECT f.match_date::date
                        FROM fixtures f
                        JOIN players p ON p.id=affected.player_id AND p.game_state_id=f.game_state_id
                        WHERE f.game_state_id=%s AND f.tournament_id=%s AND f.season=%s
                          AND f.status='scheduled' AND f.match_date::date>%s
                          AND (f.home_club_id=p.club_id OR f.away_club_id=p.club_id)
                        ORDER BY f.match_date
                        OFFSET affected.suspension_offset LIMIT 1
                      ) AS return_date
               FROM (VALUES """ + values_sql + """) AS affected(player_id,suspension_offset)"""
        )
        return_rows = conn.execute(
            return_sql,
            [save["id"],fixture["tournament_id"],fixture["season"],match_date,*values_params],
        ).fetchall()
        for row in return_rows:
            player_id = str(row["player_id"])
            if player_id in discipline_changes:
                discipline_changes[player_id]["suspension_return_date"] = row["return_date"]
    if discipline_changes:
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO player_competition_discipline
                       (game_state_id,tournament_id,season,player_id,yellow_cards,red_cards,suspension_matches,
                        suspension_reason,suspension_return_date)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (game_state_id,tournament_id,season,player_id)
                   DO UPDATE SET yellow_cards=EXCLUDED.yellow_cards,
                                 red_cards=EXCLUDED.red_cards,
                                 suspension_matches=EXCLUDED.suspension_matches,
                                 suspension_reason=coalesce(EXCLUDED.suspension_reason,player_competition_discipline.suspension_reason),
                                 suspension_return_date=coalesce(EXCLUDED.suspension_return_date,player_competition_discipline.suspension_return_date),
                                 updated_at=now()""",
                [
                    (save["id"], fixture["tournament_id"], fixture["season"], player_id,
                     values["yellow_cards"], values["red_cards"], values["suspension_matches"],
                     values["suspension_reason"], values["suspension_return_date"])
                    for player_id, values in discipline_changes.items()
                ],
            )
        ban_updates = [
            (values["added_ban"],values["suspension_reason"],values["suspension_return_date"],player_id)
            for player_id,values in discipline_changes.items() if values["added_ban"]
        ]
        if ban_updates:
            with conn.cursor() as cursor:
                cursor.executemany(
                    """UPDATE players SET suspension_matches=suspension_matches+%s,
                       suspension_reason=%s,suspension_return_date=%s,updated_at=now() WHERE id=%s""",
                    ban_updates,
                )

    if injury_updates:
        if write_batch is not None:
            write_batch["injuries"].extend(
                (injury,until,player_id,match_date) for injury,until,player_id in injury_updates
            )
        else:
            with conn.cursor() as cursor:
                cursor.executemany(
                    """UPDATE players SET injury_type=%s,injury_until=%s,updated_at=now()
                       WHERE id=%s AND (injury_until IS NULL OR injury_until<=%s)""",
                    [(injury, until, player_id, match_date) for injury, until, player_id in injury_updates],
                )

    all_records = list(player_records.values())
    mvp = max(all_records, key=lambda item: item["rating"]) if all_records else None
    if mvp:
        mvp["is_mvp"] = True
    for record in all_records:
        record.setdefault("is_mvp", False)

    insert_player_stats = [
        (
            record["game_state_id"], record["fixture_id"], record["tournament_id"],
            record["club_id"], record["player_id"], record["minutes_played"], record["rating"],
            record["goals"], record["assists"], record["shots"], record["shots_on_target"],
            record["passes"], record["accurate_passes"], record["tackles"], record["interceptions"],
            record["key_passes"], record["yellow_cards"], record["red_cards"], record["saves"],
            record["clean_sheet"], record["is_mvp"], False,
        )
        for record in all_records
    ]
    if write_batch is not None:
        write_batch["player_stats"].extend(insert_player_stats)
        write_batch["events"].extend(event_rows)
    else:
        if insert_player_stats:
            with conn.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO fixture_player_stats (
                           game_state_id,fixture_id,tournament_id,club_id,player_id,minutes_played,rating,
                           goals,assists,shots,shots_on_target,passes,accurate_passes,tackles,interceptions,
                           key_passes,yellow_cards,red_cards,saves,clean_sheet,is_mvp,is_estimate
                       ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (fixture_id,player_id) DO UPDATE SET
                           minutes_played=EXCLUDED.minutes_played,rating=EXCLUDED.rating,
                           goals=EXCLUDED.goals,assists=EXCLUDED.assists,shots=EXCLUDED.shots,
                           shots_on_target=EXCLUDED.shots_on_target,passes=EXCLUDED.passes,
                           accurate_passes=EXCLUDED.accurate_passes,tackles=EXCLUDED.tackles,
                           interceptions=EXCLUDED.interceptions,key_passes=EXCLUDED.key_passes,
                           yellow_cards=EXCLUDED.yellow_cards,red_cards=EXCLUDED.red_cards,
                           saves=EXCLUDED.saves,clean_sheet=EXCLUDED.clean_sheet,is_mvp=EXCLUDED.is_mvp,
                           is_estimate=false""",
                    insert_player_stats,
                )
        if event_rows:
            with conn.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO match_events
                           (fixture_id,minute,event_type,club_id,player_id,assist_player_id,detail)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    event_rows,
                )

    mvp_detail = None
    if mvp:
        mvp_detail = {
            "player_id": mvp["player_id"],
            "name": mvp["name"],
            "club_id": mvp["club_id"],
            "rating": mvp["rating"],
        }
    return {
        "version": 1,
        "historical_estimate": False,
        "home": team_details.get(home_id, {}),
        "away": team_details.get(away_id, {}),
        "mvp": mvp_detail,
        "goal_events": [
            {"minute": item["minute"], "club_id": item["club_id"], "player_id": item["player_id"],
             "assist_player_id": item["assist_player_id"], "event_type": item["event_type"]}
            for item in goal_events
        ],
    }


def update_players_after_matchday(
    conn: Connection, game_state_id: str, fixture_ids: list[uuid.UUID]
) -> dict[str, int]:
    """Apply skill, base OVR and value changes for clubs just after their matches."""
    if not fixture_ids:
        return {"players": 0, "overall_changes": 0}

    rows = conn.execute(
        """WITH relevant_clubs AS (
               SELECT home_club_id AS club_id FROM fixtures
               WHERE game_state_id=%s AND id=ANY(%s)
               UNION
               SELECT away_club_id AS club_id FROM fixtures
               WHERE game_state_id=%s AND id=ANY(%s)
           ),
           team_result_rows AS (
               SELECT club_id,points,
                      row_number() OVER (PARTITION BY club_id ORDER BY match_date DESC,fixture_id DESC) AS rn
               FROM (
                   SELECT f.home_club_id AS club_id,f.match_date,f.id AS fixture_id,
                          CASE WHEN f.home_score>f.away_score THEN 3
                               WHEN f.home_score=f.away_score THEN 1 ELSE 0 END AS points
                   FROM fixtures f
                   JOIN relevant_clubs rc ON rc.club_id=f.home_club_id
                   WHERE f.game_state_id=%s AND f.status='completed'
                   UNION ALL
                   SELECT f.away_club_id AS club_id,f.match_date,f.id AS fixture_id,
                          CASE WHEN f.away_score>f.home_score THEN 3
                               WHEN f.away_score=f.home_score THEN 1 ELSE 0 END AS points
                   FROM fixtures f
                   JOIN relevant_clubs rc ON rc.club_id=f.away_club_id
                   WHERE f.game_state_id=%s AND f.status='completed'
               ) played_results
           ),
           team_hype AS (
               SELECT club_id,
                      least(0.02,
                        count(*) FILTER (WHERE points=3)*0.003
                        + count(*) FILTER (WHERE points=1)*0.001
                      )::float AS hype_percent
               FROM team_result_rows
               WHERE rn<=5
               GROUP BY club_id
           ),
           current_stats AS (
               SELECT s.player_id,
                      coalesce(sum(s.minutes_played),0)::int AS minutes_played,
                      avg(s.rating)::float AS average_rating,
                      coalesce(sum(s.goals),0)::int AS goals,
                      coalesce(sum(s.assists),0)::int AS assists,
                      coalesce(sum(s.shots),0)::int AS shots,
                      coalesce(sum(s.shots_on_target),0)::int AS shots_on_target,
                      coalesce(sum(s.passes),0)::int AS passes,
                      coalesce(sum(s.accurate_passes),0)::int AS accurate_passes,
                      coalesce(sum(s.tackles),0)::int AS tackles,
                      coalesce(sum(s.interceptions),0)::int AS interceptions,
                      coalesce(sum(s.key_passes),0)::int AS key_passes,
                      coalesce(sum(s.saves),0)::int AS saves,
                      coalesce(sum(s.yellow_cards),0)::int AS yellow_cards,
                      coalesce(sum(s.red_cards),0)::int AS red_cards,
                      bool_or(s.clean_sheet) AS clean_sheet,
                      bool_or(s.is_mvp) AS is_mvp
               FROM fixture_player_stats s
               WHERE s.game_state_id=%s AND s.fixture_id=ANY(%s)
               GROUP BY s.player_id
           ),
           recent_player_rows AS (
               SELECT s.player_id,s.rating,s.goals,s.assists,s.saves,s.clean_sheet,
                      row_number() OVER (PARTITION BY s.player_id ORDER BY f.match_date DESC,f.id DESC) AS rn
               FROM fixture_player_stats s
               JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id
               JOIN current_stats relevant ON relevant.player_id=s.player_id
               WHERE s.game_state_id=%s AND f.status='completed' AND s.minutes_played>0
           ),
           recent_player_form AS (
               SELECT player_id,
                      avg(rating)::float AS average_rating,
                      coalesce(sum(goals),0)::int AS goals,
                      coalesce(sum(assists),0)::int AS assists,
                      coalesce(sum(saves),0)::int AS saves,
                      count(*) FILTER (WHERE clean_sheet)::int AS clean_sheets
               FROM recent_player_rows
               WHERE rn<=5
               GROUP BY player_id
           )
           SELECT p.id,p.overall,p.potential,p.age,p.position,p.attributes,
                  p.market_value,p.market_value_source,p.original_data,p.growth_progress,
                  b.baseline_overall AS catalog_baseline_overall,
                  b.baseline_potential AS catalog_baseline_potential,
                  b.baseline_market_value AS catalog_baseline_market_value,
                  b.baseline_attributes AS catalog_baseline_attributes,
                  b.baseline_market_value_source AS catalog_baseline_market_value_source,
                  c.league,c.country,
                  coalesce(cs.minutes_played,0)::int AS minutes_played,
                  cs.average_rating,coalesce(cs.goals,0)::int AS goals,
                  coalesce(cs.assists,0)::int AS assists,
                  coalesce(cs.shots,0)::int AS shots,
                  coalesce(cs.shots_on_target,0)::int AS shots_on_target,
                  coalesce(cs.passes,0)::int AS passes,
                  coalesce(cs.accurate_passes,0)::int AS accurate_passes,
                  coalesce(cs.tackles,0)::int AS tackles,
                  coalesce(cs.interceptions,0)::int AS interceptions,
                  coalesce(cs.key_passes,0)::int AS key_passes,
                  coalesce(cs.saves,0)::int AS saves,
                  coalesce(cs.yellow_cards,0)::int AS yellow_cards,
                  coalesce(cs.red_cards,0)::int AS red_cards,
                  coalesce(cs.clean_sheet,false) AS clean_sheet,
                  coalesce(cs.is_mvp,false) AS is_mvp,
                  rpf.average_rating AS recent_average_rating,
                  coalesce(rpf.goals,0)::int AS recent_goals,
                  coalesce(rpf.assists,0)::int AS recent_assists,
                  coalesce(rpf.saves,0)::int AS recent_saves,
                  coalesce(rpf.clean_sheets,0)::int AS recent_clean_sheets,
                  coalesce(th.hype_percent,0)::float AS hype_percent
           FROM players p
           JOIN clubs c ON c.id=p.club_id AND c.game_state_id=p.game_state_id
           JOIN relevant_clubs rc ON rc.club_id=p.club_id
           LEFT JOIN sm27_player_baseline_catalog b
             ON b.source_id=p.external_id AND b.club_source_id=c.external_id
           LEFT JOIN current_stats cs ON cs.player_id=p.id
           LEFT JOIN recent_player_form rpf ON rpf.player_id=p.id
           LEFT JOIN team_hype th ON th.club_id=p.club_id
           WHERE p.game_state_id=%s
             AND COALESCE(p.original_data->>'roster_excluded','false') <> 'true'
           ORDER BY p.id""",
        (
            game_state_id, fixture_ids,
            game_state_id, fixture_ids,
            game_state_id, game_state_id,
            game_state_id, fixture_ids,
            game_state_id,
            game_state_id,
        ),
    ).fetchall()

    updates = []
    total_overall_change = 0
    for row in rows:
        player = dict(row)
        original_data = dict(player.get("original_data") or {})
        attributes = dict(player.get("attributes") or {})
        overall = int(player.get("overall") or 40)
        potential = int(player.get("potential") or overall)
        age = int(player.get("age") or 24)
        baseline = dict(original_data.get("sm27_baseline") or {})
        baseline_overall = int(
            baseline.get("overall")
            or player.get("catalog_baseline_overall")
            or overall
        )
        baseline_potential = int(
            baseline.get("potential")
            or player.get("catalog_baseline_potential")
            or potential
        )
        baseline_attributes = dict(
            baseline.get("attributes")
            or player.get("catalog_baseline_attributes")
            or attributes
        )
        baseline_value = int(
            baseline.get("market_value")
            or player.get("catalog_baseline_market_value")
            or player.get("market_value")
            or 0
        )
        baseline_source = str(
            original_data.get("market_value_source")
            or player.get("catalog_baseline_market_value_source")
            or player.get("market_value_source")
            or "SM27 estimate"
        )

        minutes = int(player.get("minutes_played") or 0)
        new_attributes = attributes
        if minutes > 0:
            if age <= 21:
                age_factor = 1.12
            elif age <= 24:
                age_factor = 1.05
            elif age <= 28:
                age_factor = 1.0
            elif age <= 31:
                age_factor = 0.86
            elif age <= 34:
                age_factor = 0.68
            else:
                age_factor = 0.48
            # POT changes the expected pace, not the maximum possible OVR.
            growth_multiplier = clamp(1.0 + (potential - overall) * 0.003, 0.86, 1.12) * age_factor
            seed_text = f"{game_state_id}:{player['id']}:{','.join(str(item) for item in fixture_ids)}"
            seed = int(hashlib.sha256(seed_text.encode("utf-8")).hexdigest()[:8], 16)
            luck = (seed / 0xFFFFFFFF - 0.5) * 0.05
            match_stats = {
                "minutes_played": minutes,
                "rating": player.get("average_rating"),
                "goals": player.get("goals"),
                "assists": player.get("assists"),
                "shots": player.get("shots"),
                "shots_on_target": player.get("shots_on_target"),
                "passes": player.get("passes"),
                "accurate_passes": player.get("accurate_passes"),
                "tackles": player.get("tackles"),
                "interceptions": player.get("interceptions"),
                "key_passes": player.get("key_passes"),
                "saves": player.get("saves"),
                "yellow_cards": player.get("yellow_cards"),
                "red_cards": player.get("red_cards"),
                "clean_sheet": player.get("clean_sheet"),
                "is_mvp": player.get("is_mvp"),
            }
            new_attributes = apply_match_attribute_progress(
                str(player.get("position") or "CM"),
                attributes,
                match_stats,
                growth_multiplier=growth_multiplier,
                random_factor=luck,
            )

        new_overall = overall_from_attribute_delta(
            str(player.get("position") or "CM"),
            baseline_overall,
            baseline_attributes,
            new_attributes,
        )
        new_overall = min(99,new_overall+max(0,int(original_data.get("sm27_training_ovr_bonus") or 0)))
        old_model_value = estimated_market_value(
            baseline_overall, baseline_potential, age,
            player.get("league") or "", player.get("country") or "", baseline_attributes,
        )
        new_model_value = estimated_market_value(
            new_overall, potential, age,
            player.get("league") or "", player.get("country") or "", new_attributes,
        )
        if baseline_value > 0:
            dynamic_value = baseline_value * new_model_value / max(1, old_model_value)
        else:
            dynamic_value = new_model_value

        individual_multiplier = player_market_performance_multiplier(
            player.get("recent_average_rating"),
            int(player.get("recent_goals") or 0),
            int(player.get("recent_assists") or 0),
            int(player.get("recent_saves") or 0),
            int(player.get("recent_clean_sheets") or 0),
        )
        team_hype = float(player.get("hype_percent") or 0.0)
        new_market_value = int(clamp(
            round(dynamic_value * individual_multiplier * (1.0 + team_hype) / 10_000) * 10_000,
            10_000, 200_000_000,
        ))

        if baseline_source in {"Transfermarkt", "SofaScore"}:
            new_value_source = f"{baseline_source} + SM27 live adjustment"
        else:
            new_value_source = "SM27 live estimate"

        # Fill missing snapshot fields from the immutable baseline catalog. Existing
        # saved baseline values are preserved; generated players fall back to their
        # original career-start values because they have no catalogue row.
        baseline_snapshot = dict(original_data.get("sm27_baseline") or {})
        baseline_snapshot.setdefault("overall", baseline_overall)
        baseline_snapshot.setdefault("potential", baseline_potential)
        baseline_snapshot.setdefault("market_value", baseline_value)
        baseline_snapshot.setdefault("attributes", baseline_attributes)
        baseline_snapshot.setdefault("captured_at_creation", True)
        original_data["sm27_baseline"] = baseline_snapshot
        original_data.setdefault("market_value_source", baseline_source)
        original_data["sm27_last_match_development"] = {
            "minutes": minutes,
            "rating": round(float(player["average_rating"]), 2) if player.get("average_rating") is not None else None,
            "goals": int(player.get("goals") or 0),
            "assists": int(player.get("assists") or 0),
            "overall_before": overall,
            "overall_after": new_overall,
        }
        original_data["sm27_live_market_value"] = {
            "team_hype_percent": round(team_hype * 100, 2),
            "individual_multiplier": round(individual_multiplier, 4),
            "baseline_value": baseline_value,
        }
        previous_market_value = int(player.get("market_value") or 0)
        if new_market_value != previous_market_value:
            original_data["sm27_market_value_trend"] = {
                "previous": previous_market_value,
                "current": new_market_value,
                "delta": new_market_value-previous_market_value,
                "direction": "up" if new_market_value>previous_market_value else "down",
            }
        updates.append((
            new_overall, Jsonb(new_attributes), new_market_value, new_value_source,
            Jsonb(original_data), player["id"], game_state_id,
        ))
        total_overall_change += new_overall - overall

    if updates:
        _execute_values(
            conn,
            """UPDATE players p
               SET overall=v.overall,attributes=v.attributes,market_value=v.market_value,
                   market_value_source=v.market_value_source,original_data=v.original_data,updated_at=now()
               FROM (VALUES """,
            """) AS v(overall,attributes,market_value,market_value_source,original_data,player_id,game_state_id)
               WHERE p.id=v.player_id::uuid AND p.game_state_id=v.game_state_id::uuid""",
            updates,
            page_size=500,
            casts=("", "::jsonb", "", "", "::jsonb", "::uuid", "::uuid"),
        )
    bonus_rows = conn.execute(
        """SELECT p.club_id,
                  sum(CASE WHEN p.appearance_bonus_threshold=0 AND s.minutes_played>0 THEN p.appearance_bonus ELSE 0 END
                      + CASE WHEN p.goal_bonus_threshold=0 THEN p.goal_bonus*coalesce(s.goals,0) ELSE 0 END
                      + CASE WHEN p.clean_sheet_bonus_threshold=0 THEN p.clean_sheet_bonus*CASE WHEN coalesce(s.clean_sheet,false) THEN 1 ELSE 0 END ELSE 0 END)::bigint AS bonus_total
           FROM fixture_player_stats s JOIN players p ON p.id=s.player_id AND p.game_state_id=s.game_state_id
           WHERE s.game_state_id=%s AND s.fixture_id=ANY(%s) GROUP BY p.club_id
           HAVING sum(CASE WHEN p.appearance_bonus_threshold=0 AND s.minutes_played>0 THEN p.appearance_bonus ELSE 0 END
                      + CASE WHEN p.goal_bonus_threshold=0 THEN p.goal_bonus*coalesce(s.goals,0) ELSE 0 END
                      + CASE WHEN p.clean_sheet_bonus_threshold=0 THEN p.clean_sheet_bonus*CASE WHEN coalesce(s.clean_sheet,false) THEN 1 ELSE 0 END ELSE 0 END)>0""",
        (game_state_id,fixture_ids),
    ).fetchall()
    for bonus_row in bonus_rows:
        conn.execute(
            "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
            (int(bonus_row["bonus_total"] or 0),bonus_row["club_id"],game_state_id),
        )
    # Pay each contract milestone exactly once after the agreed threshold is reached.
    conn.execute(
        """WITH progress AS (
               SELECT p.id,p.appearance_bonus,p.appearance_bonus_threshold,p.appearance_bonus_paid,
                      p.goal_bonus,p.goal_bonus_threshold,p.goal_bonus_paid,p.clean_sheet_bonus,
                      p.clean_sheet_bonus_threshold,p.clean_sheet_bonus_paid,
                      count(*) FILTER (WHERE s.minutes_played>0)::int AS appearances,
                      coalesce(sum(s.goals),0)::int AS goals,
                      count(*) FILTER (WHERE s.clean_sheet)::int AS clean_sheets
               FROM players p
               JOIN fixture_player_stats s ON s.player_id=p.id AND s.game_state_id=p.game_state_id
               JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id AND f.status='completed'
                 AND f.match_date::date>=coalesce(p.contract_terms_start,'0001-01-01'::date)
               WHERE p.game_state_id=%s AND p.club_id IS NOT NULL
                 AND ((p.appearance_bonus_threshold>0 AND p.appearance_bonus>0 AND NOT p.appearance_bonus_paid)
                   OR (p.goal_bonus_threshold>0 AND p.goal_bonus>0 AND NOT p.goal_bonus_paid)
                   OR (p.clean_sheet_bonus_threshold>0 AND p.clean_sheet_bonus>0 AND NOT p.clean_sheet_bonus_paid))
               GROUP BY p.id,p.appearance_bonus,p.appearance_bonus_threshold,p.appearance_bonus_paid,
                        p.goal_bonus,p.goal_bonus_threshold,p.goal_bonus_paid,
                        p.clean_sheet_bonus,p.clean_sheet_bonus_threshold,p.clean_sheet_bonus_paid
           ), paid AS (
               UPDATE players p SET
                 appearance_bonus_paid=p.appearance_bonus_paid OR (t.appearance_bonus_threshold>0 AND t.appearances>=t.appearance_bonus_threshold),
                 goal_bonus_paid=p.goal_bonus_paid OR (t.goal_bonus_threshold>0 AND t.goals>=t.goal_bonus_threshold),
                 clean_sheet_bonus_paid=p.clean_sheet_bonus_paid OR (t.clean_sheet_bonus_threshold>0 AND t.clean_sheets>=t.clean_sheet_bonus_threshold),
                 updated_at=now()
               FROM progress t WHERE p.id=t.id
                 AND ((t.appearance_bonus_threshold>0 AND NOT t.appearance_bonus_paid AND t.appearances>=t.appearance_bonus_threshold)
                   OR (t.goal_bonus_threshold>0 AND NOT t.goal_bonus_paid AND t.goals>=t.goal_bonus_threshold)
                   OR (t.clean_sheet_bonus_threshold>0 AND NOT t.clean_sheet_bonus_paid AND t.clean_sheets>=t.clean_sheet_bonus_threshold))
               RETURNING p.club_id,
                 CASE WHEN t.appearance_bonus_threshold>0 AND NOT t.appearance_bonus_paid AND t.appearances>=t.appearance_bonus_threshold THEN t.appearance_bonus ELSE 0 END
                 + CASE WHEN t.goal_bonus_threshold>0 AND NOT t.goal_bonus_paid AND t.goals>=t.goal_bonus_threshold THEN t.goal_bonus ELSE 0 END
                 + CASE WHEN t.clean_sheet_bonus_threshold>0 AND NOT t.clean_sheet_bonus_paid AND t.clean_sheets>=t.clean_sheet_bonus_threshold THEN t.clean_sheet_bonus ELSE 0 END AS amount
           ), totals AS (SELECT club_id,sum(amount)::bigint AS amount FROM paid GROUP BY club_id)
           UPDATE clubs c SET budget=c.budget-t.amount,updated_at=now()
           FROM totals t WHERE c.id=t.club_id AND c.game_state_id=%s""",
        (game_state_id,game_state_id),
    )

    return {"players": len(updates), "overall_changes": total_overall_change}





HISTORIC_RIVALRY_GROUPS = [
    {"fcbarcelona","realmadridcf"},
    {"fcbarcelona","rcdespanyol"},
    {"realmadridcf","atleticomadrid"},
    {"mancity","manutd"},
    {"fcbayernmunich","borussiadortmund"},
    {"liverpoolfc","manutd"},
    {"liverpoolfc","everton"},
    {"arsenal","tottenhamhotspur"},
    {"chelsea","tottenhamhotspur"},
    {"celtic","rangers"},
    {"inter","acmilan"},
    {"inter","juventus"},
    {"asroma","lazio"},
    {"parissaintgermain","olympiquedemarseille"},
    {"ajax","feyenoord"},
    {"benfica","porto"},
    {"sportingcp","porto"},
    {"galatasaray","fenerbahce"},
    {"fcsb","dinamobucuresti"},
    {"spartakmoscow","cska"},
    {"borussiadortmund","schalke04"},
]
RIVALRY_NAME_ALIASES = {
    "barcelona":"fcbarcelona","realmadrid":"realmadridcf","real":"realmadridcf",
    "atleticodemadrid":"atleticomadrid","clubatleticodemadrid":"atleticomadrid",
    "clubatleticomadrid":"atleticomadrid","atletico":"atleticomadrid",
    "espanyol":"rcdespanyol","manchestercity":"mancity","manchesterunited":"manutd",
    "manunited":"manutd","manchesterunitedfc":"manutd","manchestercityfc":"mancity",
    "bayernmunich":"fcbayernmunich","bayernmunchen":"fcbayernmunich",
    "dortmund":"borussiadortmund","liverpool":"liverpoolfc","evertonfc":"everton",
    "tottenham":"tottenhamhotspur","acmilan":"acmilan","internazionale":"inter",
    "parissaintgermain":"parissaintgermain","olympiquemarseille":"olympiquedemarseille",
    "sportinglisbon":"sportingcp","fenerbahce":"fenerbahce","cska moskva":"cska"
}


def _rivalry_identity(name: str | None) -> str:
    token = normalise_player_name(name)
    return RIVALRY_NAME_ALIASES.get(token, token)


def clubs_are_historic_rivals(left: str | None, right: str | None) -> bool:
    left_key = _rivalry_identity(left)
    right_key = _rivalry_identity(right)
    if not left_key or not right_key or left_key == right_key:
        return False
    return any({left_key, right_key}.issubset(pair) for pair in HISTORIC_RIVALRY_GROUPS)


def _market_destination_allowed(
    seller_continent: str | None,
    target_continent: str | None,
    target_country: str | None,
    age: int,
    fee: int,
    market_value: int,
) -> bool:
    if str(seller_continent or "").upper() != "UEFA":
        return True
    if str(target_continent or "").upper() == "UEFA":
        return True
    country = _nationality_key(str(target_country or ""))
    priority_destinations = {
        "saudi arabia", "saudi", "united arab emirates", "uae", "united states",
        "usa", "brazil", "china"
    }
    premium_fee = fee / max(1, market_value)
    if country in priority_destinations:
        if age >= 31:
            return random.random() < 0.09
        if age <= 23:
            return premium_fee >= 1.8 and random.random() < 0.012
        return premium_fee >= 1.2 and random.random() < 0.018
    # Retirements elsewhere are possible, but unusual; young players almost never leave.
    if age >= 34:
        return random.random() < 0.008
    return random.random() < 0.0005


def process_world_transfer_market(
    conn: Connection, game_state_id: str, game_date: date,
    managed_club_id: str | None = None,
) -> None:
    """Generate up to 25 combined world/career transfers per processed game day."""
    conn.execute(
        """UPDATE sm27_world_transfer_deals
           SET stage='completed',visible_on=arrival_on,updated_at=now()
           WHERE game_state_id=%s AND stage='pending_arrival' AND arrival_on<=%s""",
        (game_state_id, game_date),
    )
    window = _transfer_window_name(game_date)
    if not window:
        return
    if not _claim_transfer_market_day(conn, game_state_id, game_date, "world"):
        return

    target_count = min(random.randint(14, 17),_remaining_transfer_slots(conn,game_state_id,game_date))
    elite_target_count = min(random.randint(1, 2),target_count)
    elite_generated = 0
    generated = 0
    transfer_window_start = date(game_date.year,1,1) if window=="winter" else date(game_date.year,6,1)
    candidates = conn.execute(
        """WITH latest_move AS (
               SELECT DISTINCT ON (player_source_id)
                      player_source_id,from_club_source_id,to_club_source_id,
                      deal_type,loan_months,arrival_on
               FROM sm27_world_transfer_deals
               WHERE game_state_id=%s AND stage='completed' AND arrival_on<=%s
               ORDER BY player_source_id,arrival_on DESC,created_at DESC
           ),
           last_permanent AS (
               SELECT player_source_id,max(arrival_on) AS last_permanent_on
               FROM sm27_world_transfer_deals
               WHERE game_state_id=%s AND stage='completed'
                 AND deal_type='permanent' AND arrival_on<=%s
               GROUP BY player_source_id
           ),
           club_transfer_flow AS (
               SELECT club_source_id,sum(incoming)::int AS incoming,sum(outgoing)::int AS outgoing
               FROM (
                   SELECT to_club_source_id AS club_source_id,1 AS incoming,0 AS outgoing
                   FROM sm27_world_transfer_deals
                   WHERE game_state_id=%s AND stage IN ('completed','pending_arrival')
                     AND deal_type='permanent'
                   UNION ALL
                   SELECT from_club_source_id AS club_source_id,0 AS incoming,1 AS outgoing
                   FROM sm27_world_transfer_deals
                   WHERE game_state_id=%s AND stage IN ('completed','pending_arrival')
                     AND deal_type='permanent'
               ) movement GROUP BY club_source_id
           )
           SELECT w.source_id,w.name,w.position,
                  coalesce(b.baseline_age,24)::int AS age,
                  coalesce(b.baseline_potential,b.fc27_potential,b.baseline_overall,b.fc27_overall,60)::int AS potential,
                  coalesce(b.baseline_overall,b.fc27_overall,60)::int AS overall,
                  coalesce(seller.continent,'UEFA') AS seller_continent,
                  seller.country AS seller_country,
                  coalesce(
                      nullif(w.market_value_eur,0),
                      nullif(b.baseline_market_value,0),
                      greatest(coalesce(b.baseline_overall,b.fc27_overall,60)::bigint-45,1)
                        * greatest(coalesce(b.baseline_overall,b.fc27_overall,60)::bigint-45,1)
                        * 50000
                  )::bigint AS market_value,
                  seller.source_id AS seller_source_id,
                  seller.club_name AS seller_name,seller.league_name AS seller_league,
                  seller.league_code AS seller_league_code,
                  coalesce(seller.league_level,1)::int AS seller_league_level,
                  coalesce(seller.team_strength,50)::int AS seller_strength,
                  (coalesce(seller.squad_count,0)+coalesce(seller_flow.incoming,0)-coalesce(seller_flow.outgoing,0))::int AS seller_squad_size
           FROM world_player_catalog w
           JOIN sm27_player_baseline_catalog b ON b.source_id=w.source_id
           LEFT JOIN latest_move lm ON lm.player_source_id=w.source_id
           LEFT JOIN last_permanent lp ON lp.player_source_id=w.source_id
           JOIN sm27_club_pool seller
             ON seller.source_id=CASE
                WHEN lm.player_source_id IS NULL THEN w.club_source_id
                WHEN lm.deal_type='loan' AND
                     lm.arrival_on+make_interval(months=>coalesce(lm.loan_months,0)::int)>%s
                  THEN lm.to_club_source_id
                WHEN lm.deal_type='loan' THEN lm.from_club_source_id
                ELSE lm.to_club_source_id
             END
           LEFT JOIN club_transfer_flow seller_flow ON seller_flow.club_source_id=seller.source_id
           WHERE seller.has_squad IS TRUE
             AND (coalesce(seller.squad_count,0)+coalesce(seller_flow.incoming,0)-coalesce(seller_flow.outgoing,0))>16
             AND coalesce(
                   nullif(w.market_value_eur,0),nullif(b.baseline_market_value,0),
                   greatest(coalesce(b.baseline_overall,b.fc27_overall,60)::bigint-45,1)
                     * greatest(coalesce(b.baseline_overall,b.fc27_overall,60)::bigint-45,1)
                     * 50000
                 )>100000
             AND coalesce(b.baseline_overall,b.fc27_overall,60) BETWEEN 55 AND 92
             AND (lp.last_permanent_on IS NULL OR lp.last_permanent_on<=%s-interval '6 months')
             AND (lm.player_source_id IS NULL OR lm.deal_type<>'loan'
                  OR lm.arrival_on+make_interval(months=>coalesce(lm.loan_months,0)::int)<=%s)
             AND NOT EXISTS (
                 SELECT 1 FROM sm27_world_transfer_deals pending
                 WHERE pending.game_state_id=%s
                   AND pending.player_source_id=w.source_id
                   AND pending.stage='pending_arrival'
             )
             -- Keep the active career's own roster in the career transfer engine.
             -- The world feed handles the other leagues independently.
             AND NOT EXISTS (
                 SELECT 1 FROM players career_player
                 WHERE career_player.game_state_id=%s
                   AND career_player.external_id=w.source_id
             )
           ORDER BY CASE
                      WHEN coalesce(b.baseline_overall,b.fc27_overall,60)>=85
                       AND coalesce(nullif(w.market_value_eur,0),b.baseline_market_value,0)>=50000000
                      THEN 0 ELSE 1 END,
                    random() LIMIT 240""",
        (game_state_id, game_date, game_state_id, game_date,
         game_state_id, game_state_id,
         game_date, game_date, game_date, game_state_id, game_state_id),
    ).fetchall()
    if candidates:
        elite_candidates = [
            candidate for candidate in candidates
            if int(candidate["overall"] or 0)>=85 and int(candidate["market_value"] or 0)>=50_000_000
        ]
        elite_source_ids = {str(candidate["source_id"]) for candidate in elite_candidates}
        regular_candidates = [
            candidate for candidate in candidates if str(candidate["source_id"]) not in elite_source_ids
        ]
        random.shuffle(elite_candidates)
        random.shuffle(regular_candidates)
        candidates = elite_candidates + regular_candidates
        attempted_sources: set[str] = set()
        seller_adjustments: dict[str, int] = {}
        for _ in range(target_count):
            moved = False
            for candidate in candidates:
                is_elite_candidate = (
                    int(candidate["overall"] or 0)>=85 and int(candidate["market_value"] or 0)>=50_000_000
                )
                if is_elite_candidate and elite_generated>=elite_target_count:
                    continue
                source_id = str(candidate["source_id"])
                if source_id in attempted_sources:
                    continue
                attempted_sources.add(source_id)
                seller_source_id = str(candidate["seller_source_id"])
                seller_size = int(candidate["seller_squad_size"] or 0) + seller_adjustments.get(seller_source_id, 0)
                if seller_size <= 16:
                    continue
                value = int(candidate["market_value"] or 0)
                base_fee = max(50000, int(value * random.uniform(0.78, 1.12)))
                buyer_candidates = conn.execute(
                    """WITH club_transfer_flow AS (
                           SELECT club_source_id,sum(incoming)::int AS incoming,sum(outgoing)::int AS outgoing
                           FROM (
                               SELECT to_club_source_id AS club_source_id,1 AS incoming,0 AS outgoing
                               FROM sm27_world_transfer_deals
                               WHERE game_state_id=%s AND stage IN ('completed','pending_arrival')
                                 AND deal_type='permanent'
                               UNION ALL
                               SELECT from_club_source_id AS club_source_id,0 AS incoming,1 AS outgoing
                               FROM sm27_world_transfer_deals
                               WHERE game_state_id=%s AND stage IN ('completed','pending_arrival')
                                 AND deal_type='permanent'
                           ) movement GROUP BY club_source_id
                       ),
                       club_transfer_finance AS (
                           SELECT to_club_source_id AS club_source_id,
                                  sum(transfer_fee)::bigint AS window_spend
                           FROM sm27_world_transfer_deals
                           WHERE game_state_id=%s AND stage IN ('completed','pending_arrival')
                             AND deal_type='permanent' AND proposed_on>=%s AND proposed_on<=%s
                           GROUP BY to_club_source_id
                       )
                       SELECT target.source_id,target.club_name,target.league_name,target.country,target.continent,
                              coalesce(target.league_level,1)::int AS buyer_league_level,
                              coalesce(target.team_strength,50)::int AS strength,
                              coalesce(target_finance.window_spend,0)::bigint AS window_spend,
                              (SELECT count(*) FROM world_player_catalog positional
                               WHERE positional.club_source_id=target.source_id
                                 AND positional.position=%s)::int AS position_depth
                       FROM sm27_club_pool target
                       LEFT JOIN club_transfer_flow target_flow ON target_flow.club_source_id=target.source_id
                       LEFT JOIN club_transfer_finance target_finance ON target_finance.club_source_id=target.source_id
                       WHERE target.has_squad IS TRUE
                         AND target.source_id<>%s
                         AND target.league_code<>%s
                         AND NOT EXISTS (
                             SELECT 1 FROM clubs managed_club
                             WHERE managed_club.game_state_id=%s
                               AND managed_club.id=%s
                               AND managed_club.external_id=target.source_id
                         )
                         AND (coalesce(target.squad_count,0)+coalesce(target_flow.incoming,0)-coalesce(target_flow.outgoing,0)) BETWEEN 17 AND 31
                         AND abs(coalesce(target.team_strength,50)-%s)<=22
                         AND coalesce(target.team_strength,50)>=%s-18
                         AND coalesce(target.team_strength,50)<=%s+22
                         AND GREATEST(
                               2000000::bigint,
                               coalesce(target.team_strength,50)::bigint *
                               coalesce(target.team_strength,50)::bigint * 18000
                             ) >= %s
                         AND (SELECT count(*) FROM world_player_catalog positional
                              WHERE positional.club_source_id=target.source_id
                                AND positional.position=%s) <= CASE WHEN %s='GK' THEN 2 ELSE 4 END
                       ORDER BY position_depth,abs(coalesce(target.team_strength,50)-%s),random()
                       LIMIT 24""",
                    (game_state_id,game_state_id,game_state_id,transfer_window_start,game_date,
                     candidate["position"],candidate["seller_source_id"],candidate["seller_league_code"],
                     game_state_id,managed_club_id,candidate["seller_strength"],candidate["overall"],
                     candidate["overall"],base_fee,candidate["position"],candidate["position"],
                     candidate["seller_strength"]),
                ).fetchall()
                buyer = None
                final_fee = base_fee
                for target in buyer_candidates:
                    if clubs_are_historic_rivals(candidate["seller_name"], target["club_name"]):
                        if random.random() >= 0.01:
                            continue
                    target_fee = base_fee
                    if str(candidate["seller_continent"] or "").upper() == "UEFA" and str(target["continent"] or "").upper() != "UEFA":
                        if int(candidate["age"] or 24) <= 23:
                            target_fee = max(target_fee, int(value * 1.8))
                        elif int(candidate["age"] or 24) <= 30:
                            target_fee = max(target_fee, int(value * 1.2))
                    if not _market_destination_allowed(
                        candidate["seller_continent"],target["continent"],target["country"],
                        int(candidate["age"] or 24),target_fee,value
                    ):
                        continue
                    if not ai_world_destination_allowed(
                        int(candidate["overall"] or 0),int(candidate["potential"] or 0),
                        int(candidate["seller_strength"] or 50),candidate["seller_country"],
                        candidate["seller_league"],int(candidate["seller_league_level"] or 1),
                        int(target["strength"] or 50),target["country"],target["league_name"],
                        int(target["buyer_league_level"] or 1),
                    ):
                        continue
                    estimated_budget=estimate_club_budget({
                        "team_strength":target["strength"],"country":target["country"],
                        "league_name":target["league_name"],
                        "league_level":target["buyer_league_level"],
                    })
                    # Reserve only 55% of the club's modeled funds for transfer fees in one window.
                    transfer_budget=max(1_500_000,int(estimated_budget*0.55))
                    if int(target["window_spend"] or 0)+target_fee>transfer_budget:
                        continue
                    buyer = target
                    final_fee = target_fee
                    break
                if not buyer:
                    continue
                arrival = game_date + timedelta(days=random.randint(2, 3))
                contract_end = date(arrival.year + random.randint(2, 4), 6, 30)
                conn.execute(
                    """INSERT INTO sm27_world_transfer_deals
                       (game_state_id,player_source_id,from_club_source_id,to_club_source_id,
                        deal_type,stage,transfer_fee,proposed_on,arrival_on,visible_on,contract_end)
                       VALUES (%s,%s,%s,%s,'permanent','pending_arrival',%s,%s,%s,%s,%s)""",
                    (game_state_id,source_id,seller_source_id,
                     buyer["source_id"],final_fee,game_date,arrival,arrival,contract_end),
                )
                seller_adjustments[seller_source_id] = seller_adjustments.get(seller_source_id, 0) - 1
                buyer_source_id = str(buyer["source_id"])
                seller_adjustments[buyer_source_id] = seller_adjustments.get(buyer_source_id, 0) + 1
                generated += 1
                if is_elite_candidate:
                    elite_generated += 1
                moved = True
                break
            if not moved:
                break

    conn.execute(
        """INSERT INTO sm27_world_transfer_window_runs
               (game_state_id,window_year,window_name,processed_on,transfers_generated)
           VALUES (%s,%s,%s,%s,%s)
           ON CONFLICT (game_state_id,window_year,window_name) DO UPDATE SET
               processed_on=EXCLUDED.processed_on,
               transfers_generated=sm27_world_transfer_window_runs.transfers_generated+EXCLUDED.transfers_generated""",
        (game_state_id,game_date.year,window,game_date,generated),
    )
    conn.execute(
        """UPDATE sm27_transfer_market_daily_runs
           SET world_transfers_generated=%s,updated_at=now()
           WHERE game_state_id=%s AND market_date=%s""",
        (generated,game_state_id,game_date),
    )

def transfer_negotiation_period_start(game_date: date) -> date:
    """Start of the most recent transfer window, kept locked until the next window."""
    return date(game_date.year, 1, 1) if game_date.month <= 5 else date(game_date.year, 6, 1)


def _transfer_window_name(game_date: date) -> str | None:
    if game_date.month in (6, 7, 8):
        return "summer"
    if game_date.month == 1:
        return "winter"
    return None


def _claim_transfer_market_day(
    conn: Connection, game_state_id: str, game_date: date, scope: str
) -> bool:
    columns = {"world": "world_processed", "career": "career_processed"}
    processed_column = columns.get(scope)
    if not processed_column:
        raise ValueError("Unknown transfer market scope")
    conn.execute(
        """INSERT INTO sm27_transfer_market_daily_runs (game_state_id,market_date)
           VALUES (%s,%s) ON CONFLICT (game_state_id,market_date) DO NOTHING""",
        (game_state_id, game_date),
    )
    claimed = conn.execute(
        f"""UPDATE sm27_transfer_market_daily_runs
            SET {processed_column}=true,updated_at=now()
            WHERE game_state_id=%s AND market_date=%s AND {processed_column}=false
            RETURNING game_state_id""",
        (game_state_id, game_date),
    ).fetchone()
    return claimed is not None


def _remaining_transfer_slots(conn: Connection, game_state_id: str, game_date: date) -> int:
    row = conn.execute(
        """SELECT
               (SELECT count(*) FROM sm27_world_transfer_deals
                WHERE game_state_id=%s AND proposed_on=%s
                  AND stage IN ('pending_arrival','completed'))
             + (SELECT count(*) FROM sm27_transfer_deals
                WHERE game_state_id=%s AND proposed_on=%s
                  AND stage IN ('pending_arrival','completed')) AS n""",
        (game_state_id,game_date,game_state_id,game_date),
    ).fetchone()
    return max(0,25-int(row["n"] or 0))


def process_ai_free_agent_signings(
    conn: Connection, game_state_id: str, game_date: date, managed_club_id: str
) -> int:
    """AI clubs may recruit free agents outside transfer windows, within squad and wage limits."""
    free_agents = conn.execute(
        """SELECT p.id,p.external_id,p.name,p.position,p.overall,p.potential,p.age,p.weekly_wage,p.market_value
           FROM players p
           WHERE p.game_state_id=%s AND p.club_id IS NULL
             AND (p.contract_end IS NULL OR p.contract_end<=%s)
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
             AND NOT EXISTS (
                 SELECT 1 FROM sm27_transfer_deals d
                 WHERE d.game_state_id=p.game_state_id AND d.player_source_id=p.external_id
                   AND d.stage IN ('club','player','pending_arrival')
             )
           ORDER BY p.overall DESC,p.market_value DESC LIMIT 30""",
        (game_state_id,game_date),
    ).fetchall()
    if not free_agents:
        return 0
    buyers = conn.execute(
        """SELECT c.id,c.name,c.reputation,c.budget,c.country,c.league,
                  coalesce(pool.league_level,1)::int AS league_level,
                  count(p.id)::int AS squad_size
           FROM clubs c
           LEFT JOIN sm27_club_pool pool ON pool.source_id=c.external_id
           LEFT JOIN players p
             ON p.game_state_id=c.game_state_id AND p.club_id=c.id
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
           WHERE c.game_state_id=%s AND c.id<>%s
           GROUP BY c.id,pool.league_level
           HAVING count(p.id)<30 AND c.budget>0
           ORDER BY c.reputation DESC,count(p.id)""",
        (game_state_id,managed_club_id),
    ).fetchall()
    if not buyers:
        return 0
    daily_limit = min(2,_remaining_transfer_slots(conn,game_state_id,game_date))
    if daily_limit<=0:
        return 0
    free_agents=list(free_agents)
    signed=0
    for player in free_agents:
        candidates=[]
        for buyer in buyers:
            buyer_budget=cap_ai_club_budget(conn,game_state_id,str(buyer["id"]),managed_club_id)
            buyer["budget"]=buyer_budget
            depth=conn.execute(
                """SELECT count(*)::int AS n FROM players
                   WHERE game_state_id=%s AND club_id=%s AND position=%s
                     AND coalesce(original_data->>'roster_excluded','false')<>'true'""",
                (game_state_id,buyer["id"],player["position"]),
            ).fetchone()
            if int(buyer["squad_size"] or 0)>=26 and int(depth["n"] or 0)>=3:
                continue
            player_ovr=int(player["overall"] or 40)
            player_potential=int(player.get("potential") or player_ovr)
            player_quality=max(player_ovr,min(99,player_potential-2))
            buyer_rep=int(buyer["reputation"] or 40)
            buyer_tier=league_market_tier(
                buyer.get("country"),buyer.get("league"),int(buyer.get("league_level") or 1)
            )
            # Global giants recruit established first-team quality, not low-rated squad fillers.
            if buyer_rep>=88 and buyer_tier<=1 and player_quality<70:
                continue
            if buyer_rep>=84 and buyer_tier<=1 and player_quality<66:
                continue
            # Elite free agents do not choose lower-division or low-reputation sides.
            if player_quality>=90 and (buyer_rep<84 or buyer_tier>1):
                continue
            if player_quality>=85 and (buyer_rep<80 or buyer_tier>1):
                continue
            if player_quality>=80 and (buyer_rep<72 or buyer_tier>2):
                continue
            if buyer_rep < player_quality-12:
                continue
            wage=estimated_weekly_wage(
                int(player["overall"] or 50),int(player["age"] or 24),
                int(buyer["reputation"] or 40),str(player["name"] or ""),
            )
            previous_wage=int(player.get("weekly_wage") or 0)
            if previous_wage>0:
                wage=min(wage,max(previous_wage,int(wage*1.15)))
            signing_bonus=min(1_500_000,wage*4)
            # Reserve enough budget for the signing bonus and two seasons of wages.
            if int(buyer["budget"] or 0)<signing_bonus+wage*52*2:
                continue
            positional_need=max(0,3-int(depth["n"] or 0))
            strength_gap=int(buyer["reputation"] or 40)-player_ovr
            chance=min(0.90,0.22+min(0.30,positional_need*0.10)+max(0,min(0.18,strength_gap*0.006)))
            candidates.append((chance,buyer,wage,signing_bonus,positional_need))
        candidates.sort(
            key=lambda item:(
                -league_market_tier(item[1].get("country"),item[1].get("league"),int(item[1].get("league_level") or 1)),
                int(item[1]["reputation"] or 0),item[4],int(item[1]["budget"] or 0),
            ),
            reverse=True,
        )
        for chance,buyer,wage,signing_bonus,_need in candidates:
            # One failed sporting fit does not send an elite free agent down the shortlist.
            if random.random()>chance:
                break
            arrival=game_date+timedelta(days=random.randint(2,3))
            conn.execute(
                """INSERT INTO sm27_transfer_deals
                   (game_state_id,player_id,player_source_id,selling_club_id,buying_club_id,
                    deal_type,stage,transfer_fee,weekly_wage_offer,signing_bonus,
                    proposed_on,accepted_on,arrival_on,visible_on,contract_years,last_message,is_ai)
                   VALUES (%s,%s,%s,NULL,%s,'permanent','pending_arrival',0,%s,%s,
                           %s,%s,%s,%s,3,%s,true)""",
                (game_state_id,player["id"],player["external_id"],buyer["id"],wage,signing_bonus,
                 game_date,game_date,arrival,arrival,
                 player["name"]+" согласовал переход в "+buyer["name"]),
            )
            conn.execute(
                "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
                (signing_bonus,buyer["id"],game_state_id),
            )
            buyer["budget"]=int(buyer["budget"] or 0)-signing_bonus
            buyer["squad_size"]=int(buyer["squad_size"] or 0)+1
            conn.execute(
                """INSERT INTO sm27_news_items
                   (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
                   VALUES (%s,%s,'transfer',%s,%s,%s,%s)
                   ON CONFLICT (game_state_id,event_key) DO NOTHING""",
                (game_state_id,"free-agent-agreed:"+str(player["id"]),
                 player["name"]+" согласовал переход в "+buyer["name"],
                 player["name"]+" согласовал контракт с клубом "+buyer["name"]+
                 ". Прибытие ожидается "+arrival.isoformat()+".",
                 game_date,player["external_id"]),
            )
            signed+=1
            break
        if signed>=daily_limit:
            break
    return signed



def ai_contract_renewal_probability(
    overall: int, potential: int, age: int, morale: int, club_reputation: int,
    transfer_listed: bool = False,
) -> float:
    """Deterministic quality/age-based renewal likelihood for AI-controlled clubs."""
    score = (
        0.62
        + (int(overall) - int(club_reputation) * 0.72) * 0.012
        + max(0, int(potential) - int(overall)) * 0.0025
        + (int(morale) - 50) * 0.002
        - max(0, int(age) - 29) * 0.025
        - (0.16 if transfer_listed else 0.0)
    )
    return float(clamp(score, 0.08, 0.96))


def ai_contract_renewal_roll(game_state_id: str, player_id: str, contract_end: date) -> float:
    digest = hashlib.sha256(
        f"{game_state_id}:{player_id}:{contract_end.isoformat()}:ai-contract".encode("utf-8")
    ).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF


def process_ai_contract_renewals(
    conn: Connection, game_state_id: str, game_date: date, managed_club_id: str,
) -> dict[str, int]:
    """Renew or decline AI players nearing expiry; the decision is persisted once per contract."""
    candidates = conn.execute(
        """SELECT p.id,p.external_id,p.name,p.club_id,p.overall,p.potential,p.age,p.morale,
                  p.weekly_wage,p.contract_end,p.transfer_listed,p.original_data,
                  c.reputation
           FROM players p
           JOIN clubs c ON c.id=p.club_id AND c.game_state_id=p.game_state_id
           WHERE p.game_state_id=%s AND p.club_id<>%s
             AND p.contract_end>=%s AND p.contract_end<=%s
             AND (p.loan_until IS NULL OR p.loan_until<=%s)
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
             AND (p.original_data->'sm27_ai_contract_decision'->>'contract_end')
                    IS DISTINCT FROM p.contract_end::text
             AND NOT EXISTS (
                 SELECT 1 FROM sm27_transfer_deals d
                 WHERE d.game_state_id=p.game_state_id AND d.player_source_id=p.external_id
                   AND d.stage IN ('club','player','pending_arrival')
             )
           ORDER BY p.contract_end,p.id
           FOR UPDATE OF p""",
        (game_state_id,managed_club_id,game_date-timedelta(days=120),
         game_date+timedelta(days=120),game_date),
    ).fetchall()
    renewed = 0
    declined = 0
    for raw in candidates:
        player = dict(raw)
        old_end = player["contract_end"]
        probability = ai_contract_renewal_probability(
            int(player.get("overall") or 50),int(player.get("potential") or 50),
            int(player.get("age") or 24),int(player.get("morale") or 50),
            int(player.get("reputation") or 50),bool(player.get("transfer_listed")),
        )
        keep = ai_contract_renewal_roll(game_state_id,str(player["id"]),old_end) < probability
        original_data = dict(player.get("original_data") or {})
        decision_date = min(game_date,old_end-timedelta(days=90))
        new_end = None
        old_wage = int(player.get("weekly_wage") or 0)
        new_wage = old_wage
        if keep:
            age = int(player.get("age") or 24)
            contract_years = 2 if age >= 31 else 3
            renewal_year = max(game_date.year+contract_years,old_end.year+1)
            new_end = date(renewal_year,6,30)
            if new_end <= old_end:
                new_end = date(old_end.year+1,6,30)
            wage_factor = clamp(
                1.0 + (int(player.get("overall") or 50)-int(player.get("reputation") or 50))*0.002
                + max(0,int(player.get("potential") or 50)-int(player.get("overall") or 50))*0.001,
                1.02,1.16,
            )
            new_wage = int(max(old_wage,round(old_wage*wage_factor/100)*100))
            original_data["sm27_ai_contract_decision"] = {
                "contract_end":old_end.isoformat(),"decision":"renewed",
                "decided_on":decision_date.isoformat(),"new_contract_end":new_end.isoformat(),
                "previous_weekly_wage":old_wage,"new_weekly_wage":new_wage,
                "retention_probability":round(probability,4),
            }
            conn.execute(
                """UPDATE players SET weekly_wage=%s,contract_end=%s,original_data=%s,updated_at=now()
                   WHERE id=%s AND game_state_id=%s""",
                (new_wage,new_end,Jsonb(original_data),player["id"],game_state_id),
            )
            conn.execute(
                """INSERT INTO sm27_contract_events
                   (game_state_id,player_id,club_id,action,occurred_on,amount_paid,
                    previous_weekly_wage,new_weekly_wage,previous_contract_end,new_contract_end,details)
                   VALUES (%s,%s,%s,'renewal',%s,0,%s,%s,%s,%s,%s)""",
                (game_state_id,player["id"],player["club_id"],game_date,old_wage,new_wage,
                 old_end,new_end,Jsonb({"source":"AI club contract renewal",
                                        "retention_probability":round(probability,4)})),
            )
            conn.execute(
                """INSERT INTO sm27_news_items
                   (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
                   VALUES (%s,%s,'transfer',%s,%s,%s,%s)
                   ON CONFLICT (game_state_id,event_key) DO NOTHING""",
                (game_state_id,
                 f"ai-contract-renewal:{player['id']}:{old_end.isoformat()}",
                 player["name"]+" продлил контракт",
                 player["name"]+" договорился с клубом о новом контракте до "+new_end.isoformat()+".",
                 game_date,player.get("external_id")),
            )
            renewed += 1
        else:
            original_data["sm27_ai_contract_decision"] = {
                "contract_end":old_end.isoformat(),"decision":"not_renewed",
                "decided_on":decision_date.isoformat(),"retention_probability":round(probability,4),
            }
            conn.execute(
                """UPDATE players SET original_data=%s,updated_at=now()
                   WHERE id=%s AND game_state_id=%s""",
                (Jsonb(original_data),player["id"],game_state_id),
            )
            declined += 1
    return {"renewed":renewed,"not_renewed":declined}


def process_career_transfer_market(
    conn: Connection, game_state_id: str, game_date: date, managed_club_id: str
) -> None:
    """Advance the save-scoped career market once for this exact in-game day."""
    save_context = {"id": game_state_id, "game_date": game_date, "managed_club_id": managed_club_id}
    if not _claim_transfer_market_day(conn, game_state_id, game_date, "career"):
        return
    # Cancel legacy AI deals addressed to the managed club before processing arrivals.
    unauthorized_arrivals=conn.execute(
        """SELECT d.id,d.player_id,d.player_source_id,d.transfer_fee,d.signing_bonus,
                  d.selling_club_id,d.buying_club_id,p.name AS player_name,
                  seller.name AS selling_club_name
           FROM sm27_transfer_deals d
           JOIN players p ON p.id=d.player_id AND p.game_state_id=d.game_state_id
           LEFT JOIN clubs seller ON seller.id=d.selling_club_id AND seller.game_state_id=d.game_state_id
           WHERE d.game_state_id=%s AND d.buying_club_id=%s
             AND d.is_ai IS TRUE AND d.stage='pending_arrival'
           ORDER BY d.arrival_on,d.created_at
           FOR UPDATE OF d""",
        (game_state_id,managed_club_id),
    ).fetchall()
    for unauthorized in unauthorized_arrivals:
        refund=int(unauthorized.get("transfer_fee") or 0)+int(unauthorized.get("signing_bonus") or 0)
        if refund:
            conn.execute(
                "UPDATE clubs SET budget=budget+%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
                (refund,managed_club_id,game_state_id),
            )
        conn.execute(
            """UPDATE sm27_transfer_deals
               SET stage='rejected',rejected_on=%s,
                   last_message='Автоматический трансфер отменён: переход в клуб менеджера требует его согласия',
                   updated_at=now()
               WHERE id=%s AND game_state_id=%s AND stage='pending_arrival' AND is_ai IS TRUE""",
            (game_date,unauthorized["id"],game_state_id),
        )
        news_body=(
            "Сделка с " + str(unauthorized.get("selling_club_name") or "бывшим клубом") +
            " отменена: менеджер не давал согласия на переход в свой клуб. " +
            ("Возвращено $" + f"{refund:,}".replace(",", " ") + "." if refund else "")
        )
        conn.execute(
            """UPDATE sm27_news_items
               SET event_key=%s,headline=%s,body=%s,occurred_on=%s
               WHERE game_state_id=%s AND event_key=%s""",
            ("transfer-auto-cancelled:"+str(unauthorized["id"]),
             "Автоматический трансфер отменён: "+str(unauthorized["player_name"]),
             news_body,game_date,game_state_id,
             "ai-transfer-agreed:"+str(unauthorized["id"])),
        )

    process_ai_contract_renewals(conn,game_state_id,game_date,managed_club_id)
    returned = conn.execute(
        """SELECT id,name,external_id,loan_original_wage FROM players
           WHERE game_state_id=%s AND loan_until IS NOT NULL AND loan_until<=%s
             AND loan_parent_club_id IS NOT NULL""",
        (game_state_id, game_date),
    ).fetchall()
    for player in returned:
        conn.execute(
            """UPDATE players SET club_id=loan_parent_club_id,
                       weekly_wage=coalesce(loan_original_wage,weekly_wage),
                       loan_parent_club_id=NULL,loan_until=NULL,loan_original_wage=NULL,updated_at=now()
               WHERE id=%s AND game_state_id=%s""",
            (player["id"], game_state_id),
        )
        conn.execute(
            """INSERT INTO sm27_news_items
               (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
               VALUES (%s,%s,'transfer',%s,%s,%s,%s)
               ON CONFLICT (game_state_id,event_key) DO NOTHING""",
            (game_state_id, "loan-return:" + str(player["id"]),
             player["name"] + " вернулся из аренды",
             player["name"] + " завершил арендное соглашение и вернулся в родной клуб.",
             game_date, player["external_id"]),
        )

    conn.execute(
        """UPDATE transfer_offers SET status='withdrawn'
           WHERE game_state_id=%s AND status='pending'
             AND expires_on IS NOT NULL AND expires_on<%s""",
        (game_state_id, game_date),
    )
    expired_contracts = conn.execute(
        """SELECT p.id,p.external_id,p.name FROM players p
           WHERE p.game_state_id=%s AND p.club_id IS NOT NULL AND p.contract_end<%s
             AND (p.loan_until IS NULL OR p.loan_until<=%s)
             AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
             AND NOT EXISTS (
                 SELECT 1 FROM sm27_transfer_deals d
                 WHERE d.game_state_id=p.game_state_id AND d.player_source_id=p.external_id
                   AND d.stage IN ('club','player','pending_arrival')
             )""",
        (game_state_id, game_date, game_date),
    ).fetchall()
    for player in expired_contracts:
        conn.execute(
            "UPDATE players SET club_id=NULL,release_clause=NULL,updated_at=now() WHERE id=%s AND game_state_id=%s",
            (player["id"], game_state_id),
        )
        conn.execute(
            """INSERT INTO sm27_news_items
               (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
               VALUES (%s,%s,'transfer',%s,%s,%s,%s)
               ON CONFLICT (game_state_id,event_key) DO NOTHING""",
            (game_state_id, "contract-expiry:" + str(player["id"]),
             player["name"] + " покинул клуб по окончании контракта",
             player["name"] + " стал свободным агентом после истечения контракта.",
             game_date, player["external_id"]),
        )

    due = conn.execute(
        """SELECT d.*,p.name AS player_name,seller.name AS seller_name,
                  buyer.name AS buyer_name,exchange_player.name AS exchange_player_name,
                  exchange_names.names AS exchange_player_names
           FROM sm27_transfer_deals d
           JOIN players p ON p.id=d.player_id
           LEFT JOIN players exchange_player ON exchange_player.id=d.exchange_player_id
             AND exchange_player.game_state_id=d.game_state_id
           LEFT JOIN LATERAL (
             SELECT array_agg(ep.name ORDER BY ep.name) AS names FROM players ep
             WHERE ep.game_state_id=d.game_state_id
               AND ep.id=ANY(coalesce(nullif(d.exchange_player_ids,'{}'::uuid[]),ARRAY[d.exchange_player_id]))
           ) exchange_names ON true
           LEFT JOIN clubs seller ON seller.id=d.selling_club_id
           LEFT JOIN clubs buyer ON buyer.id=d.buying_club_id
           WHERE d.game_state_id=%s AND d.stage='pending_arrival'
             AND d.arrival_on<=%s
           ORDER BY d.arrival_on,d.created_at""",
        (game_state_id, game_date),
    ).fetchall()
    for deal in due:
        arrival_date = deal["arrival_on"] or game_date
        if deal["deal_type"] == "loan":
            loan_end = arrival_date + timedelta(days=30 * int(deal["loan_months"] or 12))
            conn.execute(
                """UPDATE players SET club_id=%s,
                       training_focus=NULL,training_progress=0,training_last_date=NULL,
                       position_training_target=NULL,position_training_progress=0,
                       loan_original_wage=weekly_wage,
                       weekly_wage=CASE WHEN %s>0 THEN %s ELSE weekly_wage END,
                       loan_parent_club_id=%s,loan_until=%s,updated_at=now()
                   WHERE id=%s AND game_state_id=%s""",
                (deal["buying_club_id"], deal["weekly_wage_offer"], deal["weekly_wage_offer"],
                 deal["selling_club_id"], loan_end, deal["player_id"], game_state_id),
            )
            if deal["selling_club_id"]:
                conn.execute(
                    "UPDATE clubs SET budget=budget+%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
                    (deal["transfer_fee"], deal["selling_club_id"], game_state_id),
                )
        else:
            conn.execute(
                """UPDATE players SET club_id=%s,
                       training_focus=NULL,training_progress=0,training_last_date=NULL,
                       position_training_target=NULL,position_training_progress=0,
                       weekly_wage=CASE WHEN %s>0 THEN %s ELSE weekly_wage END,
                       contract_end=make_date(%s,6,30),contract_extension_option=%s,last_transfer_date=%s,
                       contract_signing_bonus=%s,appearance_bonus=%s,goal_bonus=%s,
                       clean_sheet_bonus=%s,
                       appearance_bonus_threshold=%s,appearance_bonus_paid=false,
                       goal_bonus_threshold=%s,goal_bonus_paid=false,
                       clean_sheet_bonus_threshold=%s,clean_sheet_bonus_paid=false,
                       contract_terms_start=%s,release_clause=NULLIF(%s,0),
                       updated_at=now()
                   WHERE id=%s AND game_state_id=%s""",
                (deal["buying_club_id"],deal["weekly_wage_offer"],deal["weekly_wage_offer"],
                 arrival_date.year+int(deal["contract_years"] or 3),bool(deal.get("contract_extension_option")),arrival_date,
                 deal["signing_bonus"],deal.get("appearance_bonus") or 0,
                 deal.get("goal_bonus") or 0,deal.get("clean_sheet_bonus") or 0,
                 deal.get("appearance_bonus_threshold") or 0,deal.get("goal_bonus_threshold") or 0,
                 deal.get("clean_sheet_bonus_threshold") or 0,arrival_date,
                 deal.get("release_clause_offer") or 0,deal["player_id"],game_state_id),
            )
            if deal["selling_club_id"] and deal["is_ai"]:
                conn.execute(
                    "UPDATE clubs SET budget=budget+%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
                    (deal["transfer_fee"], deal["selling_club_id"], game_state_id),
                )
            exchange_values=list(deal.get("exchange_player_ids") or [])
            if not exchange_values and deal.get("exchange_player_id"): exchange_values=[deal["exchange_player_id"]]
            if exchange_values and deal.get("selling_club_id"):
                received_id=str(deal["player_id"])
                for idx,value in enumerate(exchange_values):
                    exchange_id=str(value)
                    conn.execute(
                        """UPDATE players SET club_id=%s,last_transfer_date=%s,release_clause=NULL,
                             training_focus=NULL,training_progress=0,training_last_date=NULL,
                             position_training_target=NULL,position_training_progress=0,
                             transfer_listed=false,transfer_list_min_fee=NULL,transfer_listed_at=NULL,updated_at=now()
                           WHERE id=%s AND game_state_id=%s AND club_id=%s""",
                        (deal["selling_club_id"],arrival_date,exchange_id,game_state_id,deal["buying_club_id"]))
                    if idx==0:
                        conn.execute(
                            """UPDATE tactics SET
                                 starting_xi=CASE WHEN club_id=%s THEN array_replace(starting_xi,%s,%s) ELSE array_replace(starting_xi,%s,%s) END,
                                 bench=CASE WHEN club_id=%s THEN array_replace(bench,%s,%s) ELSE array_replace(bench,%s,%s) END,
                                 captain_id=CASE WHEN captain_id=%s THEN %s WHEN captain_id=%s THEN %s ELSE captain_id END,
                                 penalty_taker_id=CASE WHEN penalty_taker_id=%s THEN %s WHEN penalty_taker_id=%s THEN %s ELSE penalty_taker_id END,
                                 free_kick_taker_id=CASE WHEN free_kick_taker_id=%s THEN %s WHEN free_kick_taker_id=%s THEN %s ELSE free_kick_taker_id END,
                                 corner_taker_id=CASE WHEN corner_taker_id=%s THEN %s WHEN corner_taker_id=%s THEN %s ELSE corner_taker_id END,
                                 updated_at=now() WHERE game_state_id=%s AND club_id IN (%s,%s)""",
                            (deal["buying_club_id"],exchange_id,received_id,received_id,exchange_id,
                             deal["buying_club_id"],exchange_id,received_id,received_id,exchange_id,
                             exchange_id,received_id,received_id,exchange_id,exchange_id,received_id,received_id,exchange_id,
                             exchange_id,received_id,received_id,exchange_id,exchange_id,received_id,received_id,exchange_id,
                             game_state_id,deal["buying_club_id"],deal["selling_club_id"]))
                    else:
                        conn.execute(
                            """UPDATE tactics SET starting_xi=array_remove(starting_xi,%s),bench=array_remove(bench,%s),
                                 captain_id=CASE WHEN captain_id=%s THEN NULL ELSE captain_id END,
                                 penalty_taker_id=CASE WHEN penalty_taker_id=%s THEN NULL ELSE penalty_taker_id END,
                                 free_kick_taker_id=CASE WHEN free_kick_taker_id=%s THEN NULL ELSE free_kick_taker_id END,
                                 corner_taker_id=CASE WHEN corner_taker_id=%s THEN NULL ELSE corner_taker_id END,
                                 updated_at=now() WHERE game_state_id=%s AND club_id=%s""",
                            (exchange_id,exchange_id,exchange_id,exchange_id,exchange_id,exchange_id,game_state_id,deal["buying_club_id"]))
                        conn.execute(
                            """UPDATE tactics SET bench=CASE WHEN %s=ANY(bench) THEN bench ELSE array_append(bench,%s) END,
                                 updated_at=now() WHERE game_state_id=%s AND club_id=%s""",
                            (exchange_id,exchange_id,game_state_id,deal["selling_club_id"]))


        conn.execute(
            """UPDATE sm27_transfer_deals SET stage='completed',visible_on=%s,
                   last_message=%s,updated_at=now() WHERE id=%s""",
            (arrival_date,
             deal["player_name"] + " прибыл в " + (deal["buyer_name"] or "новый клуб"),
             deal["id"]),
        )
        headline = (
            deal["player_name"] + " перешёл в " + (deal["buyer_name"] or "новый клуб")
            if deal["deal_type"] == "permanent"
            else deal["player_name"] + " арендован клубом " + (deal["buyer_name"] or "новый клуб")
        )
        exchange_names=list(deal.get("exchange_player_names") or [])
        if not exchange_names and deal.get("exchange_player_name"): exchange_names=[deal["exchange_player_name"]]
        if exchange_names: headline += " · обмен на " + ", ".join(exchange_names)
        body = (
            (deal["seller_name"] or "Свободный агент") + " → " + (deal["buyer_name"] or "новый клуб")
            + ". Сумма: $" + f"{int(deal['transfer_fee'] or 0):,}".replace(",", " ")
            + (". Обмен: " + ", ".join(exchange_names) if exchange_names else "")
            + (f". Аренда на {deal['loan_months']} мес." if deal["deal_type"] == "loan" else "")
        )
        conn.execute(
            """INSERT INTO sm27_news_items
               (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
               VALUES (%s,%s,'transfer',%s,%s,%s,%s)
               ON CONFLICT (game_state_id,event_key) DO NOTHING""",
            (game_state_id, "transfer-arrived:" + str(deal["id"]), headline, body,
             arrival_date, deal["player_source_id"]),
        )

    due_payments = conn.execute(
        """SELECT id,buyer_club_id,seller_club_id,amount
           FROM sm27_transfer_payments
           WHERE game_state_id=%s AND paid_on IS NULL AND due_on<=%s
           ORDER BY due_on,id""",
        (game_state_id, game_date),
    ).fetchall()
    for payment in due_payments:
        buyer_budget = conn.execute(
            "SELECT budget FROM clubs WHERE id=%s AND game_state_id=%s FOR UPDATE",
            (payment["buyer_club_id"], game_state_id),
        ).fetchone()
        if not buyer_budget or int(buyer_budget["budget"] or 0) < int(payment["amount"] or 0):
            continue
        conn.execute(
            "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
            (payment["amount"], payment["buyer_club_id"], game_state_id),
        )
        if payment["seller_club_id"]:
            conn.execute(
                "UPDATE clubs SET budget=budget+%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
                (payment["amount"], payment["seller_club_id"], game_state_id),
            )
        conn.execute(
            "UPDATE sm27_transfer_payments SET paid_on=%s WHERE id=%s AND paid_on IS NULL",
            (game_date, payment["id"]),
        )

    process_world_transfer_market(conn, game_state_id, game_date, managed_club_id)
    process_ai_free_agent_signings(conn,game_state_id,game_date,managed_club_id)

    window = _transfer_window_name(game_date)
    if not window:
        return
    transfer_window_start=date(game_date.year,1,1) if window=="winter" else date(game_date.year,6,1)
    spend_rows=conn.execute(
        """SELECT source_id,sum(spend)::bigint AS spent FROM (
               SELECT buyer.external_id AS source_id,sum(d.transfer_fee)::bigint AS spend
               FROM sm27_transfer_deals d
               JOIN clubs buyer ON buyer.id=d.buying_club_id AND buyer.game_state_id=d.game_state_id
               WHERE d.game_state_id=%s AND d.is_ai IS TRUE
                 AND d.stage IN ('pending_arrival','completed')
                 AND d.proposed_on>=%s AND d.proposed_on<=%s
                 AND buyer.external_id IS NOT NULL
               GROUP BY buyer.external_id
               UNION ALL
               SELECT d.to_club_source_id AS source_id,sum(d.transfer_fee)::bigint AS spend
               FROM sm27_world_transfer_deals d
               WHERE d.game_state_id=%s AND d.stage IN ('pending_arrival','completed')
                 AND d.deal_type='permanent'
                 AND d.proposed_on>=%s AND d.proposed_on<=%s
               GROUP BY d.to_club_source_id
           ) all_spend GROUP BY source_id""",
        (game_state_id,transfer_window_start,game_date,
         game_state_id,transfer_window_start,game_date),
    ).fetchall()
    ai_window_spend={str(row["source_id"]):int(row["spent"] or 0) for row in spend_rows}
    target_count = min(random.randint(5, 6),_remaining_transfer_slots(conn,game_state_id,game_date))
    elite_target_count = min(random.randint(1, 2),target_count)
    elite_generated = 0
    generated = 0
    offers_generated = 0
    for _ in range(target_count):
        candidates = conn.execute(
            """SELECT p.id,p.external_id,p.name,p.club_id,p.position,p.overall,p.potential,p.age,
                      p.weekly_wage,p.market_value,
                      seller.reputation AS seller_reputation,seller.name AS seller_name,seller.league AS seller_league,
                      seller.country AS seller_country,seller.external_id AS seller_source_id,
                      coalesce(seller_pool.continent,'UEFA') AS seller_continent,
                      seller_pool.league_code AS seller_league_code,
                       coalesce(seller_pool.league_level,1)::int AS seller_league_level,
                      (SELECT count(*) FROM players squad
                       WHERE squad.game_state_id=p.game_state_id AND squad.club_id=p.club_id
                         AND coalesce(squad.original_data->>'roster_excluded','false')<>'true') AS squad_size,
                      (SELECT count(*) FROM sm27_transfer_deals d
                       JOIN players pending ON pending.game_state_id=d.game_state_id
                         AND pending.external_id=d.player_source_id AND pending.club_id=d.selling_club_id
                       WHERE d.game_state_id=p.game_state_id AND d.selling_club_id=p.club_id
                         AND d.stage='pending_arrival') AS pending_departures,
                      (SELECT count(*) FROM players gk
                       WHERE gk.game_state_id=p.game_state_id AND gk.club_id=p.club_id
                         AND gk.position='GK'
                         AND coalesce(gk.original_data->>'roster_excluded','false')<>'true') AS goalkeeper_count,
                      (SELECT count(*) FROM sm27_transfer_deals d
                       JOIN players pending ON pending.game_state_id=d.game_state_id
                         AND pending.external_id=d.player_source_id AND pending.club_id=d.selling_club_id
                       WHERE d.game_state_id=p.game_state_id AND d.selling_club_id=p.club_id
                         AND pending.position='GK' AND d.stage='pending_arrival') AS pending_goalkeeper_departures
               FROM players p
               JOIN clubs seller ON seller.id=p.club_id
               LEFT JOIN sm27_club_pool seller_pool ON seller_pool.source_id=seller.external_id
               WHERE p.game_state_id=%s AND p.club_id<>%s AND p.market_value>100000
                 AND (p.loan_until IS NULL OR p.loan_until<=%s)
                 AND (p.last_transfer_date IS NULL OR p.last_transfer_date<=%s-interval '6 months')
                 AND NOT EXISTS (
                     SELECT 1 FROM sm27_transfer_deals active
                     WHERE active.game_state_id=p.game_state_id
                       AND active.player_source_id=p.external_id
                       AND active.stage IN ('club','player','pending_arrival')
                 )
               ORDER BY CASE
                          WHEN coalesce(p.overall,0)>=85 AND coalesce(p.market_value,0)>=50000000
                          THEN 0 ELSE 1 END,
                        (
                           CASE WHEN coalesce(p.age,24)<=23 THEN 18 ELSE GREATEST(0,32-coalesce(p.age,32)) END
                           + GREATEST(0,coalesce(p.potential,p.overall)-p.overall)*0.85
                           + p.overall*0.10 + random()*10
                        ) DESC LIMIT 120""",
            (game_state_id, managed_club_id, game_date, game_date),
        ).fetchall()
        if not candidates:
            break
        moved = False
        elite_candidates = [
            candidate for candidate in candidates
            if int(candidate["overall"] or 0)>=85 and int(candidate["market_value"] or 0)>=50_000_000
        ]
        elite_source_ids = {str(candidate["id"]) for candidate in elite_candidates}
        regular_candidates = [
            candidate for candidate in candidates if str(candidate["id"]) not in elite_source_ids
        ]
        random.shuffle(elite_candidates)
        random.shuffle(regular_candidates)
        candidates = elite_candidates + regular_candidates
        for candidate in candidates:
            is_elite_candidate = (
                int(candidate["overall"] or 0)>=85 and int(candidate["market_value"] or 0)>=50_000_000
            )
            if is_elite_candidate and elite_generated>=elite_target_count:
                continue
            if int(candidate["squad_size"] or 0) <= 16:
                continue
            remaining_squad = int(candidate["squad_size"] or 0) - int(candidate.get("pending_departures") or 0)
            remaining_goalkeepers = int(candidate.get("goalkeeper_count") or 0) - int(candidate.get("pending_goalkeeper_departures") or 0)
            if remaining_squad <= 16:
                continue
            if str(candidate.get("position") or "").upper() == "GK" and remaining_goalkeepers <= 1:
                continue
            fee = max(50000, int(int(candidate["market_value"]) * random.uniform(0.82, 1.28)))
            buyer = None
            selected_buyer_source_id = ""
            try_external = bool(candidate.get("seller_source_id") and candidate.get("seller_league_code")
                                and random.random() < 0.68)
            if try_external:
                external_buyers = conn.execute(
                    """SELECT target.source_id,target.club_name,target.country,target.continent,
                              target.league_name,target.league_code,
                              coalesce(target.league_level,1)::int AS buyer_league_level,
                              coalesce(target.team_strength,50)::int AS reputation,
                              (SELECT count(*) FROM world_player_catalog positional
                               WHERE positional.club_source_id=target.source_id
                                 AND positional.position=%s)::int AS position_depth
                       FROM sm27_club_pool target
                       WHERE target.has_squad IS TRUE
                         AND target.source_id<>%s
                         AND target.league_code<>%s
                         AND NOT EXISTS (
                             SELECT 1 FROM clubs managed_club
                             WHERE managed_club.game_state_id=%s
                               AND managed_club.id=%s
                               AND managed_club.external_id=target.source_id
                         )
                         AND coalesce(target.squad_count,0) BETWEEN 17 AND 31
                         AND coalesce(target.team_strength,50) BETWEEN %s-25 AND %s+24
                         AND GREATEST(350000::bigint,
                             coalesce(target.team_strength,50)::numeric *
                             coalesce(target.team_strength,50)::numeric * 14000 *
                             CASE
                               WHEN lower(coalesce(target.country,'')) IN ('england','spain','germany','italy','france') THEN 1.0
                               WHEN lower(coalesce(target.country,''))='united kingdom' AND position('premier league' IN lower(coalesce(target.league_name,'')))>0 THEN 1.0
                               WHEN lower(coalesce(target.country,''))='united kingdom' AND position('championship' IN lower(coalesce(target.league_name,'')))>0 THEN 0.55
                               WHEN lower(coalesce(target.country,''))='united kingdom' AND position('scottish' IN lower(coalesce(target.league_name,'')))>0 THEN 0.45
                               WHEN lower(coalesce(target.country,'')) IN ('portugal','netherlands','turkey','russia') THEN 0.68
                               WHEN lower(coalesce(target.country,'')) IN ('belgium','austria','switzerland','denmark','norway','sweden','greece','ukraine','poland','scotland') THEN 0.45
                               WHEN lower(coalesce(target.country,'')) IN ('israel','cyprus','malta','bulgaria','croatia','serbia','romania','slovenia') THEN 0.28
                               ELSE 0.32
                             END *
                             power(0.58::numeric,GREATEST(0,LEAST(4,coalesce(target.league_level,1)::int-1))) *
                             CASE WHEN position('championship' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('segunda' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('serie b' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('ligue 2' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('2. bundesliga' IN lower(coalesce(target.league_name,'')))>0
                                  THEN 0.62 ELSE 1.0 END) >= %s
                         AND (SELECT count(*) FROM world_player_catalog positional
                              WHERE positional.club_source_id=target.source_id
                                AND positional.position=%s) <= CASE WHEN %s='GK' THEN 2 ELSE 4 END
                       ORDER BY position_depth,random() LIMIT 24""",
                    (candidate["position"],candidate["seller_source_id"],candidate["seller_league_code"],
                     game_state_id,managed_club_id,
                     candidate["overall"],candidate["overall"],fee,candidate["position"],candidate["position"]),
                ).fetchall()
                for target in external_buyers:
                    if clubs_are_historic_rivals(candidate["seller_name"],target["club_name"]) and random.random()>=0.01:
                        continue
                    seller_tier=league_market_tier(candidate.get("seller_country"),candidate.get("seller_league"),int(candidate.get("seller_league_level") or 1))
                    buyer_tier=league_market_tier(target.get("country"),target.get("league_name"),int(target.get("buyer_league_level") or 1))
                    if not ai_world_destination_allowed(
                        int(candidate["overall"] or 0),int(candidate["potential"] or 0),
                        int(candidate["seller_reputation"] or 50),candidate.get("seller_country"),
                        candidate.get("seller_league"),int(candidate.get("seller_league_level") or 1),
                        int(target.get("reputation") or 50),target.get("country"),
                        target.get("league_name"),int(target.get("buyer_league_level") or 1),
                    ):
                        continue
                    if buyer_tier>seller_tier:
                        if int(candidate["overall"] or 0)>=70 or int(candidate["potential"] or 0)>=75 or random.random()>=0.005:
                            continue
                    elif buyer_tier<seller_tier and random.random()>=0.48:
                        continue
                    target_fee=fee
                    if str(candidate["seller_continent"] or "").upper()=="UEFA" and str(target["continent"] or "").upper()!="UEFA":
                        if int(candidate["age"] or 24)<=23:
                            target_fee=max(target_fee,int(candidate["market_value"]*1.8))
                        elif int(candidate["age"] or 24)<=30:
                            target_fee=max(target_fee,int(candidate["market_value"]*1.2))
                    if not _market_destination_allowed(candidate["seller_continent"],target["continent"],
                                                       target["country"],int(candidate["age"] or 24),
                                                       target_fee,int(candidate["market_value"] or 1)):
                        continue
                    target_budget=estimate_club_budget({"team_strength":target["reputation"],"country":target["country"],
                                                        "league_name":target["league_name"],"league_level":target["buyer_league_level"]})
                    target_window_limit=int(
                        target_budget*ai_transfer_window_budget_share(
                            int(target["reputation"] or 50),target["country"],target["league_name"],
                            int(target["buyer_league_level"] or 1)
                        )
                    )
                    if target_budget<target_fee or ai_window_spend.get(str(target["source_id"]),0)+target_fee>target_window_limit:
                        continue
                    imported_id=_ensure_market_club_identity_in_save(conn,save_context,target["source_id"])
                    buyer=conn.execute(
                        "SELECT id,name,reputation,budget FROM clubs WHERE id=%s AND game_state_id=%s",
                        (imported_id,game_state_id),
                    ).fetchone()
                    if buyer:
                        buyer_budget=cap_ai_club_budget(conn,game_state_id,str(imported_id),managed_club_id)
                        if buyer_budget<target_fee:
                            buyer=None
                    if buyer and int(buyer["budget"] or 0)>=target_fee:
                        fee=target_fee
                        selected_buyer_source_id=str(target["source_id"])
                        break
                    buyer=None
            if buyer is None:
                internal_buyers = conn.execute(
                    """SELECT c.id,c.external_id AS source_id,c.name,c.reputation,c.budget,count(p.id)::int AS squad_size,
                              c.country,c.league,coalesce(pool.league_level,1)::int AS buyer_league_level
                       FROM clubs c
                       LEFT JOIN sm27_club_pool pool ON pool.source_id=c.external_id
                       LEFT JOIN players p
                         ON p.game_state_id=c.game_state_id AND p.club_id=c.id
                         AND coalesce(p.original_data->>'roster_excluded','false')<>'true'
                       WHERE c.game_state_id=%s AND c.id<>%s AND c.id<>%s
                       GROUP BY c.id,pool.league_level
                       HAVING count(p.id)<32 AND c.budget>=%s
                          AND abs(c.reputation-%s)<=28
                          AND count(p.id) FILTER (WHERE p.position=%s) <=
                              CASE WHEN %s='GK' THEN 1 ELSE 4 END
                       ORDER BY CASE WHEN lower(coalesce(c.league,''))=lower(coalesce(%s,'')) THEN 1 ELSE 0 END,
                                count(p.id) FILTER (WHERE p.position=%s),random() LIMIT 24""",
                    (game_state_id,candidate["club_id"],managed_club_id,fee,candidate["seller_reputation"],
                     candidate["position"],candidate["position"],candidate["seller_league"],candidate["position"]),
                ).fetchall()
                for club in internal_buyers:
                    if clubs_are_historic_rivals(candidate["seller_name"],club["name"]) and random.random()>=0.01:
                        continue
                    buyer_budget=cap_ai_club_budget(conn,game_state_id,str(club["id"]),managed_club_id)
                    if buyer_budget<fee:
                        continue
                    buyer_tier=league_market_tier(club.get("country"),club.get("league"),int(club.get("buyer_league_level") or 1))
                    if not ai_world_destination_allowed(
                        int(candidate["overall"] or 0),int(candidate["potential"] or 0),
                        int(candidate["seller_reputation"] or 50),candidate.get("seller_country"),
                        candidate.get("seller_league"),int(candidate.get("seller_league_level") or 1),
                        int(club.get("reputation") or 50),club.get("country"),club.get("league"),
                        int(club.get("buyer_league_level") or 1),
                    ):
                        continue
                    club_model_budget=estimate_club_budget({
                        "team_strength":club.get("reputation"),"country":club.get("country"),
                        "league_name":club.get("league"),"league_level":club.get("buyer_league_level") or 1,
                    })
                    club_window_limit=int(
                        club_model_budget*ai_transfer_window_budget_share(
                            int(club.get("reputation") or 50),club.get("country"),club.get("league"),
                            int(club.get("buyer_league_level") or 1)
                        )
                    )
                    if ai_window_spend.get(str(club.get("source_id") or ""),0)+fee>club_window_limit:
                        continue
                    seller_tier=league_market_tier(
                        candidate.get("seller_country"),candidate.get("seller_league"),
                        int(candidate.get("seller_league_level") or 1)
                    )
                    if buyer_tier>seller_tier and (
                        int(candidate["overall"] or 0)>=70 or int(candidate["potential"] or 0)>=75
                        or random.random()>=0.005
                    ):
                        continue
                    buyer=club
                    selected_buyer_source_id=str(club.get("source_id") or "")
                    break
            if not buyer:
                continue
            arrival = game_date + timedelta(days=random.randint(2, 3))
            created = conn.execute(
                """INSERT INTO sm27_transfer_deals
                   (game_state_id,player_id,player_source_id,selling_club_id,buying_club_id,
                    deal_type,stage,transfer_fee,weekly_wage_offer,proposed_on,accepted_on,
                    arrival_on,visible_on,last_message,is_ai)
                   VALUES (%s,%s,%s,%s,%s,'permanent','pending_arrival',%s,0,%s,%s,%s,%s,%s,true)
                   RETURNING id""",
                (game_state_id, candidate["id"], candidate["external_id"], candidate["club_id"],
                 buyer["id"], fee, game_date, game_date, arrival, arrival,
                 candidate["name"] + " переходит в " + buyer["name"]),
            ).fetchone()
            conn.execute(
                "UPDATE clubs SET budget=budget-%s,updated_at=now() WHERE id=%s AND game_state_id=%s",
                (fee, buyer["id"], game_state_id),
            )
            if selected_buyer_source_id:
                ai_window_spend[selected_buyer_source_id]=ai_window_spend.get(selected_buyer_source_id,0)+fee
            conn.execute(
                """INSERT INTO sm27_news_items
                   (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
                   VALUES (%s,%s,'transfer',%s,%s,%s,%s)
                   ON CONFLICT (game_state_id,event_key) DO NOTHING""",
                (game_state_id, "ai-transfer-agreed:" + str(created["id"]),
                 candidate["name"] + " согласовал переход в " + buyer["name"],
                 candidate["seller_name"] + " и " + buyer["name"] +
                 " договорились о трансфере за $" + f"{fee:,}".replace(",", " ") +
                 ". Прибытие ожидается через 2–3 игровых дня.",
                 game_date, candidate["external_id"]),
            )
            generated += 1
            if is_elite_candidate:
                elite_generated += 1
            moved = True
            break
        if not moved:
            break

    # Incoming offers are based on squad need and player upside, not an OVR-only shortlist.
    month_start = game_date.replace(day=1)
    month_next = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_offer_count = conn.execute(
        """SELECT count(*)::int AS n FROM transfer_offers
           WHERE game_state_id=%s AND selling_club_id=%s
             AND CASE
                   WHEN coalesce(terms->>'game_date','') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                   THEN (terms->>'game_date')::date ELSE offered_at::date
                 END >= %s
             AND CASE
                   WHEN coalesce(terms->>'game_date','') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                   THEN (terms->>'game_date')::date ELSE offered_at::date
                 END < %s""",
        (game_state_id,managed_club_id,month_start,month_next),
    ).fetchone()
    offers_needed = max(0,5-int(month_offer_count["n"] or 0))
    daily_offer_target = min(1,offers_needed)
    if daily_offer_target:
        managed_players = conn.execute(
            """SELECT p.id,p.external_id,p.name,p.overall,p.potential,p.age,p.position,
                      p.market_value,p.weekly_wage,p.transfer_listed,p.transfer_list_min_fee,c.reputation,c.name AS seller_name,
                      c.external_id AS seller_source_id,
                      coalesce(pool.continent,'UEFA') AS seller_continent,
                       coalesce(pool.league_level,1)::int AS seller_league_level,
                      c.country AS seller_country,c.league AS seller_league
               FROM players p
               JOIN clubs c ON c.id=p.club_id
               LEFT JOIN sm27_club_pool pool ON pool.source_id=c.external_id
               WHERE p.game_state_id=%s AND p.club_id=%s
                 AND p.market_value>=250000
                 AND (p.last_transfer_date IS NULL OR p.last_transfer_date<=%s-interval '6 months')
                 AND (SELECT count(*) FROM players x
                      WHERE x.game_state_id=p.game_state_id AND x.club_id=p.club_id)>16
                 AND NOT EXISTS (
                     SELECT 1 FROM transfer_offers o
                     WHERE o.game_state_id=p.game_state_id AND o.player_id=p.id
                       AND o.status IN ('pending','negotiating','accepted')
                 )
               ORDER BY p.transfer_listed DESC,(
                   CASE WHEN p.age<=23 THEN 22 ELSE GREATEST(0,36-p.age) END
                   + GREATEST(0,p.potential-p.overall)*0.9
                   + p.overall*0.12 + random()*12
               ) DESC LIMIT 30""",
            (game_state_id, managed_club_id, game_date),
        ).fetchall()
        random.shuffle(managed_players)
        bidder_created = False
        for managed in managed_players:
            amount = int(managed["market_value"] * random.uniform(1.08,1.38))
            if managed.get("transfer_listed") and int(managed.get("transfer_list_min_fee") or 0)>amount:
                amount = int(managed["transfer_list_min_fee"])
            bidders = conn.execute(
                """SELECT target.source_id,target.club_name,target.country,target.continent,
                          target.league_name,coalesce(target.league_level,1)::int AS buyer_league_level,
                          coalesce(target.team_strength,50)::int AS strength,
                          (SELECT count(*) FROM world_player_catalog positional
                           WHERE positional.club_source_id=target.source_id
                             AND positional.position=%s)::int AS position_depth
                   FROM sm27_club_pool target
                   WHERE target.has_squad IS TRUE
                     AND target.source_id<>%s
                     AND target.league_code<>(SELECT league_code FROM sm27_club_pool WHERE source_id=%s)
                     AND coalesce(target.squad_count,0) BETWEEN 17 AND 31
                     AND coalesce(target.team_strength,50)>=%s-18
                     AND GREATEST(350000::bigint,
                         coalesce(target.team_strength,50)::numeric *
                             coalesce(target.team_strength,50)::numeric * 14000 *
                             CASE
                               WHEN lower(coalesce(target.country,'')) IN ('england','spain','germany','italy','france') THEN 1.0
                               WHEN lower(coalesce(target.country,''))='united kingdom' AND position('premier league' IN lower(coalesce(target.league_name,'')))>0 THEN 1.0
                               WHEN lower(coalesce(target.country,''))='united kingdom' AND position('championship' IN lower(coalesce(target.league_name,'')))>0 THEN 0.55
                               WHEN lower(coalesce(target.country,''))='united kingdom' AND position('scottish' IN lower(coalesce(target.league_name,'')))>0 THEN 0.45
                               WHEN lower(coalesce(target.country,'')) IN ('portugal','netherlands','turkey','russia') THEN 0.68
                               WHEN lower(coalesce(target.country,'')) IN ('belgium','austria','switzerland','denmark','norway','sweden','greece','ukraine','poland','scotland') THEN 0.45
                               WHEN lower(coalesce(target.country,'')) IN ('israel','cyprus','malta','bulgaria','croatia','serbia','romania','slovenia') THEN 0.28
                               ELSE 0.32
                             END *
                             power(0.58::numeric,GREATEST(0,LEAST(4,coalesce(target.league_level,1)::int-1))) *
                             CASE WHEN position('championship' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('segunda' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('serie b' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('ligue 2' IN lower(coalesce(target.league_name,'')))>0
                                       OR position('2. bundesliga' IN lower(coalesce(target.league_name,'')))>0
                                  THEN 0.62 ELSE 1.0 END) >= %s
                     AND (SELECT count(*) FROM world_player_catalog positional
                          WHERE positional.club_source_id=target.source_id
                            AND positional.position=%s)<=4
                   ORDER BY position_depth,random() LIMIT 32""",
                (managed["position"],managed["seller_source_id"],managed["seller_source_id"],managed["overall"],
                 amount,managed["position"]),
            ).fetchall()
            for target in bidders:
                if clubs_are_historic_rivals(managed["seller_name"],target["club_name"]) and random.random()>=0.01:
                    continue
                seller_tier=league_market_tier(managed.get("seller_country"),managed.get("seller_league"),int(managed.get("seller_league_level") or 1))
                buyer_tier=league_market_tier(target.get("country"),target.get("league_name"),int(target.get("buyer_league_level") or 1))
                if buyer_tier>seller_tier:
                    if int(managed["overall"] or 0)>=70 or int(managed["potential"] or 0)>=75 or random.random()>=0.005:
                        continue
                elif buyer_tier<seller_tier and random.random()>=0.48:
                    continue
                target_amount=amount
                if str(managed["seller_continent"] or "").upper()=="UEFA" and str(target["continent"] or "").upper()!="UEFA":
                    if int(managed["age"] or 24)<=23:
                        target_amount=max(target_amount,int(managed["market_value"]*1.8))
                    elif int(managed["age"] or 24)<=30:
                        target_amount=max(target_amount,int(managed["market_value"]*1.2))
                if not _market_destination_allowed(managed["seller_continent"],target["continent"],
                                                   target["country"],int(managed["age"] or 24),
                                                   target_amount,int(managed["market_value"] or 1)):
                    continue
                imported_id=_ensure_market_club_identity_in_save(conn,save_context,target["source_id"])
                interested=conn.execute(
                    "SELECT id,name,budget FROM clubs WHERE id=%s AND game_state_id=%s",
                    (imported_id,game_state_id),
                ).fetchone()
                if interested:
                    interested_budget=cap_ai_club_budget(conn,game_state_id,str(imported_id),managed_club_id)
                    if interested_budget<target_amount:
                        interested=None
                if not interested or int(interested["budget"] or 0)<target_amount:
                    continue
                expires_on=game_date+timedelta(days=random.randint(7,14))
                conn.execute(
                    """INSERT INTO transfer_offers
                       (game_state_id,player_id,buying_club_id,selling_club_id,offer_amount,
                        status,offered_at,expires_at,expires_on,terms)
                       VALUES (%s,%s,%s,%s,%s,'pending',now(),NULL,%s,%s)""",
                    (game_state_id,managed["id"],interested["id"],managed_club_id,
                     target_amount,expires_on,
                     Jsonb({"kind":"ai_incoming_offer","game_date":game_date.isoformat(),
                            "expires_on":expires_on.isoformat(),"need_position":managed["position"],
                            "scouting_reason":"positional_need_and_potential"})),
                )
                offers_generated+=1
                conn.execute(
                    """INSERT INTO sm27_news_items
                       (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
                       VALUES (%s,%s,'transfer',%s,%s,%s,%s)
                       ON CONFLICT (game_state_id,event_key) DO NOTHING""",
                    (game_state_id,"ai-offer:"+str(managed["id"])+":"+game_date.isoformat(),
                     interested["name"]+" сделал предложение по "+managed["name"],
                     "Клуб изучил состав, потребность по позиции и потенциал игрока. Официальное предложение: $"+
                     f"{target_amount:,}".replace(",", " ")+"; решение остаётся за руководством.",
                     game_date,managed["external_id"]),
                )
                bidder_created=True
                break
            if bidder_created and offers_generated>=daily_offer_target:
                break
    conn.execute(
        """INSERT INTO sm27_transfer_window_runs
               (game_state_id,window_year,window_name,processed_on,transfers_generated)
           VALUES (%s,%s,%s,%s,%s)
           ON CONFLICT (game_state_id,window_year,window_name) DO UPDATE SET
               processed_on=EXCLUDED.processed_on,
               transfers_generated=sm27_transfer_window_runs.transfers_generated+EXCLUDED.transfers_generated""",
        (game_state_id,game_date.year,window,game_date,generated),
    )
    conn.execute(
        """UPDATE sm27_transfer_market_daily_runs
           SET career_transfers_generated=%s,offers_generated=%s,updated_at=now()
           WHERE game_state_id=%s AND market_date=%s""",
        (generated,offers_generated,game_state_id,game_date),
    )



def announce_clinched_league_titles(conn: Connection, game_state_id: str, season: str, match_date: date) -> int:
    """Publish league champions as soon as every rival's maximum possible points fall short."""
    leagues = conn.execute(
        """SELECT t.id AS tournament_id,t.name
           FROM tournaments t JOIN club_tournaments ct ON ct.tournament_id=t.id
           WHERE ct.game_state_id=%s AND ct.season=%s AND t.tournament_type='league'
           GROUP BY t.id,t.name ORDER BY t.name""",
        (game_state_id,season),
    ).fetchall()
    announced = 0
    for league in leagues:
        table = conn.execute(
            """SELECT c.id AS club_id,c.name,ct.points,ct.goal_difference,ct.goals_for,
                      count(f.id) FILTER (WHERE f.status='scheduled')::int AS remaining
               FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
               LEFT JOIN fixtures f
                 ON f.game_state_id=ct.game_state_id AND f.tournament_id=ct.tournament_id
                AND f.season=ct.season AND f.status='scheduled'
                AND (f.home_club_id=ct.club_id OR f.away_club_id=ct.club_id)
               WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
               GROUP BY c.id,c.name,ct.points,ct.goal_difference,ct.goals_for
               ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,ct.goals_for DESC,c.name""",
            (game_state_id,league["tournament_id"],season),
        ).fetchall()
        if len(table)<2:
            continue
        leader=table[0]
        if any(int(leader["points"] or 0) <= int(rival["points"] or 0) + 3*int(rival["remaining"] or 0) for rival in table[1:]):
            continue
        event_key=f"champion:{league['tournament_id']}:{season}"
        headline=f"{leader['name']} досрочно выиграл(а) {league['name']}!"
        body=(f"{leader['name']} математически обеспечил(а) чемпионский титул в турнире «{league['name']}» сезона {season}. "
              "Ни один соперник уже не может набрать больше очков.")
        inserted=conn.execute(
            """INSERT INTO sm27_news_items
               (game_state_id,event_key,category,headline,body,occurred_on)
               VALUES (%s,%s,'tournament',%s,%s,%s)
               ON CONFLICT (game_state_id,event_key) DO NOTHING RETURNING id""",
            (game_state_id,event_key,headline,body,match_date),
        ).fetchone()
        if inserted:
            announced+=1
    return announced


def simulate_matchday(
    conn: Connection,
    save: dict,
    match_date: date,
    matchday: int | None = None,
    tournament_id: str | None = None,
    through_date: date | None = None,
) -> tuple[list[dict], list[dict]]:
    """Simulate all scheduled games in a date/range and batch the shared updates."""
    simulation_started=time.perf_counter()
    select_columns = """f.*,h.name AS home_name,a.name AS away_name,
                        h.reputation AS home_rep,a.reputation AS away_rep,
                        t.tournament_type,t.format AS tournament_format"""
    base_from = """FROM fixtures f
                   JOIN clubs h ON h.id=f.home_club_id AND h.game_state_id=f.game_state_id
                   JOIN clubs a ON a.id=f.away_club_id AND a.game_state_id=f.game_state_id
                   LEFT JOIN tournaments t ON t.id=f.tournament_id"""
    if matchday is not None and tournament_id:
        rows = conn.execute(
            f"""SELECT {select_columns} {base_from}
                WHERE f.game_state_id=%s AND f.status='scheduled'
                  AND f.matchday=%s AND f.tournament_id=%s
                  AND f.match_date >= %s::date
                  AND (%s::date IS NULL OR f.match_date < %s::date + interval '1 day')
                ORDER BY f.match_date,f.id""",
            (save["id"],matchday,tournament_id,match_date,through_date,through_date),
        ).fetchall()
    elif through_date is not None:
        # advance-to-date: one indexed range query, not one query per tournament/round.
        rows = conn.execute(
            f"""SELECT {select_columns} {base_from}
                WHERE f.game_state_id=%s AND f.status='scheduled'
                  AND f.match_date >= %s::date
                  AND f.match_date < %s::date + interval '1 day'
                ORDER BY f.match_date,f.id""",
            (save["id"],match_date,through_date),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""SELECT {select_columns} {base_from}
                WHERE f.game_state_id=%s AND f.status='scheduled'
                  AND f.match_date >= %s::date
                  AND f.match_date < %s::date + interval '1 day'
                ORDER BY f.match_date,f.id""",
            (save["id"],match_date,match_date),
        ).fetchall()

    completed: list[dict] = []
    manager_results: list[dict] = []
    fixture_updates: list[tuple] = []
    table_fixtures: list[dict] = []
    fixture_ids: list[uuid.UUID] = []
    detail_write_batch = {"injuries": [], "player_stats": [], "events": []}
    club_ids: set[str] = set()
    managed_club_id = str(save["managed_club_id"])
    last_match_date = match_date
    lineup_started = time.perf_counter()
    lineups_by_fixture=_match_lineups_for_fixtures(conn,str(save["id"]),rows)
    lineup_duration_ms = (time.perf_counter()-lineup_started)*1000
    detail_started = time.perf_counter()
    if rows:
        market_date = through_date or match_date
        process_career_transfer_market(
            conn,str(save["id"]),market_date,managed_club_id
        )

    for row in rows:
        fixture = dict(row)
        fixture_date = (
            fixture["match_date"].date()
            if isinstance(fixture["match_date"],datetime)
            else fixture["match_date"]
        )
        last_match_date = max(last_match_date,fixture_date)
        home_id = str(fixture["home_club_id"])
        away_id = str(fixture["away_club_id"])
        club_ids.update((home_id,away_id))
        lineups,suspended_ids = lineups_by_fixture.get(str(fixture["id"]),({home_id:[],away_id:[]},[]))
        home_players = lineups.get(home_id,[])
        away_players = lineups.get(away_id,[])
        home_overall = lineup_match_strength(home_players)
        away_overall = lineup_match_strength(away_players)
        seed = int(hashlib.sha256(f"{fixture['id']}:{fixture_date}".encode()).hexdigest()[:8],16)
        rng = random.Random(seed ^ 0x5F27A11)
        result = simulate_score(
            fixture["home_rep"],fixture["away_rep"],home_overall,away_overall,seed
        )
        details = _record_match_detail(
            conn,save,fixture,result,lineups,suspended_ids,fixture_date,rng,detail_write_batch
        )
        fixture.update(result)
        fixture_ids.append(uuid.UUID(str(fixture["id"])))
        fixture_updates.append((
            str(fixture["id"]),result["home_score"],result["away_score"],
            result["home_xg"],result["away_xg"],result["home_possession"],result["away_possession"],
            result["home_shots"],result["away_shots"],result["home_shots_on_target"],
            result["away_shots_on_target"],Jsonb({"match":details}),
        ))
        table_fixtures.append(fixture)
        match_result = {
            "fixture_id":str(fixture["id"]),
            "home":fixture["home_name"],
            "away":fixture["away_name"],
            "home_score":result["home_score"],
            "away_score":result["away_score"],
            "match_date":fixture_date.isoformat(),
            "mvp":details.get("mvp"),
        }
        completed.append(match_result)
        if home_id == managed_club_id or away_id == managed_club_id:
            manager_results.append(match_result)

    detail_duration_ms = (time.perf_counter()-detail_started)*1000
    persist_started = time.perf_counter()
    if completed:
        if detail_write_batch["injuries"]:
            _execute_values(
                conn,
                """UPDATE players p
                   SET injury_type=v.injury_type,injury_until=v.injury_until,updated_at=now()
                   FROM (VALUES """,
                """) AS v(injury_type,injury_until,player_id,match_date)
                   WHERE p.id=v.player_id::uuid
                     AND (p.injury_until IS NULL OR p.injury_until<=v.match_date)""",
                detail_write_batch["injuries"],
                page_size=500,
                casts=("", "", "::uuid", ""),
            )
        if detail_write_batch["player_stats"]:
            _execute_values(
                conn,
                """INSERT INTO fixture_player_stats (
                       game_state_id,fixture_id,tournament_id,club_id,player_id,minutes_played,rating,
                       goals,assists,shots,shots_on_target,passes,accurate_passes,tackles,interceptions,
                       key_passes,yellow_cards,red_cards,saves,clean_sheet,is_mvp,is_estimate
                   ) VALUES """,
                """ ON CONFLICT (fixture_id,player_id) DO UPDATE SET
                       minutes_played=EXCLUDED.minutes_played,rating=EXCLUDED.rating,
                       goals=EXCLUDED.goals,assists=EXCLUDED.assists,shots=EXCLUDED.shots,
                       shots_on_target=EXCLUDED.shots_on_target,passes=EXCLUDED.passes,
                       accurate_passes=EXCLUDED.accurate_passes,tackles=EXCLUDED.tackles,
                       interceptions=EXCLUDED.interceptions,key_passes=EXCLUDED.key_passes,
                       yellow_cards=EXCLUDED.yellow_cards,red_cards=EXCLUDED.red_cards,
                       saves=EXCLUDED.saves,clean_sheet=EXCLUDED.clean_sheet,is_mvp=EXCLUDED.is_mvp,
                       is_estimate=false""",
                detail_write_batch["player_stats"],
                page_size=500,
                casts=("::uuid", "::uuid", "::uuid", "::uuid", "::uuid") + tuple("" for _ in range(17)),
            )
        if detail_write_batch["events"]:
            _execute_values(
                conn,
                """INSERT INTO match_events
                       (fixture_id,minute,event_type,club_id,player_id,assist_player_id,detail)
                   VALUES """,
                "",
                detail_write_batch["events"],
                page_size=500,
                casts=("::uuid", "", "", "::uuid", "::uuid", "::uuid", "::jsonb"),
            )
        # Persist scores in one SQL statement for the complete batch.
        placeholders=", ".join(["(%s::uuid,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)"]*len(fixture_updates))
        fixture_params=[value for row in fixture_updates for value in row]
        conn.execute(
            """UPDATE fixtures f
               SET status='completed',home_score=v.home_score,away_score=v.away_score,
                   home_xg=v.home_xg,away_xg=v.away_xg,
                   home_possession=v.home_possession,away_possession=v.away_possession,
                   home_shots=v.home_shots,away_shots=v.away_shots,
                   home_shots_on_target=v.home_shots_on_target,
                   away_shots_on_target=v.away_shots_on_target,
                   notes=coalesce(f.notes,'{}'::jsonb)||v.notes,simulated_at=now()
               FROM (VALUES """+placeholders+""") AS v(
                   id,home_score,away_score,home_xg,away_xg,home_possession,away_possession,
                   home_shots,away_shots,home_shots_on_target,away_shots_on_target,notes
               )
               WHERE f.id=v.id AND f.game_state_id=%s""",
            fixture_params+[save["id"]],
        )
        update_matchday_tables(conn,table_fixtures)
        update_player_conditions_for_matchday(
            conn,str(save["id"]),fixture_ids,sorted(club_ids)
        )
        update_players_after_matchday(conn,str(save["id"]),fixture_ids)
        announce_clinched_league_titles(
            conn,str(save["id"]),str(save.get("season") or ""),last_match_date
        )

        competition_pairs = sorted({
            (str(fixture.get("tournament_id")),str(fixture.get("season") or save.get("season") or ""))
            for fixture in table_fixtures if fixture.get("tournament_id")
        })
        tournament_ids = sorted({item[0] for item in competition_pairs})
        seasons = sorted({item[1] for item in competition_pairs})
        remaining_rows = conn.execute(
            """SELECT tournament_id,season,count(*) FILTER (WHERE status='scheduled')::int AS scheduled
               FROM fixtures
               WHERE game_state_id=%s AND tournament_id=ANY(%s) AND season=ANY(%s)
               GROUP BY tournament_id,season""",
            (save["id"],tournament_ids,seasons),
        ).fetchall()
        remaining_by_comp = {
            (str(item["tournament_id"]),str(item["season"])):int(item["scheduled"] or 0)
            for item in remaining_rows
        }
        bracket_schedule_changed = False
        for tournament_id_value,tournament_season in competition_pairs:
            if remaining_by_comp.get((tournament_id_value,tournament_season),0)>0:
                continue
            tournament = conn.execute(
                "SELECT name,tournament_type,format FROM tournaments WHERE id=%s",
                (tournament_id_value,),
            ).fetchone()
            if not tournament:
                continue
            winner = None
            tournament_format = dict(tournament.get("format") or {})
            if tournament_format.get("competition_format") == "promotion_playoff":
                winner=resolve_domestic_promotion_playoff(
                    conn,str(save["id"]),tournament_id_value,tournament_season
                )
                if not winner:
                    continue
            elif tournament_format.get("competition_format") == "uefa_swiss":
                bracket = advance_uefa_bracket_stage(
                    conn,str(save["id"]),tournament_id_value,tournament_season
                )
                if bracket.get("created"):
                    bracket_schedule_changed = True
                    continue
                winner = bracket.get("winner")
                if not winner:
                    continue
            elif tournament["tournament_type"] == "league":
                winner = conn.execute(
                    """SELECT c.id,c.name,ct.points,ct.goal_difference
                       FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
                       WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
                       ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,
                                ct.goals_for DESC,c.name LIMIT 1""",
                    (save["id"],tournament_id_value,tournament_season),
                ).fetchone()
            elif tournament["tournament_type"] == "domestic_cup":
                bracket=advance_domestic_cup_bracket(
                    conn,str(save["id"]),tournament_id_value,tournament_season
                )
                if bracket.get("created"):
                    bracket_schedule_changed = True
                    continue
                winner=bracket.get("winner")
                if not winner:
                    continue
            else:
                final_match = conn.execute(
                    """SELECT home_club_id,away_club_id,home_score,away_score,
                              home_penalties,away_penalties
                       FROM fixtures
                       WHERE game_state_id=%s AND tournament_id=%s AND season=%s
                         AND status='completed'
                       ORDER BY match_date DESC,id DESC LIMIT 1""",
                    (save["id"],tournament_id_value,tournament_season),
                ).fetchone()
                if final_match:
                    home_won = (
                        int(final_match["home_score"] or 0)>int(final_match["away_score"] or 0)
                        or (
                            int(final_match["home_score"] or 0)==int(final_match["away_score"] or 0)
                            and int(final_match["home_penalties"] or 0)>int(final_match["away_penalties"] or 0)
                        )
                    )
                    winner_id = final_match["home_club_id"] if home_won else final_match["away_club_id"]
                    winner = conn.execute(
                        "SELECT id,name FROM clubs WHERE id=%s AND game_state_id=%s",
                        (winner_id,save["id"]),
                    ).fetchone()
            if winner:
                conn.execute(
                    """INSERT INTO sm27_news_items
                       (game_state_id,event_key,category,headline,body,occurred_on)
                       VALUES (%s,%s,'tournament',%s,%s,%s)
                       ON CONFLICT (game_state_id,event_key) DO NOTHING""",
                    (
                        save["id"],f"champion:{tournament_id_value}:{tournament_season}",
                        f"{winner['name']} — победитель турнира «{tournament['name']}»",
                        f"{winner['name']} выиграл(а) турнир «{tournament['name']}» в сезоне {tournament_season}.",
                        last_match_date,
                    ),
                )
        finished_tournament_ids={
            tournament_id_value for tournament_id_value,tournament_season in competition_pairs
            if remaining_by_comp.get((tournament_id_value,tournament_season),0)==0
        }
        if ensure_domestic_promotion_playoffs(
            conn,str(save["id"]),str(save.get("season") or ""),finished_tournament_ids
        ):
            bracket_schedule_changed=True
        if bracket_schedule_changed:
            reschedule_fixtures_with_rest(
                conn,str(save["id"]),last_match_date+timedelta(days=1),
                str(save.get("season") or ""),
            )
        conn.execute(
            """UPDATE game_states SET game_date=%s,simulation_cursor=%s,last_simulated_at=now(),
                      last_autosave_at=now(),updated_at=now() WHERE id=%s""",
            (last_match_date,last_match_date,save["id"]),
        )
    persist_duration_ms = (time.perf_counter()-persist_started)*1000
    LOGGER.info(
        "Career simulation profile save=%s fixtures=%s manager_fixtures=%s "
        "lineups_ms=%.1f detail_ms=%.1f persist_ms=%.1f total_ms=%.1f",
        save["id"],len(completed),len(manager_results),lineup_duration_ms,
        detail_duration_ms,persist_duration_ms,(time.perf_counter()-simulation_started)*1000,
    )
    return completed,manager_results


def _record_calendar_player_awards(
    conn: Connection, game_state_id: str, award_date: date,
    period_start: date, award_type: str,
) -> list[dict]:
    """Record annual player awards from completed matches before the ceremony date."""
    rows=conn.execute(
        """SELECT p.id,p.external_id,p.name,p.position,max(p.age)::int AS age,
                  (array_agg(s.club_id ORDER BY f.match_date DESC,f.id DESC))[1] AS club_id,
                  coalesce(sum(s.minutes_played),0)::int AS minutes_played,
                  coalesce(sum(s.goals),0)::int AS goals,
                  coalesce(sum(s.assists),0)::int AS assists,
                  coalesce(sum(s.saves),0)::int AS saves,
                  count(*) FILTER (WHERE s.clean_sheet AND s.minutes_played>0)::int AS clean_sheets,
                  avg(s.rating)::float AS average_rating
           FROM fixture_player_stats s
           JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id
           JOIN players p ON p.id=s.player_id AND p.game_state_id=s.game_state_id
           WHERE s.game_state_id=%s AND f.status='completed'
             AND f.match_date::date>=%s AND f.match_date::date<=%s
             AND s.minutes_played>0
           GROUP BY p.id,p.external_id,p.name,p.position""",
        (game_state_id,period_start,award_date),
    ).fetchall()
    players=[dict(row) for row in rows]
    if not players:
        return []
    played=[p for p in players if int(p.get("minutes_played") or 0)>=450 and p.get("average_rating") is not None]
    scorers=[p for p in players if int(p.get("goals") or 0)>0]
    playmakers=[p for p in players if int(p.get("assists") or 0)>0]
    keepers=[p for p in played if str(p.get("position") or "").upper()=="GK"]
    young=[p for p in played if int(p.get("age") or 99)<=21 and int(p.get("minutes_played") or 0)>=900]

    def form_score(p: dict) -> float:
        return (
            float(p.get("average_rating") or 0)*10
            +int(p.get("goals") or 0)*0.28
            +int(p.get("assists") or 0)*0.18
            +min(1.5,int(p.get("minutes_played") or 0)/6000)
        )

    def keeper_score(p: dict) -> float:
        return (
            float(p.get("average_rating") or 0)*10
            +int(p.get("clean_sheets") or 0)*0.35
            +int(p.get("saves") or 0)*0.025
        )

    awards: list[tuple[str,str,dict,float]]=[]
    if award_type=="golden_boot":
        if scorers:
            winner=max(scorers,key=lambda p:(int(p["goals"]),float(p.get("average_rating") or 0),int(p["minutes_played"])))
            awards.append(("golden_boot","Золотая бутса",winner,float(winner["goals"])))
    else:
        if played:
            winner=max(played,key=lambda p:(form_score(p),int(p["minutes_played"])))
            awards.append(("ballon_dor","Золотой мяч",winner,form_score(winner)))
        if young:
            winner=max(young,key=lambda p:(form_score(p),int(p["minutes_played"])))
            awards.append(("kopa_trophy","Трофей Копа",winner,form_score(winner)))
        if keepers:
            winner=max(keepers,key=lambda p:(keeper_score(p),int(p["minutes_played"])))
            awards.append(("yashin_trophy","Трофей Яшина",winner,keeper_score(winner)))
        if scorers:
            winner=max(scorers,key=lambda p:(int(p["goals"]),float(p.get("average_rating") or 0),int(p["minutes_played"])))
            awards.append(("gerd_muller_trophy","Трофей Герда Мюллера",winner,float(winner["goals"])))
        if playmakers:
            winner=max(playmakers,key=lambda p:(int(p["assists"]),float(p.get("average_rating") or 0),int(p["minutes_played"])))
            awards.append(("playmaker_of_the_year","Лучший плеймейкер",winner,float(winner["assists"])))
        if keepers:
            winner=max(keepers,key=lambda p:(keeper_score(p),int(p["minutes_played"])))
            awards.append(("goalkeeper_of_the_year","Лучший вратарь",winner,keeper_score(winner)))

    saved=[]
    for code,label,winner,score in awards:
        details={
            "award":label,"award_title":label,"ceremony_date":award_date.isoformat(),
            "average_rating":round(float(winner.get("average_rating") or 0),2),
            "minutes_played":int(winner.get("minutes_played") or 0),
            "goals":int(winner.get("goals") or 0),"assists":int(winner.get("assists") or 0),
            "saves":int(winner.get("saves") or 0),"clean_sheets":int(winner.get("clean_sheets") or 0),
        }
        inserted=conn.execute(
            """INSERT INTO sm27_season_awards
               (game_state_id,season,player_id,club_id,award_code,score,details)
               VALUES (%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (game_state_id,season,award_code) DO NOTHING
               RETURNING id""",
            (game_state_id,str(award_date.year),winner["id"],winner.get("club_id"),code,score,Jsonb(details)),
        ).fetchone()
        if not inserted:
            continue
        conn.execute(
            """INSERT INTO sm27_news_items
               (game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
               VALUES (%s,%s,'tournament',%s,%s,%s,%s)
               ON CONFLICT (game_state_id,event_key) DO NOTHING""",
            (game_state_id,f"calendar-award:{award_date.isoformat()}:{code}",
             winner["name"]+" — "+label+"!",
             f"{winner['name']} получил(а) награду «{label}». Церемония состоялась {award_date.strftime('%d.%m.%Y')}.",
             award_date,winner.get("external_id")),
        )
        saved.append({"award_code":code,"award_title":label,"name":winner["name"]})
    return saved


def publish_2026_ballondor_news(
    conn: Connection, game_state_id: str, game_date: date, season: str,
) -> int:
    """Publish Ballon d'Or awards on 26 October and the Golden Boot on 1 January."""
    start_year=int(str(season or game_date.year)[:4])
    published=0
    for year in range(start_year,game_date.year+1):
        boot_date=date(year,1,1)
        if year>start_year and boot_date<=game_date:
            exists=conn.execute(
                """SELECT 1 FROM sm27_season_awards
                   WHERE game_state_id=%s AND season=%s AND award_code='golden_boot' LIMIT 1""",
                (game_state_id,str(year)),
            ).fetchone()
            if not exists:
                published+=len(_record_calendar_player_awards(
                    conn,game_state_id,boot_date,date(year-1,1,1),"golden_boot"
                ))
        ceremony_date=date(year,10,26)
        if ceremony_date<=game_date:
            exists=conn.execute(
                """SELECT 1 FROM sm27_season_awards
                   WHERE game_state_id=%s AND season=%s AND award_code='ballon_dor' LIMIT 1""",
                (game_state_id,str(year)),
            ).fetchone()
            if not exists:
                published+=len(_record_calendar_player_awards(
                    conn,game_state_id,ceremony_date,ceremony_date-timedelta(days=365),"ballon_dor"
                ))
    return published


def finalize_season_awards(conn: Connection, game_state_id: str, season: str) -> list[dict]:
    """Record annual player awards once per save and season from completed match statistics."""
    rows = conn.execute(
        """SELECT p.id,p.name,p.position,max(p.age)::int AS age,
                  (array_agg(s.club_id ORDER BY f.match_date DESC,f.id DESC))[1] AS club_id,
                  coalesce(sum(s.minutes_played),0)::int AS minutes_played,
                  coalesce(sum(s.goals),0)::int AS goals,
                  coalesce(sum(s.assists),0)::int AS assists,
                  coalesce(sum(s.saves),0)::int AS saves,
                  count(*) FILTER (WHERE s.clean_sheet AND s.minutes_played>0)::int AS clean_sheets,
                  avg(s.rating)::float AS average_rating
           FROM fixture_player_stats s
           JOIN fixtures f ON f.id=s.fixture_id AND f.game_state_id=s.game_state_id
           JOIN players p ON p.id=s.player_id AND p.game_state_id=s.game_state_id
           WHERE s.game_state_id=%s AND f.season=%s AND f.status='completed'
             AND s.minutes_played>0
           GROUP BY p.id,p.name,p.position""",
        (game_state_id,season),
    ).fetchall()
    candidates = [dict(row) for row in rows]
    played = [row for row in candidates if int(row.get("minutes_played") or 0)>=900 and row.get("average_rating") is not None]
    if not played:
        return []

    player_of_season = max(
        played,
        key=lambda p: (
            float(p["average_rating"])*10
            + int(p["goals"] or 0)*0.28
            + int(p["assists"] or 0)*0.18
            + min(1.5,int(p["minutes_played"] or 0)/6000),
            int(p["minutes_played"] or 0),
        ),
    )
    playmakers = [p for p in candidates if int(p.get("assists") or 0)>0]
    keepers = [
        p for p in played
        if str(p.get("position") or "").upper()=="GK"
    ]
    season_player_score=(
        float(player_of_season["average_rating"])*10
        +int(player_of_season["goals"] or 0)*0.28
        +int(player_of_season["assists"] or 0)*0.18
        +min(1.5,int(player_of_season["minutes_played"] or 0)/6000)
    )
    awards = [
        ("player_of_the_season","Игрок сезона",player_of_season,season_player_score),
    ]
    if playmakers:
        winner=max(playmakers,key=lambda p:(int(p["assists"]),float(p.get("average_rating") or 0),int(p["minutes_played"])))
        awards.append(("playmaker_of_the_season","Лучший ассистент",winner,float(winner["assists"])))
    if keepers:
        winner=max(
            keepers,
            key=lambda p:(
                float(p.get("average_rating") or 0)*10
                + int(p.get("clean_sheets") or 0)*0.35
                + int(p.get("saves") or 0)*0.025,
                int(p.get("minutes_played") or 0),
            ),
        )
        score=float(winner.get("average_rating") or 0)*10+int(winner.get("clean_sheets") or 0)*0.35+int(winner.get("saves") or 0)*0.025
        awards.append(("goalkeeper_of_the_season","Лучший вратарь",winner,score))
    young_players=[
        p for p in played
        if int(p.get("age") or 99)<=21
    ]
    if young_players:
        winner=max(
            young_players,
            key=lambda p:(
                float(p.get("average_rating") or 0)*10
                + int(p.get("goals") or 0)*0.28
                + int(p.get("assists") or 0)*0.18,
                int(p.get("minutes_played") or 0),
            ),
        )
        awards.append((
            "young_player_of_the_season","Лучший молодой игрок",winner,
            float(winner.get("average_rating") or 0)*10
            + int(winner.get("goals") or 0)*0.28
            + int(winner.get("assists") or 0)*0.18,
        ))

    saved=[]
    for code,label,winner,score in awards:
        details={
            "award":label,
            "average_rating":round(float(winner.get("average_rating") or 0),2),
            "minutes_played":int(winner.get("minutes_played") or 0),
            "goals":int(winner.get("goals") or 0),
            "assists":int(winner.get("assists") or 0),
            "saves":int(winner.get("saves") or 0),
            "clean_sheets":int(winner.get("clean_sheets") or 0),
        }
        inserted=conn.execute(
            """INSERT INTO sm27_season_awards
               (game_state_id,season,player_id,club_id,award_code,score,details)
               VALUES (%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (game_state_id,season,award_code) DO NOTHING
               RETURNING id""",
            (game_state_id,season,winner["id"],winner.get("club_id"),code,score,Jsonb(details)),
        ).fetchone()
        if not inserted:
            continue
        headline=winner["name"]+" — "+label.lower()+"!"
        body=(
            f"{winner['name']} получил(а) награду «{label}» по итогам сезона {season}. "
            f"Матчи: {round(int(winner.get('minutes_played') or 0)/90)}; "
            f"ср. оценка: {float(winner.get('average_rating') or 0):.2f}; "
            f"голы: {details['goals']}; ассисты: {details['assists']}."
        )
        conn.execute(
            """INSERT INTO sm27_news_items(game_state_id,event_key,category,headline,body,occurred_on,player_source_id)
               VALUES (%s,%s,'tournament',%s,%s,%s,(SELECT external_id FROM players WHERE id=%s))
               ON CONFLICT (game_state_id,event_key) DO NOTHING""",
            (game_state_id,"season-award:"+season+":"+code,headline,body,
             date(int(str(season)[:4])+1,6,30),winner["id"]),
        )
        saved.append({"code":code,"label":label,"player":winner["name"]})
    return saved


PROMOTION_PLAYOFF_DEFINITIONS = (
    ("DEU-BL","DEU-B2",18,18,"SM27-DEU-PROMOTION-PLAYOFF","Bundesliga promotion/relegation play-off"),
    ("FRA-L1","FRA-L2",18,18,"SM27-FRA-PROMOTION-PLAYOFF","Ligue 1 promotion/relegation play-off"),
)


def ensure_domestic_promotion_playoffs(
    conn: Connection, game_state_id: str, season: str,
    finished_tournament_ids: set[str],
) -> int:
    """Schedule a two-leg 16th-v-3rd play-off after both complete domestic leagues."""
    created=0
    for top_code,lower_code,top_size,lower_size,playoff_code,playoff_name in PROMOTION_PLAYOFF_DEFINITIONS:
        top=conn.execute("SELECT id FROM tournaments WHERE code=%s",("SM27-"+top_code,)).fetchone()
        lower=conn.execute("SELECT id FROM tournaments WHERE code=%s",("SM27-"+lower_code,)).fetchone()
        if not top or not lower:
            continue
        top_id=str(top["id"])
        lower_id=str(lower["id"])
        if top_id not in finished_tournament_ids and lower_id not in finished_tournament_ids:
            continue
        schedules=conn.execute(
            """SELECT tournament_id,count(*)::int AS fixtures,
                      count(*) FILTER (WHERE status='scheduled')::int AS scheduled,
                      max(match_date)::date AS last_date
               FROM fixtures
               WHERE game_state_id=%s AND season=%s AND tournament_id=ANY(%s)
               GROUP BY tournament_id""",
            (game_state_id,season,[top_id,lower_id]),
        ).fetchall()
        by_id={str(row["tournament_id"]):dict(row) for row in schedules}
        top_stats=by_id.get(top_id,{})
        lower_stats=by_id.get(lower_id,{})
        if (
            int(top_stats.get("fixtures") or 0)!=top_size*(top_size-1)
            or int(lower_stats.get("fixtures") or 0)!=lower_size*(lower_size-1)
            or int(top_stats.get("scheduled") or 0)>0
            or int(lower_stats.get("scheduled") or 0)>0
        ):
            continue
        existing_tournament=conn.execute(
            "SELECT id FROM tournaments WHERE code=%s",(playoff_code,)
        ).fetchone()
        if existing_tournament:
            existing=conn.execute(
                """SELECT count(*)::int AS n FROM fixtures
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                (game_state_id,existing_tournament["id"],season),
            ).fetchone()
            if int(existing["n"] or 0):
                continue

        top_rows=conn.execute(
            """SELECT c.id,c.name,c.reputation
               FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
               WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
               ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,
                        ct.goals_for DESC,c.name""",
            (game_state_id,top_id,season),
        ).fetchall()
        lower_rows=conn.execute(
            """SELECT c.id,c.name,c.reputation
               FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
               WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
               ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,
                        ct.goals_for DESC,c.name""",
            (game_state_id,lower_id,season),
        ).fetchall()
        if len(top_rows)!=top_size or len(lower_rows)!=lower_size:
            continue
        top_candidate=dict(top_rows[-3])
        lower_candidate=dict(lower_rows[2])
        if str(top_candidate["id"])==str(lower_candidate["id"]):
            continue
        # Rollover copied last season's two play-off entrants; the new tie must use
        # this season's newly qualified 16th and 3rd-placed clubs.
        conn.execute(
            """DELETE FROM club_tournaments
               WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
            (game_state_id,existing_tournament["id"],season),
        ) if existing_tournament else None
        playoff=conn.execute(
            """INSERT INTO tournaments
               (code,name,country,continent,tournament_type,tier,format,active,logo_url)
               VALUES (%s,%s,'Europe','UEFA','domestic_cup',2,%s,true,%s)
               ON CONFLICT(code) DO UPDATE SET name=EXCLUDED.name,tournament_type='domestic_cup',
                 tier=2,format=EXCLUDED.format,active=true
               RETURNING id""",
            (
                playoff_code,playoff_name,
                Jsonb({"competition_format":"promotion_playoff","teams":2,"legs":2,"season":season}),
                tournament_logo_url(playoff_name,"Europe"),
            ),
        ).fetchone()
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season,group_name)
                   VALUES (%s,%s,%s,%s,NULL)
                   ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                [
                    (game_state_id,playoff["id"],lower_candidate["id"],season),
                    (game_state_id,playoff["id"],top_candidate["id"],season),
                ],
            )
        last_date=max(top_stats["last_date"],lower_stats["last_date"])
        first_leg_date=last_date+timedelta(days=3)
        second_leg_date=last_date+timedelta(days=7)
        tie_key=f"{playoff_code}:{season}"
        rows=[
            (
                game_state_id,playoff["id"],season,
                datetime.combine(first_leg_date,datetime.min.time()).replace(tzinfo=timezone.utc)+timedelta(hours=17),
                1,"Promotion/relegation play-off",1,lower_candidate["id"],top_candidate["id"],tie_key,
            ),
            (
                game_state_id,playoff["id"],season,
                datetime.combine(second_leg_date,datetime.min.time()).replace(tzinfo=timezone.utc)+timedelta(hours=17),
                2,"Promotion/relegation play-off",2,top_candidate["id"],lower_candidate["id"],tie_key,
            ),
        ]
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO fixtures (
                       game_state_id,tournament_id,season,match_date,matchday,stage,leg,
                       home_club_id,away_club_id,tie_key,status
                   ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'scheduled')
                   ON CONFLICT (game_state_id,tournament_id,season,match_date,home_club_id,away_club_id)
                   DO NOTHING""",
                rows,
            )
        created+=2
    return created


def resolve_domestic_promotion_playoff(
    conn: Connection, game_state_id: str, tournament_id: str, season: str,
) -> dict | None:
    """Resolve a completed two-leg promotion tie by aggregate score, then penalties."""
    fixtures=conn.execute(
        """SELECT id,home_club_id,away_club_id,home_score,away_score,
                  home_penalties,away_penalties,leg,tie_key,status
           FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s
           ORDER BY leg,match_date,id""",
        (game_state_id,tournament_id,season),
    ).fetchall()
    if len(fixtures)!=2 or any(row.get("status")!="completed" for row in fixtures):
        return None
    goals: dict[str,int]={}
    for fixture in fixtures:
        home=str(fixture["home_club_id"])
        away=str(fixture["away_club_id"])
        goals[home]=goals.get(home,0)+int(fixture.get("home_score") or 0)
        goals[away]=goals.get(away,0)+int(fixture.get("away_score") or 0)
    if len(goals)!=2:
        return None
    ranked=sorted(goals.items(),key=lambda item:item[1],reverse=True)
    if ranked[0][1]!=ranked[1][1]:
        winner_id=ranked[0][0]
    else:
        second=dict(fixtures[-1])
        home=str(second["home_club_id"])
        away=str(second["away_club_id"])
        home_penalties=second.get("home_penalties")
        away_penalties=second.get("away_penalties")
        if home_penalties is None or away_penalties is None or home_penalties==away_penalties:
            seed=int(hashlib.sha256(
                f"{game_state_id}:{tournament_id}:{season}:{second.get('tie_key')}:promotion-penalties".encode()
            ).hexdigest()[:8],16)
            rng=random.Random(seed)
            home_penalties=4+rng.randint(0,3)
            away_penalties=3+rng.randint(0,2)
            if home_penalties==away_penalties:
                home_penalties+=1
            conn.execute(
                "UPDATE fixtures SET home_penalties=%s,away_penalties=%s WHERE id=%s",
                (home_penalties,away_penalties,second["id"]),
            )
        winner_id=home if int(home_penalties)>int(away_penalties) else away
    return conn.execute(
        "SELECT id,name FROM clubs WHERE id=%s AND game_state_id=%s",
        (winner_id,game_state_id),
    ).fetchone()


def apply_promotion_relegation(
    conn: Connection, game_state_id: str, previous_season: str, next_season: str,
) -> dict[str,int]:
    """Move clubs between divisions only when a real lower division exists in this save."""
    promoted_total=0
    relegated_total=0
    division_pairs=(
        ("ENG-PL","ENG-CH",3,20,24),
        ("FRA-L1","FRA-L2",2,18,18),
        ("DEU-BL","DEU-B2",2,18,18),
        ("ITA-SA","ITA-SB",3,20,19),
    )
    for top_code,lower_code,move_count,expected_top,expected_lower in division_pairs:
        rows=conn.execute(
            """SELECT code,id FROM tournaments
               WHERE code=ANY(%s) AND tournament_type='league'""",
            ([top_code,"SM27-"+top_code,lower_code,"SM27-"+lower_code],),
        ).fetchall()
        tournament_by_code={}
        for row in rows:
            tournament_by_code[str(row["code"]).removeprefix("SM27-")]=str(row["id"])
        top_id=tournament_by_code.get(top_code)
        lower_id=tournament_by_code.get(lower_code)
        if not top_id or not lower_id:
            continue

        top_rows=conn.execute(
            """SELECT ct.club_id,ct.points,ct.goal_difference,ct.goals_for,c.name
               FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
               WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
               ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,
                        ct.goals_for DESC,c.name""",
            (game_state_id,top_id,previous_season),
        ).fetchall()
        lower_rows=conn.execute(
            """SELECT ct.club_id,ct.points,ct.goal_difference,ct.goals_for,c.name
               FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
               WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
               ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,
                        ct.goals_for DESC,c.name""",
            (game_state_id,lower_id,previous_season),
        ).fetchall()
        # Do not invent relegation/promotion where the second division is absent or incomplete.
        if len(top_rows)!=expected_top or len(lower_rows)!=expected_lower:
            continue
        relegated=[str(row["club_id"]) for row in top_rows[-move_count:]]
        promoted=[str(row["club_id"]) for row in lower_rows[:move_count]]
        # The 16th-placed Bundesliga/Ligue 1 club and third-placed lower-tier club
        # contest a two-leg play-off. Only its winner is placed in the top division.
        playoff_settings={
            "DEU-BL":("SM27-DEU-PROMOTION-PLAYOFF",16,3),
            "FRA-L1":("SM27-FRA-PROMOTION-PLAYOFF",16,3),
        }
        playoff=playoff_settings.get(top_code)
        if playoff:
            playoff_code,top_position,lower_position=playoff
            playoff_tournament=conn.execute(
                "SELECT id FROM tournaments WHERE code=%s",(playoff_code,)
            ).fetchone()
            if playoff_tournament:
                playoff_winner=resolve_domestic_promotion_playoff(
                    conn,game_state_id,str(playoff_tournament["id"]),previous_season
                )
                if playoff_winner:
                    top_candidate=str(top_rows[top_position-1]["club_id"])
                    lower_candidate=str(lower_rows[lower_position-1]["club_id"])
                    if str(playoff_winner["id"])==lower_candidate:
                        relegated.append(top_candidate)
                        promoted.append(lower_candidate)
        if len(set(relegated+promoted)) != len(relegated)+len(promoted):
            raise ValueError("A club cannot be promoted and relegated in the same season")

        with conn.cursor() as cursor:
            cursor.executemany(
                """DELETE FROM club_tournaments
                   WHERE game_state_id=%s AND tournament_id=%s AND club_id=%s AND season=%s""",
                [
                    (game_state_id,top_id,club_id,next_season) for club_id in relegated
                ]+[
                    (game_state_id,lower_id,club_id,next_season) for club_id in promoted
                ],
            )
            cursor.executemany(
                """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
                [
                    (game_state_id,top_id,club_id,next_season) for club_id in promoted
                ]+[
                    (game_state_id,lower_id,club_id,next_season) for club_id in relegated
                ],
            )
        promoted_total+=len(promoted)
        relegated_total+=len(relegated)
        name_by_id={
            str(row["club_id"]):str(row["name"])
            for row in top_rows+lower_rows
        }
        country_label={
            "ENG-PL":"Англия","FRA-L1":"Франция",
            "DEU-BL":"Германия","ITA-SA":"Италия",
        }.get(top_code,top_code)
        conn.execute(
            """INSERT INTO sm27_news_items
               (game_state_id,event_key,category,headline,body,occurred_on)
               VALUES (%s,%s,'tournament',%s,%s,%s)
               ON CONFLICT (game_state_id,event_key) DO NOTHING""",
            (
                game_state_id,f"promotion-relegation:{top_code}:{previous_season}",
                "Повышение и вылет — "+country_label,
                "Повышены: "+", ".join(name_by_id.get(club_id,club_id) for club_id in promoted)
                +". Вылетели: "+", ".join(name_by_id.get(club_id,club_id) for club_id in relegated)+".",
                date(int(str(next_season)[:4]),7,1),
            ),
        )
    return {"promoted":promoted_total,"relegated":relegated_total}


@app.post("/api/game/advance")
def advance_game(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> dict:
    advance_started=time.perf_counter()
    lock_manager_for_simulation(conn, str(manager["id"]))
    save = require_save(conn, str(manager["id"]))
    current_date = save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"]
    calendar_year_season=bool((save.get("game_settings") or {}).get("calendar_year_season"))
    season_start_year=int(str(save.get("season") or "2026/27")[:4])
    season_end_date=(
        date(season_start_year,12,31) if calendar_year_season
        else date(season_start_year+1,6,30)
    )
    publish_2026_ballondor_news(
        conn,str(save["id"]),current_date,str(save.get("season") or "")
    )
    cup_fixtures_created=ensure_domestic_cups(
        conn,str(save["id"]),str(save.get("season") or ""),current_date
    )
    if cup_fixtures_created or has_scheduled_fixture_rest_violations(
        conn,str(save["id"]),str(save.get("season") or ""),current_date
    ):
        reschedule_fixtures_with_rest(
            conn,str(save["id"]),current_date,str(save.get("season") or "")
        )
    next_round = conn.execute(
        """SELECT coalesce(
                 (SELECT min(f.match_date::date) FROM fixtures f
                  WHERE f.game_state_id=%s AND f.season=%s AND f.status='scheduled'
                    AND f.match_date>=%s::date
                    AND f.match_date::date<=%s::date
                    AND (f.home_club_id=%s OR f.away_club_id=%s)),
                 (SELECT min(f.match_date::date) FROM fixtures f
                  WHERE f.game_state_id=%s AND f.season=%s AND f.status='scheduled'
                    AND f.match_date>=%s::date AND f.match_date::date<=%s::date)
               ) AS match_date""",
        (
            save["id"],save.get("season"),current_date,season_end_date,
            save["managed_club_id"],save["managed_club_id"],
            save["id"],save.get("season"),current_date,season_end_date,
        ),
    ).fetchone()
    upcoming_award_date=min(
        (
            candidate
            for year in (current_date.year,current_date.year+1)
            for candidate in (date(year,1,1),date(year,10,26))
            if candidate>current_date and candidate<=season_end_date
        ),
        default=None,
    )
    if upcoming_award_date and (
        not next_round or upcoming_award_date<next_round["match_date"]
    ):
        conn.execute(
            """UPDATE game_states SET game_date=%s,simulation_cursor=%s,
                      last_autosave_at=now(),updated_at=now() WHERE id=%s""",
            (upcoming_award_date,upcoming_award_date,save["id"]),
        )
        award_count=publish_2026_ballondor_news(
            conn,str(save["id"]),upcoming_award_date,str(save.get("season") or "")
        )
        return {
            "ok":True,"award_date":upcoming_award_date.isoformat(),
            "awards_published":True,"awards_count":award_count,
            "matches_simulated":0,"results":[],"manager_result":None,
        }

    if not next_round:
        current_year=season_start_year
        next_year=current_year+1
        current_season=str(save.get("season") or "2026/27")
        next_season=str(next_year) if calendar_year_season else f"{next_year}/{(next_year+1)%100:02d}"
        competitions=conn.execute(
            """SELECT DISTINCT t.id AS tournament_id,t.name,t.tournament_type,t.format
               FROM club_tournaments ct JOIN tournaments t ON t.id=ct.tournament_id
               WHERE ct.game_state_id=%s AND ct.season=%s
               ORDER BY t.tournament_type,t.name""",
            (save["id"],current_season),
        ).fetchall()
        if not competitions:
            raise HTTPException(status_code=409,detail="В карьере нет соревнований, которые можно перенести в новый сезон")

        awards=finalize_season_awards(conn,str(save["id"]),current_season)
        progression=update_player_season_development(conn,str(save["id"]),current_season)

        # Copy every current-season competition membership; the inserts start with a clean table row.
        conn.execute(
            """INSERT INTO club_tournaments(game_state_id,tournament_id,club_id,season)
               SELECT game_state_id,tournament_id,club_id,%s
               FROM club_tournaments
               WHERE game_state_id=%s AND season=%s
               ON CONFLICT(game_state_id,tournament_id,club_id,season) DO NOTHING""",
            (next_season,save["id"],current_season),
        )
        movement=apply_promotion_relegation(
            conn,str(save["id"]),current_season,next_season
        )
        first_day=(
            date(next_year,2,1) if calendar_year_season and (save.get("game_settings") or {}).get("calendar_league_code")=="USA-MLS"
            else date(next_year,1,1) if calendar_year_season
            else date(next_year,7,1)
        )
        ensure_world_career_competitions(
            conn,str(save["id"]),next_season,first_day,
            selected_league_code=(save.get("game_settings") or {}).get("calendar_league_code"),
            create_schedules=False,
        )
        ensure_domestic_cups(conn,str(save["id"]),next_season,first_day)
        next_competitions=conn.execute(
            """SELECT DISTINCT t.id AS tournament_id,t.name,t.tournament_type,t.format
               FROM club_tournaments ct JOIN tournaments t ON t.id=ct.tournament_id
               WHERE ct.game_state_id=%s AND ct.season=%s
               ORDER BY t.tournament_type,t.name""",
            (save["id"],next_season),
        ).fetchall()
        created_competitions=0
        scheduled_competitions=0
        for competition in next_competitions:
            competition_type=str(competition.get("tournament_type") or "").lower()
            if competition_type!="league":
                continue
            comp_format=dict(competition.get("format") or {})
            if comp_format.get("competition_format")=="uefa_swiss":
                created=create_uefa_league_phase_schedule(
                    conn,str(save["id"]),str(competition["tournament_id"]),next_season,
                    first_day,int(comp_format.get("matches_per_team") or 8),
                )
                created_competitions+=1 if created else 0
                if created:
                    scheduled_competitions+=1
                else:
                    existing_phase=conn.execute(
                        """SELECT count(*)::int AS n FROM fixtures
                           WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                        (save["id"],competition["tournament_id"],next_season),
                    ).fetchone()
                    if int(existing_phase["n"] or 0)>0:
                        scheduled_competitions+=1
                continue
            existing_fixtures=conn.execute(
                """SELECT count(*)::int AS n FROM fixtures
                   WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
                (save["id"],competition["tournament_id"],next_season),
            ).fetchone()
            if int(existing_fixtures["n"] or 0)>0:
                scheduled_competitions+=1
                continue
            clubs=conn.execute(
                """SELECT c.id,c.name,c.reputation
                   FROM clubs c JOIN club_tournaments ct
                     ON ct.game_state_id=c.game_state_id AND ct.club_id=c.id
                   WHERE ct.game_state_id=%s AND ct.season=%s AND ct.tournament_id=%s
                   ORDER BY c.name""",
                (save["id"],next_season,competition["tournament_id"]),
            ).fetchall()
            if len(clubs)<2:
                continue
            create_schedule(
                conn,str(save["id"]),str(competition["tournament_id"]),
                [dict(club) for club in clubs],season=next_season,start_date=first_day,
            )
            created_competitions+=1
            scheduled_competitions+=1
        if scheduled_competitions==0:
            raise HTTPException(status_code=409,detail="Не удалось создать расписание ни для одной лиги следующего сезона")
        reschedule_fixtures_with_rest(conn,str(save["id"]),first_day,next_season)
        conn.execute(
            """UPDATE game_states SET season=%s,game_date=%s,simulation_cursor=%s,
                      last_autosave_at=now(),updated_at=now() WHERE id=%s""",
            (next_season,first_day,first_day,save["id"]),
        )
        process_career_transfer_market(conn,str(save["id"]),first_day,str(save["managed_club_id"]))
        LOGGER.info(
            "Career advance rollover save=%s season=%s created=%s duration_ms=%.1f",
            save["id"],next_season,created_competitions,
            (time.perf_counter()-advance_started)*1000,
        )
        return {
            "ok":True,"new_season":next_season,"matches_simulated":0,
            "players_developed":progression["players"],"overall_change":progression["overall_change"],
            "promoted":movement["promoted"],"relegated":movement["relegated"],
            "competitions_created":created_competitions,"awards":awards,
            "results":[],"manager_result":None,
        }



    match_date = next_round["match_date"]
    completed, manager_results = simulate_matchday(
        conn,save,current_date,through_date=match_date
    )
    training_changes = advance_individual_training(
        conn,str(save["id"]),None,match_date,str(save["managed_club_id"])
    )
    publish_2026_ballondor_news(conn,str(save["id"]),match_date,str(save.get("season") or ""))
    LOGGER.info(
        "Career advance save=%s fixtures=%s players_trained=%s duration_ms=%.1f",
        save["id"],len(completed),training_changes,
        (time.perf_counter()-advance_started)*1000,
    )
    return {
        "ok":True,
        "matchday_date":match_date.isoformat(),
        "matches_simulated":len(completed),
        "players_trained":training_changes,
        "results":manager_results,
        "manager_result":manager_results[0] if manager_results else None,
    }


@app.post("/api/game/advance-to-date")
def advance_game_to_date(
    target_date: date,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    advance_started=time.perf_counter()
    lock_manager_for_simulation(conn, str(manager["id"]))
    save=require_save(conn,str(manager["id"]))
    current_date=save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"]
    if target_date<current_date:
        raise HTTPException(status_code=409,detail="Нельзя перемотать карьеру назад")

    total_matches=0
    total_players_trained=0
    manager_results=[]
    rolled_seasons=[]
    while True:
        save=require_save(conn,str(manager["id"]))
        current_date=save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"]
        settings=save.get("game_settings") or {}
        calendar_year_season=bool(settings.get("calendar_year_season"))
        season_start_year=int(str(save.get("season") or "2026/27")[:4])
        season_end=date(season_start_year,12,31) if calendar_year_season else date(season_start_year+1,6,30)
        if target_date<=season_end:
            break

        if current_date<=season_end:
            cup_created=ensure_domestic_cups(conn,str(save["id"]),str(save.get("season") or ""),current_date)
            if cup_created or has_scheduled_fixture_rest_violations(conn,str(save["id"]),str(save.get("season") or "")):
                reschedule_fixtures_with_rest(conn,str(save["id"]),current_date,str(save.get("season") or ""))
            completed,results=simulate_matchday(conn,save,current_date,through_date=season_end)
            total_matches+=len(completed)
            manager_results.extend(results)
            training=advance_individual_training(conn,str(save["id"]),None,season_end,str(save["managed_club_id"]))
            total_players_trained+=training
            conn.execute(
                """UPDATE game_states SET game_date=%s,simulation_cursor=%s,
                          last_autosave_at=now(),updated_at=now() WHERE id=%s""",
                (season_end,season_end,save["id"]),
            )
            publish_2026_ballondor_news(conn,str(save["id"]),season_end,str(save.get("season") or ""))

        remaining=conn.execute(
            """SELECT count(*)::int AS n FROM fixtures
               WHERE game_state_id=%s AND season=%s AND status='scheduled'
                 AND match_date::date<=%s""",
            (save["id"],save["season"],season_end),
        ).fetchone()
        if int(remaining["n"] or 0):
            raise HTTPException(status_code=409,detail="В текущем сезоне ещё остались матчи после 30 июня. Сначала заверши все соревнования.")
        previous_season=str(save.get("season") or "")
        rollover=advance_game(manager,conn)
        if not rollover.get("new_season") or str(rollover["new_season"])==previous_season:
            raise HTTPException(status_code=409,detail="Не удалось автоматически открыть следующий сезон")
        rolled_seasons.append(str(rollover["new_season"]))
        save=require_save(conn,str(manager["id"]))
        new_current=save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"]
        if new_current>target_date:
            break

    save=require_save(conn,str(manager["id"]))
    current_date=save["game_date"].date() if isinstance(save["game_date"],datetime) else save["game_date"]
    cup_created=ensure_domestic_cups(conn,str(save["id"]),str(save.get("season") or ""),current_date)
    if cup_created or has_scheduled_fixture_rest_violations(conn,str(save["id"]),str(save.get("season") or "")):
        reschedule_fixtures_with_rest(conn,str(save["id"]),current_date,str(save.get("season") or ""))
    completed,results=simulate_matchday(conn,save,current_date,through_date=target_date)
    total_matches+=len(completed)
    manager_results.extend(results)
    training=advance_individual_training(conn,str(save["id"]),None,target_date,str(save["managed_club_id"]))
    total_players_trained+=training
    conn.execute(
        """UPDATE game_states SET game_date=%s,simulation_cursor=%s,
                  last_autosave_at=now(),updated_at=now() WHERE id=%s""",
        (target_date,target_date,save["id"]),
    )
    if not completed:
        process_career_transfer_market(conn,str(save["id"]),target_date,str(save["managed_club_id"]))
    publish_2026_ballondor_news(conn,str(save["id"]),target_date,str(save.get("season") or ""))
    LOGGER.info(
        "Career date advance save=%s through=%s fixtures=%s seasons=%s players_trained=%s duration_ms=%.1f",
        save["id"],target_date,total_matches,rolled_seasons,total_players_trained,
        (time.perf_counter()-advance_started)*1000,
    )
    return {
        "ok":True,"game_date":target_date.isoformat(),"matches_simulated":total_matches,
        "players_trained":total_players_trained,"seasons_opened":rolled_seasons,
        "results":manager_results,"manager_result":manager_results[-1] if manager_results else None,
    }





@app.get("/api/season/awards")
def season_awards(
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    rows = conn.execute(
        """SELECT a.season,a.award_code,a.score,a.details,p.id AS player_id,p.name,
                  p.position,p.overall,c.name AS club_name
           FROM sm27_season_awards a
           JOIN players p ON p.id=a.player_id
           LEFT JOIN clubs c ON c.id=a.club_id
           WHERE a.game_state_id=%s
           ORDER BY a.season DESC,a.award_code""",
        (save["id"],),
    ).fetchall()
    return {"items": [dict(row) for row in rows]}


@app.get("/api/matches/{fixture_id}")
def match_details(
    fixture_id: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    fixture_row = conn.execute(
        """SELECT f.*,t.name AS tournament_name,t.logo_url AS tournament_logo,
                  h.name AS home_name,h.logo_url AS home_logo,
                  a.name AS away_name,a.logo_url AS away_logo
           FROM fixtures f
           LEFT JOIN tournaments t ON t.id=f.tournament_id
           JOIN clubs h ON h.id=f.home_club_id
           JOIN clubs a ON a.id=f.away_club_id
           WHERE f.id=%s AND f.game_state_id=%s""",
        (fixture_id, save["id"]),
    ).fetchone()
    if not fixture_row:
        raise HTTPException(status_code=404, detail="Матч не найден в текущей карьере")
    fixture = dict(fixture_row)
    match_stats = (fixture.get("notes") or {}).get("match")
    if not isinstance(match_stats, dict):
        match_stats = None

    player_rows = conn.execute(
        """SELECT s.player_id,s.club_id,c.name AS club_name,p.name,p.position,
                  s.minutes_played,s.rating,s.goals,s.assists,s.shots,s.shots_on_target,
                  s.passes,s.accurate_passes,s.tackles,s.interceptions,s.key_passes,
                  s.yellow_cards,s.red_cards,s.saves,s.clean_sheet,s.is_mvp,s.is_estimate
           FROM fixture_player_stats s
           JOIN players p ON p.id=s.player_id
           JOIN clubs c ON c.id=s.club_id
           WHERE s.fixture_id=%s
           ORDER BY s.rating DESC,s.goals DESC,s.assists DESC,p.name""",
        (fixture_id,),
    ).fetchall()
    event_rows = conn.execute(
        """SELECT e.minute,e.added_time,e.event_type,e.detail,c.name AS club_name,
                  p.name AS player_name,a.name AS assist_name
           FROM match_events e
           LEFT JOIN clubs c ON c.id=e.club_id
           LEFT JOIN players p ON p.id=e.player_id
           LEFT JOIN players a ON a.id=e.assist_player_id
           WHERE e.fixture_id=%s
           ORDER BY e.minute,e.added_time,e.id""",
        (fixture_id,),
    ).fetchall()
    return serialise({
        "fixture": fixture,
        "stats": match_stats,
        "players": [dict(row) for row in player_rows],
        "events": [dict(row) for row in event_rows],
        "historical_estimate": bool(match_stats and match_stats.get("historical_estimate")),
        "stats_available": bool(player_rows),
    })


@app.get("/api/tournaments")
def tournaments(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> list:
    save = require_save(conn, str(manager["id"]))
    rows = conn.execute(
        """SELECT t.id,t.code,t.name,t.country,t.continent,t.tournament_type,t.tier,t.logo_url,
                  ct.season,
                  count(DISTINCT ct.club_id)::int AS teams,
                  count(DISTINCT f.id)::int AS fixtures,
                  count(DISTINCT f.id) FILTER (WHERE f.status='completed')::int AS played_fixtures,
                  bool_or(ct.club_id=%s::uuid) AS is_participant,
                  (t.code='SM27-ESP-LL' OR EXISTS (
                    SELECT 1
                    FROM tournaments lower
                    JOIN club_tournaments lower_ct ON lower_ct.tournament_id=lower.id
                    WHERE lower.tournament_type='league'
                      AND lower.tier>t.tier
                      AND lower_ct.game_state_id=ct.game_state_id
                      AND lower_ct.season=ct.season
                      AND lower.code=CASE t.code
                        WHEN 'SM27-ENG-PL' THEN 'SM27-ENG-CH'
                        WHEN 'SM27-FRA-L1' THEN 'SM27-FRA-L2'
                        WHEN 'SM27-DEU-BL' THEN 'SM27-DEU-B2'
                        WHEN 'SM27-ITA-SA' THEN 'SM27-ITA-SB'
                        ELSE NULL END
                    GROUP BY lower.id
                    HAVING count(DISTINCT lower_ct.club_id)=CASE t.code
                      WHEN 'SM27-ENG-PL' THEN 24
                      WHEN 'SM27-FRA-L1' THEN 18
                      WHEN 'SM27-DEU-BL' THEN 18
                      WHEN 'SM27-ITA-SA' THEN 19
                      ELSE 0 END
                  )) AS has_lower_division
           FROM club_tournaments ct
           JOIN tournaments t ON t.id=ct.tournament_id
           LEFT JOIN fixtures f
             ON f.game_state_id=ct.game_state_id AND f.tournament_id=ct.tournament_id AND f.season=ct.season
           WHERE ct.game_state_id=%s AND ct.season=%s
           GROUP BY t.id,ct.game_state_id,ct.season
           ORDER BY CASE
                      WHEN t.tournament_type='league'
                           AND t.code NOT IN ('SM27-UCL','SM27-UEL','SM27-UECL') THEN 0
                      WHEN position('super cup' in lower(t.name))>0
                           OR position('суперкубок' in lower(t.name))>0 THEN 3
                      WHEN t.code IN ('SM27-UCL','SM27-UEL','SM27-UECL')
                           OR t.tournament_type='continental_cup' THEN 1
                      WHEN t.tournament_type='domestic_cup' THEN 2
                      ELSE 4 END,
                    t.tier,t.name""",
        (save["managed_club_id"],save["id"], save["season"]),
    ).fetchall()
    return serialise([dict(row) for row in rows])


@app.get("/api/tournaments/{tournament_id}")
def tournament_details(
    tournament_id: str,
    manager: dict = Depends(manager_dep),
    conn: Connection = Depends(db_dep),
) -> dict:
    save = require_save(conn, str(manager["id"]))
    tournament = conn.execute(
        """SELECT t.id,t.code,t.name,t.country,t.continent,t.tournament_type,t.logo_url,t.format,
                  ct.season
           FROM tournaments t
           JOIN club_tournaments ct ON ct.tournament_id=t.id
           WHERE t.id=%s AND ct.game_state_id=%s AND ct.season=%s
           LIMIT 1""",
        (tournament_id, save["id"], save["season"]),
    ).fetchone()
    if not tournament:
        raise HTTPException(status_code=404, detail="Турнир не найден в текущем сезоне")

    standings_rows = conn.execute(
        """WITH match_results AS (
               SELECT f.home_club_id AS club_id,f.id AS fixture_id,f.match_date,
                      CASE WHEN f.home_score>f.away_score THEN 'W'
                           WHEN f.home_score=f.away_score THEN 'D' ELSE 'L' END AS result
               FROM fixtures f
               WHERE f.game_state_id=%s AND f.tournament_id=%s AND f.season=%s
                 AND f.status='completed'
               UNION ALL
               SELECT f.away_club_id AS club_id,f.id AS fixture_id,f.match_date,
                      CASE WHEN f.away_score>f.home_score THEN 'W'
                           WHEN f.away_score=f.home_score THEN 'D' ELSE 'L' END AS result
               FROM fixtures f
               WHERE f.game_state_id=%s AND f.tournament_id=%s AND f.season=%s
                 AND f.status='completed'
           ),
           ranked_form AS (
               SELECT club_id,fixture_id,match_date,result,
                      row_number() OVER(PARTITION BY club_id ORDER BY match_date DESC,fixture_id DESC) AS rn
               FROM match_results
           ),
           form AS (
               SELECT club_id,json_agg(result ORDER BY match_date ASC,fixture_id ASC) AS results
               FROM ranked_form WHERE rn<=5 GROUP BY club_id
           )
           SELECT c.id AS club_id,c.name,c.logo_url,ct.played,ct.won,ct.drawn,ct.lost,
                  ct.goals_for,ct.goals_against,ct.goal_difference,ct.points,
                  coalesce(form.results,'[]'::json) AS form
           FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
           LEFT JOIN form ON form.club_id=ct.club_id
           WHERE ct.game_state_id=%s AND ct.tournament_id=%s AND ct.season=%s
           ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,ct.goals_for DESC,c.name""",
        (save["id"],tournament_id,save["season"],
         save["id"],tournament_id,save["season"],
         save["id"],tournament_id,save["season"]),
    ).fetchall()
    player_rows = conn.execute(
        """SELECT p.id AS player_id,p.name,p.position,p.nationality,p.nationality_flag,
                  c.name AS club_name,c.logo_url AS club_logo,
                  count(*)::int AS appearances,
                  round(avg(s.rating)::numeric,2)::float AS average_rating,
                  sum(s.goals)::int AS goals,sum(s.assists)::int AS assists,
                  (sum(s.goals)+sum(s.assists))::int AS goal_contributions,
                  count(*) FILTER (WHERE s.is_mvp)::int AS mvp,
                  sum(s.yellow_cards)::int AS yellow_cards,sum(s.red_cards)::int AS red_cards,
                  count(*) FILTER (WHERE s.clean_sheet)::int AS clean_sheets
           FROM fixture_player_stats s
           JOIN fixtures f ON f.id=s.fixture_id AND f.status='completed'
           JOIN players p ON p.id=s.player_id
           JOIN clubs c ON c.id=s.club_id
           WHERE s.game_state_id=%s AND s.tournament_id=%s AND f.season=%s
           GROUP BY p.id,p.name,p.position,c.name,c.logo_url
           ORDER BY average_rating DESC,goal_contributions DESC,goals DESC,p.name""",
        (save["id"], tournament_id, save["season"]),
    ).fetchall()
    team_rows = conn.execute(
        """SELECT c.id AS club_id,c.name,c.logo_url,
                  coalesce(sum(s.goals),0)::int AS goals,
                  round(avg(s.rating)::numeric,2)::float AS average_rating,
                  count(*) FILTER (WHERE s.is_mvp)::int AS mvp,
                  coalesce(sum(s.yellow_cards),0)::int AS yellow_cards,
                  coalesce(sum(s.red_cards),0)::int AS red_cards,
                  count(*) FILTER (WHERE s.clean_sheet)::int AS clean_sheets
           FROM fixture_player_stats s
           JOIN fixtures f ON f.id=s.fixture_id AND f.status='completed'
           JOIN clubs c ON c.id=s.club_id
           WHERE s.game_state_id=%s AND s.tournament_id=%s AND f.season=%s
           GROUP BY c.id,c.name,c.logo_url
           ORDER BY goals DESC,average_rating DESC,c.name""",
        (save["id"], tournament_id, save["season"]),
    ).fetchall()
    match_rows: list[dict] = []
    tournament_type = str(tournament.get("tournament_type") or "")
    is_knockout_cup = tournament_type in {"domestic_cup", "continental_cup"}
    tournament_format = tournament.get("format") or {}
    is_uefa_swiss = (
        isinstance(tournament_format, dict)
        and tournament_format.get("competition_format") == "uefa_swiss"
    )
    if is_knockout_cup or is_uefa_swiss:
        stage_filter = ""
        match_rows = [
            dict(row) for row in conn.execute(
                """SELECT f.id,f.matchday,f.stage,f.leg,f.match_date::date AS match_date,
                          f.status,f.home_score,f.away_score,f.home_penalties,f.away_penalties,
                          home.name AS home_name,home.logo_url AS home_logo,
                          away.name AS away_name,away.logo_url AS away_logo,
                          (f.home_club_id=%s OR f.away_club_id=%s) AS is_managed
                   FROM fixtures f
                   JOIN clubs home ON home.id=f.home_club_id AND home.game_state_id=f.game_state_id
                   JOIN clubs away ON away.id=f.away_club_id AND away.game_state_id=f.game_state_id
                   WHERE f.game_state_id=%s AND f.tournament_id=%s AND f.season=%s""" + stage_filter + """
                   ORDER BY f.matchday,f.match_date,f.id""",
                (save["managed_club_id"],save["managed_club_id"],save["id"],tournament_id,save["season"]),
            ).fetchall()
        ]
    totals = conn.execute(
        """SELECT count(*) FILTER (WHERE status='completed')::int AS played_matches,
                  count(*) FILTER (WHERE status='scheduled')::int AS scheduled_matches,
                  count(*)::int AS total_matches,
                  coalesce(sum(home_score+away_score) FILTER (WHERE status='completed'),0)::int AS goals
           FROM fixtures
           WHERE game_state_id=%s AND tournament_id=%s AND season=%s""",
        (save["id"], tournament_id, save["season"]),
    ).fetchone()
    return serialise({
        "tournament": dict(tournament),
        "standings": [dict(row) for row in standings_rows],
        "players": [
            {**dict(row), "nationality_flag": row["nationality_flag"] or flag_for_nationality(row["nationality"])}
            for row in player_rows
        ],
        "teams": [dict(row) for row in team_rows],
        "matches": [dict(row) for row in match_rows],
        "totals": dict(totals),
    })


@app.get("/api/standings")
def standings(manager: dict = Depends(manager_dep), conn: Connection = Depends(db_dep)) -> list:
    save = require_save(conn, str(manager["id"]))
    rows = conn.execute(
        """WITH match_results AS (
               SELECT f.home_club_id AS club_id,f.id AS fixture_id,f.match_date,
                      CASE WHEN f.home_score>f.away_score THEN 'W'
                           WHEN f.home_score=f.away_score THEN 'D' ELSE 'L' END AS result
               FROM fixtures f WHERE f.game_state_id=%s AND f.season=%s AND f.status='completed'
               UNION ALL
               SELECT f.away_club_id AS club_id,f.id AS fixture_id,f.match_date,
                      CASE WHEN f.away_score>f.home_score THEN 'W'
                           WHEN f.away_score=f.home_score THEN 'D' ELSE 'L' END AS result
               FROM fixtures f WHERE f.game_state_id=%s AND f.season=%s AND f.status='completed'
           ),
           ranked_form AS (
               SELECT club_id,fixture_id,match_date,result,
                      row_number() OVER(PARTITION BY club_id ORDER BY match_date DESC,fixture_id DESC) AS rn
               FROM match_results
           ),
           form AS (
               SELECT club_id,json_agg(result ORDER BY match_date ASC,fixture_id ASC) AS results
               FROM ranked_form WHERE rn<=5 GROUP BY club_id
           )
           SELECT c.name,c.logo_url,ct.played,ct.won,ct.drawn,ct.lost,ct.goals_for,ct.goals_against,
                  ct.goal_difference,ct.points,coalesce(form.results,'[]'::json) AS form
           FROM club_tournaments ct JOIN clubs c ON c.id=ct.club_id
           LEFT JOIN form ON form.club_id=ct.club_id
           WHERE ct.game_state_id=%s AND ct.season=%s
           ORDER BY ct.points DESC,coalesce(ct.goal_difference,0) DESC,ct.goals_for DESC,c.name""",
        (save["id"],save["season"],save["id"],save["season"],save["id"],save["season"]),
    ).fetchall()
    return serialise([dict(row) for row in rows])

@app.get("/api/data-status")
def data_status(conn: Connection = Depends(db_dep)) -> dict:
    counts = conn.execute(
        """SELECT (SELECT count(*) FROM sm27_club_pool) AS clubs,
                  (SELECT count(*) FROM world_player_catalog) AS players,
                  (SELECT count(*) FROM sm27_club_pool WHERE has_squad) AS clubs_with_squads,
                  (SELECT max(source_snapshot) FROM sm27_club_pool) AS snapshot,
                  (SELECT count(*) FROM fc27_player_catalog) AS fc27_catalog_players,
                  (SELECT count(*) FROM players WHERE fc27_player_id IS NOT NULL) AS career_players_with_fc27,
                  (SELECT status FROM fc27_import_state WHERE import_key='ratings') AS fc27_import_status"""
    ).fetchone()
    return serialise({"status": "ready" if counts["clubs"] >= 100 else "needs_import", **dict(counts)})
