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


def _normalize_sportapi_base(raw: str) -> str:
    val = (raw or "https://sportapi.ai/api").strip().rstrip(")/ ")
    if not val:
        val = "https://sportapi.ai/api"
    if val in ("https://sportapi.ai", "http://sportapi.ai"):
        val = "https://sportapi.ai/api"
    return val


# SportAPI (sportapi.ai) = fixtures + standings + live scores.
SPORTAPI_KEY = os.environ.get("SPORTAPI_KEY", "").strip() or os.environ.get("SPORTS_API_KEY", "").strip()
SPORTAPI_BASE_URL = _normalize_sportapi_base(os.environ.get("SPORTAPI_BASE_URL", "https://sportapi.ai/api"))

# API-Football = ODDS ONLY. Never live, never fixtures, never standings.
API_FOOTBALL_KEY = (
    os.environ.get("API_FOOTBALL_KEY", "").strip()
    or os.environ.get("APIFOOTBALL_KEY", "").strip()
    or os.environ.get("API_SPORTS_KEY", "").strip()
)
APIFOOTBALL_BASE_URL = "https://v3.football.api-sports.io"

REQUEST_TIMEOUT = 12
MAX_TOTAL_SPORTAPI_CALLS_PER_DAY = 1000
LIVE_SCORE_INTERVAL_SEC = 300  # 5 minutes
MAX_LIVE_SCORE_CALLS_PER_DAY = 180
STANDINGS_CACHE_TTL_SEC = 72 * 3600  # 72 hours
HISTORY_RETENTION_DAYS = 10

CAPPED_148_MARKETS = {"Over 2.5", "BTTS", "Home Over 1.5", "Away Over 1.5", "Home Win (1)", "Away Win (2)"}
CAPPED_148_MIN = 1.30
CAPPED_148_MAX = 1.48

LIVE_STATUS_CODES = {"1H", "2H", "HT", "ET", "LIVE", "P", "BT", "IN_PROGRESS"}
FINISHED_STATUS_CODES = {
    "FT", "AET", "PEN", "PENS", "PST", "CANC", "ABD", "AWD", "WO",
    "FINAL", "POSTPONED", "CANCELED", "CANCELLED",
}
ALL_APPROVED_MARKETS = [
    "Over 1.5", "Over 2.5", "BTTS", "Home Over 1.5", "Away Over 1.5",
    "Home Win (1)", "Away Win (2)", "First-Half Over 0.5",
    "Home Score Over 0.5", "Away Score Over 0.5",
]
MIX_ALLOWED_MARKETS = [
    "BTTS", "Over 2.5", "Over 1.5", "First-Half Over 0.5",
    "Home Score Over 0.5", "Away Score Over 0.5", "Home Win (1)", "Away Win (2)",
]
TEAM_STOPWORDS = {
    "fc", "cf", "sc", "ac", "as", "afc", "fk", "sk", "nk", "bk",
    "cd", "sd", "rc", "ud", "sv", "bv", "vfb", "fsv", "ssc", "us",
    "real", "club", "de", "del", "la", "las", "los", "el",
    "atletico", "atl", "balompie", "sporting", "inter",
    "united", "utd", "city",
}

_CACHE: Dict[str, Tuple[float, object]] = {}


def local_today() -> str:
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d")


def valid_date(v) -> bool:
    try:
        datetime.strptime(str(v), "%Y-%m-%d")
        return True
    except Exception:
        return False


def _clean_goal_val(val) -> Optional[int]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    try:
        return int(str(val).strip())
    except Exception:
        return None


def _format_score(hg, ag) -> str:
    h = _clean_goal_val(hg)
    a = _clean_goal_val(ag)
    return f"{h} - {a}" if h is not None and a is not None else ""


def _cache_get(k: str):
    it = _CACHE.get(k)
    if not it:
        return None
    exp, payload = it
    if time.time() > exp:
        _CACHE.pop(k, None)
        return None
    return payload


def _cache_set(k: str, payload: object, ttl: int = 86400) -> None:
    _CACHE[k] = (time.time() + ttl, payload)


def _clean_supabase_url() -> str:
    c = SUPABASE_URL.rstrip("/")
    if c.endswith("/rest/v1"):
        c = c[: -len("/rest/v1")]
    return c


def _supabase_enabled() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE)


def _sb_headers(service: bool = True, prefer: Optional[str] = None) -> Dict[str, str]:
    key = SUPABASE_SERVICE if service else SUPABASE_ANON
    h = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        h["Prefer"] = prefer
    return h


def _sb_request(method: str, table: str, query: str = "", data=None, service: bool = True, prefer: Optional[str] = None):
    if not SUPABASE_URL:
        return {"error": "SUPABASE_URL is not configured"}
    key = SUPABASE_SERVICE if service else SUPABASE_ANON
    if not key:
        return {"error": "Supabase key is not configured"}
    url = f"{_clean_supabase_url()}/rest/v1/{table}"
    if query:
        url += "?" + query
    last = ""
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
            last = str(exc)
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    return {"error": last}


