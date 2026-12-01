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
LIVE_SYNC_INTERVAL_SECONDS = 1200  # 20 minutes
REQUEST_TIMEOUT = 15
KEEP_DAYS = 10

# Strict daily API call caps (70 total/day, leaving 30-call safety buffer out of 100)
MAX_FIXTURE_CALLS_PER_DAY = 3     # Today + Tomorrow fixtures + 1 retry headroom
MAX_ODDS_PAGES_PER_DAY = 4        # Today odds pages (1..3 on free plan + 1 retry headroom)
MAX_LIVE_SCORE_CALLS_PER_DAY = 63 # 20-min live updates capped so total never exceeds 70
MAX_TOTAL_API_CALLS_PER_DAY = 70

# Shared estimated range (strictly <= 1.50) for Over 2.5, BTTS, Home/Away Over 1.5, Home/Away Win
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

LIVE_STATUS_CODES = {"1H", "2H", "HT", "ET", "LIVE", "P", "BT"}
FINISHED_STATUS_CODES = {"FT", "AET", "PEN", "PST", "CANC", "ABD", "AWD", "WO"}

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


def _cache_set(key: str, payload: object, ttl: int = LIVE_SYNC_INTERVAL_SECONDS) -> None:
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
            b = {
                "budget_date": budget_date,
                "fixture_calls_used": int(r.get("fixture_calls_used") or 0),
                "odds_pages_used": int(r.get("odds_pages_used") or 0),
                "live_score_calls_used": int(r.get("live_score_calls_used") or 0),
                "total_calls_used": int(r.get("total_calls_used") or 0),
                "fetched_fixture_dates": r.get("fetched_fixture_dates") or [],
                "odds_fetched_for_today": bool(r.get("odds_fetched_for_today")),
                "last_live_sync_at": r.get("last_live_sync_at") or "",
                "updated_at": r.get("updated_at") or "",
            }
            _cache_set(f"budget:{budget_date}", b, ttl=86400)
            return b
    fresh = _default_budget(budget_date)
    _cache_set(f"budget:{budget_date}", fresh, ttl=86400)
    return fresh


def sb_save_budget(budget: Dict) -> None:
    b_date = budget["budget_date"]
    budget["total_calls_used"] = (
        int(budget.get("fixture_calls_used", 0))
        + int(budget.get("odds_pages_used", 0))
        + int(budget.get("live_score_calls_used", 0))
    )
    budget["updated_at"] = datetime.now(timezone.utc).isoformat()
    _cache_set(f"budget:{b_date}", budget, ttl=86400)
    if _supabase_enabled():
        _sb_request("POST", "goalzone_api_budget", query="on_conflict=budget_date", data=budget, service=True)


def _remaining_daily_budget(budget: Dict) -> int:
    used = (
        int(budget.get("fixture_calls_used", 0))
        + int(budget.get("odds_pages_used", 0))
        + int(budget.get("live_score_calls_used", 0))
    )
    return max(0, MAX_TOTAL_API_CALLS_PER_DAY - used)


def _can_spend_fixture_call(budget: Dict, target_date: str) -> bool:
    if _remaining_daily_budget(budget) <= 0:
        return False
    return int(budget.get("fixture_calls_used", 0)) < MAX_FIXTURE_CALLS_PER_DAY


def _record_fixture_call(budget: Dict, target_date: str, succeeded: bool) -> None:
    fetched_dates = list(budget.get("fetched_fixture_dates") or [])
    if succeeded and target_date not in fetched_dates:
        fetched_dates.append(target_date)
    budget["fetched_fixture_dates"] = fetched_dates
    budget["fixture_calls_used"] = int(budget.get("fixture_calls_used", 0)) + 1
    sb_save_budget(budget)


def _can_spend_odds_page(budget: Dict, today_str: str, target_date: str) -> bool:
    if target_date != today_str:
        return False
    if _remaining_daily_budget(budget) <= 0:
        return False
    return int(budget.get("odds_pages_used", 0)) < MAX_ODDS_PAGES_PER_DAY


