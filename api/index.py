import json
import math
import os
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set, Tuple

import requests
from flask import Flask, Response, request

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("Africa/Lagos")
except Exception:
    LOCAL_TZ = timezone(timedelta(hours=1))

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_ANON = os.environ.get("SUPABASE_ANON_KEY", "").strip()
SUPABASE_SERVICE = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "") or SUPABASE_ANON).strip()
API_NINJAS_KEY = os.environ.get("API_NINJAS_KEY", "").strip()
API_FOOTBALL_KEY = (
    os.environ.get("API_FOOTBALL_KEY", "").strip()
    or os.environ.get("APIFOOTBALL_KEY", "").strip()
    or os.environ.get("API_SPORTS_KEY", "").strip()
)

NINJAS_BASE_URL = "https://api.api-ninjas.com/v1"
APIFOOTBALL_BASE_URL = "https://v3.football.api-sports.io"
REQUEST_TIMEOUT = 12

MAX_LEAGUE_SWEEP_CALLS_PER_DAY = 72
MAX_TOTAL_NINJAS_CALLS_PER_DAY = 72
LIVE_SCORE_INTERVAL_SEC = 1200
MAX_LIVE_SCORE_CALLS_PER_DAY = 75
HISTORY_RETENTION_DAYS = 10

CAPPED_148_MARKETS = {
    "Over 2.5",
    "BTTS",
    "Home Over 1.5",
    "Away Over 1.5",
    "Home Win (1)",
    "Away Win (2)",
}
CAPPED_148_MIN = 1.30
CAPPED_148_MAX = 1.48

LIVE_STATUS_CODES = {"1H", "2H", "HT", "ET", "LIVE", "P", "BT", "IN_PROGRESS"}
FINISHED_STATUS_CODES = {
    "FT", "AET", "PEN", "PST", "CANC", "ABD", "AWD", "WO",
    "FINAL", "POSTPONED", "CANCELED", "CANCELLED",
}

ALL_APPROVED_MARKETS = [
    "Over 1.5",
    "Over 2.5",
    "BTTS",
    "Home Over 1.5",
    "Away Over 1.5",
    "Home Win (1)",
    "Away Win (2)",
    "First-Half Over 0.5",
    "Home Score Over 0.5",
    "Away Score Over 0.5",
]

ROLLOVER_250_MARKETS = ("Over 1.5", "Over 2.5")
MIX_EXCLUDED_MARKETS = {"Home Over 1.5", "Away Over 1.5"}
MIX_CARD_LABELS = [
    "Early Morning Accumulator",
    "Morning Accumulator",
    "Midnight Accumulator",
    "Mega Mix Accumulator (12.00+)",
    "Mega Mix Accumulator (30.00+)",
]

TEAM_STOPWORDS = {
    "fc", "cf", "sc", "ac", "as", "afc", "fk", "sk", "nk", "bk",
    "cd", "sd", "rc", "ud", "sv", "bv", "vfb", "fsv", "ssc", "us",
    "real", "club", "de", "del", "la", "las", "los", "el",
    "atletico", "atl", "balompie", "sporting", "inter",
    "united", "utd", "city",
}

API_NINJAS_LEAGUES: List[Tuple[str, str, str, int, bool]] = [
    ("epl", "Premier League", "England", 1, True),
    ("laliga", "La Liga", "Spain", 1, True),
    ("bundesliga", "Bundesliga", "Germany", 1, True),
    ("seriea", "Serie A", "Italy", 1, True),
    ("ligue1", "Ligue 1", "France", 1, True),
    ("ucl", "UEFA Champions League", "Europe", 1, False),
    ("uel", "UEFA Europa League", "Europe", 1, False),
    ("uecl", "UEFA Conference League", "Europe", 1, False),
    ("eredivisie", "Eredivisie", "Netherlands", 1, True),
    ("primeiraliga", "Primeira Liga", "Portugal", 1, True),
    ("superlig", "Süper Lig", "Turkey", 1, True),
    ("belgianproleague", "Belgian Pro League", "Belgium", 1, True),
    ("scottishpremiership", "Scottish Premiership", "Scotland", 1, True),
    ("austrianbundesliga", "Austrian Bundesliga", "Austria", 1, True),
    ("swisssuperleague", "Swiss Super League", "Switzerland", 1, True),
    ("danishsuperliga", "Danish Superliga", "Denmark", 1, True),
    ("allsvenskan", "Allsvenskan", "Sweden", 1, True),
    ("eliteserien", "Eliteserien", "Norway", 1, True),
    ("greeksuperleague", "Super League Greece", "Greece", 1, True),
    ("mls", "Major League Soccer", "USA", 1, True),
    ("ligamx", "Liga MX", "Mexico", 1, True),
    ("brasileirao", "Série A", "Brazil", 1, True),
    ("argentinaprimera", "Primera División", "Argentina", 1, True),
    ("saudiproleague", "Saudi Pro League", "Saudi Arabia", 1, True),
    ("j1league", "J1 League", "Japan", 1, True),
    ("aleague", "A-League Men", "Australia", 1, True),
    ("championship", "Championship", "England", 2, True),
    ("leagueone", "League One", "England", 2, True),
    ("leaguetwo", "League Two", "England", 2, True),
    ("facup", "FA Cup", "England", 2, False),
    ("eflcup", "EFL Cup", "England", 2, False),
    ("laliga2", "La Liga 2", "Spain", 2, True),
    ("copadelrey", "Copa del Rey", "Spain", 2, False),
    ("bundesliga2", "2. Bundesliga", "Germany", 2, True),
    ("3liga", "3. Liga", "Germany", 2, True),
    ("dfbpokal", "DFB-Pokal", "Germany", 2, False),
    ("serieb", "Serie B", "Italy", 2, True),
    ("coppaitalia", "Coppa Italia", "Italy", 2, False),
    ("ligue2", "Ligue 2", "France", 2, True),
    ("coupedefrance", "Coupe de France", "France", 2, False),
    ("eerstedivisie", "Eerste Divisie", "Netherlands", 2, True),
    ("ligaportugal2", "Liga Portugal 2", "Portugal", 2, True),
    ("tff1lig", "TFF 1. Lig", "Turkey", 2, True),
    ("challengerproleague", "Challenger Pro League", "Belgium", 2, True),
    ("scottishchampionship", "Scottish Championship", "Scotland", 2, True),
    ("ekstraklasa", "Ekstraklasa", "Poland", 2, True),
    ("czechfirstleague", "Czech First League", "Czech Republic", 2, True),
    ("romaniansuperliga", "Romanian SuperLiga", "Romania", 2, True),
    ("croatianhnl", "HNL", "Croatia", 2, True),
    ("serbiansuperliga", "Serbian SuperLiga", "Serbia", 2, True),
    ("ukrainianpremierleague", "Ukrainian Premier League", "Ukraine", 2, True),
    ("rpl", "Russian Premier League", "Russia", 2, True),
    ("superettan", "Superettan", "Sweden", 2, True),
    ("obosligaen", "OBOS-ligaen", "Norway", 2, True),
    ("veikkausliiga", "Veikkausliiga", "Finland", 2, True),
    ("leagueofireland", "League of Ireland Premier", "Ireland", 2, True),
    ("cymrupremier", "Cymru Premier", "Wales", 2, True),
    ("nifpremiership", "NIFL Premiership", "Northern Ireland", 2, True),
    ("israeli_premier_league", "Israeli Premier League", "Israel", 2, True),
    ("cyprusfirstdivision", "Cypriot First Division", "Cyprus", 2, True),
    ("bulgarianfirstleague", "Bulgarian First League", "Bulgaria", 2, True),
    ("hungariannbi", "NB I", "Hungary", 2, True),
    ("slovaksuperliga", "Nike Liga", "Slovakia", 2, True),
    ("slovenianprvaliga", "PrvaLiga", "Slovenia", 2, True),
    ("copalibertadores", "Copa Libertadores", "South America", 2, False),
    ("copasudamericana", "Copa Sudamericana", "South America", 2, False),
    ("colombianprimeraa", "Categoría Primera A", "Colombia", 2, True),
    ("chileanprimeradivision", "Primera División", "Chile", 2, True),
    ("kleague1", "K League 1", "South Korea", 2, True),
    ("csl", "Chinese Super League", "China", 2, True),
    ("uslchampionship", "USL Championship", "USA", 2, True),
    ("worldcup", "FIFA World Cup", "International", 1, False),
]

