import json
import math
import os
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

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
STANDINGS_SEASON = 2024
FIXTURES_SEASON = 2026
FIXTURES_FALLBACK_SEASONS = (2025, 2024)
STANDINGS_PAUSE_SECONDS = 0.25
CACHE_TTL_SECONDS = 1800
REQUEST_TIMEOUT = 15
KEEP_DAYS = 10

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

# Tuple format: (key, api_football_id, name, country, tier, top_cut, allow_top2_win)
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
    if c[0] not in EXCLUDED_COMPETITION_KEYS
]

_CACHE: Dict[str, Tuple[float, object]] = {}


def local_today() -> str:
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d")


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


def sb_upsert_snapshot(date_str: str, payload: Dict) -> None:
    _cache_set(f"snapshot:{date_str}", payload)
    if not _supabase_enabled():
        return
    row = {
        "snapshot_date": date_str,
        "timezone": payload.get("timezone", "Africa/Lagos"),
        "source": "Supabase + Option 2 Tiered Engine",
        "cards": payload.get("cards", []),
        "matches": payload.get("matches", []),
        "standings": payload.get("standings", {}),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    _sb_request("POST", "goalzone_daily_snapshots", query="on_conflict=snapshot_date", data=row, service=True)

    standings_dict = payload.get("standings", {})
    if isinstance(standings_dict, dict) and standings_dict:
        st_rows = [
            {
                "snapshot_date": date_str,
                "league_name": lg_name,
                "rows": lg_rows,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            for lg_name, lg_rows in standings_dict.items()
        ]
        _sb_request(
            "POST",
            "goalzone_standings",
            query="on_conflict=snapshot_date,league_name",
            data=st_rows,
            service=True,
        )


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
        _cache_set(f"snapshot:{date_str}", snap)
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


def api_get(endpoint: str, params: Dict[str, object]) -> Dict:
    if not API_FOOTBALL_KEY:
        raise RuntimeError("API_FOOTBALL_KEY environment variable is not set.")
    headers = {"x-apisports-key": API_FOOTBALL_KEY}
    resp = requests.get(
        f"{API_BASE_URL}/{endpoint.lstrip('/')}",
        headers=headers,
        params=params,
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json()


def fetch_standings_map(league_id: int, season: int = STANDINGS_SEASON) -> Dict[int, Dict]:
    cache_key = f"standings:{league_id}:{season}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached  # type: ignore

    time.sleep(STANDINGS_PAUSE_SECONDS)
    data = api_get("standings", {"league": league_id, "season": season})
    table_map: Dict[int, Dict] = {}

    for item in data.get("response", []):
        league_obj = item.get("league", {})
        standings_groups = league_obj.get("standings", [])
        if not standings_groups:
            continue
        for row in standings_groups[0]:
            team = row.get("team", {})
            tid = team.get("id")
            if tid is None:
                continue
            played = max(int(row.get("all", {}).get("played", 0) or 0), 1)
            gf = int(row.get("all", {}).get("goals", {}).get("for", 0) or 0)
            ga = int(row.get("all", {}).get("goals", {}).get("against", 0) or 0)
            wins = int(row.get("all", {}).get("win", 0) or 0)
            table_map[int(tid)] = {
                "rank": int(row.get("rank", 999) or 999),
                "team": team.get("name", ""),
                "played": played,
                "wins": wins,
                "win_rate": round(wins / played, 3),
                "gf": gf,
                "ga": ga,
                "gd": int(row.get("goalsDiff", gf - ga) or (gf - ga)),
                "avg_gf": round(gf / played, 2),
                "avg_ga": round(ga / played, 2),
                "avg_total_goals": round((gf + ga) / played, 2),
                "points": int(row.get("points", 0) or 0),
            }

    _cache_set(cache_key, table_map)
    return table_map


def fetch_fixtures_for_date(league_id: int, date_str: str, season: int = FIXTURES_SEASON) -> List[Dict]:
    cache_key = f"fixtures:{league_id}:{season}:{date_str}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached  # type: ignore

    data = api_get("fixtures", {
        "league": league_id,
        "season": season,
        "date": date_str,
        "timezone": "Africa/Lagos",
    })
    fixtures = data.get("response", [])
    _cache_set(cache_key, fixtures)
    return fixtures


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


def _implied_odd(prob: float, floor_odd: float = 1.15, cap_odd: float = 3.50) -> float:
    if prob <= 0.05:
        return cap_odd
    raw = 0.94 / prob
    return round(max(floor_odd, min(cap_odd, raw)), 2)


def evaluate_fixture_all_markets(
    comp: Tuple[str, int, str, str, int, int, bool],
    fixture: Dict,
    standings_map: Dict[int, Dict],
) -> Tuple[Optional[Dict], bool]:
    _, league_id, comp_name, country, tier, top_cut, allow_top2_win = comp

    teams = fixture.get("teams", {})
    home_team = teams.get("home", {})
    away_team = teams.get("away", {})
    home_id = home_team.get("id")
    away_id = away_team.get("id")
    if home_id is None or away_id is None:
        return None, False

    home_stats = standings_map.get(int(home_id))
    away_stats = standings_map.get(int(away_id))

    home_rank = home_stats["rank"] if home_stats else None
    away_rank = away_stats["rank"] if away_stats else None

    in_cut = False
    if home_rank is not None and home_rank <= top_cut:
        in_cut = True
    if away_rank is not None and away_rank <= top_cut:
        in_cut = True
    if standings_map and not in_cut:
        return None, False

    h_gf = home_stats["avg_gf"] if home_stats else 1.45
    h_ga = home_stats["avg_ga"] if home_stats else 1.15
    a_gf = away_stats["avg_gf"] if away_stats else 1.30
    a_ga = away_stats["avg_ga"] if away_stats else 1.25

    exp_home_goals = max(0.35, (h_gf + a_ga) / 2.0)
    exp_away_goals = max(0.30, (a_gf + h_ga) / 2.0)
    exp_total_goals = exp_home_goals + exp_away_goals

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
    p_fh_o05 = round(min(0.92, _poisson_over_prob(exp_total_goals * 0.44, 0.5)), 4)

    qualified_markets: Dict[str, Dict] = {}

    if p_over_15 >= 0.70 and exp_total_goals >= 2.15:
        qualified_markets["Over 1.5"] = {
            "confidence": p_over_15,
            "odds": _implied_odd(p_over_15, 1.18, 1.90),
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O1.5)={p_over_15:.0%}",
        }
    if p_over_25 >= 0.55 and exp_total_goals >= 2.70:
        qualified_markets["Over 2.5"] = {
            "confidence": p_over_25,
            "odds": _implied_odd(p_over_25, 1.40, 2.80),
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O2.5)={p_over_25:.0%}",
        }
    if p_btts >= 0.55 and exp_home_goals >= 1.10 and exp_away_goals >= 1.00:
        qualified_markets["BTTS"] = {
            "confidence": p_btts,
            "odds": _implied_odd(p_btts, 1.38, 2.65),
            "reason": f"Exp H/A {exp_home_goals:.2f}/{exp_away_goals:.2f} | P(BTTS)={p_btts:.0%}",
        }
    if exp_home_goals >= 1.70:
        qualified_markets["Home Over 1.5"] = {
            "confidence": max(0.60, p_h_o15),
            "odds": _implied_odd(max(0.60, p_h_o15), 1.35, 2.60),
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(HO1.5)={p_h_o15:.0%}",
        }
    if exp_away_goals >= 1.60:
        qualified_markets["Away Over 1.5"] = {
            "confidence": max(0.58, p_a_o15),
            "odds": _implied_odd(max(0.58, p_a_o15), 1.45, 2.90),
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(AO1.5)={p_a_o15:.0%}",
        }
    if p_fh_o05 >= 0.65:
        qualified_markets["First-Half Over 0.5"] = {
            "confidence": p_fh_o05,
            "odds": _implied_odd(p_fh_o05, 1.22, 2.10),
            "reason": f"1H expected flow {exp_total_goals * 0.44:.2f} | P(1H O0.5)={p_fh_o05:.0%}",
        }
    if p_h_o05 >= 0.75:
        qualified_markets["Home Score Over 0.5"] = {
            "confidence": p_h_o05,
            "odds": _implied_odd(p_h_o05, 1.15, 1.85),
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(H O0.5)={p_h_o05:.0%}",
        }
    if p_a_o05 >= 0.72:
        qualified_markets["Away Score Over 0.5"] = {
            "confidence": p_a_o05,
            "odds": _implied_odd(p_a_o05, 1.18, 2.05),
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(A O0.5)={p_a_o05:.0%}",
        }

    if allow_top2_win:
        if home_rank in (1, 2) and home_stats and home_stats["win_rate"] >= 0.55:
            win_edge = round(min(0.92, home_stats["win_rate"] + 0.12), 4)
            qualified_markets["Home Win (1)"] = {
                "confidence": win_edge,
                "odds": _implied_odd(win_edge, 1.25, 2.35),
                "reason": f"Home ranked #{home_rank} (W-rate {home_stats['win_rate']:.0%}, GD {home_stats['gd']:+d})",
            }
        if away_rank in (1, 2) and away_stats and away_stats["win_rate"] >= 0.55:
            win_edge = round(min(0.90, away_stats["win_rate"] + 0.08), 4)
            qualified_markets["Away Win (2)"] = {
                "confidence": win_edge,
                "odds": _implied_odd(win_edge, 1.35, 2.65),
                "reason": f"Away ranked #{away_rank} (W-rate {away_stats['win_rate']:.0%}, GD {away_stats['gd']:+d})",
            }

    if not qualified_markets:
        return None, True

    mix_candidates = {
        k: v for k, v in qualified_markets.items() if k not in MIX_EXCLUDED_MARKETS
    } or qualified_markets

    best_mkt_name, best_mkt_info = max(
        mix_candidates.items(),
        key=lambda kv: kv[1]["confidence"],
    )

    kickoff_str = fixture.get("fixture", {}).get("date", "")
    dt_lagos = _parse_lagos_dt(kickoff_str) if kickoff_str else datetime.now(LOCAL_TZ)
    fix_meta = fixture.get("fixture", {})
    goals_obj = fixture.get("goals", {})
    status_obj = fix_meta.get("status", {})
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
        "home_rank": home_rank,
        "away_rank": away_rank,
        "status": status_obj.get("short") or "Upcoming",
        "status_short": status_obj.get("short") or "",
        "elapsed": status_obj.get("elapsed"),
        "home_goals": goals_obj.get("home"),
        "away_goals": goals_obj.get("away"),
        "selected_market": best_mkt_name,
        "confidence": best_mkt_info["confidence"],
        "capability_score": round(best_mkt_info["confidence"] + tier_bonus, 4),
        "reason": best_mkt_info["reason"],
        "qualified_markets": qualified_markets,
        "market_odds": {mkt: info["odds"] for mkt, info in qualified_markets.items()},
    }, True