def _record_odds_pages(budget: Dict, pages_spent: int, completed: bool) -> None:
    budget["odds_pages_used"] = min(
        MAX_ODDS_PAGES_PER_DAY,
        int(budget.get("odds_pages_used", 0)) + max(0, pages_spent),
    )
    if completed:
        budget["odds_fetched_for_today"] = True
    sb_save_budget(budget)


def _can_spend_live_score_call(budget: Dict) -> bool:
    if _remaining_daily_budget(budget) <= 0:
        return False
    return int(budget.get("live_score_calls_used", 0)) < MAX_LIVE_SCORE_CALLS_PER_DAY


def _record_live_score_call(budget: Dict) -> None:
    budget["live_score_calls_used"] = int(budget.get("live_score_calls_used", 0)) + 1
    budget["last_live_sync_at"] = datetime.now(timezone.utc).isoformat()
    sb_save_budget(budget)


def sb_upsert_snapshot(date_str: str, payload: Dict) -> None:
    _cache_set(f"snapshot:{date_str}", payload, ttl=86400)
    if not _supabase_enabled():
        return
    row = {
        "snapshot_date": date_str,
        "timezone": payload.get("timezone", "Africa/Lagos"),
        "source": payload.get("source", "Supabase 70-Call Budget Engine"),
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


def sb_upsert_live_scores(date_str: str, items: List[Dict], synced_at_iso: Optional[str] = None) -> None:
    ts = synced_at_iso or datetime.now(timezone.utc).isoformat()
    _cache_set(f"live_scores_doc:{date_str}", {"items": items, "synced_at": ts}, ttl=86400)
    if not _supabase_enabled():
        return
    row = {
        "snapshot_date": date_str,
        "timezone": "Africa/Lagos",
        "items": items,
        "synced_at": ts,
    }
    _sb_request("POST", "goalzone_live_scores", query="on_conflict=snapshot_date", data=row, service=True)


def sb_get_live_scores(date_str: str) -> Optional[Dict]:
    cached = _cache_get(f"live_scores_doc:{date_str}")
    if isinstance(cached, dict):
        return cached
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
        doc = rows[0]
        _cache_set(f"live_scores_doc:{date_str}", doc, ttl=86400)
        return doc
    return None


def _api_get(endpoint: str, params: Dict) -> Tuple[Optional[Dict], Optional[str]]:
    if not API_FOOTBALL_KEY:
        return None, "API_FOOTBALL_KEY environment variable is not set."
    try:
        resp = requests.get(
            f"{API_BASE_URL}/{endpoint.lstrip('/')}",
            headers={"x-apisports-key": API_FOOTBALL_KEY},
            params=params,
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        return None, f"Network/API error on {endpoint}: {exc}"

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
    """
    Strictly enforce non-overlapping WAT (Africa/Lagos) kickoff windows:
    - Midnight Accumulator: 00:00 - 03:59 WAT (hour 0..3)
    - Early Morning Accumulator: 04:00 - 07:59 WAT (hour 4..7)
    - Morning Accumulator: 08:00 - 11:59 WAT (hour 8..11)
    """
    h = dt_lagos.hour
    if card_label == "Midnight Accumulator":
        return 0 <= h <= 3
    if card_label == "Early Morning Accumulator":
        return 4 <= h <= 7
    if card_label == "Morning Accumulator":
        return 8 <= h <= 11
    return True


def _is_from_8am_onward(match_item: Dict) -> bool:
    """Strictly allow only matches kicking off from 08:00 WAT onward through night (hour >= 8)."""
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
    """
    Compute conservative estimated odds when real bookmaker odds are unavailable:
    - Over 2.5, BTTS, Home Over 1.5, Away Over 1.5, Home Win (1), Away Win (2)
      use the shared [1.30, 1.48] range (strictly <= 1.50).
    - Other markets stay within their specified [floor_odd, cap_odd] range.
    """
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


def _format_score(hg: Optional[int], ag: Optional[int]) -> str:
    if hg is None or ag is None:
        return ""
    return f"{hg} - {ag}"


def _format_minute_badge(status_short: str, elapsed: Optional[int]) -> str:
    st = (status_short or "").upper()
    if st in FINISHED_STATUS_CODES:
        return "FT" if st in ("FT", "AET", "PEN") else st
    if st == "HT":
        return "HT"
    if st in LIVE_STATUS_CODES:
        return f"{elapsed}'" if elapsed is not None else "LIVE"
    if st in ("NS", "TBD"):
        return "NS"
    return status_short or "Upcoming"


def _is_eligible_for_new_card(match_item: Dict, now_lagos: Optional[datetime] = None) -> bool:
    """
    Strictly allow only matches that have NOT started, are NOT live, and have NOT ended:
    - status_short must not be in LIVE_STATUS_CODES or FINISHED_STATUS_CODES
    - kickoff time in WAT must be strictly in the future (ko_dt > ref_now)
    """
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

    match_seed = int(home_id) * 7 + int(away_id) * 13 + seed_offset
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

    bm_map = bm_odds_for_fixture or {}
    qualified_markets: Dict[str, Dict] = {}

    def _pick_odd(mkt_key: str, prob: float, floor_odd: float, cap_odd: float, mkt_salt: int) -> Tuple[float, str]:
        if mkt_key in bm_map and bm_map[mkt_key] is not None:
            return round(float(bm_map[mkt_key]), 2), "bookmaker"
        est = _estimated_odd_for_market(mkt_key, prob, match_seed + mkt_salt, floor_odd, cap_odd)
        return est, "estimated"

    if p_over_15 >= 0.55 and exp_total_goals >= 1.80:
        odd_v, src_v = _pick_odd("Over 1.5", p_over_15, 1.15, 1.35, 11)
        qualified_markets["Over 1.5"] = {
            "confidence": p_over_15,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O1.5)={p_over_15:.0%}",
        }
    if p_over_25 >= 0.40 and exp_total_goals >= 2.20:
        odd_v, src_v = _pick_odd("Over 2.5", p_over_25, 1.30, 1.48, 23)
        qualified_markets["Over 2.5"] = {
            "confidence": max(0.55, p_over_25),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O2.5)={p_over_25:.0%}",
        }
    if p_btts >= 0.42 and exp_home_goals >= 0.90 and exp_away_goals >= 0.85:
        odd_v, src_v = _pick_odd("BTTS", p_btts, 1.30, 1.48, 37)
        qualified_markets["BTTS"] = {
            "confidence": max(0.56, p_btts),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Exp H/A {exp_home_goals:.2f}/{exp_away_goals:.2f} | P(BTTS)={p_btts:.0%}",
        }
    if exp_home_goals >= 1.20:
        odd_v, src_v = _pick_odd("Home Over 1.5", p_h_o15, 1.30, 1.48, 41)
        qualified_markets["Home Over 1.5"] = {
            "confidence": max(0.58, p_h_o15),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(HO1.5)={p_h_o15:.0%}",
        }
    if exp_away_goals >= 1.00:
        odd_v, src_v = _pick_odd("Away Over 1.5", p_a_o15, 1.30, 1.48, 53)
        qualified_markets["Away Over 1.5"] = {
            "confidence": max(0.56, p_a_o15),
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(AO1.5)={p_a_o15:.0%}",
        }
    if p_fh_o05 >= 0.55:
        odd_v, src_v = _pick_odd("First-Half Over 0.5", p_fh_o05, 1.15, 1.32, 61)
        qualified_markets["First-Half Over 0.5"] = {
            "confidence": p_fh_o05,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"1H flow {exp_total_goals * 0.45:.2f} | P(1H O0.5)={p_fh_o05:.0%}",
        }
    if p_h_o05 >= 0.60:
        odd_v, src_v = _pick_odd("Home Score Over 0.5", p_h_o05, 1.08, 1.22, 71)
        qualified_markets["Home Score Over 0.5"] = {
            "confidence": p_h_o05,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(H O0.5)={p_h_o05:.0%}",
        }
    if p_a_o05 >= 0.58:
        odd_v, src_v = _pick_odd("Away Score Over 0.5", p_a_o05, 1.12, 1.28, 83)
        qualified_markets["Away Score Over 0.5"] = {
            "confidence": p_a_o05,
            "odds": odd_v,
            "odds_source": src_v,
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(A O0.5)={p_a_o05:.0%}",
        }

    if allow_top2_win:
        if exp_home_goals >= exp_away_goals:
            win_prob = min(0.85, max(0.45, 0.55 + (exp_home_goals - exp_away_goals) * 0.25))
            odd_v, src_v = _pick_odd("Home Win (1)", win_prob, 1.30, 1.48, 97)
            qualified_markets["Home Win (1)"] = {
                "confidence": round(win_prob, 4),
                "odds": odd_v,
                "odds_source": src_v,
                "reason": f"Home attack edge ({exp_home_goals:.2f} vs {exp_away_goals:.2f})",
            }
        else:
            away_prob = min(0.82, max(0.42, 0.50 + (exp_away_goals - exp_home_goals) * 0.25))
            odd_v, src_v = _pick_odd("Away Win (2)", away_prob, 1.30, 1.48, 101)
            qualified_markets["Away Win (2)"] = {
                "confidence": round(away_prob, 4),
                "odds": odd_v,
                "odds_source": src_v,
                "reason": f"Away attack edge ({exp_away_goals:.2f} vs {exp_home_goals:.2f})",
            }

    if not qualified_markets:
        odd_v, src_v = _pick_odd("Over 1.5", 0.65, 1.15, 1.35, 107)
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