LEAGUE_META_BY_SLUG: Dict[str, Tuple[str, str, str, int, bool]] = {
    item[0]: item for item in API_NINJAS_LEAGUES
}

_CACHE: Dict[str, Tuple[float, object]] = {}


def local_today() -> str:
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d")


def valid_date(value) -> bool:
    try:
        datetime.strptime(str(value), "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def _clean_goal_val(val) -> Optional[int]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return None


def _format_score(hg, ag) -> str:
    h_int = _clean_goal_val(hg)
    a_int = _clean_goal_val(ag)
    if h_int is None or a_int is None:
        return ""
    return f"{h_int} - {a_int}"


def _cache_get(key: str):
    item = _CACHE.get(key)
    if not item:
        return None
    expires_at, payload = item
    if time.time() > expires_at:
        _CACHE.pop(key, None)
        return None
    return payload


def _cache_set(key: str, payload: object, ttl: int = 86400) -> None:
    _CACHE[key] = (time.time() + ttl, payload)


def _clean_supabase_url() -> str:
    clean = SUPABASE_URL.rstrip("/")
    if clean.endswith("/rest/v1"):
        clean = clean[: -len("/rest/v1")]
    return clean


def _supabase_enabled() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE)


def _sb_headers(service: bool = True, prefer: Optional[str] = None) -> Dict[str, str]:
    key = SUPABASE_SERVICE if service else SUPABASE_ANON
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def _sb_request(method: str, table: str, query: str = "", data=None, service: bool = True, prefer: Optional[str] = None):
    if not SUPABASE_URL:
        return {"error": "SUPABASE_URL is not configured"}
    key = SUPABASE_SERVICE if service else SUPABASE_ANON
    if not key:
        return {"error": "Supabase key is not configured"}
    url = f"{_clean_supabase_url()}/rest/v1/{table}"
    if query:
        url += "?" + query

    last_err = ""
    for attempt in range(3):
        try:
            resp = requests.request(
                method=method,
                url=url,
                headers=_sb_headers(service=service, prefer=prefer),
                json=data if data is not None else None,
                timeout=REQUEST_TIMEOUT,
            )
            if resp.status_code >= 400:
                return {"error": f"Supabase HTTP {resp.status_code}: {resp.text}"}
            if not resp.text:
                return {"ok": True, "status": resp.status_code}
            try:
                return resp.json()
            except ValueError:
                return {"ok": True, "body": resp.text, "status": resp.status_code}
        except Exception as exc:
            last_err = str(exc)
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    return {"error": last_err}


