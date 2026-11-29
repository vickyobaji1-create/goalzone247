import os
import time
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Dict, List, Optional, Tuple

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

# ==============================================================================
# 1. TIMEZONE, API-FOOTBALL & QUOTA SETTINGS
# ==============================================================================
LAGOS_TZ = ZoneInfo("Africa/Lagos")
API_BASE_URL = "https://v3.football.api-sports.io"
API_FOOTBALL_KEY = os.getenv("API_FOOTBALL_KEY", "")

STANDINGS_SEASON = 2024
FIXTURES_SEASON = 2026
STANDINGS_PAUSE_SECONDS = 0.4
CACHE_TTL_SECONDS = 1800  # 30-minute cache to protect API-Football quota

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

# ==============================================================================
# 2. APPROVED MARKETS (ZERO COMBO MARKETS)
# ==============================================================================
PURE_GOAL_MARKETS = [
    "Over 1.5",
    "Over 2.5",
    "BTTS",
    "Home Over 1.5",
    "Away Over 1.5",
    "Home Over 0.5",
    "Away Over 0.5",
    "First-Half Over 0.5",
]

# Home Win ("1") and Away Win ("2") are ONLY allowed when the target team
# sits at rank #1 or #2 in its league table.
TOP_TWO_WIN_MARKETS = [
    "Home Win (1)",
    "Away Win (2)",
]

ALL_APPROVED_MARKETS = PURE_GOAL_MARKETS + TOP_TWO_WIN_MARKETS