def _build_leg(m: Dict, mkt_name: str, odds_val: float, odds_source: str, conf_val: float) -> Dict:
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
        "odds_source": odds_source,
        "confidence": conf_val,
        "status": m["status"],
        "status_short": m["status_short"],
        "minute_badge": m.get("minute_badge") or _format_minute_badge(m["status_short"], m.get("elapsed")),
        "elapsed": m.get("elapsed"),
        "home_goals": m.get("home_goals"),
        "away_goals": m.get("away_goals"),
        "score": m.get("score") or _format_score(m.get("home_goals"), m.get("away_goals")),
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
    """
    Build a mixed accumulator card where:
      - Over 1.5 always comes in first (at least base_o15_quota legs) and stays strictly
        greater in leg count than both Over 2.5 and BTTS.
      - Over 2.5 is capped at max_o25_cap and BTTS is capped at max_btts_cap so neither
        overwhelms the card.
      - If target_odds is not yet met, more Over 1.5 legs are added first, and only if
        still needed are other allowed markets (excluding MIX_EXCLUDED_MARKETS) added.
    """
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

    # 1. Primary Over 1.5 block first
    for m in pool:
        if counts["Over 1.5"] >= base_o15_quota:
            break
        _try_add(m, "Over 1.5", enforce_caps=False)

    # 2. Capped Over 2.5 block
    for m in pool:
        if counts["Over 2.5"] >= max_o25_cap:
            break
        _try_add(m, "Over 2.5", enforce_caps=True)

    # 3. Capped BTTS block
    for m in pool:
        if counts["BTTS"] >= max_btts_cap:
            break
        _try_add(m, "BTTS", enforce_caps=True)

    # 4. Top up with more Over 1.5 first if target odds not yet reached
    if not (running_odds >= target_odds and len(legs) >= min_legs):
        for m in pool:
            if running_odds >= target_odds and len(legs) >= min_legs:
                break
            _try_add(m, "Over 1.5", enforce_caps=False)

    # 5. Fallback to other allowed markets (excluding Home/Away Over 1.5) if still below target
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
    """
    Build all cards strictly from genuinely upcoming matches (not live, not ended,
    and kickoff strictly after now_lagos) with tight time-window isolation:
    - Individual market cards & Mega Mix cards: strictly 08:00 WAT onward (hour >= 8)
      and strictly upcoming (no live, finished, or already-started matches).
    - Time-windowed cards (Midnight 00-03 WAT, Early Morning 04-07 WAT, Morning 08-11 WAT):
      strictly stay inside their own WAT kickoff hour window with no leakage.
    - Mixed cards: Over 1.5 leads first and stays larger than Over 2.5 and BTTS.
    """
    ref_now = now_lagos or datetime.now(LOCAL_TZ)
    upcoming_pool = [m for m in evaluated_matches if _is_eligible_for_new_card(m, ref_now)]
    upcoming_pool.sort(key=lambda item: item["capability_score"], reverse=True)

    individual_and_mega_pool = [m for m in upcoming_pool if _is_from_8am_onward(m)]

    cards: List[Dict] = []

    # 1. Individual market accumulator cards (08:00 WAT onward, strictly upcoming)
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

        total_odds = round(running_odds, 2) if legs else None
        cards.append({
            "market": mkt_name,
            "target": "12.00+",
            "total_odds": total_odds,
            "legs": legs,
        })

    # 2. 2.50 Rollover cards (strictly upcoming matches only, Over 1.5 prioritized)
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

            roll_odds = round(running_roll, 2) if rollover_legs else None
            cards.append({
                "market": f"2.50 rollover - {session} card {slot}",
                "target": "2.50+",
                "total_odds": roll_odds,
                "legs": rollover_legs,
            })

    # 3. Strictly time-scoped & Mega Mix cards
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

        mix_odds = round(
            math.prod(float(leg["odds"]) for leg in mix_legs),
            2,
        ) if mix_legs else None

        cards.append({
            "market": card_label,
            "target": "30.00+" if is_mega_30 else "12.00+",
            "total_odds": mix_odds,
            "legs": mix_legs,
        })

    return cards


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
    cards = _build_cards_from_matches(evaluated_matches, datetime.now(LOCAL_TZ))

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


