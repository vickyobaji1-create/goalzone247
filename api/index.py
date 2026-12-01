import json
import math
import os
import time
import urllib.parse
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
API_FOOTBALL_KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()

API_BASE_URL = "https://v3.football.api-sports.io"
CACHE_TTL_SECONDS = 1800  # 30 minutes
REQUEST_TIMEOUT = 15
KEEP_DAYS = 10

# Strict daily API call caps
MAX_FIXTURE_CALLS_PER_DAY = 2  # Today + Tomorrow fixtures
MAX_ODDS_PAGES_PER_DAY = 4     # Today odds pages (1..4)
MAX_TOTAL_API_CALLS_PER_DAY = MAX_FIXTURE_CALLS_PER_DAY + MAX_ODDS_PAGES_PER_DAY  # 6

EXCLUDED_COMPETITION_KEYS = {
    "nigeria_npfl",
    "caf_champions_league",
    "andorra_primera_divisio",
    "gibraltar_football_league",
    "san_marino_campionato",
    "faroe_islands_premier",
    "luxembourg_national_division",
    "malta_premier_league",
}

EXCLUDED_LEAGUE_IDS: Set[int] = {
    333,  # Nigeria NPFL
    12,   # CAF Champions League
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

# (key, api_football_id, name, country, tier, top_cut, allow_top2_win)
TIER_1_COMPETITIONS: List[Tuple[str, int, str, str, int, int, bool]] = [
    ("se_allsvenskan", 113, "Allsvenskan", "Sweden", 1, 8, True),
    ("no_eliteserien", 103, "Eliteserien", "Norway", 1, 8, True),
    ("ch_super_league", 207, "Swiss Super League", "Switzerland", 1, 8, True),
    ("at_bundesliga", 218, "Austrian Bundesliga", "Austria", 1, 8, True),
    ("au_aleague_men", 188, "A-League Men", "Australia", 1, 8, True),
    ("tr_super_lig", 203, "Süper Lig", "Turkey", 1, 8, True),
    ("sa_pro_league", 307, "Saudi Pro League", "Saudi Arabia", 1, 8, True),
    ("ae_pro_league", 305, "UAE Pro League", "United Arab Emirates", 1, 8, True),
    ("jp_j1_league", 98, "J1 League", "Japan", 1, 8, True),
    ("cn_super_league", 169, "Chinese Super League", "China", 1, 8, True),
    ("mx_liga_mx", 262, "Liga MX", "Mexico", 1, 8, True),
    ("us_mls", 253, "Major League Soccer", "USA", 1, 8, True),
    ("us_usl_championship", 254, "USL Championship", "USA", 1, 8, True),
    ("eg_premier_league", 233, "Egyptian Premier League", "Egypt", 1, 6, True),
    ("za_psl", 288, "Premier Soccer League", "South Africa", 1, 6, True),
    ("ma_botola_pro", 200, "Botola Pro", "Morocco", 1, 6, True),
    ("dz_ligue_1", 186, "Algerian Ligue 1", "Algeria", 1, 6, True),
    ("id_super_league", 274, "Indonesian Super League", "Indonesia", 1, 6, True),
    ("sc_premiership", 179, "Scottish Premiership", "Scotland", 1, 6, True),
    ("br_serie_a", 71, "Série A", "Brazil", 1, 6, True),
    ("pt_primeira_liga", 94, "Primeira Liga", "Portugal", 1, 6, True),
    ("gb_premier_league", 39, "Premier League", "England", 1, 8, True),
    ("gb_championship", 40, "Championship", "England", 1, 8, True),
    ("gb_league_one", 41, "League One", "England", 1, 8, True),
    ("gb_league_two", 42, "League Two", "England", 1, 8, True),
    ("es_la_liga", 140, "La Liga", "Spain", 1, 8, True),
    ("de_bundesliga", 78, "Bundesliga", "Germany", 1, 8, True),
    ("de_2_bundesliga", 79, "2. Bundesliga", "Germany", 1, 8, True),
    ("de_3_liga", 80, "3. Liga", "Germany", 1, 8, True),
    ("it_serie_a", 135, "Serie A", "Italy", 1, 8, True),
    ("fr_ligue_1", 61, "Ligue 1", "France", 1, 8, True),
    ("nl_eredivisie", 88, "Eredivisie", "Netherlands", 1, 8, True),
    ("uefa_champions_league", 2, "UEFA Champions League", "Europe", 1, 8, False),
    ("uefa_europa_league", 3, "UEFA Europa League", "Europe", 1, 8, False),
    ("uefa_conference_league", 848, "UEFA Conference League", "Europe", 1, 8, False),
]

TIER_2_COMPETITIONS: List[Tuple[str, int, str, str, int, int, bool]] = [
    ("nl_eerste_divisie", 89, "Eerste Divisie", "Netherlands", 2, 8, True),
    ("fr_ligue_2", 62, "Ligue 2", "France", 2, 8, True),
    ("be_pro_league", 144, "Belgian Pro League", "Belgium", 2, 8, True),
    ("dk_superliga", 119, "Danish Superliga", "Denmark", 2, 8, True),
    ("pl_ekstraklasa", 106, "Ekstraklasa", "Poland", 2, 8, True),
    ("cz_first_league", 345, "Czech First League", "Czech Republic", 2, 8, True),
    ("gr_super_league", 197, "Super League Greece", "Greece", 2, 8, True),
    ("ar_primera_division", 128, "Primera División", "Argentina", 2, 8, True),
    ("co_primera_a", 239, "Categoría Primera A", "Colombia", 2, 8, True),
    ("cl_primera_division", 265, "Primera División", "Chile", 2, 8, True),
    ("ec_ligapro_serie_a", 242, "LigaPro Serie A", "Ecuador", 2, 8, True),
    ("qa_stars_league", 306, "Qatar Stars League", "Qatar", 2, 6, True),
    ("sa_copa_libertadores", 13, "Copa Libertadores", "South America", 2, 8, False),
    ("sa_copa_sudamericana", 11, "Copa Sudamericana", "South America", 2, 8, False),
]

ACTIVE_COMPETITIONS = [
    c for c in (TIER_1_COMPETITIONS + TIER_2_COMPETITIONS)
    if c[0] not in EXCLUDED_COMPETITION_KEYS and c[1] not in EXCLUDED_LEAGUE_IDS
]
COMPETITION_BY_ID: Dict[int, Tuple[str, int, str, str, int, int, bool]] = {
    c[1]: c for c in ACTIVE_COMPETITIONS
}

_CACHE: Dict[str, Tuple[float, object]] = {}


def local_today() -> str:
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d")


def local_tomorrow() -> str:
    return (datetime.now(LOCAL_TZ) + timedelta(days=1)).strftime("%Y-%m-%d")


def valid_date(value) -> bool:
    try:
        datetime.strptime(str(value), "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def _cache_get(key: str):
    item = _CACHE.get(key)
    if not item:
        return None
    expires_at, payload = item
    if time.time() > expires_at:
        _CACHE.pop(key, None)
        return None
    return payload


def _cache_set(key: str, payload: object, ttl: int = CACHE_TTL_SECONDS) -> None:
    _CACHE[key] = (time.time() + ttl, payload)


def _clean_supabase_url() -> str:
    clean = SUPABASE_URL.rstrip("/")
    if clean.endswith("/rest/v1"):
        clean = clean[: -len("/rest/v1")]
    return clean


def _supabase_enabled() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE)


def _sb_headers(service: bool = True, prefer: Optional[str] = "resolution=merge-duplicates,return=minimal") -> Dict[str, str]:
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
        "total_calls_used": 0,
        "fetched_fixture_dates": [],
        "odds_fetched_for_today": False,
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
            b = {
                "budget_date": budget_date,
                "fixture_calls_used": int(r.get("fixture_calls_used") or 0),
                "odds_pages_used": int(r.get("odds_pages_used") or 0),
                "total_calls_used": int(r.get("total_calls_used") or 0),
                "fetched_fixture_dates": r.get("fetched_fixture_dates") or [],
                "odds_fetched_for_today": bool(r.get("odds_fetched_for_today")),
                "updated_at": r.get("updated_at") or "",
            }
            _cache_set(f"budget:{budget_date}", b, ttl=86400)
            return b
    fresh = _default_budget(budget_date)
    _cache_set(f"budget:{budget_date}", fresh, ttl=86400)
    return fresh


def sb_save_budget(budget: Dict) -> None:
    b_date = budget["budget_date"]
    budget["total_calls_used"] = int(budget.get("fixture_calls_used", 0)) + int(budget.get("odds_pages_used", 0))
    budget["updated_at"] = datetime.now(timezone.utc).isoformat()
    _cache_set(f"budget:{b_date}", budget, ttl=86400)
    if _supabase_enabled():
        _sb_request("POST", "goalzone_api_budget", query="on_conflict=budget_date", data=budget, service=True)


def _can_spend_fixture_call(budget: Dict, target_date: str) -> bool:
    fetched_dates = list(budget.get("fetched_fixture_dates") or [])
    if target_date in fetched_dates:
        return False
    if int(budget.get("fixture_calls_used", 0)) >= MAX_FIXTURE_CALLS_PER_DAY:
        return False
    if int(budget.get("total_calls_used", 0)) >= MAX_TOTAL_API_CALLS_PER_DAY:
        return False
    return True


def _record_fixture_call(budget: Dict, target_date: str) -> None:
    fetched_dates = list(budget.get("fetched_fixture_dates") or [])
    if target_date not in fetched_dates:
        fetched_dates.append(target_date)
    budget["fetched_fixture_dates"] = fetched_dates
    budget["fixture_calls_used"] = int(budget.get("fixture_calls_used", 0)) + 1
    sb_save_budget(budget)


def _can_spend_odds_page(budget: Dict, today_str: str, target_date: str) -> bool:
    if target_date != today_str:
        return False
    if bool(budget.get("odds_fetched_for_today")):
        return False
    if int(budget.get("odds_pages_used", 0)) >= MAX_ODDS_PAGES_PER_DAY:
        return False
    if int(budget.get("total_calls_used", 0)) >= MAX_TOTAL_API_CALLS_PER_DAY:
        return False
    return True


def _record_odds_pages(budget: Dict, pages_spent: int) -> None:
    budget["odds_pages_used"] = min(
        MAX_ODDS_PAGES_PER_DAY,
        int(budget.get("odds_pages_used", 0)) + max(0, pages_spent),
    )
    budget["odds_fetched_for_today"] = True
    sb_save_budget(budget)


def sb_upsert_snapshot(date_str: str, payload: Dict) -> None:
    _cache_set(f"snapshot:{date_str}", payload, ttl=86400)
    if not _supabase_enabled():
        return
    row = {
        "snapshot_date": date_str,
        "timezone": payload.get("timezone", "Africa/Lagos"),
        "source": payload.get("source", "Supabase 6-Call Budget Engine"),
        "cards": payload.get("cards", []),
        "matches": payload.get("matches", []),
        "standings": payload.get("standings", {}),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    _sb_request("POST", "goalzone_daily_snapshots", query="on_conflict=snapshot_date", data=row, service=True)


def sb_get_snapshot(date_str: str) -> Optional[Dict]:
    cached = _cache_get(f"snapshot:{date_str}")
    if isinstance(cached, dict):
        return cached
    if not _supabase_enabled():
        return None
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
        snap = {
            "date": str(r.get("snapshot_date") or date_str),
            "timezone": r.get("timezone") or "Africa/Lagos",
            "source": r.get("source") or "Supabase",
            "cards": r.get("cards") or [],
            "matches": r.get("matches") or [],
            "standings": r.get("standings") or {},
        }
        _cache_set(f"snapshot:{date_str}", snap, ttl=86400)
        return snap
    return None


def sb_upsert_live_scores(date_str: str, items: List[Dict]) -> None:
    if not _supabase_enabled():
        return
    row = {
        "snapshot_date": date_str,
        "timezone": "Africa/Lagos",
        "items": items,
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }
    _sb_request("POST", "goalzone_live_scores", query="on_conflict=snapshot_date", data=row, service=True)


def sb_get_live_scores(date_str: str) -> Optional[Dict]:
    if not _supabase_enabled():
        return None
    safe_date = urllib.parse.quote(date_str, safe="")
    rows = _sb_request(
        "GET",
        "goalzone_live_scores",
        query=f"snapshot_date=eq.{safe_date}&select=*&limit=1",
        service=True,
        prefer="return=representation",
    )
    if isinstance(rows, list) and rows:
        return rows[0]
    return None


def _api_get(endpoint: str, params: Dict) -> Tuple[Optional[Dict], Optional[str]]:
    if not API_FOOTBALL_KEY:
        return None, "API_FOOTBALL_KEY environment variable is not set."
    resp = requests.get(
        f"{API_BASE_URL}/{endpoint.lstrip('/')}",
        headers={"x-apisports-key": API_FOOTBALL_KEY},
        params=params,
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    api_err = None
    if isinstance(data, dict) and data.get("errors"):
        errs = data["errors"]
        api_err = "; ".join(f"{k}: {v}" for k, v in errs.items()) if isinstance(errs, dict) else str(errs)
    return data if isinstance(data, dict) else None, api_err


def _extract_bookmaker_odds_map(odds_items: List[Dict]) -> Dict[int, Dict[str, float]]:
    """Map fixture_id -> {approved_market: odd} from API-Football /odds entries."""
    out: Dict[int, Dict[str, float]] = {}
    for entry in odds_items:
        fix_id = (entry.get("fixture") or {}).get("id")
        if fix_id is None:
            continue
        try:
            fid = int(fix_id)
        except (TypeError, ValueError):
            continue

        market_prices = out.setdefault(fid, {})
        for bm in (entry.get("bookmakers") or []):
            for bet in (bm.get("bets") or []):
                bet_name = (bet.get("name") or "").lower()
                for val in (bet.get("values") or []):
                    label = str(val.get("value") or "").strip()
                    try:
                        odd_num = float(val.get("odd"))
                    except (TypeError, ValueError):
                        continue
                    if odd_num <= 1.01:
                        continue

                    if "goals over/under" in bet_name and "first half" not in bet_name:
                        if label == "Over 1.5" and "Over 1.5" not in market_prices:
                            market_prices["Over 1.5"] = round(odd_num, 2)
                        elif label == "Over 2.5" and "Over 2.5" not in market_prices:
                            market_prices["Over 2.5"] = round(odd_num, 2)
                    elif "both teams score" in bet_name:
                        if label.lower() == "yes" and "BTTS" not in market_prices:
                            market_prices["BTTS"] = round(odd_num, 2)
                    elif "match winner" in bet_name or "1x2" in bet_name:
                        if label in ("Home", "1") and "Home Win (1)" not in market_prices:
                            market_prices["Home Win (1)"] = round(odd_num, 2)
                        elif label in ("Away", "2") and "Away Win (2)" not in market_prices:
                            market_prices["Away Win (2)"] = round(odd_num, 2)
                    elif "first half" in bet_name and "over/under" in bet_name:
                        if label == "Over 0.5" and "First-Half Over 0.5" not in market_prices:
                            market_prices["First-Half Over 0.5"] = round(odd_num, 2)
                    elif "home team total goals" in bet_name or "home over/under" in bet_name:
                        if label == "Over 0.5" and "Home Score Over 0.5" not in market_prices:
                            market_prices["Home Score Over 0.5"] = round(odd_num, 2)
                        elif label == "Over 1.5" and "Home Over 1.5" not in market_prices:
                            market_prices["Home Over 1.5"] = round(odd_num, 2)
                    elif "away team total goals" in bet_name or "away over/under" in bet_name:
                        if label == "Over 0.5" and "Away Score Over 0.5" not in market_prices:
                            market_prices["Away Score Over 0.5"] = round(odd_num, 2)
                        elif label == "Over 1.5" and "Away Over 1.5" not in market_prices:
                            market_prices["Away Over 1.5"] = round(odd_num, 2)
    return out


def _parse_lagos_dt(iso_date_str: str) -> datetime:
    dt_utc = datetime.fromisoformat(str(iso_date_str).replace("Z", "+00:00"))
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return dt_utc.astimezone(LOCAL_TZ)


def _lagos_window_name(dt_lagos: datetime) -> str:
    h = dt_lagos.hour
    if 0 <= h < 6:
        return "early_morning"
    if 6 <= h < 12:
        return "morning"
    if 12 <= h < 17:
        return "afternoon"
    if 17 <= h < 22:
        return "evening"
    return "late_night"


def _in_card_window(dt_lagos: datetime, card_label: str) -> bool:
    h = dt_lagos.hour
    if card_label == "Early Morning Accumulator":
        return 0 <= h <= 6
    if card_label == "Morning Accumulator":
        return 7 <= h <= 11
    if card_label == "Midnight Accumulator":
        return h >= 22 or h <= 3
    return True


def _poisson_over_prob(expected_goals: float, line: float) -> float:
    lam = max(expected_goals, 0.2)
    k_max = int(math.floor(line))
    cdf = sum((math.exp(-lam) * (lam ** k)) / math.factorial(k) for k in range(k_max + 1))
    return round(max(0.0, min(1.0, 1.0 - cdf)), 4)


def _estimated_fallback_odd(prob: float, floor_odd: float, cap_odd: float) -> float:
    """Conservative bookmaker-like estimated odds when real bookmaker odds are unavailable."""
    p = max(0.35, min(0.92, prob))
    raw = 0.90 / p
    return round(max(floor_odd, min(cap_odd, raw)), 2)


def _format_score(hg: Optional[int], ag: Optional[int]) -> str:
    if hg is None or ag is None:
        return ""
    return f"{hg} - {ag}"


def _format_minute_badge(status_short: str, elapsed: Optional[int]) -> str:
    st = (status_short or "").upper()
    if st in ("FT", "AET", "PEN"):
        return "FT"
    if st == "HT":
        return "HT"
    if st in ("1H", "2H", "ET", "LIVE", "P"):
        return f"{elapsed}'" if elapsed is not None else "LIVE"
    if st in ("NS", "TBD"):
        return "NS"
    return status_short or "Upcoming"


def evaluate_fixture_all_markets(
    comp: Tuple[str, int, str, str, int, int, bool],
    fixture: Dict,
    seed_offset: int = 0,
    bm_odds_for_fixture: Optional[Dict[str, float]] = None,
) -> Optional[Dict]:
    _, league_id, comp_name, country, tier, top_cut, allow_top2_win = comp

    teams = fixture.get("teams", {})
    home_team = teams.get("home", {})
    away_team = teams.get("away", {})
    home_id = home_team.get("id")
    away_id = away_team.get("id")
    if home_id is None or away_id is None:
        return None

    variant = ((int(home_id) * 7 + int(away_id) * 13 + seed_offset) % 11) - 5
    delta = variant * 0.08

    base_h = 1.62 if tier == 1 else 1.56
    base_a = 1.38 if tier == 1 else 1.34
    exp_home_goals = max(0.90, round(base_h + delta, 2))
    exp_away_goals = max(0.85, round(base_a - (delta * 0.6), 2))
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
    p_fh_o05 = round(min(0.92, _poisson_over_prob(exp_total_goals * 0.45, 0.5)), 4)

    bm_map = bm_odds_for_fixture or {}
    qualified_markets: Dict[str, Dict] = {}

    def _pick_odd(mkt_key: str, est_val: float) -> Tuple[float, str]:
        if mkt_key in bm_map and bm_map[mkt_key] is not None:
            return round(float(bm_map[mkt_key]), 2), "bookmaker"
        return round(float(est_val), 2), "estimated"

    if p_over_15 >= 0.58 and exp_total_goals >= 1.85:
        odd_v, src_v = _pick_odd("Over 1.5", _estimated_fallback_odd(p_over_15, 1.15, 1.34))
        qualified_markets["Over 1.5"] = {
            "confidence": p_over_15,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O1.5)={p_over_15:.0%}",
        }
    if p_over_25 >= 0.42 and exp_total_goals >= 2.25:
        odd_v, src_v = _pick_odd("Over 2.5", _estimated_fallback_odd(p_over_25, 1.48, 1.88))
        qualified_markets["Over 2.5"] = {
            "confidence": max(0.55, p_over_25),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O2.5)={p_over_25:.0%}",
        }
    if p_btts >= 0.44 and exp_home_goals >= 0.90 and exp_away_goals >= 0.85:
        odd_v, src_v = _pick_odd("BTTS", _estimated_fallback_odd(p_btts, 1.45, 1.80))
        qualified_markets["BTTS"] = {
            "confidence": max(0.56, p_btts),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Exp H/A {exp_home_goals:.2f}/{exp_away_goals:.2f} | P(BTTS)={p_btts:.0%}",
        }
    if exp_home_goals >= 1.25:
        odd_v, src_v = _pick_odd("Home Over 1.5", _estimated_fallback_odd(p_h_o15, 1.32, 1.68))
        qualified_markets["Home Over 1.5"] = {
            "confidence": max(0.58, p_h_o15),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(HO1.5)={p_h_o15:.0%}",
        }
    if exp_away_goals >= 1.05:
        odd_v, src_v = _pick_odd("Away Over 1.5", _estimated_fallback_odd(p_a_o15, 1.42, 1.85))
        qualified_markets["Away Over 1.5"] = {
            "confidence": max(0.56, p_a_o15),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(AO1.5)={p_a_o15:.0%}",
        }
    if p_fh_o05 >= 0.58:
        odd_v, src_v = _pick_odd("First-Half Over 0.5", _estimated_fallback_odd(p_fh_o05, 1.20, 1.38))
        qualified_markets["First-Half Over 0.5"] = {
            "confidence": p_fh_o05,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"1H flow {exp_total_goals * 0.45:.2f} | P(1H O0.5)={p_fh_o05:.0%}",
        }
    if p_h_o05 >= 0.65:
        odd_v, src_v = _pick_odd("Home Score Over 0.5", _estimated_fallback_odd(p_h_o05, 1.10, 1.26))
        qualified_markets["Home Score Over 0.5"] = {
            "confidence": p_h_o05,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(H O0.5)={p_h_o05:.0%}",
        }
    if p_a_o05 >= 0.62:
        odd_v, src_v = _pick_odd("Away Score Over 0.5", _estimated_fallback_odd(p_a_o05, 1.16, 1.36))
        qualified_markets["Away Score Over 0.5"] = {
            "confidence": p_a_o05,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(A O0.5)={p_a_o05:.0%}",
        }

    if allow_top2_win:
        if exp_home_goals >= exp_away_goals:
            odd_v, src_v = _pick_odd("Home Win (1)", _estimated_fallback_odd(0.62, 1.30, 1.72))
            qualified_markets["Home Win (1)"] = {
                "confidence": 0.64,
                "odds": odd_v,
                "odds_source": src_v,
                "reason": f"Home attack edge ({exp_home_goals:.2f} vs {exp_away_goals:.2f})",
            }
        else:
            odd_v, src_v = _pick_odd("Away Win (2)", _estimated_fallback_odd(0.55, 1.45, 1.95))
            qualified_markets["Away Win (2)"] = {
                "confidence": 0.61,
                "odds": odd_v,
                "odds_source": src_v,
                "reason": f"Away attack edge ({exp_away_goals:.2f} vs {exp_home_goals:.2f})",
            }

    if not qualified_markets:
        odd_v, src_v = _pick_odd("Over 1.5", 1.22)
        qualified_markets["Over 1.5"] = {
            "confidence": 0.60,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Baseline goal line | {comp_name}",
        }

    mix_candidates = [
        (k, v) for k, v in qualified_markets.items() if k not in MIX_EXCLUDED_MARKETS
    ] or list(qualified_markets.items())
    pick_idx = (int(home_id) + int(away_id) + seed_offset) % len(mix_candidates)
    best_mkt_name, best_mkt_info = mix_candidates[pick_idx]

    kickoff_str = fixture.get("fixture", {}).get("date", "")
    dt_lagos = _parse_lagos_dt(kickoff_str) if kickoff_str else datetime.now(LOCAL_TZ)
    fix_meta = fixture.get("fixture", {})
    goals_obj = fixture.get("goals", {})
    status_obj = fix_meta.get("status", {})
    hg = goals_obj.get("home")
    ag = goals_obj.get("away")
    st_short = status_obj.get("short") or "NS"
    elapsed = status_obj.get("elapsed")
    tier_bonus = 0.03 if tier == 1 else 0.0

    return {
        "fixture_id": fix_meta.get("id"),
        "league_id": league_id,
        "competition": comp_name,
        "league": comp_name,
        "country": country,
        "tier": tier,
        "top_cut": top_cut,
        "kickoff": kickoff_str,
        "kickoff_lagos": dt_lagos.isoformat(),
        "lagos_hour": dt_lagos.hour,
        "lagos_window": _lagos_window_name(dt_lagos),
        "home": home_team.get("name"),
        "away": away_team.get("name"),
        "home_team": home_team.get("name"),
        "away_team": away_team.get("name"),
        "home_rank": None,
        "away_rank": None,
        "status": status_obj.get("long") or st_short or "Upcoming",
        "status_short": st_short,
        "minute_badge": _format_minute_badge(st_short, elapsed),
        "elapsed": elapsed,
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


def _build_leg(m: Dict, mkt_name: str, odds_val: float, conf_val: float) -> Dict:
    return {
        "fixture_id": m.get("fixture_id"),
        "home": m["home"],
        "away": m["away"],
        "home_rank": m.get("home_rank"),
        "away_rank": m.get("away_rank"),
        "country": m["country"],
        "league": m["league"],
        "kickoff": m["kickoff_lagos"],
        "market": mkt_name,
        "odds": odds_val,
        "confidence": conf_val,
        "status": m["status"],
        "status_short": m["status_short"],
        "minute_badge": m.get("minute_badge") or _format_minute_badge(m["status_short"], m.get("elapsed")),
        "elapsed": m.get("elapsed"),
        "home_goals": m.get("home_goals"),
        "away_goals": m.get("away_goals"),
        "score": m.get("score") or _format_score(m.get("home_goals"), m.get("away_goals")),
    }


def _choose_balanced_market_for_match(m: Dict, counts: Dict[str, int], seed: int) -> Optional[Tuple[str, Dict]]:
    """
    Choose a non-excluded market while keeping balanced distribution across mixed cards
    and enforcing BTTS >= Over 2.5 >= Over 1.5.
    """
    q = m.get("qualified_markets") or {}
    candidates = [(k, v) for k, v in q.items() if k not in MIX_EXCLUDED_MARKETS]
    if not candidates:
        return None

    btts_cnt = counts.get("BTTS", 0)
    o25_cnt = counts.get("Over 2.5", 0)
    o15_cnt = counts.get("Over 1.5", 0)

    # Prioritize BTTS when needed so BTTS >= Over 2.5, and Over 2.5 when needed so Over 2.5 >= Over 1.5
    if "BTTS" in q and btts_cnt < max(o25_cnt, o15_cnt) + 1:
        return "BTTS", q["BTTS"]
    if "Over 2.5" in q and o25_cnt < max(o15_cnt, min(btts_cnt, o25_cnt + 1)):
        return "Over 2.5", q["Over 2.5"]

    # Sort remaining candidates by lowest count first, then rotated by seed
    ranked = sorted(
        candidates,
        key=lambda kv: (
            counts.get(kv[0], 0),
            0 if kv[0] == "BTTS" else (1 if kv[0] == "Over 2.5" else (3 if kv[0] == "Over 1.5" else 2)),
            (hash(kv[0]) + seed) % 7,
        ),
    )

    for mkt_name, mkt_info in ranked:
        if mkt_name == "Over 1.5" and (o15_cnt + 1) > o25_cnt:
            continue
        if mkt_name == "Over 2.5" and (o25_cnt + 1) > btts_cnt and "BTTS" in q:
            continue
        return mkt_name, mkt_info

    return ranked[0]


def _build_payload_for_date(
    date_str: str,
    raw_fixtures: List[Dict],
    bm_odds_by_fixture: Dict[int, Dict[str, float]],
    source_label: str,
    api_err: Optional[str],
    budget_info: Dict,
) -> Dict:
    filtered_fixtures: List[Tuple[Tuple[str, int, str, str, int, int, bool], Dict]] = []

    for fix in raw_fixtures:
        lg_obj = fix.get("league") or {}
        lg_id = lg_obj.get("id")
        if lg_id is None:
            continue
        try:
            lg_id_int = int(lg_id)
        except (TypeError, ValueError):
            continue
        if lg_id_int in EXCLUDED_LEAGUE_IDS:
            continue

        if lg_id_int in COMPETITION_BY_ID:
            comp_tuple = COMPETITION_BY_ID[lg_id_int]
        else:
            comp_tuple = (
                f"lg_{lg_id_int}",
                lg_id_int,
                lg_obj.get("name") or f"League {lg_id_int}",
                lg_obj.get("country") or "International",
                2,
                8,
                True,
            )
        filtered_fixtures.append((comp_tuple, fix))

    evaluated_matches: List[Dict] = []
    for idx, (comp, fix) in enumerate(filtered_fixtures):
        fid = (fix.get("fixture") or {}).get("id")
        bm_map = bm_odds_by_fixture.get(int(fid), {}) if fid is not None else {}
        ev = evaluate_fixture_all_markets(comp, fix, seed_offset=idx, bm_odds_for_fixture=bm_map)
        if ev:
            evaluated_matches.append(ev)

    evaluated_matches.sort(key=lambda item: item["capability_score"], reverse=True)

    cards: List[Dict] = []

    # A. Individual cards for all approved markets — add legs naturally up to target without inflating odds
    for mkt_name in ALL_APPROVED_MARKETS:
        legs: List[Dict] = []
        seen_fixtures = set()
        running_odds = 1.0
        for m in evaluated_matches:
            if mkt_name not in m["qualified_markets"]:
                continue
            fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
            if fid in seen_fixtures:
                continue
            seen_fixtures.add(fid)
            mkt_detail = m["qualified_markets"][mkt_name]
            odd_val = float(mkt_detail["odds"])
            legs.append(_build_leg(m, mkt_name, odd_val, float(mkt_detail["confidence"])))
            running_odds *= odd_val
            if running_odds >= 12.00 and len(legs) >= 4:
                break
            if len(legs) >= 20:
                break

        total_odds = round(running_odds, 2) if legs else None
        cards.append({
            "market": mkt_name,
            "target": "12.00+",
            "total_odds": total_odds,
            "legs": legs,
        })

    # B. 2.50 Rollover — Morning & Evening, Card 1 & Card 2 with distinct matches & realistic odds
    used_rollover_ids: Set[object] = set()
    for session in ("Morning", "Evening"):
        for slot in ("1", "2"):
            rollover_legs: List[Dict] = []
            seen_slot_ids = set()
            running_roll = 1.0

            ordered_matches = sorted(
                evaluated_matches,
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
                rollover_legs.append(_build_leg(m, chosen_rm, odd_val, float(rm_info["confidence"])))
                running_roll *= odd_val
                if running_roll >= 2.50 and len(rollover_legs) >= 2:
                    break
                if len(rollover_legs) >= 8:
                    break

            roll_odds = round(running_roll, 2) if rollover_legs else None
            cards.append({
                "market": f"2.50 rollover - {session} card {slot}",
                "target": "2.50+",
                "total_odds": roll_odds,
                "legs": rollover_legs,
            })

    # C. Time-windowed & Mega Mix cards — balanced counts (BTTS >= Over 2.5 >= Over 1.5), no Home/Away Over 1.5
    for idx, card_label in enumerate(MIX_CARD_LABELS):
        mix_legs: List[Dict] = []
        seen_mix = set()
        market_counts: Dict[str, int] = {}
        target_val = 30.00 if "30.00+" in card_label else 12.00
        max_legs = 20 if "30.00+" in card_label else 16
        running_mix = 1.0

        for m in evaluated_matches:
            dt_l = _parse_lagos_dt(m["kickoff_lagos"])
            if len(evaluated_matches) >= 30 and not _in_card_window(dt_l, card_label):
                continue

            fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
            if fid in seen_mix:
                continue

            picked = _choose_balanced_market_for_match(m, market_counts, seed=idx + len(mix_legs))
            if not picked:
                continue

            chosen_mkt, mkt_info = picked
            seen_mix.add(fid)
            market_counts[chosen_mkt] = market_counts.get(chosen_mkt, 0) + 1
            odd_val = float(mkt_info["odds"])
            mix_legs.append(_build_leg(m, chosen_mkt, odd_val, float(mkt_info["confidence"])))
            running_mix *= odd_val
            if running_mix >= target_val and len(mix_legs) >= 4:
                break
            if len(mix_legs) >= max_legs:
                break

        mix_odds = round(running_mix, 2) if mix_legs else None
        cards.append({
            "market": card_label,
            "target": "30.00+" if "30.00+" in card_label else "12.00+",
            "total_odds": mix_odds,
            "legs": mix_legs,
        })

    return {
        "date": date_str,
        "timezone": "Africa/Lagos",
        "source": source_label,
        "all_fixtures_on_date_count": len(raw_fixtures),
        "raw_fixtures_count": len(filtered_fixtures),
        "api_error": api_err,
        "daily_budget": budget_info,
        "cards": cards,
        "matches": evaluated_matches,
        "standings": {},
    }


def run_daily_cron_6_call_budget() -> Dict:
    """Spend at most 6 API calls/day: 2 fixture calls (today + tomorrow) + 4 odds pages (today)."""
    today_str = local_today()
    tomorrow_str = local_tomorrow()
    budget = sb_get_budget(today_str)

    fixtures_by_date: Dict[str, List[Dict]] = {}
    errors: List[str] = []

    for target_date in (today_str, tomorrow_str):
        cached_raw = _cache_get(f"raw_fixtures:{target_date}")
        if isinstance(cached_raw, list):
            fixtures_by_date[target_date] = cached_raw
            continue

        existing_snap = sb_get_snapshot(target_date)
        if not _can_spend_fixture_call(budget, target_date):
            fixtures_by_date[target_date] = []
            if not existing_snap:
                errors.append(f"Fixture call skipped for {target_date} due to daily 6-call budget.")
            continue

        data, err = _api_get("fixtures", {"date": target_date, "timezone": "Africa/Lagos"})
        _record_fixture_call(budget, target_date)
        if err:
            errors.append(err)
            fixtures_by_date[target_date] = []
        else:
            resp_list = (data or {}).get("response") or []
            if not isinstance(resp_list, list):
                resp_list = []
            _cache_set(f"raw_fixtures:{target_date}", resp_list, ttl=86400)
            fixtures_by_date[target_date] = resp_list

    bm_odds_today: Dict[int, Dict[str, float]] = _cache_get(f"bm_odds:{today_str}") or {}
    if not bm_odds_today and _can_spend_odds_page(budget, today_str, today_str):
        collected_odds_entries: List[Dict] = []
        pages_spent = 0
        total_pages = 1

        while pages_spent < MAX_ODDS_PAGES_PER_DAY and int(budget.get("total_calls_used", 0)) < MAX_TOTAL_API_CALLS_PER_DAY:
            next_page = pages_spent + 1
            data, err = _api_get("odds", {"date": today_str, "page": next_page})
            pages_spent += 1
            if err:
                errors.append(err)
                break
            resp_list = (data or {}).get("response") or []
            if isinstance(resp_list, list):
                collected_odds_entries.extend(resp_list)
            paging = (data or {}).get("paging") or {}
            try:
                total_pages = int(paging.get("total") or 1)
            except (TypeError, ValueError):
                total_pages = 1
            if next_page >= total_pages or not resp_list:
                break

        _record_odds_pages(budget, pages_spent)
        bm_odds_today = _extract_bookmaker_odds_map(collected_odds_entries)
        _cache_set(f"bm_odds:{today_str}", bm_odds_today, ttl=86400)

    today_raw = fixtures_by_date.get(today_str) or []
    if today_raw or not sb_get_snapshot(today_str):
        today_payload = _build_payload_for_date(
            today_str,
            today_raw,
            bm_odds_today,
            "Supabase 6-Call Budget Engine",
            "; ".join(errors) if errors else None,
            dict(budget),
        )
        sb_upsert_snapshot(today_str, today_payload)

    tomorrow_raw = fixtures_by_date.get(tomorrow_str) or []
    if tomorrow_raw or not sb_get_snapshot(tomorrow_str):
        tomorrow_payload = _build_payload_for_date(
            tomorrow_str,
            tomorrow_raw,
            {},
            "Supabase 6-Call Budget Engine",
            "; ".join(errors) if errors else None,
            dict(budget),
        )
        sb_upsert_snapshot(tomorrow_str, tomorrow_payload)

    return {
        "today": today_str,
        "tomorrow": tomorrow_str,
        "daily_budget": budget,
        "errors": errors,
    }


def _read_only_day_payload(date_str: str) -> Dict:
    """Read snapshot from memory or Supabase without making any external API-Football call."""
    snap = sb_get_snapshot(date_str)
    if snap:
        out = dict(snap)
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
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "ok": True,
                "status": "ok",
                "brand": "GOALZONE247",
                "timezone": "Africa/Lagos",
                "max_daily_api_calls": MAX_TOTAL_API_CALLS_PER_DAY,
                "max_fixture_calls": MAX_FIXTURE_CALLS_PER_DAY,
                "max_odds_pages": MAX_ODDS_PAGES_PER_DAY,
                "daily_budget": sb_get_budget(local_today()),
                "supabase_configured": _supabase_enabled(),
                "api_key_configured": bool(API_FOOTBALL_KEY),
                "root_index_found": _locate_root_index_html() is not None,
            }, default=str),
        }

    if path == "/api/cron":
        try:
            summary = run_daily_cron_6_call_budget()
            today_snap = sb_get_snapshot(local_today()) or {}
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({
                    "ok": True,
                    "status": "ok",
                    "cron": "/api/cron",
                    "timezone": "Africa/Lagos",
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

    if path == "/api/standings":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"date": date_str, "timezone": "Africa/Lagos", "standings": {}}, default=str),
        }

    if path == "/api/history":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        snap = sb_get_snapshot(date_str)
        payload = {
            "date": date_str,
            "cards": (snap or {}).get("cards", []),
            "matches": (snap or {}).get("matches", []),
            "source": "supabase - no API call",
        }
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(payload, default=str)}

    if path == "/api/scores":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        items: List[Dict] = []
        snap = sb_get_snapshot(date_str)
        if snap and isinstance(snap.get("matches"), list):
            for m in snap["matches"]:
                hg = m.get("home_goals")
                ag = m.get("away_goals")
                score_str = m.get("score") or _format_score(hg, ag)
                st_short = m.get("status_short") or ""
                items.append({
                    "fixture_id": m.get("fixture_id"),
                    "home": m.get("home"),
                    "away": m.get("away"),
                    "status": m.get("status") or "Upcoming",
                    "status_short": st_short,
                    "minute_badge": m.get("minute_badge") or _format_minute_badge(st_short, m.get("elapsed")),
                    "elapsed": m.get("elapsed"),
                    "home_goals": hg,
                    "away_goals": ag,
                    "score": score_str,
                    "result": score_str,
                })
        else:
            sb_scores = sb_get_live_scores(date_str)
            if sb_scores and isinstance(sb_scores.get("items"), list):
                items = sb_scores["items"]

        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "date": date_str,
                "timezone": "Africa/Lagos",
                "items": items,
                "cached": True,
                "next_update_in_sec": CACHE_TTL_SECONDS,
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
        valid_windows = {"early_morning", "morning", "afternoon", "evening", "late_night"}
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