# ==============================================================================
# 3. OPTION 2: TIERED LEAGUE & COMPETITION POOLS (NIGERIA & CAF CL EXCLUDED)
# ==============================================================================
# Each entry: (key, api_football_id, name, country, tier, top_cut, allow_top2_win)
TIER_1_COMPETITIONS: List[Tuple[str, int, str, str, int, int, bool]] = [
    # Top-8 Core (including Sweden)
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

    # Top-6 Core (Nigeria & CAF CL strictly excluded)
    ("eg_premier_league", 233, "Egyptian Premier League", "Egypt", 1, 6, True),
    ("za_psl", 288, "Premier Soccer League", "South Africa", 1, 6, True),
    ("ma_botola_pro", 200, "Botola Pro", "Morocco", 1, 6, True),
    ("dz_ligue_1", 186, "Algerian Ligue 1", "Algeria", 1, 6, True),
    ("id_super_league", 274, "Indonesian Super League", "Indonesia", 1, 6, True),
    ("sc_premiership", 179, "Scottish Premiership", "Scotland", 1, 6, True),
    ("br_serie_a", 71, "Série A", "Brazil", 1, 6, True),
    ("pt_primeira_liga", 94, "Primeira Liga", "Portugal", 1, 6, True),

    # Major European Goal Leagues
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

    # Core Continental (UEFA only; CAF CL excluded)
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

# ==============================================================================
# 4. AFRICA/LAGOS TIME WINDOWS (USED AS FILTER + CAPABILITY SCORING)
# ==============================================================================
# Each window: (name, start_hour_24, end_hour_24) in Africa/Lagos (WAT, UTC+1)
LAGOS_TIME_WINDOWS: List[Tuple[str, int, int]] = [
    ("early_morning", 0, 11),   # 00:00 - 10:59 WAT
    ("afternoon", 11, 16),      # 11:00 - 15:59 WAT
    ("evening", 16, 21),        # 16:00 - 20:59 WAT
    ("late_night", 21, 24),     # 21:00 - 23:59 WAT
]


# ==============================================================================
# 5. IN-MEMORY CACHE & API-FOOTBALL CLIENT
# ==============================================================================
_CACHE: Dict[str, Tuple[float, object]] = {}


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


def api_get(endpoint: str, params: Dict[str, object]) -> Dict:
    if not API_FOOTBALL_KEY:
        raise RuntimeError("API_FOOTBALL_KEY environment variable is not set.")
    headers = {"x-apisports-key": API_FOOTBALL_KEY}
    resp = requests.get(f"{API_BASE_URL}/{endpoint.lstrip('/')}", headers=headers, params=params, timeout=20)
    resp.raise_for_status()
    return resp.json()


def fetch_standings_map(league_id: int, season: int = STANDINGS_SEASON) -> Dict[int, Dict]:
    """
    Returns {team_id: {"rank": int, "played": int, "gf": int, "ga": int, "gd": int, "points": int}}
    using season=2024 and pausing 0.4s between calls to respect API limits.
    """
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
                "team_name": team.get("name", ""),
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


# ==============================================================================
# 6. CAPABILITY & CAPACITY SCORING ENGINE (NO TIME-FILLING BIAS)
# ==============================================================================
def _parse_lagos_dt(iso_date_str: str) -> datetime:
    dt_utc = datetime.fromisoformat(iso_date_str.replace("Z", "+00:00"))
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return dt_utc.astimezone(LAGOS_TZ)


def _lagos_window_name(dt_lagos: datetime) -> str:
    h = dt_lagos.hour
    for w_name, start_h, end_h in LAGOS_TIME_WINDOWS:
        if start_h <= h < end_h:
            return w_name
    return "late_night"


def _poisson_over_prob(expected_goals: float, line: float) -> float:
    """
    Probability that total goals > line using Poisson PMF:
    P(X > floor(line)) = 1 - sum_{k=0}^{floor(line)} e^-lambda * lambda^k / k!
    """
    lam = max(expected_goals, 0.2)
    k_max = int(math.floor(line))
    cdf = sum((math.exp(-lam) * (lam ** k)) / math.factorial(k) for k in range(k_max + 1))
    return round(max(0.0, min(1.0, 1.0 - cdf)), 4)


def evaluate_fixture_capability(
    comp: Tuple[str, int, str, str, int, int, bool],
    fixture: Dict,
    standings_map: Dict[int, Dict],
) -> Optional[Dict]:
    """
    Evaluates a fixture purely on team capability/capacity, table cut (Top 6 / Top 8),
    and strict #1/#2 eligibility for Home Win ("1") or Away Win ("2").
    Returns None if the match does not meet capability or cut thresholds.
    """
    comp_key, league_id, comp_name, country, tier, top_cut, allow_top2_win = comp

    teams = fixture.get("teams", {})
    home_team = teams.get("home", {})
    away_team = teams.get("away", {})
    home_id = home_team.get("id")
    away_id = away_team.get("id")
    if home_id is None or away_id is None:
        return None

    home_stats = standings_map.get(int(home_id))
    away_stats = standings_map.get(int(away_id))

    # Enforce Top-6 / Top-8 table cut when standings are available
    home_rank = home_stats["rank"] if home_stats else None
    away_rank = away_stats["rank"] if away_stats else None

    in_cut = False
    if home_rank is not None and home_rank <= top_cut:
        in_cut = True
    if away_rank is not None and away_rank <= top_cut:
        in_cut = True
    if standings_map and not in_cut:
        return None

    # Compute expected goals from attacking/defensive averages (fallback to league/baseline)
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

    candidate_picks: List[Dict] = []

    # Pure Goal / Team-Goal Market Candidates
    if p_over_15 >= 0.72 and exp_total_goals >= 2.2:
        candidate_picks.append({
            "market": "Over 1.5",
            "confidence": p_over_15,
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O1.5)={p_over_15:.0%}",
        })
    if p_over_25 >= 0.56 and exp_total_goals >= 2.75:
        candidate_picks.append({
            "market": "Over 2.5",
            "confidence": p_over_25,
            "reason": f"Exp goals {exp_total_goals:.2f} | P(O2.5)={p_over_25:.0%}",
        })
    if p_btts >= 0.55 and exp_home_goals >= 1.1 and exp_away_goals >= 1.0:
        candidate_picks.append({
            "market": "BTTS",
            "confidence": p_btts,
            "reason": f"Exp H/A {exp_home_goals:.2f}/{exp_away_goals:.2f} | P(BTTS)={p_btts:.0%}",
        })
    if exp_home_goals >= 1.75:
        p_h_o15 = _poisson_over_prob(exp_home_goals, 1.5)
        candidate_picks.append({
            "market": "Home Over 1.5",
            "confidence": p_h_o15,
            "reason": f"Home exp goals {exp_home_goals:.2f} | P(HO1.5)={p_h_o15:.0%}",
        })
    if exp_away_goals >= 1.65:
        p_a_o15 = _poisson_over_prob(exp_away_goals, 1.5)
        candidate_picks.append({
            "market": "Away Over 1.5",
            "confidence": p_a_o15,
            "reason": f"Away exp goals {exp_away_goals:.2f} | P(AO1.5)={p_a_o15:.0%}",
        })

    # Strict #1 and #2 Table Rule for Home Win ("1") and Away Win ("2")
    if allow_top2_win:
        if home_rank in (1, 2) and home_stats and home_stats["win_rate"] >= 0.55:
            win_edge = round(min(0.92, home_stats["win_rate"] + 0.12), 4)
            candidate_picks.append({
                "market": "Home Win (1)",
                "confidence": win_edge,
                "reason": f"Home ranked #{home_rank} (W-rate {home_stats['win_rate']:.0%}, GD {home_stats['gd']:+d})",
            })
        if away_rank in (1, 2) and away_stats and away_stats["win_rate"] >= 0.55:
            win_edge = round(min(0.90, away_stats["win_rate"] + 0.08), 4)
            candidate_picks.append({
                "market": "Away Win (2)",
                "confidence": win_edge,
                "reason": f"Away ranked #{away_rank} (W-rate {away_stats['win_rate']:.0%}, GD {away_stats['gd']:+d})",
            })

    if not candidate_picks:
        return None

    # Sort candidates by highest statistical capability/confidence
    candidate_picks.sort(key=lambda x: x["confidence"], reverse=True)
    best_pick = candidate_picks[0]

    kickoff_str = fixture.get("fixture", {}).get("date", "")
    dt_lagos = _parse_lagos_dt(kickoff_str) if kickoff_str else datetime.now(LAGOS_TZ)
    window = _lagos_window_name(dt_lagos)

    # Tier 1 gets a slight priority boost over Tier 2 while still ranking by capability
    tier_bonus = 0.03 if tier == 1 else 0.0
    capability_score = round(best_pick["confidence"] + tier_bonus, 4)

    return {
        "fixture_id": fixture.get("fixture", {}).get("id"),
        "league_id": league_id,
        "competition": comp_name,
        "country": country,
        "tier": tier,
        "top_cut": top_cut,
        "kickoff_lagos": dt_lagos.isoformat(),
        "lagos_window": window,
        "home_team": home_team.get("name"),
        "away_team": away_team.get("name"),
        "home_rank": home_rank,
        "away_rank": away_rank,
        "selected_market": best_pick["market"],
        "confidence": best_pick["confidence"],
        "capability_score": capability_score,
        "reason": best_pick["reason"],
        "all_qualified_markets": candidate_picks,
    }