def _apply_live_fixtures_to_snapshot(date_str: str, raw_fixtures: List[Dict], synced_at_iso: str) -> List[Dict]:
    """Update live scores, minutes, and statuses on existing matches and card legs without rebuilding cards."""
    by_id: Dict[str, Dict] = {}
    by_pair: Dict[str, Dict] = {}
    items: List[Dict] = []

    for fix in raw_fixtures:
        lg_obj = fix.get("league") or {}
        lg_id = lg_obj.get("id")
        try:
            if lg_id is not None and int(lg_id) in EXCLUDED_LEAGUE_IDS:
                continue
        except (TypeError, ValueError):
            pass

        fix_meta = fix.get("fixture") or {}
        teams = fix.get("teams") or {}
        goals_obj = fix.get("goals") or {}
        status_obj = fix_meta.get("status") or {}

        fid = fix_meta.get("id")
        home_name = (teams.get("home") or {}).get("name")
        away_name = (teams.get("away") or {}).get("name")
        hg = goals_obj.get("home")
        ag = goals_obj.get("away")
        st_short = status_obj.get("short") or "NS"
        st_long = status_obj.get("long") or st_short or "Upcoming"
        elapsed = status_obj.get("elapsed")
        score_str = _format_score(hg, ag)
        badge = _format_minute_badge(st_short, elapsed)

        entry = {
            "fixture_id": fid,
            "home": home_name,
            "away": away_name,
            "status": st_long,
            "status_short": st_short,
            "minute_badge": badge,
            "elapsed": elapsed,
            "home_goals": hg,
            "away_goals": ag,
            "score": score_str,
            "result": score_str,
            "synced_at": synced_at_iso,
        }
        items.append(entry)
        if fid is not None:
            by_id[str(fid)] = entry
        if home_name and away_name:
            by_pair[f"{home_name}||{away_name}"] = entry

    def _patch_obj(obj: Dict) -> None:
        hit = None
        if obj.get("fixture_id") is not None:
            hit = by_id.get(str(obj.get("fixture_id")))
        if not hit and obj.get("home") and obj.get("away"):
            hit = by_pair.get(f"{obj.get('home')}||{obj.get('away')}")
        if not hit:
            return
        obj["home_goals"] = hit["home_goals"]
        obj["away_goals"] = hit["away_goals"]
        obj["score"] = hit["score"]
        obj["status"] = hit["status"]
        obj["status_short"] = hit["status_short"]
        obj["minute_badge"] = hit["minute_badge"]
        obj["elapsed"] = hit["elapsed"]

    snap = sb_get_snapshot(date_str)
    if snap:
        for m in snap.get("matches") or []:
            _patch_obj(m)
        for c in snap.get("cards") or []:
            for leg in c.get("legs") or []:
                _patch_obj(leg)
        sb_upsert_snapshot(date_str, snap)

    sb_upsert_live_scores(date_str, items, synced_at_iso=synced_at_iso)
    return items