def _collect_day_dataset(date_str: str, allow_refresh: bool = True) -> Dict:
    existing_snap = sb_get_snapshot(date_str)
    if existing_snap and (not allow_refresh or not API_FOOTBALL_KEY):
        return existing_snap

    evaluated_matches: List[Dict] = []
    standings_by_league: Dict[str, List[Dict]] = {}
    raw_fixtures_count = 0
    after_top_cut_count = 0
    seasons_to_try = [FIXTURES_SEASON] + [s for s in FIXTURES_FALLBACK_SEASONS if s != FIXTURES_SEASON]
    fixture_season_used = FIXTURES_SEASON

    for season_candidate in seasons_to_try:
        candidate_matches: List[Dict] = []
        candidate_standings: Dict[str, List[Dict]] = {}
        candidate_raw_count = 0
        candidate_top_cut_count = 0

        for comp in sorted(ACTIVE_COMPETITIONS, key=lambda x: x[4]):
            _, league_id, comp_name, _, _, _, _ = comp
            try:
                standings_map = fetch_standings_map(league_id, STANDINGS_SEASON)
                fixtures = fetch_fixtures_for_date(league_id, date_str, season_candidate)
            except Exception:
                continue

            if standings_map and comp_name not in candidate_standings:
                sorted_rows = sorted(standings_map.values(), key=lambda r: r.get("rank", 999))
                candidate_standings[comp_name] = [
                    {
                        "position": r.get("rank", "-"),
                        "team": r.get("team", "Team"),
                        "played": r.get("played", "-"),
                        "points": r.get("points", "-"),
                    }
                    for r in sorted_rows[:5]
                ]

            candidate_raw_count += len(fixtures)
            for fix in fixtures:
                ev, passed_cut = evaluate_fixture_all_markets(comp, fix, standings_map)
                if passed_cut:
                    candidate_top_cut_count += 1
                if ev:
                    candidate_matches.append(ev)

        raw_fixtures_count = candidate_raw_count
        after_top_cut_count = candidate_top_cut_count
        evaluated_matches = candidate_matches
        standings_by_league = candidate_standings
        fixture_season_used = season_candidate

        if candidate_raw_count > 0:
            break

    evaluated_matches.sort(key=lambda item: item["capability_score"], reverse=True)

    cards: List[Dict] = []

    for mkt_name in ALL_APPROVED_MARKETS:
        legs: List[Dict] = []
        seen_fixtures = set()
        for m in evaluated_matches:
            if mkt_name not in m["qualified_markets"]:
                continue
            fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
            if fid in seen_fixtures:
                continue
            seen_fixtures.add(fid)
            mkt_detail = m["qualified_markets"][mkt_name]
            legs.append({
                "fixture_id": m.get("fixture_id"),
                "home": m["home"],
                "away": m["away"],
                "home_rank": m["home_rank"],
                "away_rank": m["away_rank"],
                "country": m["country"],
                "league": m["league"],
                "kickoff": m["kickoff_lagos"],
                "market": mkt_name,
                "odds": mkt_detail["odds"],
                "confidence": mkt_detail["confidence"],
                "status": m["status"],
                "status_short": m["status_short"],
                "elapsed": m["elapsed"],
                "home_goals": m["home_goals"],
                "away_goals": m["away_goals"],
            })
            if len(legs) >= 5:
                break

        total_odds = round(math.prod(float(l["odds"]) for l in legs), 2) if legs else None
        cards.append({
            "market": mkt_name,
            "target": "12.00+",
            "total_odds": total_odds,
            "legs": legs,
        })

    for session in ("Morning", "Evening"):
        for slot in ("1", "2"):
            rollover_legs: List[Dict] = []
            seen_roll = set()
            for m in evaluated_matches:
                dt_l = _parse_lagos_dt(m["kickoff_lagos"])
                if session == "Morning" and dt_l.hour >= 14:
                    continue
                if session == "Evening" and dt_l.hour < 14:
                    continue

                eligible_roll_mkts = [
                    rm for rm in ROLLOVER_250_MARKETS
                    if rm in m["qualified_markets"]
                ]
                if not eligible_roll_mkts:
                    continue
                chosen_rm = eligible_roll_mkts[0] if slot == "1" else eligible_roll_mkts[-1]
                fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
                if fid in seen_roll:
                    continue
                seen_roll.add(fid)
                rm_info = m["qualified_markets"][chosen_rm]
                rollover_legs.append({
                    "fixture_id": m.get("fixture_id"),
                    "home": m["home"],
                    "away": m["away"],
                    "home_rank": m["home_rank"],
                    "away_rank": m["away_rank"],
                    "country": m["country"],
                    "league": m["league"],
                    "kickoff": m["kickoff_lagos"],
                    "market": chosen_rm,
                    "odds": rm_info["odds"],
                    "confidence": rm_info["confidence"],
                    "status": m["status"],
                    "status_short": m["status_short"],
                    "elapsed": m["elapsed"],
                    "home_goals": m["home_goals"],
                    "away_goals": m["away_goals"],
                })
                if len(rollover_legs) >= 2:
                    break

            roll_odds = round(math.prod(float(l["odds"]) for l in rollover_legs), 2) if rollover_legs else None
            cards.append({
                "market": f"2.50 rollover - {session} card {slot}",
                "target": "2.50+",
                "total_odds": roll_odds,
                "legs": rollover_legs,
            })

    for idx, card_label in enumerate(MIX_CARD_LABELS):
        mix_legs: List[Dict] = []
        seen_mix = set()
        max_legs = 6 if idx >= 3 else 4

        for m in evaluated_matches:
            dt_l = _parse_lagos_dt(m["kickoff_lagos"])
            if not _in_card_window(dt_l, card_label):
                continue

            eligible_mix = {
                k: v for k, v in m["qualified_markets"].items()
                if k not in MIX_EXCLUDED_MARKETS
            }
            if not eligible_mix:
                continue

            fid = m.get("fixture_id") or f"{m['home']}-{m['away']}"
            if fid in seen_mix:
                continue
            seen_mix.add(fid)

            chosen_mkt, mkt_info = max(eligible_mix.items(), key=lambda kv: kv[1]["confidence"])
            mix_legs.append({
                "fixture_id": m.get("fixture_id"),
                "home": m["home"],
                "away": m["away"],
                "home_rank": m["home_rank"],
                "away_rank": m["away_rank"],
                "country": m["country"],
                "league": m["league"],
                "kickoff": m["kickoff_lagos"],
                "market": chosen_mkt,
                "odds": mkt_info["odds"],
                "confidence": mkt_info["confidence"],
                "status": m["status"],
                "status_short": m["status_short"],
                "elapsed": m["elapsed"],
                "home_goals": m["home_goals"],
                "away_goals": m["away_goals"],
            })
            if len(mix_legs) >= max_legs:
                break

        mix_odds = round(math.prod(float(l["odds"]) for l in mix_legs), 2) if mix_legs else None
        cards.append({
            "market": card_label,
            "target": "30.00+" if "30.00+" in card_label else "12.00+",
            "total_odds": mix_odds,
            "legs": mix_legs,
        })

    payload = {
        "date": date_str,
        "timezone": "Africa/Lagos",
        "source": "Supabase + Option 2 Tiered Engine",
        "fixture_season_used": fixture_season_used,
        "raw_fixtures_count": raw_fixtures_count,
        "after_top_cut_count": after_top_cut_count,
        "cards": cards,
        "matches": evaluated_matches,
        "standings": standings_by_league,
    }
    sb_upsert_snapshot(date_str, payload)
    return payload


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
                "keep_days": KEEP_DAYS,
                "supabase_configured": _supabase_enabled(),
                "api_key_configured": bool(API_FOOTBALL_KEY),
                "root_index_found": _locate_root_index_html() is not None,
                "standings_season": STANDINGS_SEASON,
                "fixtures_season": FIXTURES_SEASON,
                "active_competitions_count": len(ACTIVE_COMPETITIONS),
                "excluded_competitions": sorted(EXCLUDED_COMPETITION_KEYS),
                "approved_markets": ALL_APPROVED_MARKETS,
                "mix_excluded_markets": sorted(MIX_EXCLUDED_MARKETS),
            }, default=str),
        }

    if path == "/api/cron":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        try:
            dataset = _collect_day_dataset(date_str, allow_refresh=True)
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({
                    "ok": True,
                    "status": "ok",
                    "cron": "/api/cron",
                    "date": date_str,
                    "timezone": "Africa/Lagos",
                    "supabase_configured": _supabase_enabled(),
                    "fixture_season_used": dataset.get("fixture_season_used"),
                    "raw_fixtures_count": dataset.get("raw_fixtures_count", 0),
                    "after_top_cut_count": dataset.get("after_top_cut_count", 0),
                    "cards_count": len(dataset.get("cards", [])),
                    "matches_count": len(dataset.get("matches", [])),
                }, default=str),
            }
        except Exception as exc:
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"ok": False, "status": "error", "cron": "/api/cron", "date": date_str, "error": str(exc)}, default=str),
            }

    if path == "/api/today":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        try:
            dataset = _collect_day_dataset(date_str, allow_refresh=True)
            return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(dataset, default=str)}
        except Exception as exc:
            snap = sb_get_snapshot(date_str)
            if snap:
                return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(snap, default=str)}
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({
                    "date": date_str,
                    "timezone": "Africa/Lagos",
                    "source": "Supabase Fallback",
                    "cards": [],
                    "matches": [],
                    "standings": {},
                    "error": str(exc),
                }, default=str),
            }

    if path == "/api/standings":
        date_str = query.get("date") or local_today()
        if not valid_date(date_str):
            return {"statusCode": 400, "headers": {"Content-Type": "application/json"}, "body": '{"error":"Invalid date"}'}
        dataset = _collect_day_dataset(date_str, allow_refresh=True)
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"date": date_str, "timezone": "Africa/Lagos", "standings": dataset.get("standings", {})}, default=str),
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
        cache_key = f"scores_sync:{date_str}"
        cached_item = _cache.get(cache_key)
        now_ts = time.time()
        if cached_item and now_ts < cached_item[0]:
            payload = dict(cached_item[1])  # type: ignore
            payload["cached"] = True
            payload["next_update_in_sec"] = max(1, int(cached_item[0] - now_ts))
            return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(payload, default=str)}

        items: List[Dict] = []
        try:
            dataset = _collect_day_dataset(date_str, allow_refresh=True)
            for m in dataset.get("matches", []):
                hg = m.get("home_goals")
                ag = m.get("away_goals")
                score_str = f"{hg} - {ag}" if hg is not None and ag is not None else ""
                items.append({
                    "fixture_id": m.get("fixture_id"),
                    "home": m.get("home"),
                    "away": m.get("away"),
                    "status": m.get("status") or "Upcoming",
                    "status_short": m.get("status_short") or "",
                    "elapsed": m.get("elapsed"),
                    "home_goals": hg,
                    "away_goals": ag,
                    "score": score_str,
                    "result": score_str,
                })
            sb_upsert_live_scores(date_str, items)
        except Exception:
            sb_scores = sb_get_live_scores(date_str)
            if sb_scores and isinstance(sb_scores.get("items"), list):
                items = sb_scores["items"]

        result_payload = {
            "date": date_str,
            "timezone": "Africa/Lagos",
            "items": items,
            "cached": False,
            "next_update_in_sec": CACHE_TTL_SECONDS,
        }
        _cache_set(cache_key, result_payload, ttl=CACHE_TTL_SECONDS)
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(result_payload, default=str)}

    if path == "/api/picks":
        date_str = query.get("date") or local_today()
        limit = int(query.get("limit", 8))
        dataset = _collect_day_dataset(date_str, allow_refresh=True)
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
        dataset = _collect_day_dataset(date_str, allow_refresh=True)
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