def build_capability_picks(date_str: Optional[str] = None, max_legs: int = 8) -> List[Dict]:
    """
    Pulls fixtures for date_str (default: today in Africa/Lagos) across Tier 1 then Tier 2,
    ranks purely by team capability/capacity, and returns top selections.
    """
    if not date_str:
        date_str = datetime.now(LAGOS_TZ).strftime("%Y-%m-%d")

    qualified: List[Dict] = []

    # Process Tier 1 first, then Tier 2 (Option 2 tiered rollout)
    for comp in sorted(ACTIVE_COMPETITIONS, key=lambda x: x[4]):
        _, league_id, _, _, _, _, _ = comp
        try:
            standings_map = fetch_standings_map(league_id, STANDINGS_SEASON)
            fixtures = fetch_fixtures_for_date(league_id, date_str, FIXTURES_SEASON)
        except Exception as exc:
            app.logger.warning(f"Skipping league {league_id} due to error: {exc}")
            continue

        for fix in fixtures:
            evaluated = evaluate_fixture_capability(comp, fix, standings_map)
            if evaluated:
                qualified.append(evaluated)

    # Sort strictly by capability_score (highest capability first, never time-stuffed)
    qualified.sort(key=lambda item: item["capability_score"], reverse=True)
    return qualified[:max_legs]


# ==============================================================================
# 7. FLASK ROUTES
# ==============================================================================
@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "brand": "GOALZONE247",
        "strategy": "Option 2 (Tiered Core + Secondary)",
        "timezone": "Africa/Lagos",
        "standings_season": STANDINGS_SEASON,
        "fixtures_season": FIXTURES_SEASON,
        "active_competitions_count": len(ACTIVE_COMPETITIONS),
        "excluded_competitions": sorted(EXCLUDED_COMPETITION_KEYS),
        "approved_markets": ALL_APPROVED_MARKETS,
    })


@app.route("/api/picks", methods=["GET"])
def api_picks():
    """
    Normal accumulator picks: capability-first across active competitions.
    Optional query params:
      - date: YYYY-MM-DD (defaults to today in Africa/Lagos)
      - limit: int (default 8)
    """
    date_str = request.args.get("date")
    limit = int(request.args.get("limit", 8))
    picks = build_capability_picks(date_str=date_str, max_legs=limit)
    return jsonify({
        "timezone": "Africa/Lagos",
        "date": date_str or datetime.now(LAGOS_TZ).strftime("%Y-%m-%d"),
        "count": len(picks),
        "picks": picks,
    })


@app.route("/api/picks/window/<window_name>", methods=["GET"])
def api_picks_by_window(window_name: str):
    """
    Time-windowed accumulator picks: filters fixtures to the requested Africa/Lagos
    time window (early_morning, afternoon, evening, late_night), then selects
    purely on team capability/capacity without forcing weak picks into the slot.
    """
    valid_windows = {w[0] for w in LAGOS_TIME_WINDOWS}
    if window_name not in valid_windows:
        return jsonify({
            "error": f"Invalid window '{window_name}'. Valid windows: {sorted(valid_windows)}"
        }), 400

    date_str = request.args.get("date")
    limit = int(request.args.get("limit", 6))
    all_capability_picks = build_capability_picks(date_str=date_str, max_legs=50)
    window_picks = [p for p in all_capability_picks if p["lagos_window"] == window_name][:limit]

    return jsonify({
        "timezone": "Africa/Lagos",
        "window": window_name,
        "date": date_str or datetime.now(LAGOS_TZ).strftime("%Y-%m-%d"),
        "count": len(window_picks),
        "picks": window_picks,
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=False)