def sync_live_scores_20m(date_str: Optional[str] = None, force: bool = False) -> Dict:
    """
    Refresh live scores & match minutes up to once every 20 minutes while respecting
    the 70-call daily budget and retry protection.
    """
    target_date = date_str or local_today()
    today_str = local_today()
    budget = sb_get_budget(today_str)

    cached_doc = sb_get_live_scores(target_date)
    now_utc = datetime.now(timezone.utc)
    if not force and cached_doc and cached_doc.get("synced_at"):
        try:
            last_dt = datetime.fromisoformat(str(cached_doc["synced_at"]).replace("Z", "+00:00"))
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            elapsed_sec = (now_utc - last_dt).total_seconds()
            if elapsed_sec < LIVE_SYNC_INTERVAL_SECONDS:
                return {
                    "ok": True,
                    "cached": True,
                    "date": target_date,
                    "synced_at": cached_doc.get("synced_at"),
                    "next_update_in_sec": max(1, int(LIVE_SYNC_INTERVAL_SECONDS - elapsed_sec)),
                    "items": cached_doc.get("items") or [],
                    "daily_budget": budget,
                }
        except Exception:
            pass

    if not _can_spend_live_score_call(budget):
        fallback_items = (cached_doc or {}).get("items") or []
        return {
            "ok": True,
            "cached": True,
            "budget_capped": True,
            "date": target_date,
            "synced_at": (cached_doc or {}).get("synced_at") or "",
            "next_update_in_sec": LIVE_SYNC_INTERVAL_SECONDS,
            "items": fallback_items,
            "daily_budget": budget,
        }

    data, err = _api_get("fixtures", {"date": target_date, "timezone": "Africa/Lagos"})
    _record_live_score_call(budget)
    if err and _can_spend_live_score_call(budget):
        time.sleep(0.5)
        data, err = _api_get("fixtures", {"date": target_date, "timezone": "Africa/Lagos"})
        _record_live_score_call(budget)

    synced_at_iso = now_utc.isoformat()
    if err or not data:
        fallback_items = (cached_doc or {}).get("items") or []
        return {
            "ok": False,
            "cached": True,
            "date": target_date,
            "error": err or "Empty live score response",
            "synced_at": (cached_doc or {}).get("synced_at") or synced_at_iso,
            "next_update_in_sec": LIVE_SYNC_INTERVAL_SECONDS,
            "items": fallback_items,
            "daily_budget": budget,
        }

    raw_fixtures = data.get("response") or []
    if not isinstance(raw_fixtures, list):
        raw_fixtures = []
    _cache_set(f"raw_fixtures:{target_date}", raw_fixtures, ttl=86400)
    items = _apply_live_fixtures_to_snapshot(target_date, raw_fixtures, synced_at_iso)

    return {
        "ok": True,
        "cached": False,
        "date": target_date,
        "synced_at": synced_at_iso,
        "next_update_in_sec": LIVE_SYNC_INTERVAL_SECONDS,
        "items": items,
        "daily_budget": budget,
    }