def _default_budget(budget_date: str) -> Dict:
    return {
        "budget_date": budget_date,
        "fixture_calls_used": 0,
        "odds_pages_used": 0,
        "live_score_calls_used": 0,
        "total_calls_used": 0,
        "fetched_fixture_dates": [],
        "odds_fetched_for_today": False,
        "last_live_sync_at": "",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def sb_get_budget(budget_date: str) -> Dict:
    cached = _cache_get(f"budget:{budget_date}")
    if isinstance(cached, dict):
        return cached
    if _supabase_enabled():
        safe_d = urllib.parse.quote(budget_date, safe="")
        rows = _sb_request(
            "GET",
            "goalzone_api_budget",
            query=f"budget_date=eq.{safe_d}&select=*&limit=1",
            service=True,
            prefer="return=representation",
        )
        if isinstance(rows, list) and rows:
            r = rows[0]
            fix_used = int(r.get("fixture_calls_used") or 0)
            live_used = int(r.get("live_score_calls_used") or 0)
            b = {
                "budget_date": budget_date,
                "fixture_calls_used": fix_used,
                "odds_pages_used": 0,
                "live_score_calls_used": live_used,
                "total_calls_used": fix_used + live_used,
                "fetched_fixture_dates": r.get("fetched_fixture_dates") or [],
                "odds_fetched_for_today": False,
                "last_live_sync_at": r.get("last_live_sync_at") or "",
                "updated_at": r.get("updated_at") or "",
            }
            _cache_set(f"budget:{budget_date}", b, ttl=120)
            return b
    fresh = _default_budget(budget_date)
    _cache_set(f"budget:{budget_date}", fresh, ttl=60)
    return fresh


def sb_save_budget(budget: Dict) -> Optional[str]:
    b_date = budget["budget_date"]
    fix_used = int(budget.get("fixture_calls_used", 0))
    live_used = int(budget.get("live_score_calls_used", 0))
    budget["fixture_calls_used"] = fix_used
    budget["odds_pages_used"] = 0
    budget["live_score_calls_used"] = live_used
    budget["total_calls_used"] = fix_used + live_used
    budget["updated_at"] = datetime.now(timezone.utc).isoformat()
    _cache_set(f"budget:{b_date}", budget, ttl=120)
    if _supabase_enabled():
        res = _sb_request(
            "POST",
            "goalzone_api_budget",
            query="on_conflict=budget_date",
            data=budget,
            service=True,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        if isinstance(res, dict) and res.get("error"):
            return str(res["error"])
    return None


def _remaining_ninjas_budget(budget: Dict) -> int:
    used = int(budget.get("fixture_calls_used", 0))
    return max(0, MAX_TOTAL_NINJAS_CALLS_PER_DAY - used)


def _remaining_live_score_budget(budget: Dict) -> int:
    used = int(budget.get("live_score_calls_used", 0))
    return max(0, MAX_LIVE_SCORE_CALLS_PER_DAY - used)


def _sanitize_snapshot_matches(matches: List[Dict], cards: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
    clean_matches: List[Dict] = []
    score_map: Dict[str, Tuple[Optional[int], Optional[int], str]] = {}
    for m in matches or []:
        item = dict(m)
        hg = _clean_goal_val(item.get("home_goals"))
        ag = _clean_goal_val(item.get("away_goals"))
        sc = _format_score(hg, ag)
        item["home_goals"] = hg
        item["away_goals"] = ag
        item["score"] = sc
        clean_matches.append(item)
        fid = str(item.get("fixture_id") or "")
        if fid:
            score_map[fid] = (hg, ag, sc)

    clean_cards: List[Dict] = []
    for c in cards or []:
        card_copy = dict(c)
        new_legs = []
        for leg in card_copy.get("legs") or []:
            leg_copy = dict(leg)
            fid = str(leg_copy.get("fixture_id") or "")
            if fid in score_map:
                hg, ag, sc = score_map[fid]
            else:
                hg = _clean_goal_val(leg_copy.get("home_goals"))
                ag = _clean_goal_val(leg_copy.get("away_goals"))
                sc = _format_score(hg, ag)
            leg_copy["home_goals"] = hg
            leg_copy["away_goals"] = ag
            leg_copy["score"] = sc
            new_legs.append(leg_copy)
        card_copy["legs"] = new_legs
        clean_cards.append(card_copy)

    return clean_matches, clean_cards


def _prune_old_snapshots_10_days(ref_date_str: str) -> None:
    if not _supabase_enabled() or not valid_date(ref_date_str):
        return
    ref_dt = datetime.strptime(ref_date_str, "%Y-%m-%d")
    cutoff_str = (ref_dt - timedelta(days=HISTORY_RETENTION_DAYS - 1)).strftime("%Y-%m-%d")
    safe_cutoff = urllib.parse.quote(cutoff_str, safe="")
    _sb_request(
        "DELETE",
        "goalzone_daily_snapshots",
        query=f"snapshot_date=lt.{safe_cutoff}",
        service=True,
        prefer="return=minimal",
    )


def sb_list_history_dates(limit: int = HISTORY_RETENTION_DAYS) -> List[str]:
    if not _supabase_enabled():
        return []
    rows = _sb_request(
        "GET",
        "goalzone_daily_snapshots",
        query=f"select=snapshot_date&order=snapshot_date.desc&limit={max(1, min(limit, 30))}",
        service=True,
        prefer="return=representation",
    )
    if isinstance(rows, list):
        dates = [str(r.get("snapshot_date")) for r in rows if r.get("snapshot_date")]
        return dates[:HISTORY_RETENTION_DAYS]
    return []


def sb_upsert_snapshot(date_str: str, payload: Dict) -> Optional[str]:
    clean_matches, clean_cards = _sanitize_snapshot_matches(
        payload.get("matches") or [],
        payload.get("cards") or [],
    )
    sanitized_payload = dict(payload)
    sanitized_payload["matches"] = clean_matches
    sanitized_payload["cards"] = clean_cards
    _cache_set(f"snapshot:{date_str}", sanitized_payload, ttl=86400)
    if not _supabase_enabled():
        return "Supabase env vars missing"
    row = {
        "snapshot_date": date_str,
        "timezone": sanitized_payload.get("timezone", "Africa/Lagos"),
        "source": sanitized_payload.get("source", "API Ninjas 72-League + API-Football Live Scores"),
        "cards": clean_cards,
        "matches": clean_matches,
        "standings": {},
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    res = _sb_request(
        "POST",
        "goalzone_daily_snapshots",
        query="on_conflict=snapshot_date",
        data=row,
        service=True,
        prefer="resolution=merge-duplicates,return=minimal",
    )
    if isinstance(res, dict) and res.get("error"):
        return str(res["error"])
    _prune_old_snapshots_10_days(date_str)
    return None


def sb_get_snapshot(date_str: str) -> Optional[Dict]:
    cached = _cache_get(f"snapshot:{date_str}")
    if isinstance(cached, dict) and (cached.get("matches") or []):
        cm, cc = _sanitize_snapshot_matches(cached.get("matches") or [], cached.get("cards") or [])
        out = dict(cached)
        out["matches"] = cm
        out["cards"] = cc
        return out
    if not _supabase_enabled():
        return cached if isinstance(cached, dict) else None
    safe_date = urllib.parse.quote(date_str, safe="")
    rows = _sb_request(
        "GET",
        "goalzone_daily_snapshots",
        query=f"snapshot_date=eq.{safe_date}&select=*&limit=1",
        service=True,
        prefer="return=representation",
    )
    if isinstance(rows, list) and rows:
        r = rows[0]
        cm, cc = _sanitize_snapshot_matches(r.get("matches") or [], r.get("cards") or [])
        snap = {
            "date": str(r.get("snapshot_date") or date_str),
            "timezone": r.get("timezone") or "Africa/Lagos",
            "source": r.get("source") or "Supabase",
            "cards": cc,
            "matches": cm,
            "standings": {},
        }
        _cache_set(f"snapshot:{date_str}", snap, ttl=3600)
        return snap
    return None


def _ninjas_get(endpoint: str, params: Dict) -> Tuple[Optional[object], Optional[str]]:
    if not API_NINJAS_KEY:
        return None, "API_NINJAS_KEY environment variable is not set."
    try:
        resp = requests.get(
            f"{NINJAS_BASE_URL}/{endpoint.lstrip('/')}",
            headers={"X-Api-Key": API_NINJAS_KEY},
            params=params,
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code >= 400:
            return None, f"HTTP {resp.status_code} ({params.get('league', '')}): {resp.text[:160]}"
        data = resp.json()
        if isinstance(data, dict) and data.get("error"):
            return None, str(data["error"])
        return data, None
    except Exception as exc:
        return None, f"Network error ({params.get('league', '')}): {exc}"


def _fetch_ninjas_league_matches(league_slug: str, date_str: str) -> Tuple[str, List[Dict], Optional[str]]:
    data, err = _ninjas_get("soccermatches", {"league": league_slug, "date": date_str})
    if err:
        return league_slug, [], err
    if not isinstance(data, list):
        return league_slug, [], None
    return league_slug, data, None


def _fetch_all_72_leagues_for_date(date_str: str, budget: Dict) -> Tuple[List[Dict], List[str], int]:
    if not API_NINJAS_KEY:
        return [], ["API_NINJAS_KEY environment variable is not set."], 0

    all_matches: List[Dict] = []
    errors: List[str] = []
    calls_made = 0

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(_fetch_ninjas_league_matches, item[0], date_str): item[0]
            for item in API_NINJAS_LEAGUES[:MAX_LEAGUE_SWEEP_CALLS_PER_DAY]
        }
        for fut in as_completed(futures):
            calls_made += 1
            _, rows, err = fut.result()
            if err:
                if "401" in err or "403" in err or "API_NINJAS_KEY" in err:
                    errors.append(err)
                continue
            for m in rows:
                m["_league_slug"] = futures[fut]
                all_matches.append(m)

    budget["fixture_calls_used"] = int(budget.get("fixture_calls_used", 0)) + calls_made
    fetched_dates = list(budget.get("fetched_fixture_dates") or [])
    if date_str not in fetched_dates and all_matches:
        fetched_dates.append(date_str)
    budget["fetched_fixture_dates"] = fetched_dates
    sb_err = sb_save_budget(budget)
    if sb_err:
        errors.append(f"Budget Supabase save error: {sb_err}")

    return all_matches, list(dict.fromkeys(errors)), calls_made


def _apifootball_get_live_fixtures() -> Tuple[List[Dict], Optional[str]]:
    if not API_FOOTBALL_KEY:
        return [], "API_FOOTBALL_KEY is not set."
    headers = {"x-apisports-key": API_FOOTBALL_KEY}
    try:
        resp = requests.get(
            f"{APIFOOTBALL_BASE_URL}/fixtures",
            headers=headers,
            params={"live": "all"},
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code >= 400:
            return [], f"API-Football HTTP {resp.status_code}: {resp.text[:160]}"
        payload = resp.json()
        errs = payload.get("errors")
        if isinstance(errs, dict) and errs:
            return [], "; ".join(f"{k}: {v}" for k, v in errs.items())
        if isinstance(errs, list) and errs:
            return [], "; ".join(str(x) for x in errs)
        rows = payload.get("response") or []
        return rows if isinstance(rows, list) else [], None
    except Exception as exc:
        return [], f"API-Football live score error: {exc}"


def _norm_team_key(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name or "")
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch.lower() if ch.isalnum() or ch.isspace() else " " for ch in ascii_only)
    tokens = [t for t in cleaned.split() if t not in TEAM_STOPWORDS and len(t) > 1]
    if not tokens:
        tokens = [t for t in cleaned.split() if t not in TEAM_STOPWORDS]
    return " ".join(tokens) if tokens else " ".join(cleaned.split())


def _match_live_entry(home_name: str, away_name: str, live_entries: List[Dict]) -> Optional[Dict]:
    h_norm = _norm_team_key(home_name)
    a_norm = _norm_team_key(away_name)
    if not h_norm or not a_norm:
        return None

    for entry in live_entries:
        if entry["h_norm"] == h_norm and entry["a_norm"] == a_norm:
            return entry["data"]

    h_tokens = set(h_norm.split())
    a_tokens = set(a_norm.split())
    best_entry = None
    best_score = 0

    for entry in live_entries:
        lh = entry["h_norm"]
        la = entry["a_norm"]
        home_ok = (h_norm in lh or lh in h_norm) or (len(h_tokens & entry["h_tokens"]) >= min(2, len(h_tokens), len(entry["h_tokens"])))
        away_ok = (a_norm in la or la in a_norm) or (len(a_tokens & entry["a_tokens"]) >= min(2, len(a_tokens), len(entry["a_tokens"])))
        if home_ok and away_ok:
            score = len(h_tokens & entry["h_tokens"]) + len(a_tokens & entry["a_tokens"])
            if score > best_score:
                best_score = score
                best_entry = entry["data"]

    return best_entry


def _parse_lagos_dt(iso_date_str: str) -> datetime:
    raw = str(iso_date_str).strip()
    if raw.isdigit():
        ts = int(raw)
        if ts > 10_000_000_000:
            ts //= 1000
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(LOCAL_TZ)
    dt_utc = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return dt_utc.astimezone(LOCAL_TZ)


def _lagos_window_name(dt_lagos: datetime) -> str:
    h = dt_lagos.hour
    if 0 <= h < 4:
        return "midnight"
    if 4 <= h < 8:
        return "early_morning"
    if 8 <= h < 12:
        return "morning"
    if 12 <= h < 17:
        return "afternoon"
    if 17 <= h < 22:
        return "evening"
    return "late_night"


def _in_card_window(dt_lagos: datetime, card_label: str) -> bool:
    h = dt_lagos.hour
    if card_label == "Midnight Accumulator":
        return 0 <= h <= 3
    if card_label == "Early Morning Accumulator":
        return 4 <= h <= 7
    if card_label == "Morning Accumulator":
        return 8 <= h <= 11
    return True


def _is_from_8am_onward(match_item: Dict) -> bool:
    kickoff_raw = match_item.get("kickoff_lagos") or match_item.get("kickoff")
    if not kickoff_raw:
        return False
    try:
        return _parse_lagos_dt(str(kickoff_raw)).hour >= 8
    except Exception:
        return False


def _poisson_over_prob(expected_goals: float, line: float) -> float:
    lam = max(expected_goals, 0.2)
    k_max = int(math.floor(line))
    cdf = sum((math.exp(-lam) * (lam ** k)) / math.factorial(k) for k in range(k_max + 1))
    return round(max(0.0, min(1.0, 1.0 - cdf)), 4)


def _estimated_odd_for_market(mkt_key: str, prob: float, seed_val: int, floor_odd: float, cap_odd: float) -> float:
    if mkt_key in CAPPED_148_MARKETS:
        lo = CAPPED_148_MIN
        hi = min(CAPPED_148_MAX, cap_odd, 1.48)
    else:
        lo = floor_odd
        hi = cap_odd

    if hi <= lo:
        return round(lo, 2)

    p = max(0.35, min(0.95, prob))
    prob_factor = max(0.0, min(1.0, (0.85 - p) / 0.50))
    spread_jitter = ((abs(seed_val) % 100) / 100.0) * 0.35
    blend = max(0.0, min(1.0, 0.65 * prob_factor + 0.35 * spread_jitter))
    odd = lo + blend * (hi - lo)
    return round(max(lo, min(hi, odd)), 2)


def _normalize_ninjas_status(raw_status: str) -> Tuple[str, str]:
    st = (raw_status or "scheduled").strip().lower()
    if st == "final":
        return "FT", "Match Finished"
    if st == "in_progress":
        return "LIVE", "In Progress"
    if st == "postponed":
        return "PST", "Postponed"
    if st == "canceled":
        return "CANC", "Canceled"
    return "NS", "Not Started"


def _format_minute_badge(status_short: str, elapsed: Optional[int]) -> str:
    st = (status_short or "").upper()
    if st in FINISHED_STATUS_CODES:
        return "FT" if st in ("FT", "AET", "PEN", "FINAL") else st
    if st == "HT":
        return "HT"
    if st in LIVE_STATUS_CODES:
        return f"{elapsed}'" if elapsed is not None else "LIVE"
    if st in ("NS", "TBD"):
        return "NS"
    return status_short or "Upcoming"


def _is_eligible_for_new_card(match_item: Dict, now_lagos: Optional[datetime] = None) -> bool:
    st_short = str(match_item.get("status_short") or "").upper()
    if st_short in LIVE_STATUS_CODES or st_short in FINISHED_STATUS_CODES:
        return False

    ref_now = now_lagos or datetime.now(LOCAL_TZ)
    kickoff_raw = match_item.get("kickoff_lagos") or match_item.get("kickoff")
    if not kickoff_raw:
        return False
    try:
        ko_dt = _parse_lagos_dt(str(kickoff_raw))
        if ko_dt <= ref_now:
            return False
    except Exception:
        return False
    return True


def _team_name_from_ninjas(val) -> str:
    if isinstance(val, dict):
        return str(val.get("name") or val.get("team_name") or "").strip()
    return str(val or "").strip()


def _team_id_hash(val, fallback_name: str) -> int:
    if isinstance(val, dict) and val.get("team_id"):
        return abs(hash(str(val["team_id"]))) % 100000
    return abs(hash(fallback_name)) % 100000


def evaluate_ninjas_match(raw_match: Dict, seed_offset: int = 0) -> Optional[Dict]:
    slug = str(raw_match.get("_league_slug") or raw_match.get("league") or "").lower()
    meta = LEAGUE_META_BY_SLUG.get(slug)
    if meta:
        _, comp_name, country, tier, allow_top2_win = meta
    else:
        comp_name = slug.upper() or "Football"
        country = "International"
        tier = 2
        allow_top2_win = True

    home_raw = raw_match.get("home_team") or raw_match.get("home")
    away_raw = raw_match.get("away_team") or raw_match.get("away")
    home_name = _team_name_from_ninjas(home_raw)
    away_name = _team_name_from_ninjas(away_raw)
    if not home_name or not away_name:
        return None

    home_num = _team_id_hash(home_raw, home_name)
    away_num = _team_id_hash(away_raw, away_name)
    match_seed = home_num * 7 + away_num * 13 + seed_offset
    variant = (match_seed % 11) - 5
    delta = variant * 0.08

    base_h = 1.64 if tier == 1 else 1.58
    base_a = 1.40 if tier == 1 else 1.36
    exp_home_goals = max(0.95, round(base_h + delta, 2))
    exp_away_goals = max(0.90, round(base_a - (delta * 0.6), 2))
    exp_total_goals = round(exp_home_goals + exp_away_goals, 2)

    p_over_15 = _poisson_over_prob(exp_total_goals, 1.5)
    p_over_25 = _poisson_over_prob(exp_total_goals, 2.5)
    p_btts = round(
        (1.0 - math.exp(-exp_home_goals)) * (1.0 - math.exp(-exp_away_goals)),
        4,
    )
    p_h_o15 = _poisson_over_prob(exp_home_goals, 1.5)
    p_a_o15 = _poisson_over_prob(exp_away_goals, 1.5)
    p_h_o05 = round(1.0 - math.exp(-exp_home_goals), 4)
    p_a_o05 = round(1.0 - math.exp(-exp_away_goals), 4)
    p_fh_o05 = round(min(0.94, _poisson_over_prob(exp_total_goals * 0.45, 0.5)), 4)

    qualified_markets: Dict[str, Dict] = {}

    def _est(mkt_key: str, prob: float, floor_odd: float, cap_odd: float, mkt_salt: int) -> float:
        return _estimated_odd_for_market(mkt_key, prob, match_seed + mkt_salt, floor_odd, cap_odd)

    if p_over_15 >= 0.55 and exp_total_goals >= 1.80:
        qualified_markets["Over 1.5"] = {
            "confidence": p_over_15,
            "odds": _est("Over 1.5", p_over_15, 1.15, 1.35, 11),
            "odds_source": "estimated",
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O1.5)={p_over_15:.0%}",
        }
    if p_over_25 >= 0.40 and exp_total_goals >= 2.20:
        qualified_markets["Over 2.5"] = {
            "confidence": max(0.55, p_over_25),
            "odds": _est("Over 2.5", p_over_25, 1.30, 1.48, 23),
            "odds_source": "estimated",
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O2.5)={p_over_25:.0%}",
        }
    if p_btts >= 0.42 and exp_home_goals >= 0.90 and exp_away_goals >= 0.85:
        qualified_markets["BTTS"] = {
            "confidence": max(0.56, p_btts),
            "odds": _est("BTTS", p_btts, 1.30, 1.48, 37),
            "odds_source": "estimated",
            "reason": f"Exp H/A {exp_home_goals:.2f}/{exp_away_goals:.2f} | P(BTTS)={p_btts:.0%}",
        }
    if exp_home_goals >= 1.20:
        qualified_markets["Home Over 1.5"] = {
            "confidence": max(0.58, p_h_o15),
            "odds": _est("Home Over 1.5", p_h_o15, 1.30, 1.48, 41),
            "odds_source": "estimated",
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(HO1.5)={p_h_o15:.0%}",
        }
    if exp_away_goals >= 1.00:
        qualified_markets["Away Over 1.5"] = {
            "confidence": max(0.56, p_a_o15),
            "odds": _est("Away Over 1.5", p_a_o15, 1.30, 1.48, 53),
            "odds_source": "estimated",
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(AO1.5)={p_a_o15:.0%}",
        }
    if p_fh_o05 >= 0.55:
        qualified_markets["First-Half Over 0.5"] = {
            "confidence": p_fh_o05,
            "odds": _est("First-Half Over 0.5", p_fh_o05, 1.15, 1.32, 61),
            "odds_source": "estimated",
            "reason": f"1H flow {exp_total_goals * 0.45:.2f} | P(1H O0.5)={p_fh_o05:.0%}",
        }
    if p_h_o05 >= 0.60:
        qualified_markets["Home Score Over 0.5"] = {
            "confidence": p_h_o05,
            "odds": _est("Home Score Over 0.5", p_h_o05, 1.08, 1.22, 71),
            "odds_source": "estimated",
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(H O0.5)={p_h_o05:.0%}",
        }
    if p_a_o05 >= 0.58:
        qualified_markets["Away Score Over 0.5"] = {
            "confidence": p_a_o05,
            "odds": _est("Away Score Over 0.5", p_a_o05, 1.12, 1.28, 83),
            "odds_source": "estimated",
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(A O0.5)={p_a_o05:.0%}",
        }

    if allow_top2_win:
        if exp_home_goals >= exp_away_goals:
            win_prob = min(0.85, max(0.45, 0.55 + (exp_home_goals - exp_away_goals) * 0.25))
            qualified_markets["Home Win (1)"] = {
                "confidence": round(win_prob, 4),
                "odds": _est("Home Win (1)", win_prob, 1.30, 1.48, 97),
                "odds_source": "estimated",
                "reason": f"Home attack edge ({exp_home_goals:.2f} vs {exp_away_goals:.2f})",
            }
        else:
            away_prob = min(0.82, max(0.42, 0.50 + (exp_away_goals - exp_home_goals) * 0.25))
            qualified_markets["Away Win (2)"] = {
                "confidence": round(away_prob, 4),
                "odds": _est("Away Win (2)", away_prob, 1.30, 1.48, 101),
                "odds_source": "estimated",
                "reason": f"Away attack edge ({exp_away_goals:.2f} vs {exp_home_goals:.2f})",
            }

    if not qualified_markets:
        qualified_markets["Over 1.5"] = {
            "confidence": 0.60,
            "odds": _est("Over 1.5", 0.65, 1.15, 1.35, 107),
            "odds_source": "estimated",
            "reason": f"Baseline goal line | {comp_name}",
        }

    mix_candidates = [
        (k, v) for k, v in qualified_markets.items() if k not in MIX_EXCLUDED_MARKETS
    ] or list(qualified_markets.items())
    pick_idx = (home_num + away_num + seed_offset) % len(mix_candidates)
    best_mkt_name, best_mkt_info = mix_candidates[pick_idx]

    start_raw = raw_match.get("start_time") or raw_match.get("date") or ""
    if not start_raw:
        return None
    try:
        dt_lagos = _parse_lagos_dt(str(start_raw))
    except Exception:
        return None

    st_short, st_long = _normalize_ninjas_status(str(raw_match.get("status") or "scheduled"))
    hg = _clean_goal_val(raw_match.get("home_score"))
    ag = _clean_goal_val(raw_match.get("away_score"))
    game_id = raw_match.get("game_id") or f"{slug}-{dt_lagos.strftime('%Y%m%d%H%M')}-{home_name}-{away_name}"
    tier_bonus = 0.03 if tier == 1 else 0.0

    return {
        "fixture_id": game_id,
        "league_slug": slug,
        "competition": comp_name,
        "league": comp_name,
        "country": country,
        "tier": tier,
        "kickoff": str(start_raw),
        "kickoff_lagos": dt_lagos.isoformat(),
        "lagos_hour": dt_lagos.hour,
        "lagos_window": _lagos_window_name(dt_lagos),
        "home": home_name,
        "away": away_name,
        "home_team": home_name,
        "away_team": away_name,
        "home_rank": None,
        "away_rank": None,
        "status": st_long,
        "status_short": st_short,
        "minute_badge": _format_minute_badge(st_short, None),
        "elapsed": None,
        "home_goals": hg,
        "away_goals": ag,
        "score": _format_score(hg, ag),
        "selected_market": best_mkt_name,
        "confidence": best_mkt_info["confidence"],
        "capability_score": round(best_mkt_info["confidence"] + tier_bonus, 4),
        "reason": best_mkt_info["reason"],
        "qualified_markets": qualified_markets,
        "market_odds": {mkt: info["odds"] for mkt, info in qualified_markets.items()},
    }


def _build_leg(m: Dict, mkt_name: str, odds_val: float, odds_source: str, conf_val: float) -> Dict:
    hg = _clean_goal_val(m.get("home_goals"))
    ag = _clean_goal_val(m.get("away_goals"))
    return {
        "fixture_id": m.get("fixture_id"),
        "league_slug": m.get("league_slug"),
        "home": m["home"],
        "away": m["away"],
        "home_rank": m.get("home_rank"),
        "away_rank": m.get("away_rank"),
        "country": m["country"],
        "league": m["league"],
        "kickoff": m["kickoff_lagos"],
        "market": mkt_name,
        "odds": odds_val,
        "odds_source": odds_source,
        "confidence": conf_val,
        "status": m["status"],
        "status_short": m["status_short"],
        "minute_badge": m.get("minute_badge") or _format_minute_badge(m["status_short"], m.get("elapsed")),
        "elapsed": m.get("elapsed"),
        "home_goals": hg,
        "away_goals": ag,
        "score": _format_score(hg, ag),
    }


def _build_over15_first_mix_legs(
    pool: List[Dict],
    target_odds: float,
    min_legs: int,
    max_legs: int,
    base_o15_quota: int,
    max_o25_cap: int,
    max_btts_cap: int,
) -> List[Dict]:
    legs: List[Dict] = []
    used_fids: Set[object] = set()
    counts: Dict[str, int] = {"Over 1.5": 0, "Over 2.5": 0, "BTTS": 0}
    running_odds = 1.0

    def _try_add(m: Dict, mkt_name: str, enforce_caps: bool = True) -> bool:
        nonlocal running_odds
        if len(legs) >= max_legs:
            return False
        fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
        if fid in used_fids:
            return False
        if enforce_caps:
            if mkt_name == "Over 2.5" and counts["Over 2.5"] >= max_o25_cap:
                return False
            if mkt_name == "BTTS" and counts["BTTS"] >= max_btts_cap:
                return False
        q = m.get("qualified_markets") or {}
        if mkt_name not in q:
            return False
        info = q[mkt_name]
        odd_val = float(info["odds"])
        src_val = str(info.get("odds_source") or "estimated")
        legs.append(_build_leg(m, mkt_name, odd_val, src_val, float(info["confidence"])))
        used_fids.add(fid)
        counts[mkt_name] = counts.get(mkt_name, 0) + 1
        running_odds *= odd_val
        return True

    for m in pool:
        if counts["Over 1.5"] >= base_o15_quota:
            break
        _try_add(m, "Over 1.5", enforce_caps=False)

    for m in pool:
        if counts["Over 2.5"] >= max_o25_cap:
            break
        _try_add(m, "Over 2.5", enforce_caps=True)

    for m in pool:
        if counts["BTTS"] >= max_btts_cap:
            break
        _try_add(m, "BTTS", enforce_caps=True)

    if not (running_odds >= target_odds and len(legs) >= min_legs):
        for m in pool:
            if running_odds >= target_odds and len(legs) >= min_legs:
                break
            _try_add(m, "Over 1.5", enforce_caps=False)

    other_markets = [
        mk for mk in ALL_APPROVED_MARKETS
        if mk not in MIX_EXCLUDED_MARKETS and mk not in ("Over 1.5", "Over 2.5", "BTTS")
    ]
    if not (running_odds >= target_odds and len(legs) >= min_legs):
        for m in pool:
            if running_odds >= target_odds and len(legs) >= min_legs:
                break
            for mk in other_markets:
                if _try_add(m, mk, enforce_caps=True):
                    break

    return legs


def _build_cards_from_matches(evaluated_matches: List[Dict], now_lagos: Optional[datetime] = None) -> List[Dict]:
    ref_now = now_lagos or datetime.now(LOCAL_TZ)
    upcoming_pool = [m for m in evaluated_matches if _is_eligible_for_new_card(m, ref_now)]
    upcoming_pool.sort(key=lambda item: item["capability_score"], reverse=True)

    individual_and_mega_pool = [m for m in upcoming_pool if _is_from_8am_onward(m)]

    cards: List[Dict] = []

    for mkt_name in ALL_APPROVED_MARKETS:
        legs: List[Dict] = []
        seen_fixtures = set()
        running_odds = 1.0
        for m in individual_and_mega_pool:
            if mkt_name not in m["qualified_markets"]:
                continue
            fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
            if fid in seen_fixtures:
                continue
            seen_fixtures.add(fid)
            mkt_detail = m["qualified_markets"][mkt_name]
            odd_val = float(mkt_detail["odds"])
            src_val = str(mkt_detail.get("odds_source") or "estimated")
            legs.append(_build_leg(m, mkt_name, odd_val, src_val, float(mkt_detail["confidence"])))
            running_odds *= odd_val
            if running_odds >= 12.00 and len(legs) >= 4:
                break
            if len(legs) >= 20:
                break

        cards.append({
            "market": mkt_name,
            "target": "12.00+",
            "total_odds": round(running_odds, 2) if legs else None,
            "legs": legs,
        })

    used_rollover_ids: Set[object] = set()
    for session in ("Morning", "Evening"):
        for slot in ("1", "2"):
            rollover_legs: List[Dict] = []
            seen_slot_ids = set()
            running_roll = 1.0

            ordered_matches = sorted(
                upcoming_pool,
                key=lambda m: (1 if (m.get("fixture_id") or f"{m['home']}-{m['away']}") in used_rollover_ids else 0, -m["capability_score"]),
            )

            for m in ordered_matches:
                dt_l = _parse_lagos_dt(m["kickoff_lagos"])
                if session == "Morning" and dt_l.hour >= 14:
                    continue
                if session == "Evening" and dt_l.hour < 14:
                    continue

                eligible_roll_mkts = [rm for rm in ROLLOVER_250_MARKETS if rm in m["qualified_markets"]]
                if not eligible_roll_mkts:
                    continue
                chosen_rm = eligible_roll_mkts[0] if slot == "1" else eligible_roll_mkts[-1]
                fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
                if fid in seen_slot_ids:
                    continue
                seen_slot_ids.add(fid)
                used_rollover_ids.add(fid)

                rm_info = m["qualified_markets"][chosen_rm]
                odd_val = float(rm_info["odds"])
                src_val = str(rm_info.get("odds_source") or "estimated")
                rollover_legs.append(_build_leg(m, chosen_rm, odd_val, src_val, float(rm_info["confidence"])))
                running_roll *= odd_val
                if running_roll >= 2.50 and len(rollover_legs) >= 3:
                    break
                if len(rollover_legs) >= 10:
                    break

            cards.append({
                "market": f"2.50 rollover - {session} card {slot}",
                "target": "2.50+",
                "total_odds": round(running_roll, 2) if rollover_legs else None,
                "legs": rollover_legs,
            })

    for card_label in MIX_CARD_LABELS:
        is_time_scoped = card_label in (
            "Midnight Accumulator",
            "Early Morning Accumulator",
            "Morning Accumulator",
        )
        if is_time_scoped:
            pool = [
                m for m in upcoming_pool
                if _in_card_window(_parse_lagos_dt(m["kickoff_lagos"]), card_label)
            ]
        else:
            pool = individual_and_mega_pool

        is_mega_30 = "30.00+" in card_label
        target_val = 30.00 if is_mega_30 else 12.00
        min_legs = 6 if is_mega_30 else 5
        max_legs = 22 if is_mega_30 else 18
        o15_quota = 4 if is_mega_30 else 3
        o25_cap = 3 if is_mega_30 else 2
        btts_cap = 3 if is_mega_30 else 2

        mix_legs = _build_over15_first_mix_legs(
            pool=pool,
            target_odds=target_val,
            min_legs=min_legs,
            max_legs=max_legs,
            base_o15_quota=o15_quota,
            max_o25_cap=o25_cap,
            max_btts_cap=btts_cap,
        )

        cards.append({
            "market": card_label,
            "target": "30.00+" if is_mega_30 else "12.00+",
            "total_odds": round(math.prod(float(leg["odds"]) for leg in mix_legs), 2) if mix_legs else None,
            "legs": mix_legs,
        })

    return cards


def _build_payload_for_date(
    date_str: str,
    raw_ninjas_matches: List[Dict],
    api_err: Optional[str],
    budget_info: Dict,
) -> Dict:
    seen_ids: Set[str] = set()
    evaluated_matches: List[Dict] = []

    for idx, raw_m in enumerate(raw_ninjas_matches):
        ev = evaluate_ninjas_match(raw_m, seed_offset=idx)
        if not ev:
            continue
        if not str(ev["kickoff_lagos"]).startswith(date_str):
            continue
        fid = str(ev["fixture_id"])
        if fid in seen_ids:
            continue
        seen_ids.add(fid)
        evaluated_matches.append(ev)

    evaluated_matches.sort(key=lambda item: item["capability_score"], reverse=True)
    cards = _build_cards_from_matches(evaluated_matches, datetime.now(LOCAL_TZ))

    return {
        "date": date_str,
        "timezone": "Africa/Lagos",
        "source": "API Ninjas 72-League + API-Football Live Scores",
        "all_fixtures_on_date_count": len(raw_ninjas_matches),
        "raw_fixtures_count": len(evaluated_matches),
        "api_error": api_err,
        "daily_budget": budget_info,
        "cards": cards,
        "matches": evaluated_matches,
        "standings": {},
    }


def run_daily_cron_ninjas(force_refresh: bool = False) -> Dict:
    today_str = local_today()
    budget = sb_get_budget(today_str)
    existing_snap = sb_get_snapshot(today_str)

    if not force_refresh and existing_snap and (existing_snap.get("matches") or []):
        return {
            "today": today_str,
            "cached": True,
            "calls_made_now": 0,
            "daily_budget": budget,
            "errors": [],
        }

    if not force_refresh and int(budget.get("fixture_calls_used", 0)) >= MAX_TOTAL_NINJAS_CALLS_PER_DAY:
        return {
            "today": today_str,
            "cached": True,
            "calls_made_now": 0,
            "daily_budget": budget,
            "errors": ["Daily 72-call Ninjas sweep budget already used for today."],
        }

    raw_matches, errors, calls_made = _fetch_all_72_leagues_for_date(today_str, budget)
    payload = _build_payload_for_date(
        date_str=today_str,
        raw_ninjas_matches=raw_matches,
        api_err="; ".join(errors) if errors else None,
        budget_info=dict(budget),
    )
    sb_err = sb_upsert_snapshot(today_str, payload)
    if sb_err:
        errors.append(f"Snapshot Supabase save error: {sb_err}")

    return {
        "today": today_str,
        "cached": False,
        "calls_made_now": calls_made,
        "daily_budget": budget,
        "errors": list(dict.fromkeys(errors)),
    }


def _apply_live_scores_to_snapshot(date_str: str, snap: Dict, budget: Dict) -> Tuple[Dict, bool, int, Optional[str]]:
    clean_m, clean_c = _sanitize_snapshot_matches(snap.get("matches") or [], snap.get("cards") or [])
    matches = clean_m
    cards = clean_c
    last_sync_iso = str(budget.get("last_live_sync_at") or "")

    elapsed_since_sync = LIVE_SCORE_INTERVAL_SEC + 1
    if last_sync_iso:
        try:
            dt_last = datetime.fromisoformat(last_sync_iso.replace("Z", "+00:00"))
            if dt_last.tzinfo is None:
                dt_last = dt_last.replace(tzinfo=timezone.utc)
            elapsed_since_sync = max(0.0, time.time() - dt_last.timestamp())
        except Exception:
            elapsed_since_sync = LIVE_SCORE_INTERVAL_SEC + 1

    live_used = int(budget.get("live_score_calls_used") or 0)
    remaining_live = max(0, MAX_LIVE_SCORE_CALLS_PER_DAY - live_used)

    if not matches or not API_FOOTBALL_KEY or remaining_live <= 0 or elapsed_since_sync < LIVE_SCORE_INTERVAL_SEC:
        out_snap = dict(snap)
        out_snap["matches"] = matches
        out_snap["cards"] = cards
        return out_snap, False, 0, None

    live_rows, err = _apifootball_get_live_fixtures()
    budget["live_score_calls_used"] = live_used + 1
    budget["last_live_sync_at"] = datetime.now(timezone.utc).isoformat()
    sb_save_budget(budget)

    if err:
        out_snap = dict(snap)
        out_snap["matches"] = matches
        out_snap["cards"] = cards
        return out_snap, False, 1, err

    live_entries: List[Dict] = []
    for item in live_rows:
        teams = item.get("teams") or {}
        goals = item.get("goals") or {}
        fixture = item.get("fixture") or {}
        status = fixture.get("status") or {}
        h_name = str((teams.get("home") or {}).get("name") or "")
        a_name = str((teams.get("away") or {}).get("name") or "")
        h_norm = _norm_team_key(h_name)
        a_norm = _norm_team_key(a_name)
        if not h_norm or not a_norm:
            continue
        st_short = str(status.get("short") or "LIVE").upper()
        el = status.get("elapsed")
        hg = _clean_goal_val(goals.get("home"))
        ag = _clean_goal_val(goals.get("away"))
        live_entries.append({
            "h_norm": h_norm,
            "a_norm": a_norm,
            "h_tokens": set(h_norm.split()),
            "a_tokens": set(a_norm.split()),
            "data": {
                "status_short": st_short,
                "status": str(status.get("long") or ("Match Finished" if st_short in FINISHED_STATUS_CODES else "In Progress")),
                "elapsed": el,
                "minute_badge": _format_minute_badge(st_short, el),
                "home_goals": hg,
                "away_goals": ag,
                "score": _format_score(hg, ag),
            },
        })

    updated_any = False
    for m in matches:
        upd = _match_live_entry(str(m.get("home") or ""), str(m.get("away") or ""), live_entries)
        if upd:
            m.update(upd)
            updated_any = True

    for c in cards:
        for leg in c.get("legs") or []:
            upd = _match_live_entry(str(leg.get("home") or ""), str(leg.get("away") or ""), live_entries)
            if upd:
                leg.update(upd)

    new_snap = dict(snap)
    new_snap["matches"] = matches
    new_snap["cards"] = cards
    if updated_any:
        sb_upsert_snapshot(date_str, new_snap)
    return new_snap, updated_any, 1, None


def _read_only_day_payload(date_str: str) -> Dict:
    snap = sb_get_snapshot(date_str)
    if snap:
        cm, cc = _sanitize_snapshot_matches(snap.get("matches") or [], snap.get("cards") or [])
        out = dict(snap)
        out["matches"] = cm
        out["cards"] = cc
        out["daily_budget"] = sb_get_budget(local_today())
        return out
    return {
        "date": date_str,
        "timezone": "Africa/Lagos",
        "source": "Read-Only Cache/Supabase (No API Call)",
        "daily_budget": sb_get_budget(local_today()),
        "cards": [],
        "matches": [],
        "standings": {},
    }


def _locate_root_index_html() -> Optional[str]:
    candidates = [
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "index.html"),
        os.path.join(os.getcwd(), "index.html"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def handler(event, context):
    raw_path = event.get("path", "/") or "/"
    path = raw_path.split("?", 1)[0]
    method = event.get("httpMethod", "GET")
    query = event.get("queryStringParameters") or {}

    if method == "OPTIONS":
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": '{"ok":true}'}

    if path in ("/health", "/api/health"):
        b = sb_get_budget(local_today())
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "ok": True,
                "status": "ok",
                "brand": "GOALZONE247",
                "provider": "API Ninjas (72-League Sweep) + API-Football (20-Min Live Scores Only)",
                "timezone": "Africa/Lagos",
                "configured_leagues_count": len(API_NINJAS_LEAGUES),
                "max_daily_ninjas_calls": MAX_TOTAL_NINJAS_CALLS_PER_DAY,
                "remaining_ninjas_budget": _remaining_ninjas_budget(b),
                "live_score_interval_sec": LIVE_SCORE_INTERVAL_SEC,
                "max_daily_live_score_calls": MAX_LIVE_SCORE_CALLS_PER_DAY,
                "remaining_live_score_budget": _remaining_live_score_budget(b),
                "history_retention_days": HISTORY_RETENTION_DAYS,
                "daily_budget": b,
                "supabase_configured": _supabase_enabled(),
                "api_ninjas_key_configured": bool(API_NINJAS_KEY),
                "api_football_key_configured": bool(API_FOOTBALL_KEY),
                "root_index_found": _locate_root_index_html() is not None,
            }, default=str),
        }

    if path == "/api/cron":
        try:
            force_flag = str(query.get("force", "")).lower() in ("1", "true", "yes")
            summary = run_daily_cron_ninjas(force_refresh=force_flag)
            today_snap = sb_get_snapshot(local_today()) or {}
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({
                    "ok": True,
                    "status": "ok",
                    "cron": "/api/cron",
                    "provider": "API Ninjas Football (72-League Single Sweep)",
                    "timezone": "Africa/Lagos",
                    "cached": summary.get("cached", False),
                    "calls_made_now": summary.get("calls_made_now", 0),
                    "daily_budget": summary.get("daily_budget"),
                    "errors": summary.get("errors", []),
                    "today_matches_count": len(today_snap.get("matches", [])),
                    "today_cards_count": len(today_snap.get("cards", [])),
                }, default=str),
            }
        except Exception as exc:
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"ok": False, "status": "error", "cron": "/api/cron", "error": str(exc)}, default=str),
            }

    if path == "/api/today":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        payload = _read_only_day_payload(date_str)
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(payload, default=str)}

    if path == "/api/history":
        dates = sb_list_history_dates(HISTORY_RETENTION_DAYS)
        date_str = query.get("date") or (dates[0] if dates else local_today())
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        snap = sb_get_snapshot(date_str) or {}
        cm, cc = _sanitize_snapshot_matches(snap.get("matches") or [], snap.get("cards") or [])
        payload = {
            "date": date_str,
            "dates": dates,
            "retention_days": HISTORY_RETENTION_DAYS,
            "cards": cc,
            "matches": cm,
            "source": "supabase - no API call",
        }
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(payload, default=str)}

    if path == "/api/scores":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        budget = sb_get_budget(local_today())
        snap = sb_get_snapshot(date_str) or {"matches": [], "cards": []}
        updated_snap, did_poll, _, live_err = _apply_live_scores_to_snapshot(date_str, snap, budget)
        items = [
            {
                "fixture_id": m.get("fixture_id"),
                "home": m.get("home"),
                "away": m.get("away"),
                "status": m.get("status"),
                "status_short": m.get("status_short"),
                "minute_badge": m.get("minute_badge"),
                "home_goals": _clean_goal_val(m.get("home_goals")),
                "away_goals": _clean_goal_val(m.get("away_goals")),
                "score": _format_score(m.get("home_goals"), m.get("away_goals")),
            }
            for m in updated_snap.get("matches", [])
        ]
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "ok": True,
                "date": date_str,
                "timezone": "Africa/Lagos",
                "items": items,
                "cached": not did_poll,
                "interval_sec": LIVE_SCORE_INTERVAL_SEC,
                "synced_at": budget.get("last_live_sync_at", ""),
                "next_update_in_sec": LIVE_SCORE_INTERVAL_SEC,
                "daily_budget": budget,
                "error": live_err,
            }, default=str),
        }

    if path == "/api/picks":
        date_str = query.get("date") or local_today()
        limit = int(query.get("limit", 8))
        dataset = _read_only_day_payload(date_str)
        picks = dataset.get("matches", [])[:limit]
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"timezone": "Africa/Lagos", "date": date_str, "count": len(picks), "picks": picks}, default=str),
        }

    if path.startswith("/api/picks/window/"):
        window_name = path.split("/api/picks/window/", 1)[1].strip("/")
        valid_windows = {"midnight", "early_morning", "morning", "afternoon", "evening", "late_night"}
        if window_name not in valid_windows:
            return {
                "statusCode": 400,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": f"Invalid window '{window_name}'"}, default=str),
            }
        date_str = query.get("date") or local_today()
        limit = int(query.get("limit", 6))
        dataset = _read_only_day_payload(date_str)
        window_picks = [p for p in dataset.get("matches", []) if p.get("lagos_window") == window_name][:limit]
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"timezone": "Africa/Lagos", "window": window_name, "date": date_str, "count": len(window_picks), "picks": window_picks}, default=str),
        }

    if path == "/":
        html_path = _locate_root_index_html()
        if html_path:
            with open(html_path, encoding="utf-8") as f:
                return {"statusCode": 200, "headers": {"Content-Type": "text/html; charset=utf-8"}, "body": f.read()}
        return {
            "statusCode": 500,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": "index.html could not be loaded"}, default=str),
        }

    return {
        "statusCode": 404,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"error": "Not found", "path": path}, default=str),
    }


app = Flask(__name__)


@app.route("/", defaults={"subpath": ""}, methods=["GET", "POST", "OPTIONS"])
@app.route("/<path:subpath>", methods=["GET", "POST", "OPTIONS"])
def vercel_entry(subpath):
    result = handler({
        "path": request.path,
        "httpMethod": request.method,
        "body": request.get_data(as_text=True) or "",
        "queryStringParameters": dict(request.args),
    }, None)
    return Response(
        result.get("body", ""),
        status=result.get("statusCode", 200),
        headers=result.get("headers", {}),
    )