def _default_budget(d: str) -> Dict:
    return {
        "budget_date": d,
        "fixture_calls_used": 0,
        "odds_pages_used": 0,
        "live_score_calls_used": 0,
        "total_calls_used": 0,
        "fetched_fixture_dates": [],
        "odds_fetched_for_today": False,
        "last_live_sync_at": "",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def sb_get_budget(d: str) -> Dict:
    cached = _cache_get(f"budget:{d}")
    if isinstance(cached, dict):
        return cached
    if _supabase_enabled():
        safe = urllib.parse.quote(d, safe="")
        rows = _sb_request(
            "GET",
            "goalzone_api_budget",
            query=f"budget_date=eq.{safe}&select=*&limit=1",
            service=True,
            prefer="return=representation",
        )
        if isinstance(rows, list) and rows:
            r = rows[0]
            fix_used = int(r.get("fixture_calls_used") or 0)
            live_used = int(r.get("live_score_calls_used") or 0)
            odds_pages = int(r.get("odds_pages_used") or 0)
            b = {
                "budget_date": d,
                "fixture_calls_used": fix_used,
                "odds_pages_used": odds_pages,
                "live_score_calls_used": live_used,
                "total_calls_used": fix_used + live_used,
                "fetched_fixture_dates": r.get("fetched_fixture_dates") or [],
                "odds_fetched_for_today": bool(odds_pages > 0 or r.get("odds_fetched_for_today")),
                "last_live_sync_at": r.get("last_live_sync_at") or "",
                "updated_at": r.get("updated_at") or "",
            }
            _cache_set(f"budget:{d}", b, ttl=120)
            return b
    fresh = _default_budget(d)
    _cache_set(f"budget:{d}", fresh, ttl=60)
    return fresh


def sb_save_budget(budget: Dict) -> Optional[str]:
    b_date = budget["budget_date"]
    fix = int(budget.get("fixture_calls_used", 0))
    live = int(budget.get("live_score_calls_used", 0))
    odds_pages = int(budget.get("odds_pages_used", 0))
    budget["fixture_calls_used"] = fix
    budget["live_score_calls_used"] = live
    budget["odds_pages_used"] = odds_pages
    budget["odds_fetched_for_today"] = bool(odds_pages > 0 or budget.get("odds_fetched_for_today"))
    budget["total_calls_used"] = fix + live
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


def _remaining_sportapi_budget(b: Dict) -> int:
    return max(0, MAX_TOTAL_SPORTAPI_CALLS_PER_DAY - int(b.get("fixture_calls_used", 0)) - int(b.get("live_score_calls_used", 0)))


def _remaining_live_score_budget(b: Dict) -> int:
    return max(0, MAX_LIVE_SCORE_CALLS_PER_DAY - int(b.get("live_score_calls_used", 0)))


def _get_cached_standings_72h(league_id: str) -> Optional[object]:
    ck = f"std72:{league_id}"
    mem = _cache_get(ck)
    if isinstance(mem, (list, dict)) and mem:
        return mem
    if not _supabase_enabled():
        return None
    safe_lid = urllib.parse.quote(str(league_id), safe="")
    rows = _sb_request(
        "GET",
        "goalzone_standings_cache",
        query=f"league_id=eq.{safe_lid}&select=standings,updated_at&limit=1",
        service=True,
        prefer="return=representation",
    )
    if isinstance(rows, list) and rows:
        row = rows[0]
        upd_raw = str(row.get("updated_at") or "")
        st_data = row.get("standings")
        if upd_raw and isinstance(st_data, (list, dict)) and st_data:
            try:
                dt_upd = datetime.fromisoformat(upd_raw.replace("Z", "+00:00"))
                if dt_upd.tzinfo is None:
                    dt_upd = dt_upd.replace(tzinfo=timezone.utc)
                age_sec = max(0.0, datetime.now(timezone.utc).timestamp() - dt_upd.timestamp())
                if age_sec < STANDINGS_CACHE_TTL_SEC:
                    _cache_set(ck, st_data, ttl=int(STANDINGS_CACHE_TTL_SEC - age_sec))
                    return st_data
            except Exception:
                pass
    return None


def _save_cached_standings_72h(league_id: str, standings_data: object) -> None:
    if not standings_data:
        return
    ck = f"std72:{league_id}"
    _cache_set(ck, standings_data, ttl=STANDINGS_CACHE_TTL_SEC)
    if not _supabase_enabled():
        return
    _sb_request(
        "POST",
        "goalzone_standings_cache",
        query="on_conflict=league_id",
        data={
            "league_id": str(league_id),
            "standings": standings_data,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        service=True,
        prefer="resolution=merge-duplicates,return=minimal",
    )


def _sanitize_snapshot_matches(matches: List[Dict], cards: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
    clean: List[Dict] = []
    smap: Dict[str, Tuple[Optional[int], Optional[int], str]] = {}
    for m in matches or []:
        item = dict(m)
        hg = _clean_goal_val(item.get("home_goals"))
        ag = _clean_goal_val(item.get("away_goals"))
        sc = _format_score(hg, ag)
        item["home_goals"] = hg
        item["away_goals"] = ag
        item["score"] = sc
        clean.append(item)
        fid = str(item.get("fixture_id") or "")
        if fid:
            smap[fid] = (hg, ag, sc)
    cc: List[Dict] = []
    for c in cards or []:
        cp = dict(c)
        nl = []
        for leg in cp.get("legs") or []:
            lc = dict(leg)
            fid = str(lc.get("fixture_id") or "")
            if fid in smap:
                hg, ag, sc = smap[fid]
            else:
                hg = _clean_goal_val(lc.get("home_goals"))
                ag = _clean_goal_val(lc.get("away_goals"))
                sc = _format_score(hg, ag)
            lc["home_goals"] = hg
            lc["away_goals"] = ag
            lc["score"] = sc
            nl.append(lc)
        cp["legs"] = nl
        cc.append(cp)
    return clean, cc


def _prune_old_snapshots_10_days(ref: str) -> None:
    if not _supabase_enabled() or not valid_date(ref):
        return
    ref_dt = datetime.strptime(ref, "%Y-%m-%d")
    cutoff = (ref_dt - timedelta(days=HISTORY_RETENTION_DAYS - 1)).strftime("%Y-%m-%d")
    _sb_request(
        "DELETE",
        "goalzone_daily_snapshots",
        query=f"snapshot_date=lt.{urllib.parse.quote(cutoff, safe='')}",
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
        return [str(r.get("snapshot_date")) for r in rows if r.get("snapshot_date")][:HISTORY_RETENTION_DAYS]
    return []


def sb_upsert_snapshot(date_str: str, payload: Dict) -> Optional[str]:
    cm, cc = _sanitize_snapshot_matches(payload.get("matches") or [], payload.get("cards") or [])
    sp = dict(payload)
    sp["matches"] = cm
    sp["cards"] = cc
    _CACHE.pop(f"snapshot:{date_str}", None)
    _cache_set(f"snapshot:{date_str}", sp, ttl=86400)
    if not _supabase_enabled():
        return "Supabase env vars missing"
    row = {
        "snapshot_date": date_str,
        "timezone": sp.get("timezone", "Africa/Lagos"),
        "source": sp.get("source", "SportAPI + API-Football Odds Only"),
        "cards": cc,
        "matches": cm,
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
    safe = urllib.parse.quote(date_str, safe="")
    rows = _sb_request(
        "GET",
        "goalzone_daily_snapshots",
        query=f"snapshot_date=eq.{safe}&select=*&limit=1",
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


# ---------- SportAPI (sportapi.ai): fixtures + standings + live ----------
def _sportapi_get(path: str, params: Optional[Dict] = None) -> Tuple[Optional[object], Optional[str]]:
    if not SPORTAPI_KEY:
        return None, "SPORTAPI_KEY is not set."
    headers = {"X-Api-Key": SPORTAPI_KEY, "Accept": "application/json"}
    clean_path = path.lstrip("/")
    full_url = f"{SPORTAPI_BASE_URL}/{clean_path}"
    try:
        resp = requests.get(
            full_url,
            headers=headers,
            params=params or {},
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code >= 400:
            snippet = resp.text.strip().replace("\n", " ")[:140]
            return None, f"SportAPI HTTP {resp.status_code} on {full_url}: {snippet}"
        data = resp.json()
        if isinstance(data, dict):
            if data.get("error"):
                return None, str(data["error"])
            for k in ("data", "response", "results", "fixtures", "standings"):
                if k in data and isinstance(data[k], list):
                    return data[k], None
            return data, None
        return data, None
    except Exception as e:
        return None, f"SportAPI error on {full_url}: {e}"


def _sportapi_fetch_all_for_date(date_str: str, budget: Dict) -> Tuple[List[Dict], List[str], int]:
    """1 sweep: GET /fixtures/date/{YYYY-MM-DD} + 72h-cached GET /standings/{league_id}."""
    fixtures, err = _sportapi_get(f"fixtures/date/{date_str}")
    calls_made = 1
    budget["fixture_calls_used"] = int(budget.get("fixture_calls_used", 0)) + 1
    if err:
        sb_save_budget(budget)
        return [], [err], calls_made
    if not isinstance(fixtures, list):
        fixtures = []

    league_ids: List[object] = []
    for f in fixtures:
        lid = (f.get("league") or {}).get("id") if isinstance(f.get("league"), dict) else (f.get("league_id") or f.get("competition_id"))
        if lid and lid not in league_ids:
            league_ids.append(lid)

    standings_by_league: Dict[str, object] = {}
    uncached_league_ids: List[object] = []

    for lid in league_ids:
        cached_std = _get_cached_standings_72h(str(lid))
        if isinstance(cached_std, (list, dict)) and cached_std:
            standings_by_league[str(lid)] = cached_std
        else:
            uncached_league_ids.append(lid)

    def _fetch_std(lid):
        rows, _e = _sportapi_get(f"standings/{lid}")
        return lid, rows

    if uncached_league_ids:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = {pool.submit(_fetch_std, lid): lid for lid in uncached_league_ids}
            for fut in as_completed(futs):
                lid, rows = fut.result()
                calls_made += 1
                budget["fixture_calls_used"] = int(budget.get("fixture_calls_used", 0)) + 1
                if isinstance(rows, (list, dict)) and rows:
                    standings_by_league[str(lid)] = rows
                    _save_cached_standings_72h(str(lid), rows)

    for f in fixtures:
        lid = (f.get("league") or {}).get("id") if isinstance(f.get("league"), dict) else (f.get("league_id") or f.get("competition_id"))
        f["_standings"] = standings_by_league.get(str(lid), [])
        f["_league_id"] = lid

    fetched = list(budget.get("fetched_fixture_dates") or [])
    if date_str not in fetched and fixtures:
        fetched.append(date_str)
    budget["fetched_fixture_dates"] = fetched
    sb_save_budget(budget)
    return fixtures, [], calls_made


# ---------- API-Football: ODDS ONLY ----------
def _apifootball_get_odds_for_date(date_str: str, budget: Dict) -> Tuple[Dict, Optional[str]]:
    """Paginated odds by date. Returns dict keyed by (home_norm, away_norm, date) and ('__id__', fid)."""
    if not API_FOOTBALL_KEY:
        return {}, "API_FOOTBALL_KEY is not set."
    headers = {"x-apisports-key": API_FOOTBALL_KEY}
    odds_map: Dict = {}
    page = 1
    while page <= 20:
        try:
            resp = requests.get(
                f"{APIFOOTBALL_BASE_URL}/odds",
                headers=headers,
                params={"date": date_str, "page": page},
                timeout=REQUEST_TIMEOUT,
            )
            if resp.status_code >= 400:
                return odds_map, f"API-Football odds HTTP {resp.status_code}: {resp.text[:160]}"
            payload = resp.json()
            rows = payload.get("response") or []
            budget["odds_pages_used"] = int(budget.get("odds_pages_used", 0)) + 1
            if not rows:
                break
            for item in rows:
                _teams = item.get("teams") or (item.get("fixture") or {}).get("teams") or {}
                _h = str((_teams.get("home") or {}).get("name") or "")
                _a = str((_teams.get("away") or {}).get("name") or "")
                if not _h or not _a:
                    continue
                _key = (_norm_team_key(_h), _norm_team_key(_a), date_str)
                _fid = str((item.get("fixture") or {}).get("id") or "")
                for bm in item.get("bookmakers") or []:
                    for bet in bm.get("bets") or []:
                        label = str(bet.get("name") or "").lower()
                        for v in bet.get("values") or []:
                            val = str(v.get("value") or "")
                            odd = v.get("odd")
                            try:
                                odd_f = float(odd)
                            except Exception:
                                continue
                            mkt = None
                            if "over/under" in label or "goals over/under" in label:
                                if val == "Over 1.5":
                                    mkt = "Over 1.5"
                                elif val == "Over 2.5":
                                    mkt = "Over 2.5"
                            elif "both teams to score" in label or "btts" in label:
                                if val.lower() == "yes":
                                    mkt = "BTTS"
                            elif "home team total" in label or "home over" in label:
                                if val == "Over 1.5":
                                    mkt = "Home Over 1.5"
                            elif "away team total" in label or "away over" in label:
                                if val == "Over 1.5":
                                    mkt = "Away Over 1.5"
                            elif "match winner" in label or label == "1x2":
                                if val == "Home":
                                    mkt = "Home Win (1)"
                                elif val == "Away":
                                    mkt = "Away Win (2)"
                            if mkt:
                                odds_map.setdefault(_key, {})[mkt] = odd_f
                            if mkt and _fid:
                                odds_map.setdefault(("__id__", _fid), {})[mkt] = odd_f
            paging = payload.get("paging") or {}
            total = int(paging.get("total") or 1)
            current = int(paging.get("current") or page)
            if current >= total:
                break
            page += 1
        except Exception as e:
            return odds_map, f"API-Football odds error: {e}"
    return odds_map, None


# ---------- Helpers ----------
def _norm_team_key(name: str) -> str:
    dec = unicodedata.normalize("NFKD", name or "")
    ascii_only = "".join(ch for ch in dec if not unicodedata.combining(ch))
    cleaned = "".join(ch.lower() if ch.isalnum() or ch.isspace() else " " for ch in ascii_only)
    tokens = [t for t in cleaned.split() if t not in TEAM_STOPWORDS and len(t) > 1]
    if not tokens:
        tokens = [t for t in cleaned.split() if t not in TEAM_STOPWORDS]
    return " ".join(tokens) if tokens else " ".join(cleaned.split())


def _parse_lagos_dt(s: str) -> datetime:
    raw = str(s).strip()
    if raw.isdigit():
        ts = int(raw)
        if ts > 10_000_000_000:
            ts //= 1000
        return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(LOCAL_TZ)
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


def _lagos_window_name(dt: datetime) -> str:
    h = dt.hour
    if 0 <= h < 4:
        return "midnight"
    if 4 <= h < 12:
        return "early_morning" if h < 8 else "morning"
    if 12 <= h < 17:
        return "afternoon"
    if 17 <= h < 22:
        return "evening"
    return "late_night"


def _poisson_over_prob(exp: float, line: float) -> float:
    lam = max(exp, 0.2)
    kmax = int(math.floor(line))
    cdf = sum((math.exp(-lam) * (lam ** k)) / math.factorial(k) for k in range(kmax + 1))
    return round(max(0.0, min(1.0, 1.0 - cdf)), 4)


def _estimated_odd(mkt: str, prob: float, seed: int, floor: float, cap: float) -> float:
    if mkt in CAPPED_148_MARKETS:
        lo = CAPPED_148_MIN
        hi = min(CAPPED_148_MAX, cap, 1.48)
    else:
        lo = floor
        hi = cap
    if hi <= lo:
        return round(lo, 2)
    p = max(0.35, min(0.95, prob))
    pf = max(0.0, min(1.0, (0.85 - p) / 0.50))
    jit = ((abs(seed) % 100) / 100.0) * 0.35
    blend = max(0.0, min(1.0, 0.65 * pf + 0.35 * jit))
    return round(max(lo, min(hi, lo + blend * (hi - lo))), 2)


def _format_minute_badge(st: str, elapsed) -> str:
    st = (st or "").upper()
    if st in FINISHED_STATUS_CODES:
        return "FT" if st in ("FT", "AET", "PEN", "PENS", "FINAL") else st
    if st == "HT":
        return "HT"
    if st in LIVE_STATUS_CODES:
        return f"{elapsed}'" if elapsed is not None else "LIVE"
    if st in ("NS", "TBD", "SCHEDULED"):
        return "NS"
    return st or "Upcoming"


def _is_eligible(m: Dict, now: Optional[datetime] = None) -> bool:
    st = str(m.get("status_short") or "").upper()
    if st in LIVE_STATUS_CODES or st in FINISHED_STATUS_CODES:
        return False
    ref = now or datetime.now(LOCAL_TZ)
    raw = m.get("kickoff_lagos") or m.get("kickoff")
    if not raw:
        return False
    try:
        if _parse_lagos_dt(str(raw)) <= ref:
            return False
    except Exception:
        return False
    return True


def _has_active_or_pending_matches(matches: List[Dict], now_lagos: Optional[datetime] = None) -> bool:
    if not matches:
        return False
    ref = now_lagos or datetime.now(LOCAL_TZ)
    for m in matches:
        st = str(m.get("status_short") or "").upper()
        if st in LIVE_STATUS_CODES:
            return True
        if st in FINISHED_STATUS_CODES:
            continue
        raw = m.get("kickoff_lagos") or m.get("kickoff")
        if not raw:
            continue
        try:
            ko = _parse_lagos_dt(str(raw))
            if timedelta(hours=-3) <= (ref - ko) <= timedelta(hours=3):
                return True
        except Exception:
            continue
    return False


def _standings_lookup(standings, home_name: str, away_name: str):
    rows = []
    if isinstance(standings, dict):
        if isinstance(standings.get("standings"), list):
            rows = standings["standings"]
        elif isinstance(standings.get("table"), list):
            rows = standings["table"]
        elif isinstance(standings.get("league"), dict) and isinstance(standings["league"].get("standings"), list):
            rows = standings["league"]["standings"]
    elif isinstance(standings, list):
        rows = standings
    flat = []
    for r in rows:
        if isinstance(r, dict) and isinstance(r.get("standings"), list):
            flat.extend(r["standings"])
        elif isinstance(r, dict) and isinstance(r.get("table"), list):
            flat.extend(r["table"])
        else:
            flat.append(r)

    def find(name: str):
        nk = _norm_team_key(name)
        for r in flat:
            if not isinstance(r, dict):
                continue
            team = r.get("team") if isinstance(r.get("team"), dict) else {}
            tname = str(team.get("name") or r.get("team_name") or (r.get("team") if isinstance(r.get("team"), str) else "") or r.get("name") or "")
            if _norm_team_key(tname) == nk:
                return r
        for r in flat:
            if not isinstance(r, dict):
                continue
            team = r.get("team") if isinstance(r.get("team"), dict) else {}
            tname = str(team.get("name") or r.get("team_name") or (r.get("team") if isinstance(r.get("team"), str) else "") or r.get("name") or "")
            if nk and (nk in _norm_team_key(tname) or _norm_team_key(tname) in nk):
                return r
        return None

    return find(home_name), find(away_name)


def _team_stats(row) -> Optional[Dict]:
    if not isinstance(row, dict):
        return None
    all_s = row.get("all") or {}
    home = row.get("home") or {}
    away = row.get("away") or {}

    def get(d, *keys):
        for k in keys:
            if k in d and d[k] is not None:
                return d[k]
        return None

    played = int(get(all_s, "played", "matches_played", "games") or get(row, "played", "matches_played", "games", "mp") or 0)
    gf = int(get(all_s, "goals_for", "gf", "goals", "scored") or get(row, "goals_for", "gf", "scored") or 0)
    ga = int(get(all_s, "goals_against", "ga", "conceded") or get(row, "goals_against", "ga", "conceded") or 0)
    if isinstance(all_s.get("goals"), dict):
        gf = int(all_s["goals"].get("for") or gf)
        ga = int(all_s["goals"].get("against") or ga)
    h_played = int(get(home, "played", "matches_played") or 0) or played
    a_played = int(get(away, "played", "matches_played") or 0) or played
    h_gf = int(get(home, "goals_for", "gf") or 0)
    h_ga = int(get(home, "goals_against", "ga") or 0)
    if isinstance(home.get("goals"), dict):
        h_gf = int(home["goals"].get("for") or h_gf)
        h_ga = int(home["goals"].get("against") or h_ga)
    a_gf = int(get(away, "goals_for", "gf") or 0)
    a_ga = int(get(away, "goals_against", "ga") or 0)
    if isinstance(away.get("goals"), dict):
        a_gf = int(away["goals"].get("for") or a_gf)
        a_ga = int(away["goals"].get("against") or a_ga)
    return {
        "played": played, "gf": gf, "ga": ga,
        "h_played": h_played, "a_played": a_played,
        "h_gf": h_gf, "h_ga": h_ga, "a_gf": a_gf, "a_ga": a_ga,
    }


def evaluate_sportapi_match(raw: Dict, odds_map: Dict, seed_offset: int = 0) -> Optional[Dict]:
    league = raw.get("league") if isinstance(raw.get("league"), dict) else {}
    fixture = raw.get("fixture") if isinstance(raw.get("fixture"), dict) else {}
    teams = raw.get("teams") if isinstance(raw.get("teams"), dict) else {}
    goals = raw.get("goals") if isinstance(raw.get("goals"), dict) else {}
    score = raw.get("score") if isinstance(raw.get("score"), dict) else {}

    comp = str(league.get("name") or raw.get("league_name") or raw.get("competition") or "Football")
    country = str(league.get("country") or raw.get("country") or raw.get("country_name") or "International")
    home_name = str((teams.get("home") or {}).get("name") or raw.get("home_team") or raw.get("home") or "")
    away_name = str((teams.get("away") or {}).get("name") or raw.get("away_team") or raw.get("away") or "")
    if not home_name or not away_name:
        return None

    start_raw = str(fixture.get("date") or raw.get("datetime") or raw.get("date") or raw.get("start_time") or raw.get("kickoff") or "")
    if not start_raw:
        return None
    try:
        dt_lagos = _parse_lagos_dt(start_raw)
    except Exception:
        return None

    fid = str(
        fixture.get("id")
        or raw.get("fixture_id")
        or raw.get("id")
        or f"{comp}-{dt_lagos.strftime('%Y%m%d%H%M')}-{home_name}-{away_name}"
    )

    status_obj = fixture.get("status") if isinstance(fixture.get("status"), dict) else {}
    st_raw = str(status_obj.get("short") or raw.get("status_short") or raw.get("status") or "NS").upper()
    st_short = "NS" if st_raw == "SCHEDULED" else st_raw
    st_long = str(
        status_obj.get("long")
        or raw.get("status_long")
        or ("Match Finished" if st_short in FINISHED_STATUS_CODES else ("In Progress" if st_short in LIVE_STATUS_CODES else "Not Started"))
    )
    elapsed = status_obj.get("elapsed") if status_obj else (raw.get("minute") if raw.get("minute") is not None else raw.get("elapsed"))

    hg = _clean_goal_val(goals.get("home") if goals else (score.get("fulltime") or {}).get("home"))
    ag = _clean_goal_val(goals.get("away") if goals else (score.get("fulltime") or {}).get("away"))
    if hg is None:
        hg = _clean_goal_val(raw.get("home_score"))
    if ag is None:
        ag = _clean_goal_val(raw.get("away_score"))

    h_row, a_row = _standings_lookup(raw.get("_standings") or [], home_name, away_name)
    hs = _team_stats(h_row)
    as_ = _team_stats(a_row)
    seed = abs(hash(home_name)) * 7 + abs(hash(away_name)) * 13 + seed_offset

    if hs and as_ and hs["played"] >= 3 and as_["played"] >= 3:
        h_gpg = (hs["h_gf"] / hs["h_played"]) if (hs["h_played"] and hs["h_gf"]) else (hs["gf"] / hs["played"] if hs["played"] else 1.3)
        h_conc = (hs["h_ga"] / hs["h_played"]) if (hs["h_played"] and hs["h_ga"]) else (hs["ga"] / hs["played"] if hs["played"] else 1.1)
        a_gpg = (as_["a_gf"] / as_["a_played"]) if (as_["a_played"] and as_["a_gf"]) else (as["gf"] / as["played"] if as["played"] else 1.1)
        a_conc = (as_["a_ga"] / as_["a_played"]) if (as_["a_played"] and as_["a_ga"]) else (as["ga"] / as["played"] if as["played"] else 1.2)
        exp_home = round(max(0.6, min(3.2, (h_gpg + a_conc) / 2)), 2)
        exp_away = round(max(0.5, min(3.0, (a_gpg + h_conc) / 2)), 2)
        standings_note = f"Standings H {h_gpg:.2f} GF/GP vs A conc {a_conc:.2f} | A {a_gpg:.2f} GF/GP vs H conc {h_conc:.2f}"
    else:
        exp_home = 1.35
        exp_away = 1.15
        standings_note = "Standings missing - league average used"

    exp_total = round(exp_home + exp_away, 2)
    p_o15 = _poisson_over_prob(exp_total, 1.5)
    p_o25 = _poisson_over_prob(exp_total, 2.5)
    p_btts = round((1 - math.exp(-exp_home)) * (1 - math.exp(-exp_away)), 4)
    p_h_o15 = _poisson_over_prob(exp_home, 1.5)
    p_a_o15 = _poisson_over_prob(exp_away, 1.5)
    p_h_o05 = round(1 - math.exp(-exp_home), 4)
    p_a_o05 = round(1 - math.exp(-exp_away), 4)
    p_fh_o05 = round(min(0.94, _poisson_over_prob(exp_total * 0.45, 0.5)), 4)

    _okey = (_norm_team_key(home_name), _norm_team_key(away_name), str(dt_lagos.strftime("%Y-%m-%d")))
    real_odds = odds_map.get(_okey) or odds_map.get(("__id__", fid)) or {}
    qualified: Dict[str, Dict] = {}

    def add(mkt: str, prob: float, floor: float, cap: float, reason: str):
        if mkt in real_odds:
            odd = float(real_odds[mkt])
            src = "bookmaker"
        else:
            odd = _estimated_odd(mkt, prob, seed + len(mkt) * 7, floor, cap)
            src = "estimated"
        qualified[mkt] = {"confidence": prob, "odds": odd, "odds_source": src, "reason": reason}

    if p_o15 >= 0.55 and exp_total >= 1.80:
        add("Over 1.5", p_o15, 1.15, 1.35, f"{standings_note} | P(O1.5)={p_o15:.0%}")
    if p_o25 >= 0.40 and exp_total >= 2.20:
        add("Over 2.5", max(0.55, p_o25), 1.30, 1.48, f"{standings_note} | P(O2.5)={p_o25:.0%}")
    if p_btts >= 0.42 and exp_home >= 0.90 and exp_away >= 0.85:
        add("BTTS", max(0.56, p_btts), 1.30, 1.48, f"{standings_note} | P(BTTS)={p_btts:.0%}")
    if exp_home >= 1.20:
        add("Home Over 1.5", max(0.58, p_h_o15), 1.30, 1.48, f"Home exp {exp_home:.2f} | P={p_h_o15:.0%}")
    if exp_away >= 1.00:
        add("Away Over 1.5", max(0.56, p_a_o15), 1.30, 1.48, f"Away exp {exp_away:.2f} | P={p_a_o15:.0%}")
    if p_fh_o05 >= 0.55:
        add("First-Half Over 0.5", p_fh_o05, 1.15, 1.32, f"1H flow {exp_total * 0.45:.2f}")
    if p_h_o05 >= 0.60:
        add("Home Score Over 0.5", p_h_o05, 1.08, 1.22, f"Home exp {exp_home:.2f}")
    if p_a_o05 >= 0.58:
        add("Away Score Over 0.5", p_a_o05, 1.12, 1.28, f"Away exp {exp_away:.2f}")

    if exp_home >= exp_away:
        wp = min(0.85, max(0.45, 0.55 + (exp_home - exp_away) * 0.25))
        add("Home Win (1)", round(wp, 4), 1.30, 1.48, f"Home attack edge {exp_home:.2f} vs {exp_away:.2f}")
    else:
        ap = min(0.82, max(0.42, 0.50 + (exp_away - exp_home) * 0.25))
        add("Away Win (2)", round(ap, 4), 1.30, 1.48, f"Away attack edge {exp_away:.2f} vs {exp_home:.2f}")

    if not qualified:
        add("Over 1.5", 0.60, 1.15, 1.35, f"Baseline | {comp}")

    best_name = max(qualified, key=lambda k: qualified[k]["confidence"])
    best = qualified[best_name]
    return {
        "fixture_id": fid,
        "league_slug": str(league.get("id") or raw.get("league_id") or comp),
        "competition": comp,
        "league": comp,
        "country": country,
        "tier": 1,
        "kickoff": start_raw,
        "kickoff_lagos": dt_lagos.isoformat(),
        "lagos_hour": dt_lagos.hour,
        "lagos_window": _lagos_window_name(dt_lagos),
        "home": home_name,
        "away": away_name,
        "home_team": home_name,
        "away_team": away_name,
        "home_rank": (h_row or {}).get("rank") or (h_row or {}).get("position") if isinstance(h_row, dict) else None,
        "away_rank": (a_row or {}).get("rank") or (a_row or {}).get("position") if isinstance(a_row, dict) else None,
        "status": st_long,
        "status_short": st_short,
        "minute_badge": _format_minute_badge(st_short, elapsed),
        "elapsed": elapsed,
        "home_goals": hg,
        "away_goals": ag,
        "score": _format_score(hg, ag),
        "selected_market": best_name,
        "confidence": best["confidence"],
        "capability_score": round(best["confidence"], 4),
        "reason": best["reason"],
        "qualified_markets": qualified,
        "market_odds": {k: v["odds"] for k, v in qualified.items()},
    }


def _build_leg(m: Dict, mkt: str) -> Dict:
    q = m["qualified_markets"][mkt]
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
        "market": mkt,
        "odds": float(q["odds"]),
        "odds_source": str(q.get("odds_source") or "estimated"),
        "confidence": float(q["confidence"]),
        "status": m["status"],
        "status_short": m["status_short"],
        "minute_badge": m.get("minute_badge") or _format_minute_badge(m["status_short"], m.get("elapsed")),
        "elapsed": m.get("elapsed"),
        "home_goals": hg,
        "away_goals": ag,
        "score": _format_score(hg, ag),
    }


def _build_target_card(
    title: str,
    target_label: str,
    min_odds: float,
    min_legs: int,
    max_legs: int,
    candidates: List[Dict],
    market_order: List[str],
    used_fids: Set[str],
    strict_unique: bool = True,
    require_target: bool = True,
) -> Optional[Dict]:
    legs: List[Dict] = []
    running = 1.0
    picked_local: Set[str] = set()

    for m in candidates:
        if running >= min_odds and len(legs) >= min_legs:
            break
        fid = str(m.get("fixture_id") or "")
        if not fid or fid in picked_local:
            continue
        if strict_unique and fid in used_fids:
            continue
        q = m.get("qualified_markets") or {}
        chosen = None
        for mk in market_order:
            if mk in q:
                chosen = mk
                break
        if not chosen:
            continue
        legs.append(_build_leg(m, chosen))
        picked_local.add(fid)
        running *= float(q[chosen]["odds"])
        if len(legs) >= max_legs:
            break

    reached_target = (running >= min_odds and len(legs) >= min_legs)
    if reached_target or (not require_target and len(legs) >= min_legs):
        if strict_unique:
            used_fids.update(picked_local)
        return {
            "market": title,
            "target": target_label,
            "total_odds": round(running, 2),
            "legs": legs,
        }
    return None


def _build_cards_from_matches(evaluated: List[Dict], now: Optional[datetime] = None) -> List[Dict]:
    """Builds exact cards expected by index.html: 2.50 rollover, 12.00+ / 30.00+ mix cards, and 12.00+ individual market cards."""
    ref = now or datetime.now(LOCAL_TZ)
    pool = [m for m in evaluated if _is_eligible(m, ref)]
    pool.sort(key=lambda x: x["capability_score"], reverse=True)

    used_fids: Set[str] = set()
    cards: List[Dict] = []

    morning_pool = [m for m in pool if int(m.get("lagos_hour", 12)) < 15] or pool
    evening_pool = [m for m in pool if int(m.get("lagos_hour", 12)) >= 15] or pool

    roll_specs = [
        ("2.50 rollover - Morning card 1", morning_pool, ["Over 1.5", "BTTS", "Over 2.5", "Home Score Over 0.5", "Away Score Over 0.5"]),
        ("2.50 rollover - Morning card 2", list(reversed(morning_pool)), ["BTTS", "Over 1.5", "Over 2.5", "First-Half Over 0.5"]),
        ("2.50 rollover - Evening card 1", evening_pool, ["Over 1.5", "BTTS", "Over 2.5", "Home Score Over 0.5", "Away Score Over 0.5"]),
        ("2.50 rollover - Evening card 2", list(reversed(evening_pool)), ["BTTS", "Over 1.5", "Over 2.5", "First-Half Over 0.5"]),
    ]
    for title, c_pool, m_order in roll_specs:
        c = _build_target_card(title, "2.50+", 2.50, 2, 5, c_pool, m_order, used_fids, strict_unique=True, require_target=True)
        if c:
            cards.append(c)

    mix_specs = [
        ("Early Morning Accumulator", "12.00+", 12.00, 4, 14, [m for m in pool if m.get("lagos_window") == "early_morning"] or pool, MIX_ALLOWED_MARKETS),
        ("Morning Accumulator", "12.00+", 12.00, 4, 14, [m for m in pool if m.get("lagos_window") == "morning"] or pool, MIX_ALLOWED_MARKETS),
        ("Midnight Accumulator", "12.00+", 12.00, 4, 14, [m for m in pool if m.get("lagos_window") in ("midnight", "late_night")] or pool, MIX_ALLOWED_MARKETS),
        ("Mega Mix Accumulator (12.00+)", "12.00+", 12.00, 5, 16, pool, MIX_ALLOWED_MARKETS),
        ("Mega Mix Accumulator (30.00+)", "30.00+", 30.00, 6, 18, pool, MIX_ALLOWED_MARKETS),
    ]
    for title, t_label, min_o, min_l, max_l, c_pool, m_order in mix_specs:
        c = _build_target_card(title, t_label, min_o, min_l, max_l, c_pool, m_order, used_fids, strict_unique=True, require_target=False)
        if c:
            cards.append(c)

    for mkt in ALL_APPROVED_MARKETS:
        mkt_matches = [m for m in pool if mkt in (m.get("qualified_markets") or {})]
        if len(mkt_matches) >= 3:
            c = _build_target_card(mkt, "12.00+", 12.00, 4, 16, mkt_matches, [mkt], used_fids, strict_unique=False, require_target=False)
            if c:
                cards.append(c)

    return cards


def _build_payload_for_date(date_str: str, raw_fixtures: List[Dict], odds_map: Dict, api_err: Optional[str], budget: Dict) -> Dict:
    seen: Set[str] = set()
    evaluated: List[Dict] = []
    for idx, raw in enumerate(raw_fixtures):
        ev = evaluate_sportapi_match(raw, odds_map, seed_offset=idx)
        if not ev:
            continue
        if not str(ev["kickoff_lagos"]).startswith(date_str):
            continue
        fid = str(ev["fixture_id"])
        if fid in seen:
            continue
        seen.add(fid)
        evaluated.append(ev)
    evaluated.sort(key=lambda x: x["capability_score"], reverse=True)
    cards = _build_cards_from_matches(evaluated, datetime.now(LOCAL_TZ))
    return {
        "date": date_str,
        "timezone": "Africa/Lagos",
        "source": "SportAPI Fixtures + Standings + Live Scores + API-Football Odds Only",
        "all_fixtures_on_date_count": len(raw_fixtures),
        "raw_fixtures_count": len(evaluated),
        "api_error": api_err,
        "daily_budget": budget,
        "cards": cards,
        "matches": evaluated,
        "standings": {},
    }


def run_daily_cron(force_refresh: bool = False) -> Dict:
    today = local_today()
    budget = sb_get_budget(today)
    existing = sb_get_snapshot(today)
    if not force_refresh and existing and (existing.get("matches") or []):
        return {"today": today, "cached": True, "calls_made_now": 0, "daily_budget": budget, "errors": []}
    if not force_refresh and int(budget.get("fixture_calls_used", 0)) >= MAX_TOTAL_SPORTAPI_CALLS_PER_DAY:
        return {"today": today, "cached": True, "calls_made_now": 0, "daily_budget": budget, "errors": ["Daily SportAPI budget already used."]}
    _calls_before = int(budget.get("fixture_calls_used", 0)) + int(budget.get("live_score_calls_used", 0))
    raw, errors, _ = _sportapi_fetch_all_for_date(today, budget)
    odds_map, odds_err = _apifootball_get_odds_for_date(today, budget)
    if odds_err:
        errors.append(odds_err)
    sb_save_budget(budget)
    payload = _build_payload_for_date(
        date_str=today,
        raw_fixtures=raw,
        odds_map=odds_map,
        api_err="; ".join(errors) if errors else None,
        budget=dict(budget),
    )
    sb_err = sb_upsert_snapshot(today, payload)
    if sb_err:
        errors.append(f"Snapshot save error: {sb_err}")
    _calls_now = (int(budget.get("fixture_calls_used", 0)) + int(budget.get("live_score_calls_used", 0))) - _calls_before
    return {"today": today, "cached": False, "calls_made_now": _calls_now, "daily_budget": budget, "errors": list(dict.fromkeys(errors))}


# ---------- Live scores: SportAPI GET /fixtures/date/{date_str} (5-min window + smart gating) ----------
def _apply_live_scores_to_snapshot(date_str: str, snap: Dict, budget: Dict, force: bool = False):
    cm, cc = _sanitize_snapshot_matches(snap.get("matches") or [], snap.get("cards") or [])
    matches = cm
    cards = cc
    last = str(budget.get("last_live_sync_at") or "")
    elapsed = LIVE_SCORE_INTERVAL_SEC + 1
    if last:
        try:
            dt_last = datetime.fromisoformat(last.replace("Z", "+00:00"))
            if dt_last.tzinfo is None:
                dt_last = dt_last.replace(tzinfo=timezone.utc)
            elapsed = max(0.0, time.time() - dt_last.timestamp())
        except Exception:
            elapsed = LIVE_SCORE_INTERVAL_SEC + 1

    live_used = int(budget.get("live_score_calls_used") or 0)
    remaining = max(0, MAX_LIVE_SCORE_CALLS_PER_DAY - live_used)
    has_active = _has_active_or_pending_matches(matches, datetime.now(LOCAL_TZ))

    if not matches or not SPORTAPI_KEY or remaining <= 0 or (not has_active and not force) or (elapsed < LIVE_SCORE_INTERVAL_SEC and not force):
        out = dict(snap)
        out["matches"] = matches
        out["cards"] = cards
        return out, False, 0, None

    live_rows, err = _sportapi_get(f"fixtures/date/{date_str}")
    budget["live_score_calls_used"] = live_used + 1
    budget["last_live_sync_at"] = datetime.now(timezone.utc).isoformat()
    sb_save_budget(budget)

    if err:
        out = dict(snap)
        out["matches"] = matches
        out["cards"] = cards
        return out, False, 1, err

    live_entries = []
    for item in (live_rows if isinstance(live_rows, list) else []):
        teams = item.get("teams") if isinstance(item.get("teams"), dict) else {}
        goals = item.get("goals") if isinstance(item.get("goals"), dict) else {}
        fixture = item.get("fixture") if isinstance(item.get("fixture"), dict) else {}
        status = fixture.get("status") if isinstance(fixture.get("status"), dict) else {}
        h_name = str((teams.get("home") or {}).get("name") or item.get("home_team") or item.get("home") or "")
        a_name = str((teams.get("away") or {}).get("name") or item.get("away_team") or item.get("away") or "")
        hn = _norm_team_key(h_name)
        an = _norm_team_key(a_name)
        if not hn or not an:
            continue
        st_raw = str(status.get("short") or item.get("status_short") or item.get("status") or "NS").upper()
        st = "NS" if st_raw == "SCHEDULED" else st_raw
        el = status.get("elapsed") if status else (item.get("minute") if item.get("minute") is not None else item.get("elapsed"))
        hg = _clean_goal_val(goals.get("home") if goals else item.get("home_score"))
        ag = _clean_goal_val(goals.get("away") if goals else item.get("away_score"))
        live_entries.append({
            "fid": str(fixture.get("id") or item.get("fixture_id") or item.get("id") or ""),
            "h_norm": hn,
            "a_norm": an,
            "h_tokens": set(hn.split()),
            "a_tokens": set(an.split()),
            "data": {
                "status_short": st,
                "status": str(status.get("long") or ("Match Finished" if st in FINISHED_STATUS_CODES else ("In Progress" if st in LIVE_STATUS_CODES else "Not Started"))),
                "elapsed": el,
                "minute_badge": _format_minute_badge(st, el),
                "home_goals": hg,
                "away_goals": ag,
                "score": _format_score(hg, ag),
            },
        })

    def match_live(fid: str, h: str, a: str):
        if fid:
            for e in live_entries:
                if e["fid"] and e["fid"] == fid:
                    return e["data"]
        hn = _norm_team_key(h)
        an = _norm_team_key(a)
        for e in live_entries:
            if e["h_norm"] == hn and e["a_norm"] == an:
                return e["data"]
        best = None
        bs = 0
        ht = set(hn.split())
        at = set(an.split())
        for e in live_entries:
            ho = (hn in e["h_norm"] or e["h_norm"] in hn) or (len(ht & e["h_tokens"]) >= min(2, len(ht), len(e["h_tokens"])))
            ao = (an in e["a_norm"] or e["a_norm"] in an) or (len(at & e["a_tokens"]) >= min(2, len(at), len(e["a_tokens"])))
            if ho and ao:
                s = len(ht & e["h_tokens"]) + len(at & e["a_tokens"])
                if s > bs:
                    bs = s
                    best = e["data"]
        return best

    updated = False
    for m in matches:
        upd = match_live(str(m.get("fixture_id") or ""), str(m.get("home") or ""), str(m.get("away") or ""))
        if upd:
            m.update(upd)
            updated = True
    for c in cards:
        for leg in c.get("legs") or []:
            upd = match_live(str(leg.get("fixture_id") or ""), str(leg.get("home") or ""), str(leg.get("away") or ""))
            if upd:
                leg.update(upd)

    new = dict(snap)
    new["matches"] = matches
    new["cards"] = cards
    if updated:
        sb_upsert_snapshot(date_str, new)
    return new, updated, 1, None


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
    cands = [
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "index.html"),
        os.path.join(os.getcwd(), "index.html"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"),
    ]
    for p in cands:
        if os.path.isfile(p):
            return p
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
                "provider": "SportAPI (Fixtures + Standings + Live) + API-Football (Odds Only)",
                "sportapi_base_url": SPORTAPI_BASE_URL,
                "timezone": "Africa/Lagos",
                "max_daily_sportapi_calls": MAX_TOTAL_SPORTAPI_CALLS_PER_DAY,
                "remaining_sportapi_budget": _remaining_sportapi_budget(b),
                "live_score_interval_sec": LIVE_SCORE_INTERVAL_SEC,
                "standings_cache_ttl_sec": STANDINGS_CACHE_TTL_SEC,
                "max_daily_live_score_calls": MAX_LIVE_SCORE_CALLS_PER_DAY,
                "remaining_live_score_budget": _remaining_live_score_budget(b),
                "history_retention_days": HISTORY_RETENTION_DAYS,
                "daily_budget": b,
                "supabase_configured": _supabase_enabled(),
                "sportapi_key_configured": bool(SPORTAPI_KEY),
                "api_football_key_configured": bool(API_FOOTBALL_KEY),
                "root_index_found": _locate_root_index_html() is not None,
            }, default=str),
        }

    if path == "/api/cron":
        try:
            force = str(query.get("force", "")).lower() in ("1", "true", "yes")
            summary = run_daily_cron(force_refresh=force)
            snap = sb_get_snapshot(local_today()) or {}
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({
                    "ok": True,
                    "status": "ok",
                    "cron": "/api/cron",
                    "provider": "SportAPI + API-Football Odds Only",
                    "timezone": "Africa/Lagos",
                    "cached": summary.get("cached", False),
                    "calls_made_now": summary.get("calls_made_now", 0),
                    "daily_budget": summary.get("daily_budget"),
                    "errors": summary.get("errors", []),
                    "today_matches_count": len(snap.get("matches", [])),
                    "today_cards_count": len(snap.get("cards", [])),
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
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(_read_only_day_payload(date_str), default=str)}

    if path == "/api/history":
        dates = sb_list_history_dates(HISTORY_RETENTION_DAYS)
        date_str = query.get("date") or (dates[0] if dates else local_today())
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        snap = sb_get_snapshot(date_str) or {}
        cm, cc = _sanitize_snapshot_matches(snap.get("matches") or [], snap.get("cards") or [])
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({
                "date": date_str,
                "dates": dates,
                "retention_days": HISTORY_RETENTION_DAYS,
                "cards": cc,
                "matches": cm,
                "source": "supabase - no API call",
            }, default=str),
        }

    if path == "/api/scores":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        force_live = str(query.get("force", "")).lower() in ("1", "true", "yes")
        budget = sb_get_budget(local_today())
        snap = sb_get_snapshot(date_str) or {"matches": [], "cards": []}
        updated_snap, did_poll, _, live_err = _apply_live_scores_to_snapshot(date_str, snap, budget, force=force_live)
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
                "max_daily_sportapi_calls": MAX_TOTAL_SPORTAPI_CALLS_PER_DAY,
                "daily_budget": budget,
                "error": live_err,
            }, default=str),
        }

    if path == "/api/picks":
        date_str = query.get("date") or local_today()
        limit = int(query.get("limit", 8))
        dataset = _read_only_day_payload(date_str)
        picks = dataset.get("matches", [])[:limit]
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"timezone": "Africa/Lagos", "date": date_str, "count": len(picks), "picks": picks}, default=str)}

    if path.startswith("/api/picks/window/"):
        wn = path.split("/api/picks/window/", 1)[1].strip("/")
        valid = {"midnight", "early_morning", "morning", "afternoon", "evening", "late_night"}
        if wn not in valid:
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"error": f"Invalid window '{wn}'"}, default=str)}
        date_str = query.get("date") or local_today()
        limit = int(query.get("limit", 6))
        dataset = _read_only_day_payload(date_str)
        wp = [p for p in dataset.get("matches", []) if p.get("lagos_window") == wn][:limit]
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"timezone": "Africa/Lagos", "window": wn, "date": date_str, "count": len(wp), "picks": wp}, default=str)}

    if path == "/":
        hp = _locate_root_index_html()
        if hp:
            with open(hp, encoding="utf-8") as f:
                return {"statusCode": 200, "headers": {"Content-Type": "text/html; charset=utf-8"}, "body": f.read()}
        return {"statusCode": 500, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"error": "index.html could not be loaded"}, default=str)}

    return {"statusCode": 404, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"error": "Not found", "path": path}, default=str)}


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