def run_daily_cron_budget() -> Dict:
    """
    Fetch today & tomorrow fixtures + today bookmaker odds (pages 1..3) with controlled retry
    and upcoming-only card generation inside the 70-call daily cap.
    """
    today_str = local_today()
    tomorrow_str = local_tomorrow()
    budget = sb_get_budget(today_str)

    fixtures_by_date: Dict[str, List[Dict]] = {}
    errors: List[str] = []

    for target_date in (today_str, tomorrow_str):
        cached_raw = _cache_get(f"raw_fixtures:{target_date}")
        if isinstance(cached_raw, list) and cached_raw:
            fixtures_by_date[target_date] = cached_raw
            continue

        existing_snap = sb_get_snapshot(target_date)
        if not _can_spend_fixture_call(budget, target_date):
            fixtures_by_date[target_date] = []
            if not existing_snap:
                errors.append(f"Fixture call skipped for {target_date} due to daily budget cap.")
            continue

        data, err = _api_get("fixtures", {"date": target_date, "timezone": "Africa/Lagos"})
        succeeded = (err is None and isinstance((data or {}).get("response"), list))
        _record_fixture_call(budget, target_date, succeeded=succeeded)

        if (err or not succeeded or len((data or {}).get("response") or []) == 0) and _can_spend_fixture_call(budget, target_date):
            time.sleep(0.5)
            retry_data, retry_err = _api_get("fixtures", {"date": target_date, "timezone": "Africa/Lagos"})
            retry_ok = (retry_err is None and isinstance((retry_data or {}).get("response"), list))
            _record_fixture_call(budget, target_date, succeeded=retry_ok)
            if retry_ok and ((retry_data or {}).get("response") or []):
                data, err, succeeded = retry_data, retry_err, True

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
        completed_all_pages = False
        next_page = 1

        while next_page <= 3 and _can_spend_odds_page(budget, today_str, today_str):
            data, err = _api_get("odds", {"date": today_str, "page": next_page})
            pages_spent += 1
            if err:
                if _can_spend_odds_page(budget, today_str, today_str):
                    time.sleep(0.5)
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
                total_pages = min(3, int(paging.get("total") or 1))
            except (TypeError, ValueError):
                total_pages = 1

            if next_page >= total_pages or not resp_list:
                completed_all_pages = True
                break
            next_page += 1

        _record_odds_pages(budget, pages_spent, completed=completed_all_pages)
        bm_odds_today = _extract_bookmaker_odds_map(collected_odds_entries)
        _cache_set(f"bm_odds:{today_str}", bm_odds_today, ttl=86400)

    today_raw = fixtures_by_date.get(today_str) or []
    if today_raw or not sb_get_snapshot(today_str):
        today_payload = _build_payload_for_date(
            today_str,
            today_raw,
            bm_odds_today,
            "Supabase 70-Call Budget Engine",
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
            "Supabase 70-Call Budget Engine",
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
        b = sb_get_budget(local_today())
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "ok": True,
                "status": "ok",
                "brand": "GOALZONE247",
                "timezone": "Africa/Lagos",
                "live_sync_interval_sec": LIVE_SYNC_INTERVAL_SECONDS,
                "max_daily_api_calls": MAX_TOTAL_API_CALLS_PER_DAY,
                "remaining_daily_budget": _remaining_daily_budget(b),
                "max_fixture_calls": MAX_FIXTURE_CALLS_PER_DAY,
                "max_odds_pages": MAX_ODDS_PAGES_PER_DAY,
                "max_live_score_calls": MAX_LIVE_SCORE_CALLS_PER_DAY,
                "daily_budget": b,
                "supabase_configured": _supabase_enabled(),
                "api_key_configured": bool(API_FOOTBALL_KEY),
                "root_index_found": _locate_root_index_html() is not None,
            }, default=str),
        }

    if path == "/api/cron":
        try:
            summary = run_daily_cron_budget()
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
        force_sync = str(query.get("force", "")).lower() in ("1", "true", "yes")
        result = sync_live_scores_20m(date_str=date_str, force=force_sync)
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "ok": result.get("ok", True),
                "date": date_str,
                "timezone": "Africa/Lagos",
                "items": result.get("items") or [],
                "cached": bool(result.get("cached")),
                "synced_at": result.get("synced_at") or "",
                "next_update_in_sec": result.get("next_update_in_sec", LIVE_SYNC_INTERVAL_SECONDS),
                "daily_budget": result.get("daily_budget"),
                "error": result.get("error"),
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