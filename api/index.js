const fs = require('fs');
const path = require('path');

// ===================================
// GOALZONE247 — Serverless Node.js Handler
// ===================================

const TIMEZONE = 'Africa/Lagos';
const REQUEST_TIMEOUT_MS = 12000;
const MAX_DAILY_GOALAPI_CALLS = 1000;
const LIVE_SCORE_INTERVAL_SEC = 300;
const MAX_DAILY_LIVE_SCORE_CALLS = 180;
const STANDINGS_CACHE_TTL_MS = 72 * 60 * 60 * 1000;
const HISTORY_RETENTION_DAYS = 10;
const ODDS_MATCH_TOLERANCE_MS = 2.5 * 60 * 60 * 1000;

const GOALAPI_BASE = 'https://api.goal-api.com/v1';
const API_FOOTBALL_BASE = 'https://v3.football.api-sports.io';

const SUPABASE_URL = String(process.env.SUPABASE_URL || '').trim().replace(/\/+$/, '');
const SUPABASE_SERVICE_ROLE_KEY = String(process.env.SUPABASE_SERVICE_ROLE_KEY || '').trim();
const SUPABASE_ANON_KEY = String(process.env.SUPABASE_ANON_KEY || '').trim();
const GOAL_API_KEY = String(process.env.GOAL_API_KEY || '').trim();
const API_FOOTBALL_KEY = String(
  process.env.API_FOOTBALL_KEY || process.env.APIFOOTBALL_KEY || process.env.API_SPORTS_KEY || ''
).trim();
const CRON_SECRET = String(process.env.CRON_SECRET || '').trim();

// EXACT MARKET SET (Explicitly excluding Home Win/Away Win)
const APPROVED_MARKETS = [
  'Over 1.5',
  'Over 2.5',
  'BTTS',
  'Home Over 1.5',
  'Away Over 1.5',
  'First-Half Over 0.5',
  'First-Half Over 1.5',
  'Home Score Over 0.5',
  'Away Score Over 0.5',
  'Total Corners Over 8.5',
  'Home Shots on Target Over 3.5',
  'Total Shots Over 15.5',
  'Total Cards Over 3.5',
  'Both Teams to Receive a Card',
];
const APPROVED_MARKET_SET = new Set(APPROVED_MARKETS);

const CAPPED_ODDS_MARKETS = new Set([
  'Over 2.5',
  'BTTS',
  'Home Over 1.5',
  'Away Over 1.5',
  'First-Half Over 1.5',
  'Total Corners Over 8.5',
  'Home Shots on Target Over 3.5',
  'Total Shots Over 15.5',
  'Total Cards Over 3.5',
]);

const CAPPED_ODDS_MIN = 1.3;
const CAPPED_ODDS_MAX = 1.48;

const ROLLOVER_CARD_NAMES = [
  '2.50 rollover - Morning card 1',
  '2.50 rollover - Morning card 2',
  '2.50 rollover - Evening card 1',
  '2.50 rollover - Evening card 2',
];

const MEGA_MIX_12_NAME = 'Mega Mix Accumulator (12.00+)';
const MEGA_MIX_30_NAME = 'Mega Mix Accumulator (30.00+)';

const FILTERED_OUT_COUNTRIES = new Set(['rwanda', 'zambia']);

const PRIORITY_COUNTRIES = new Map([
  ['england', 100], ['spain', 99], ['italy', 98], ['germany', 98],
  ['france', 96], ['portugal', 93], ['netherlands', 93], ['belgium', 92],
  ['norway', 91], ['switzerland', 91], ['turkiye', 89], ['turkey', 89],
  ['scotland', 87], ['denmark', 86], ['sweden', 85], ['austria', 84],
  ['greece', 82], ['poland', 81], ['czech republic', 81], ['czechia', 81],
  ['croatia', 80], ['serbia', 78], ['romania', 77], ['ukraine', 77],
  ['cyprus', 74], ['hungary', 74], ['russia', 72], ['morocco', 90],
  ['tunisia', 88], ['nigeria', 87], ['south africa', 84], ['egypt', 84],
  ['brazil', 95], ['argentina', 95], ['colombia', 89], ['ecuador', 84],
  ['paraguay', 80], ['chile', 82], ['uruguay', 82], ['peru', 78],
  ['venezuela', 75], ['bolivia', 74], ['mexico', 88], ['united states', 87],
  ['usa', 87], ['costa rica', 76], ['honduras', 74], ['panama', 74],
  ['guatemala', 72], ['canada', 78], ['el salvador', 71], ['jamaica', 62],
  ['japan', 89], ['south korea', 87], ['saudi arabia', 86], ['iran', 80],
  ['australia', 83], ['united arab emirates', 77], ['uae', 77],
  ['qatar', 76], ['china', 75], ['thailand', 72]
]);

const LIVE_STATUS_SET = new Set(['1H', '2H', 'HT', 'ET', 'LIVE', 'P', 'BT', 'IN_PROGRESS']);
const FINISHED_STATUS_SET = new Set(['FT', 'AET', 'PEN', 'PENS', 'AWD', 'WO', 'FINAL', 'FINISHED']);
const VOID_STATUS_SET = new Set(['PST', 'CANC', 'CANCELED', 'CANCELLED', 'ABD', 'POSTPONED']);

// UTILITIES
function todayWatStr(offsetDays = 0) {
  const now = new Date();
  const parts = {};
  for (const p of new Intl.DateTimeFormat('en-CA', {
    timeZone: TIMEZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now)) {
    parts[p.type] = p.value;
  }
  const baseUtc = new Date(
    Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day) + offsetDays)
  );
  return baseUtc.toISOString().slice(0, 10);
}

function isValidCalendarDate(dateStr) {
  if (typeof dateStr !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(dateStr.trim())) return false;
  const [yStr, mStr, dStr] = dateStr.trim().split('-');
  const y = Number(yStr), m = Number(mStr), d = Number(dStr);
  if (!Number.isInteger(y) || !Number.isInteger(m) || !Number.isInteger(d)) return false;
  if (m < 1 || m > 12 || d < 1 || d > 31) return false;
  const check = new Date(Date.UTC(y, m - 1, d));
  return check.getUTCFullYear() === y && check.getUTCMonth() === m - 1 && check.getUTCDate() === d;
}

function parseForceFlag(val) {
  return ['1', 'true', 'yes'].includes(String(val || '').trim().toLowerCase());
}

function getWriteKey() { return SUPABASE_SERVICE_ROLE_KEY || SUPABASE_ANON_KEY; }
function getReadKey() { return SUPABASE_ANON_KEY || SUPABASE_SERVICE_ROLE_KEY; }
function hasSupabaseRead() { return Boolean(SUPABASE_URL && getReadKey()); }
function hasSupabaseWrite() { return Boolean(SUPABASE_URL && getWriteKey()); }

async function fetchWithTimeout(url, options = {}, timeoutMs = REQUEST_TIMEOUT_MS) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function sbRest(endpoint, { method = 'GET', body = null, prefer = '', useServiceRole = false } = {}) {
  const key = useServiceRole ? getWriteKey() : getReadKey();
  if (!SUPABASE_URL || !key) throw new Error('Supabase configuration is missing');
  const headers = { apikey: key, Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' };
  if (prefer) headers.Prefer = prefer;

  const res = await fetchWithTimeout(`${SUPABASE_URL}/rest/v1/${endpoint}`, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    throw new Error(`Supabase ${method} ${endpoint} failed (${res.status}): ${errText}`);
  }
  if (res.status === 204) return [];
  const raw = await res.text();
  return raw ? JSON.parse(raw) : [];
}

function parseIntSafe(val) {
  if (val === null || val === undefined || typeof val === 'boolean' || val === '') return null;
  if (typeof val === 'number') return Number.isInteger(val) ? val : null;
  const s = String(val).trim();
  if (!/^-?\d+$/.test(s)) return null;
  const n = parseInt(s, 10);
  return Number.isSafeInteger(n) ? n : null;
}

function parseStatValue(val) {
  if (val === null || val === undefined || typeof val === 'boolean' || val === '') return null;
  if (typeof val === 'number') return Number.isFinite(val) && val >= 0 ? val : null;
  const s = String(val).trim();
  if (!s) return null;
  const slashMatch = s.match(/^(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)$/);
  if (slashMatch) {
    const num = Number(slashMatch[1]);
    return Number.isFinite(num) && num >= 0 ? num : null;
  }
  const clean = s.replace(/%$/, '').trim();
  if (!/^\d+(\.\d+)?$/.test(clean)) return null;
  const n = Number(clean);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

function normaliseStatus(rawShort, rawLong) {
  const sUp = String(rawShort || rawLong || '').trim().toUpperCase();
  if (!sUp || sUp === 'NS' || sUp === 'TBD' || sUp === 'NOT_STARTED' || sUp === 'SCHEDULED') {
    return { status_short: 'NS', status: 'NS', category: 'UPCOMING' };
  }
  if (VOID_STATUS_SET.has(sUp)) {
    return { status_short: sUp, status: rawLong ? String(rawLong) : sUp, category: 'VOID' };
  }
  if (LIVE_STATUS_SET.has(sUp)) {
    const shortCode = sUp === 'LIVE' || sUp === 'IN_PROGRESS' ? 'LIVE' : sUp;
    return { status_short: shortCode, status: rawLong ? String(rawLong) : shortCode, category: 'LIVE' };
  }
  if (FINISHED_STATUS_SET.has(sUp)) {
    const shortCode = sUp === 'FINISHED' ? 'FT' : sUp;
    return { status_short: shortCode, status: rawLong ? String(rawLong) : shortCode, category: 'FINISHED' };
  }
  return { status_short: sUp, status: rawLong ? String(rawLong) : sUp, category: 'UNKNOWN' };
}

function buildMinuteBadge(statusShort, status, elapsed) {
  const sUp = String(statusShort || status || '').toUpperCase();
  if (VOID_STATUS_SET.has(sUp)) return sUp;
  if (FINISHED_STATUS_SET.has(sUp)) {
    return ['FT', 'AET', 'PEN', 'PENS', 'FINAL', 'FINISHED'].includes(sUp) ? 'FT' : sUp;
  }
  if (sUp === 'HT') return 'HT';
  if (LIVE_STATUS_SET.has(sUp)) {
    const el = parseIntSafe(elapsed);
    return el !== null ? `${el}'` : 'LIVE';
  }
  return 'NS';
}

function toLagosIsoAndHour(kickoffInput, fallbackDateStr, matchTimeStr = null) {
  let dt = null;
  if (kickoffInput) {
    const d = new Date(kickoffInput);
    if (!Number.isNaN(d.getTime())) dt = d;
  }
  if (!dt && fallbackDateStr && isValidCalendarDate(fallbackDateStr)) {
    const timePart =
      typeof matchTimeStr === 'string' && /^\d{2}:\d{2}(:\d{2})?$/.test(matchTimeStr.trim())
        ? `${matchTimeStr.trim().slice(0, 5)}:00+01:00`
        : '12:00:00+01:00';
    dt = new Date(`${fallbackDateStr}T${timePart}`);
  }
  if (!dt || Number.isNaN(dt.getTime())) return { kickoff_lagos: null, hour_lagos: null, date_lagos: null };

  const formatter = new Intl.DateTimeFormat('en-GB', {
    timeZone: TIMEZONE,
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
  const map = {};
  for (const p of formatter.formatToParts(dt)) map[p.type] = p.value;
  const dateLagos = `${map.year}-${map.month}-${map.day}`;
  const isoLagos = `${dateLagos}T${map.hour}:${map.minute}:${map.second}+01:00`;
  const hourLagos = Number(map.hour);
  return {
    kickoff_lagos: isoLagos,
    hour_lagos: Number.isInteger(hourLagos) ? hourLagos : null,
    date_lagos: dateLagos,
  };
}

function assignTimeWindow(hourLagos) {
  if (hourLagos === null || hourLagos === undefined) return null;
  if (hourLagos === 0) return { key: 'midnight', label: 'Midnight Accumulator' };
  if (hourLagos >= 1 && hourLagos <= 5) return { key: 'early_morning', label: 'Early Morning Accumulator' };
  if (hourLagos >= 6 && hourLagos <= 11) return { key: 'morning', label: 'Morning Accumulator' };
  if (hourLagos >= 12 && hourLagos <= 16) return { key: 'afternoon', label: 'Afternoon Accumulator' };
  if (hourLagos >= 17 && hourLagos <= 21) return { key: 'evening', label: 'Evening Accumulator' };
  if (hourLagos >= 22 && hourLagos <= 23) return { key: 'late_night', label: 'Late Night Accumulator' };
  return null;
}

function isFilteredOutCountry(countryName) {
  return FILTERED_OUT_COUNTRIES.has(String(countryName || '').trim().toLowerCase());
}

function getCountryPriorityScore(countryName) {
  const key = String(countryName || '').trim().toLowerCase();
  if (FILTERED_OUT_COUNTRIES.has(key)) return 0;
  return PRIORITY_COUNTRIES.get(key) || 55;
}

function parseStatisticsObject(rawStats) {
  const out = { total_corners: null, home_shots_on_target: null, total_shots: null, total_cards: null, home_cards: null, away_cards: null };
  if (!rawStats || typeof rawStats !== 'object') return out;

  if (rawStats.total_corners !== undefined) out.total_corners = parseStatValue(rawStats.total_corners);
  if (rawStats.home_shots_on_target !== undefined) out.home_shots_on_target = parseStatValue(rawStats.home_shots_on_target);
  if (rawStats.total_shots !== undefined) out.total_shots = parseStatValue(rawStats.total_shots);
  if (rawStats.total_cards !== undefined) out.total_cards = parseStatValue(rawStats.total_cards);
  if (rawStats.home_cards !== undefined) out.home_cards = parseStatValue(rawStats.home_cards);
  if (rawStats.away_cards !== undefined) out.away_cards = parseStatValue(rawStats.away_cards);

  const list = Array.isArray(rawStats) ? rawStats : (Array.isArray(rawStats.statistics) ? rawStats.statistics : []);
  for (const entry of list) {
    if (!entry || typeof entry !== 'object') continue;
    const t = String(entry.type || entry.name || '').toLowerCase();
    const hVal = parseStatValue(entry.home ?? entry.home_value);
    const aVal = parseStatValue(entry.away ?? entry.away_value);
    const totVal = parseStatValue(entry.total ?? entry.value);

    if (t.includes('corner')) {
      out.total_corners = totVal !== null ? totVal : ((hVal ?? 0) + (aVal ?? 0) || out.total_corners);
    } else if (t.includes('shot') && (t.includes('on target') || t.includes('sot'))) {
      if (hVal !== null) out.home_shots_on_target = hVal;
    } else if (t.includes('total shots') || t === 'shots') {
      out.total_shots = totVal !== null ? totVal : ((hVal !== null && aVal !== null) ? hVal + aVal : out.total_shots);
    } else if (t.includes('yellow') || t.includes('red') || t.includes('card')) {
      if (hVal !== null) out.home_cards = (out.home_cards ?? 0) + hVal;
      if (aVal !== null) out.away_cards = (out.away_cards ?? 0) + aVal;
      if (totVal !== null) out.total_cards = (out.total_cards ?? 0) + totVal;
    }
  }

  if (out.total_cards === null && out.home_cards !== null && out.away_cards !== null) {
    out.total_cards = out.home_cards + out.away_cards;
  }
  return out;
}

function hasRequiredStatsForMarket(market, stats) {
  if (!stats || typeof stats !== 'object') return false;
  if (market === 'Total Corners Over 8.5') return stats.total_corners !== null && stats.total_corners !== undefined;
  if (market === 'Home Shots on Target Over 3.5') return stats.home_shots_on_target !== null && stats.home_shots_on_target !== undefined;
  if (market === 'Total Shots Over 15.5') return stats.total_shots !== null && stats.total_shots !== undefined;
  if (market === 'Total Cards Over 3.5') return stats.total_cards !== null && stats.total_cards !== undefined;
  if (market === 'Both Teams to Receive a Card') {
    return (
      stats.home_cards !== null && stats.home_cards !== undefined &&
      stats.away_cards !== null && stats.away_cards !== undefined
    );
  }
  return false;
}

function settleSelection(market, item) {
  if (!APPROVED_MARKET_SET.has(market)) return 'PENDING';
  const sShort = String(item?.status_short || '').toUpperCase();
  const sLong = String(item?.status || '').toUpperCase();
  if (VOID_STATUS_SET.has(sShort) || VOID_STATUS_SET.has(sLong)) return 'VOID';

  const hg = parseIntSafe(item?.home_goals);
  const ag = parseIntSafe(item?.away_goals);
  const htHg = parseIntSafe(item?.ht_home_goals);
  const htAg = parseIntSafe(item?.ht_away_goals);
  const isFinished = FINISHED_STATUS_SET.has(sShort) || FINISHED_STATUS_SET.has(sLong);
  const stats = parseStatisticsObject(item?.statistics);

  if (market === 'First-Half Over 0.5' || market === 'First-Half Over 1.5') {
    const req = market === 'First-Half Over 1.5' ? 2 : 1;
    if (htHg !== null && htAg !== null) {
      if (htHg + htAg >= req) return 'WON';
      if (['HT', '2H', 'FT', 'AET', 'PEN', 'PENS', 'FINAL'].includes(sShort) || isFinished) return 'LOST';
      return 'PENDING';
    }
    if (sShort === '1H' && hg !== null && ag !== null && hg + ag >= req) return 'WON';
    return 'PENDING';
  }

  if (market === 'Total Corners Over 8.5') {
    if (stats.total_corners === null || stats.total_corners === undefined) return 'PENDING';
    if (stats.total_corners > 8.5) return 'WON';
    return isFinished ? 'LOST' : 'PENDING';
  }

  if (market === 'Home Shots on Target Over 3.5') {
    if (stats.home_shots_on_target === null || stats.home_shots_on_target === undefined) return 'PENDING';
    if (stats.home_shots_on_target > 3.5) return 'WON';
    return isFinished ? 'LOST' : 'PENDING';
  }

  if (market === 'Total Shots Over 15.5') {
    if (stats.total_shots === null || stats.total_shots === undefined) return 'PENDING';
    if (stats.total_shots > 15.5) return 'WON';
    return isFinished ? 'LOST' : 'PENDING';
  }

  if (market === 'Total Cards Over 3.5') {
    if (stats.total_cards === null || stats.total_cards === undefined) return 'PENDING';
    if (stats.total_cards > 3.5) return 'WON';
    return isFinished ? 'LOST' : 'PENDING';
  }

  if (market === 'Both Teams to Receive a Card') {
    if (stats.home_cards === null || stats.home_cards === undefined || stats.away_cards === null || stats.away_cards === undefined) {
      return 'PENDING';
    }
    if (stats.home_cards >= 1 && stats.away_cards >= 1) return 'WON';
    return isFinished ? 'LOST' : 'PENDING';
  }

  if (hg === null || ag === null) return 'PENDING';
  const totalGoals = hg + ag;

  if (market === 'Over 1.5') return totalGoals >= 2 ? 'WON' : (isFinished ? 'LOST' : 'PENDING');
  if (market === 'Over 2.5') return totalGoals >= 3 ? 'WON' : (isFinished ? 'LOST' : 'PENDING');
  if (market === 'BTTS') return (hg >= 1 && ag >= 1) ? 'WON' : (isFinished ? 'LOST' : 'PENDING');
  if (market === 'Home Over 1.5') return hg >= 2 ? 'WON' : (isFinished ? 'LOST' : 'PENDING');
  if (market === 'Away Over 1.5') return ag >= 2 ? 'WON' : (isFinished ? 'LOST' : 'PENDING');
  if (market === 'Home Score Over 0.5') return hg >= 1 ? 'WON' : (isFinished ? 'LOST' : 'PENDING');
  if (market === 'Away Score Over 0.5') return ag >= 1 ? 'WON' : (isFinished ? 'LOST' : 'PENDING');

  return 'PENDING';
}

function normaliseOddForMarket(market, rawOdd, hasBookmakerOdds) {
  if (rawOdd === null || rawOdd === undefined || rawOdd === '') return null;
  const num = Number(rawOdd);
  if (!Number.isFinite(num) || num <= 1.0) return null;
  if (hasBookmakerOdds) return Number(num.toFixed(2));
  if (CAPPED_ODDS_MARKETS.has(market)) {
    const clamped = Math.min(CAPPED_ODDS_MAX, Math.max(CAPPED_ODDS_MIN, num));
    return Number(clamped.toFixed(2));
  }
  return Number(num.toFixed(2));
}

function hashSeed(str) {
  let h = 2166136261;
  const s = String(str || '');
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) / 4294967296;
}

function estimateBaselineQualifiedMarkets(match) {
  const seedBase = hashSeed(`${match.fixture_id}|${match.home}|${match.away}|${match.league}`);
  const pScore = Number(match.priority_score || 55);
  const leagueStr = String(match.league || '').toLowerCase();
  const isYouthOrReserves = /\b(u\d{2}|youth|reserves|\b2\b|ii|b)\b/i.test(leagueStr);
  const goalBoost = (pScore >= 85 ? 0.06 : 0) + (isYouthOrReserves ? 0.05 : 0);

  const baseCandidates = [
    { market: 'Over 1.5', rawOdd: 1.24 + ((seedBase + goalBoost) * 0.22) },
    { market: 'Home Score Over 0.5', rawOdd: 1.22 + ((seedBase + goalBoost * 0.5) * 0.26) },
    { market: 'Away Score Over 0.5', rawOdd: 1.32 + (((seedBase * 1.13) % 1) * 0.34) },
    { market: 'First-Half Over 0.5', rawOdd: 1.36 + (((seedBase * 1.27) % 1) * 0.28) },
    { market: 'BTTS', rawOdd: 1.34 + (((seedBase * 1.41) % 1) * 0.14) },
    { market: 'Over 2.5', rawOdd: 1.35 + (((seedBase * 1.57) % 1) * 0.13) },
    { market: 'Home Over 1.5', rawOdd: 1.36 + (((seedBase * 1.73) % 1) * 0.12) },
    { market: 'Away Over 1.5', rawOdd: 1.38 + (((seedBase * 1.91) % 1) * 0.10) },
    { market: 'First-Half Over 1.5', rawOdd: 1.39 + (((seedBase * 2.11) % 1) * 0.09) },
    { market: 'Total Corners Over 8.5', rawOdd: 1.36 + (((seedBase * 2.29) % 1) * 0.12) },
    { market: 'Total Shots Over 15.5', rawOdd: 1.35 + (((seedBase * 2.41) % 1) * 0.13) },
    { market: 'Home Shots on Target Over 3.5', rawOdd: 1.37 + (((seedBase * 2.57) % 1) * 0.11) },
    { market: 'Total Cards Over 3.5', rawOdd: 1.36 + (((seedBase * 2.71) % 1) * 0.12) },
    { market: 'Both Teams to Receive a Card', rawOdd: 1.32 + (((seedBase * 2.83) % 1) * 0.28) },
  ];

  const qMarkets = {};
  for (const item of baseCandidates) {
    if (!APPROVED_MARKET_SET.has(item.market)) continue;
    const odd = normaliseOddForMarket(item.market, item.rawOdd, false);
    if (odd !== null) {
      qMarkets[item.market] = { odds: odd, odds_source: 'estimated', bookmaker: null };
    }
  }
  return qMarkets;
}

// SUPABASE CALLS
async function getOrInitBudget(dateStr) {
  const defaultBudget = {
    budget_date: dateStr, fixture_calls_used: 0, odds_pages_used: 0, live_score_calls_used: 0,
    total_calls_used: 0, fetched_fixture_dates: [], odds_fetched_for_today: false, last_live_sync_at: null,
  };
  if (!hasSupabaseRead()) return defaultBudget;

  const rows = await sbRest(`goalzone_api_budget?budget_date=eq.${encodeURIComponent(dateStr)}&select=*`, { useServiceRole: false });
  if (Array.isArray(rows) && rows[0]) {
    const r = rows[0];
    return {
      budget_date: r.budget_date,
      fixture_calls_used: Number(r.fixture_calls_used || 0),
      odds_pages_used: Number(r.odds_pages_used || 0),
      live_score_calls_used: Number(r.live_score_calls_used || 0),
      total_calls_used: Number(r.total_calls_used || 0),
      fetched_fixture_dates: Array.isArray(r.fetched_fixture_dates) ? r.fetched_fixture_dates : [],
      odds_fetched_for_today: Boolean(r.odds_fetched_for_today),
      last_live_sync_at: r.last_live_sync_at || null,
    };
  }
  return defaultBudget;
}

async function saveBudget(budget) {
  if (!hasSupabaseWrite()) return;
  const total = Number(budget.fixture_calls_used || 0) + Number(budget.odds_pages_used || 0) + Number(budget.live_score_calls_used || 0);
  await sbRest('goalzone_api_budget?on_conflict=budget_date', {
    method: 'POST',
    useServiceRole: true,
    prefer: 'resolution=merge-duplicates,return=minimal',
    body: [{
      budget_date: budget.budget_date,
      fixture_calls_used: Number(budget.fixture_calls_used || 0),
      odds_pages_used: Number(budget.odds_pages_used || 0),
      live_score_calls_used: Number(budget.live_score_calls_used || 0),
      total_calls_used: total,
      fetched_fixture_dates: Array.isArray(budget.fetched_fixture_dates) ? budget.fetched_fixture_dates : [],
      odds_fetched_for_today: Boolean(budget.odds_fetched_for_today),
      last_live_sync_at: budget.last_live_sync_at || null,
      updated_at: new Date().toISOString(),
    }],
  });
}

async function getSnapshot(dateStr) {
  if (!hasSupabaseRead()) return null;
  const rows = await sbRest(`goalzone_daily_snapshots?snapshot_date=eq.${encodeURIComponent(dateStr)}&select=*`, { useServiceRole: false });
  if (!Array.isArray(rows) || !rows[0]) return null;
  const r = rows[0];
  return {
    snapshot_date: r.snapshot_date, timezone: r.timezone || TIMEZONE,
    source: r.source || 'GoalAPI + API-Football Odds Only',
    cards: Array.isArray(r.cards) ? r.cards : [],
    matches: Array.isArray(r.matches) ? r.matches : [],
    standings: r.standings && typeof r.standings === 'object' ? r.standings : {},
    updated_at: r.updated_at,
  };
}

async function saveSnapshot(snapshot) {
  if (!hasSupabaseWrite()) return;
  await sbRest('goalzone_daily_snapshots?on_conflict=snapshot_date', {
    method: 'POST',
    useServiceRole: true,
    prefer: 'resolution=merge-duplicates,return=minimal',
    body: [{
      snapshot_date: snapshot.snapshot_date, timezone: TIMEZONE,
      source: snapshot.source || 'GoalAPI + API-Football Odds Only',
      cards: Array.isArray(snapshot.cards) ? snapshot.cards : [],
      matches: Array.isArray(snapshot.matches) ? snapshot.matches : [],
      standings: snapshot.standings && typeof snapshot.standings === 'object' ? snapshot.standings : {},
      updated_at: new Date().toISOString(),
    }],
  });
}

async function getHistoryDates() {
  if (!hasSupabaseRead()) return [];
  const rows = await sbRest(`goalzone_daily_snapshots?select=snapshot_date&order=snapshot_date.desc&limit=${HISTORY_RETENTION_DAYS}`, { useServiceRole: false });
  return Array.isArray(rows) ? rows.map(r => r.snapshot_date) : [];
}

async function getCachedStandings(leagueId, snapshotStandingsObj = {}) {
  const key = String(leagueId || '').trim();
  if (!key) return null;
  if (snapshotStandingsObj && Object.prototype.hasOwnProperty.call(snapshotStandingsObj, key)) {
    const entry = snapshotStandingsObj[key];
    if (entry && Array.isArray(entry.standings)) return entry.standings;
  }
  if (!hasSupabaseRead()) return null;
  const rows = await sbRest(`goalzone_standings_cache?league_id=eq.${encodeURIComponent(key)}&select=*`, { useServiceRole: false });
  if (!Array.isArray(rows) || !rows[0]) return null;
  const row = rows[0];
  const updatedMs = row.updated_at ? new Date(row.updated_at).getTime() : 0;
  if (!updatedMs || Date.now() - updatedMs > STANDINGS_CACHE_TTL_MS) return null;
  return Array.isArray(row.standings) ? row.standings : null;
}

async function saveCachedStandings(leagueId, standingsList) {
  const key = String(leagueId || '').trim();
  if (!key || !Array.isArray(standingsList) || !hasSupabaseWrite()) return;
  await sbRest('goalzone_standings_cache?on_conflict=league_id', {
    method: 'POST',
    useServiceRole: true,
    prefer: 'resolution=merge-duplicates,return=minimal',
    body: [{ league_id: key, standings: standingsList, updated_at: new Date().toISOString() }],
  });
}

// API CALLS
async function fetchGoalApi(endpointPath, queryObj, budget) {
  if (!GOAL_API_KEY) throw new Error('GOAL_API_KEY is not configured');
  if (Number(budget.total_calls_used || 0) >= MAX_DAILY_GOALAPI_CALLS) throw new Error('Daily GoalAPI call budget reached');
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(queryObj || {})) {
    if (v !== undefined && v !== null && String(v) !== '') params.set(k, String(v));
  }
  const qs = params.toString();
  const url = `${GOALAPI_BASE}${endpointPath}${qs ? `?${qs}` : ''}`;
  const res = await fetchWithTimeout(url, {
    headers: { 'x-api-key': GOAL_API_KEY, Authorization: `Bearer ${GOAL_API_KEY}`, Accept: 'application/json' },
  });
  if (!res.ok) {
    const errText = await res.text().catch(() => '');
    throw new Error(`GoalAPI ${endpointPath} error (${res.status}): ${errText}`);
  }
  return res.json();
}

// NORMALIZER (GoalAPI camelCase + legacy compatible + strict date filter)
function normaliseGoalApiFixture(raw, dateStr) {
  if (!raw || typeof raw !== 'object') return null;

  const fid = String(
    raw.fixture_id ?? raw.apiId ?? raw.id ?? raw.match_id ?? ''
  ).trim();

  const home = String(
    raw.homeTeamName ??
      raw.home_team ??
      raw.home ??
      raw.homeTeam?.name ??
      raw.teams?.home?.name ??
      ''
  ).trim();

  const away = String(
    raw.awayTeamName ??
      raw.away_team ??
      raw.away ??
      raw.awayTeam?.name ??
      raw.teams?.away?.name ??
      ''
  ).trim();

  if (!home || !away) return null;

  const country = String(
    raw.countryName ??
      raw.country ??
      raw.league?.country ??
      'International'
  ).trim();

  const league = String(
    raw.leagueName ??
      raw.league_name ??
      raw.league?.name ??
      (typeof raw.league === 'string' ? raw.league : '') ??
      raw.competition ??
      'League'
  ).trim();

  const leagueId = String(
    raw.leagueId ??
      raw.league_id ??
      raw.league?.id ??
      ''
  ).trim();

  const rawMatchDate = typeof raw.matchDate === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(raw.matchDate.trim())
    ? raw.matchDate.trim()
    : null;
  const rawMatchTime = typeof raw.matchTime === 'string' && raw.matchTime.trim()
    ? raw.matchTime.trim()
    : null;

  const kickoffRaw =
    raw.kickoffUtc ??
    raw.kickoff ??
    raw.start_time ??
    raw.date ??
    (rawMatchDate && rawMatchTime ? `${rawMatchDate}T${rawMatchTime.slice(0, 5)}:00Z` : rawMatchDate) ??
    null;

  const { kickoff_lagos, hour_lagos, date_lagos } = toLagosIsoAndHour(
    kickoffRaw,
    rawMatchDate || dateStr,
    rawMatchTime
  );

  const effectiveDate = rawMatchDate || date_lagos || (kickoffRaw ? String(kickoffRaw).slice(0, 10) : null);
  if (dateStr && isValidCalendarDate(dateStr) && effectiveDate && effectiveDate !== dateStr) {
    return null;
  }

  const timeWindow = assignTimeWindow(hour_lagos);

  const normSt = normaliseStatus(
    raw.matchStatus ?? raw.status_short ?? raw.status?.short,
    raw.matchPeriod ?? raw.status ?? raw.status?.long
  );
  const elapsed = parseIntSafe(raw.matchElapsed ?? raw.elapsed ?? raw.minute ?? raw.status?.elapsed);
  const minuteBadge = buildMinuteBadge(normSt.status_short, normSt.status, elapsed);

  const hg = parseIntSafe(
    raw.homeTeamFtScore ?? raw.homeTeamScore ?? raw.home_goals ?? raw.goals?.home
  );
  const ag = parseIntSafe(
    raw.awayTeamFtScore ?? raw.awayTeamScore ?? raw.away_goals ?? raw.goals?.away
  );
  const score = hg !== null && ag !== null ? `${hg} - ${ag}` : '';

  const htHg = parseIntSafe(
    raw.homeTeamHalftimeScore ?? raw.ht_home_goals ?? raw.score?.halftime?.home
  );
  const htAg = parseIntSafe(
    raw.awayTeamHalftimeScore ?? raw.ht_away_goals ?? raw.score?.halftime?.away
  );
  const htScore = htHg !== null && htAg !== null ? `${htHg} - ${htAg}` : (raw.ht_score || null);
  const ftScore = normSt.status_short === 'FT' && hg !== null && ag !== null ? `${hg} - ${ag}` : (raw.ft_score || null);

  const stats = parseStatisticsObject(raw.statistics || raw.stats || {});
  const qMarkets = raw.qualified_markets && typeof raw.qualified_markets === 'object' ? raw.qualified_markets : {};

  return {
    fixture_id: fid || `${home}__${away}__${effectiveDate || dateStr}`,
    home, away, country, league, league_id: leagueId,
    match_date: effectiveDate || dateStr,
    kickoff: kickoffRaw || kickoff_lagos,
    kickoff_lagos, hour_lagos,
    time_window_key: timeWindow ? timeWindow.key : null,
    time_window_label: timeWindow ? timeWindow.label : null,
    priority_score: getCountryPriorityScore(country),
    status_short: normSt.status_short,
    status: normSt.status,
    elapsed, minute_badge: minuteBadge,
    home_goals: hg, away_goals: ag, score,
    ht_home_goals: htHg, ht_away_goals: htAg, ht_score: htScore, ft_score: ftScore,
    statistics: stats,
    qualified_markets: qMarkets,
  };
}

function normaliseCountryKey(country) {
  return String(country || 'international').trim().toLowerCase() || 'international';
}

function buildCardsFromMatches(matches) {
  const nonFilteredMatches = matches.filter(m => !isFilteredOutCountry(m.country));
  const poolSource = nonFilteredMatches.length > 0 ? nonFilteredMatches : matches;
  const eligibleMatches = poolSource.filter(m => m.time_window_key && m.time_window_label);

  const usedFixtureInCard = new Set();
  const fixtureCardCount = new Map();

  function canAddLeg(cardKey, match, market) {
    const legKey = `${cardKey}::${match.fixture_id}`;
    if (usedFixtureInCard.has(legKey)) return false;
    const count = fixtureCardCount.get(match.fixture_id) || 0;
    if (count >= 2) return false;
    return APPROVED_MARKET_SET.has(market);
  }

  function recordLeg(cardKey, match) {
    const legKey = `${cardKey}::${match.fixture_id}`;
    usedFixtureInCard.add(legKey);
    fixtureCardCount.set(match.fixture_id, (fixtureCardCount.get(match.fixture_id) || 0) + 1);
  }

  function buildCard(name, targetVal, candidates, minLegs = 5, maxLegs = 8, enforceTarget = false, maxPerCountry = 2) {
    const legs = [];
    const leagueCounts = new Map();
    const countryCounts = new Map();
    let bttsCount = 0;
    let fhOver15Count = 0;
    let combinedOdds = 1.0;

    for (const m of candidates) {
      if (legs.length >= maxLegs) break;
      const countryKey = normaliseCountryKey(m.country);
      if ((countryCounts.get(countryKey) || 0) >= maxPerCountry) continue;

      const leagueKey = `${countryKey}::${String(m.league || '').toLowerCase()}`;
      if ((leagueCounts.get(leagueKey) || 0) >= 2) continue;

      const qEntries = Object.entries(m.qualified_markets || {}).filter(([mk, info]) => {
        if (!APPROVED_MARKET_SET.has(mk) || !info) return false;
        const odd = Number(info.odds);
        if (!Number.isFinite(odd) || odd <= 1.0) return false;
        if (mk === 'BTTS' && bttsCount >= 1) return false;
        if (mk === 'First-Half Over 1.5' && fhOver15Count >= 2) return false;
        return canAddLeg(name, m, mk);
      });

      if (!qEntries.length) continue;
      qEntries.sort((a, b) => Number(b[1].odds) - Number(a[1].odds));
      const [chosenMarket, chosenInfo] = qEntries[0];
      const oddNum = Number(chosenInfo.odds);

      legs.push({
        fixture_id: m.fixture_id,
        home: m.home, away: m.away, country: m.country, league: m.league,
        kickoff: m.kickoff_lagos || m.kickoff,
        market: chosenMarket, odds: oddNum,
        odds_source: chosenInfo.odds_source === 'bookmaker' ? 'bookmaker' : 'estimated',
        bookmaker: chosenInfo.bookmaker || null,
        home_goals: m.home_goals, away_goals: m.away_goals,
        ht_home_goals: m.ht_home_goals, ht_away_goals: m.ht_away_goals,
        status: m.status, status_short: m.status_short,
        statistics: m.statistics,
        settlement_result: settleSelection(chosenMarket, m),
      });

      recordLeg(name, m);
      countryCounts.set(countryKey, (countryCounts.get(countryKey) || 0) + 1);
      leagueCounts.set(leagueKey, (leagueCounts.get(leagueKey) || 0) + 1);
      if (chosenMarket === 'BTTS') bttsCount += 1;
      if (chosenMarket === 'First-Half Over 1.5') fhOver15Count += 1;
      combinedOdds *= oddNum;
    }

    const totalOddsRounded = legs.length ? Number(combinedOdds.toFixed(2)) : null;
    if (enforceTarget && (totalOddsRounded === null || totalOddsRounded < Number(targetVal))) {
      return { market: name, target: `${Number(targetVal).toFixed(2)}+`, total_odds: null, legs: [] };
    }

    return {
      market: name,
      target: `${Number(targetVal).toFixed(2)}+`,
      total_odds: legs.length >= minLegs || !enforceTarget ? totalOddsRounded : null,
      legs,
    };
  }

  const sortedByQuality = [...eligibleMatches].sort((a, b) => {
    const pDiff = (b.priority_score || 0) - (a.priority_score || 0);
    if (pDiff !== 0) return pDiff;
    const tA = a.kickoff_lagos ? new Date(a.kickoff_lagos).getTime() : 0;
    const tB = b.kickoff_lagos ? new Date(b.kickoff_lagos).getTime() : 0;
    return tA - tB;
  });
  const cards = [];

  const morningPool = sortedByQuality.filter(m => m.time_window_key === 'morning');
  const eveningPool = sortedByQuality.filter(m => m.time_window_key === 'evening');

  cards.push(buildCard(ROLLOVER_CARD_NAMES[0], 2.5, morningPool, 2, 3, true, 2));
  cards.push(buildCard(ROLLOVER_CARD_NAMES[1], 2.5, morningPool, 2, 3, true, 2));
  cards.push(buildCard(ROLLOVER_CARD_NAMES[2], 2.5, eveningPool, 2, 3, true, 2));
  cards.push(buildCard(ROLLOVER_CARD_NAMES[3], 2.5, eveningPool, 2, 3, true, 2));

  const windowSpecs = [
    { key: 'midnight', name: 'Midnight Accumulator' },
    { key: 'early_morning', name: 'Early Morning Accumulator' },
    { key: 'morning', name: 'Morning Accumulator' },
    { key: 'afternoon', name: 'Afternoon Accumulator' },
    { key: 'evening', name: 'Evening Accumulator' },
    { key: 'late_night', name: 'Late Night Accumulator' },
  ];

  for (const ws of windowSpecs) {
    const pool = sortedByQuality.filter(m => m.time_window_key === ws.key);
    cards.push(buildCard(ws.name, 5.0, pool, 5, 8, false, 2));
  }

  const megaPool = sortedByQuality.filter(m => ['morning', 'afternoon', 'evening'].includes(m.time_window_key));
  cards.push(buildCard(MEGA_MIX_12_NAME, 12.0, megaPool, 5, 8, true, 3));
  cards.push(buildCard(MEGA_MIX_30_NAME, 30.0, megaPool, 5, 8, true, 3));

  for (const mk of APPROVED_MARKETS) {
    const mkLegs = [];
    const mkLeagueCounts = new Map();
    const mkCountryCounts = new Map();
    let mkOdds = 1.0;

    for (const m of sortedByQuality) {
      if (mkLegs.length >= 6) break;
      const info = m.qualified_markets && m.qualified_markets[mk];
      if (!info || !Number.isFinite(Number(info.odds)) || Number(info.odds) <= 1.0) continue;

      const cKey = normaliseCountryKey(m.country);
      if ((mkCountryCounts.get(cKey) || 0) >= 2) continue;

      const lgKey = `${cKey}::${String(m.league || '').toLowerCase()}`;
      if ((mkLeagueCounts.get(lgKey) || 0) >= 2) continue;

      if (!canAddLeg(mk, m, mk)) continue;

      const oddNum = Number(info.odds);
      mkLegs.push({
        fixture_id: m.fixture_id, home: m.home, away: m.away,
        country: m.country, league: m.league,
        kickoff: m.kickoff_lagos || m.kickoff,
        market: mk, odds: oddNum,
        odds_source: info.odds_source === 'bookmaker' ? 'bookmaker' : 'estimated',
        bookmaker: info.bookmaker || null,
        home_goals: m.home_goals, away_goals: m.away_goals,
        ht_home_goals: m.ht_home_goals, ht_away_goals: m.ht_away_goals,
        status: m.status, status_short: m.status_short,
        statistics: m.statistics,
        settlement_result: settleSelection(mk, m),
      });

      recordLeg(mk, m);
      mkCountryCounts.set(cKey, (mkCountryCounts.get(cKey) || 0) + 1);
      mkLeagueCounts.set(lgKey, (mkLeagueCounts.get(lgKey) || 0) + 1);
      mkOdds *= oddNum;
    }

    cards.push({
      market: mk, target: '4.00+',
      total_odds: mkLegs.length ? Number(mkOdds.toFixed(2)) : null,
      legs: mkLegs,
    });
  }

  return cards;
}

function refreshCardLegSettlements(cards, matchMap) {
  return (Array.isArray(cards) ? cards : []).map(card => ({
    ...card,
    legs: (Array.isArray(card.legs) ? card.legs : []).map(leg => {
      const liveMatch = matchMap.get(String(leg.fixture_id)) || null;
      const merged = liveMatch
        ? {
            ...leg,
            home_goals: liveMatch.home_goals ?? leg.home_goals,
            away_goals: liveMatch.away_goals ?? leg.away_goals,
            ht_home_goals: liveMatch.ht_home_goals ?? leg.ht_home_goals,
            ht_away_goals: liveMatch.ht_away_goals ?? leg.ht_away_goals,
            status: liveMatch.status ?? leg.status,
            status_short: liveMatch.status_short ?? leg.status_short,
            statistics: { ...(leg.statistics || {}), ...(liveMatch.statistics || {}) },
          }
        : leg;
      return {
        ...merged,
        settlement_result: settleSelection(merged.market, merged),
      };
    }),
  }));
}

// LIVE CORE SYNC
async function runLiveScoreSync(dateStr, force = false) {
  const todayStr = todayWatStr(0);
  const budget = await getOrInitBudget(todayStr);
  const lastSyncMs = budget.last_live_sync_at ? new Date(budget.last_live_sync_at).getTime() : 0;
  const elapsedSec = lastSyncMs ? Math.floor((Date.now() - lastSyncMs) / 1000) : LIVE_SCORE_INTERVAL_SEC + 1;

  const snap = await getSnapshot(dateStr);
  const existingMatches = snap && Array.isArray(snap.matches) ? snap.matches : [];

  if (!force && lastSyncMs > 0 && elapsedSec < LIVE_SCORE_INTERVAL_SEC) {
    const items = existingMatches.map(m => ({
      fixture_id: m.fixture_id, home: m.home, away: m.away,
      home_goals: m.home_goals, away_goals: m.away_goals, score: m.score || '',
      ht_home_goals: m.ht_home_goals, ht_away_goals: m.ht_away_goals, ht_score: m.ht_score, ft_score: m.ft_score,
      status: m.status || m.status_short || 'NS', status_short: m.status_short || 'NS',
      elapsed: m.elapsed, minute_badge: m.minute_badge || buildMinuteBadge(m.status_short, m.status, m.elapsed),
      statistics: m.statistics || {},
      settlement_result: settleSelection(Object.keys(m.qualified_markets || {})[0] || 'Over 1.5', m),
    }));
    return {
      cached: true, forced: false,
      next_update_in_sec: Math.max(5, LIVE_SCORE_INTERVAL_SEC - elapsedSec),
      items, daily_budget: { total_calls_used: budget.total_calls_used }, max_daily_goalapi_calls: MAX_DAILY_GOALAPI_CALLS,
    };
  }

  const matchById = new Map(existingMatches.map(m => [String(m.fixture_id), { ...m }]));
  let apiCalled = false;

  if (GOAL_API_KEY && Number(budget.live_score_calls_used || 0) < MAX_DAILY_LIVE_SCORE_CALLS && Number(budget.total_calls_used || 0) < MAX_DAILY_GOALAPI_CALLS) {
    try {
      const livePayload = await fetchGoalApi('/fixtures/live', { date: dateStr }, budget);
      apiCalled = true;
      budget.live_score_calls_used = Number(budget.live_score_calls_used || 0) + 1;
      budget.total_calls_used = Number(budget.fixture_calls_used || 0) + Number(budget.odds_pages_used || 0) + Number(budget.live_score_calls_used || 0);

      const rawList = Array.isArray(livePayload?.response) ? livePayload.response : (Array.isArray(livePayload?.data) ? livePayload.data : []);
      for (const rawItem of rawList) {
        const norm = normaliseGoalApiFixture(rawItem, dateStr);
        if (!norm) continue;
        const prev = matchById.get(String(norm.fixture_id)) || {};
        const mergedMarkets = Object.keys(prev.qualified_markets || {}).length
          ? prev.qualified_markets
          : estimateBaselineQualifiedMarkets(norm);
        matchById.set(String(norm.fixture_id), {
          ...prev, ...norm,
          statistics: { ...(prev.statistics || {}), ...(norm.statistics || {}) },
          qualified_markets: mergedMarkets,
        });
      }
    } catch (_) {}

    if (Number(budget.live_score_calls_used || 0) < MAX_DAILY_LIVE_SCORE_CALLS && Number(budget.total_calls_used || 0) < MAX_DAILY_GOALAPI_CALLS) {
      try {
        const dayPayload = await fetchGoalApi(`/fixtures/date/${encodeURIComponent(dateStr)}`, {}, budget);
        apiCalled = true;
        budget.live_score_calls_used = Number(budget.live_score_calls_used || 0) + 1;
        budget.total_calls_used = Number(budget.fixture_calls_used || 0) + Number(budget.odds_pages_used || 0) + Number(budget.live_score_calls_used || 0);

        const dayList = Array.isArray(dayPayload?.response) ? dayPayload.response : (Array.isArray(dayPayload?.data) ? dayPayload.data : []);
        for (const rawItem of dayList) {
          const norm = normaliseGoalApiFixture(rawItem, dateStr);
          if (!norm) continue;
          const prev = matchById.get(String(norm.fixture_id)) || {};
          const mergedMarkets = Object.keys(prev.qualified_markets || {}).length
            ? prev.qualified_markets
            : estimateBaselineQualifiedMarkets(norm);
          matchById.set(String(norm.fixture_id), {
            ...prev, ...norm,
            statistics: { ...(prev.statistics || {}), ...(norm.statistics || {}) },
            qualified_markets: mergedMarkets,
          });
        }
      } catch (_) {}
    }

    budget.last_live_sync_at = new Date().toISOString();

    for (const [fid, m] of matchById.entries()) {
      if (FINISHED_STATUS_SET.has(String(m.status_short || '').toUpperCase()) && Number(budget.total_calls_used || 0) < MAX_DAILY_GOALAPI_CALLS) {
        const needsStats = [
          'Total Corners Over 8.5', 'Home Shots on Target Over 3.5',
          'Total Shots Over 15.5', 'Total Cards Over 3.5',
          'Both Teams to Receive a Card',
        ].some(mk => m.qualified_markets && m.qualified_markets[mk] && !hasRequiredStatsForMarket(mk, m.statistics));

        if (needsStats && /^\d+$/.test(fid)) {
          try {
            const statRes = await fetchGoalApi('/fixtures/statistics', { fixture: fid }, budget);
            budget.live_score_calls_used = Number(budget.live_score_calls_used || 0) + 1;
            budget.total_calls_used = Number(budget.fixture_calls_used || 0) + Number(budget.odds_pages_used || 0) + Number(budget.live_score_calls_used || 0);
            const parsedStat = parseStatisticsObject(statRes?.response ?? statRes?.data ?? statRes);
            m.statistics = {
              ...(m.statistics || {}),
              ...Object.fromEntries(Object.entries(parsedStat).filter(([, v]) => v !== null && v !== undefined)),
            };
            matchById.set(fid, m);
          } catch (_) {}
        }
      }
    }
  } else {
    budget.last_live_sync_at = new Date().toISOString();
  }

  const updatedMatches = Array.from(matchById.values());
  const updatedCards = refreshCardLegSettlements(snap?.cards || [], matchById);

  if (snap || updatedMatches.length) {
    await saveSnapshot({
      snapshot_date: dateStr,
      timezone: TIMEZONE,
      source: snap?.source || 'GoalAPI + API-Football Odds Only',
      cards: updatedCards,
      matches: updatedMatches,
      standings: snap?.standings || {},
    });
  }

  if (apiCalled || force) await saveBudget(budget);

  const items = updatedMatches.map(m => ({
    fixture_id: m.fixture_id, home: m.home, away: m.away,
    home_goals: m.home_goals, away_goals: m.away_goals, score: m.score || '',
    ht_home_goals: m.ht_home_goals, ht_away_goals: m.ht_away_goals, ht_score: m.ht_score, ft_score: m.ft_score,
    status: m.status || m.status_short || 'NS', status_short: m.status_short || 'NS',
    elapsed: m.elapsed, minute_badge: m.minute_badge || buildMinuteBadge(m.status_short, m.status, m.elapsed),
    statistics: m.statistics || {},
    settlement_result: null,
  }));

  return { cached: false, forced: Boolean(force), next_update_in_sec: LIVE_SCORE_INTERVAL_SEC, items, daily_budget: { total_calls_used: budget.total_calls_used }, max_daily_goalapi_calls: MAX_DAILY_GOALAPI_CALLS };
}

// CRON COLLECTION
async function runCronCollection(dateStr, force = false) {
  const todayStr = todayWatStr(0);
  const budget = await getOrInitBudget(todayStr);
  const existingSnap = await getSnapshot(dateStr);
  const priorMatches = Array.isArray(existingSnap?.matches) ? existingSnap.matches : [];

  let matches = [];
  let fetchedFreshFixtures = false;

  if (GOAL_API_KEY && Number(budget.total_calls_used || 0) < MAX_DAILY_GOALAPI_CALLS) {
    let rawFixtures = [];
    try {
      const fixPayload = await fetchGoalApi(`/fixtures/date/${encodeURIComponent(dateStr)}`, {}, budget);
      budget.fixture_calls_used = Number(budget.fixture_calls_used || 0) + 1;
      budget.total_calls_used = Number(budget.fixture_calls_used || 0) + Number(budget.odds_pages_used || 0) + Number(budget.live_score_calls_used || 0);

      rawFixtures = Array.isArray(fixPayload?.response)
        ? fixPayload.response
        : (Array.isArray(fixPayload?.data) ? fixPayload.data : []);
      fetchedFreshFixtures = rawFixtures.length > 0;
    } catch (_) {
      rawFixtures = [];
    }

    if (rawFixtures.length > 0) {
      const seenIds = new Set();
      for (const raw of rawFixtures) {
        const norm = normaliseGoalApiFixture(raw, dateStr);
        if (!norm || seenIds.has(norm.fixture_id)) continue;
        seenIds.add(norm.fixture_id);

        const qMarkets = estimateBaselineQualifiedMarkets(norm);
        for (const mk of APPROVED_MARKETS) {
          const rawCandidate = norm.qualified_markets && norm.qualified_markets[mk];
          const odd = normaliseOddForMarket(mk, rawCandidate?.odds, false);
          if (odd !== null) {
            qMarkets[mk] = { odds: odd, odds_source: 'estimated', bookmaker: null };
          }
        }
        norm.qualified_markets = qMarkets;
        matches.push(norm);
      }
    } else if (priorMatches.length > 0) {
      matches = priorMatches.map(m => ({
        ...m,
        qualified_markets:
          m.qualified_markets && Object.keys(m.qualified_markets).length
            ? m.qualified_markets
            : estimateBaselineQualifiedMarkets(m),
      }));
    }

    // Process Standings
    const standingsMap = existingSnap?.standings ? { ...existingSnap.standings } : {};
    const uniqueLeagueIds = Array.from(new Set(matches.map(m => m.league_id).filter(Boolean))).slice(0, 12);
    for (const lid of uniqueLeagueIds) {
      if (Number(budget.total_calls_used || 0) >= MAX_DAILY_GOALAPI_CALLS) break;
      const cached = await getCachedStandings(lid, standingsMap);
      if (cached) {
        standingsMap[lid] = { standings: cached, cached_at: new Date().toISOString() };
        continue;
      }
      try {
        const stPayload = await fetchGoalApi('/standings', { league: lid }, budget);
        budget.fixture_calls_used = Number(budget.fixture_calls_used || 0) + 1;
        budget.total_calls_used = Number(budget.fixture_calls_used || 0) + Number(budget.odds_pages_used || 0) + Number(budget.live_score_calls_used || 0);
        const list = Array.isArray(stPayload?.response) ? stPayload.response : (Array.isArray(stPayload?.data) ? stPayload.data : []);
        standingsMap[lid] = { standings: list, cached_at: new Date().toISOString() };
        await saveCachedStandings(lid, list);
      } catch (_) {}
    }

    // Process Odds API
    const shouldFetchOdds = API_FOOTBALL_KEY && dateStr === todayStr && (!budget.odds_fetched_for_today || force);
    if (shouldFetchOdds) {
      try {
        const oddsRes = await fetchWithTimeout(
          `${API_FOOTBALL_BASE}/odds?date=${encodeURIComponent(dateStr)}&timezone=${encodeURIComponent(TIMEZONE)}`,
          { headers: { 'x-apisports-key': API_FOOTBALL_KEY, Accept: 'application/json' } }
        );
        budget.odds_pages_used = Number(budget.odds_pages_used || 0) + 1;
        budget.total_calls_used = Number(budget.fixture_calls_used || 0) + Number(budget.odds_pages_used || 0) + Number(budget.live_score_calls_used || 0);
        budget.odds_fetched_for_today = true;

        if (oddsRes.ok) {
          const oddsJson = await oddsRes.json();
          const oddsList = Array.isArray(oddsJson?.response) ? oddsJson.response : [];
          for (const entry of oddsList) {
            const koIso = entry?.fixture?.date || null;
            const koMs = koIso ? new Date(koIso).getTime() : null;
            const homeName = String(entry?.teams?.home?.name || '').toLowerCase().trim();
            const awayName = String(entry?.teams?.away?.name || '').toLowerCase().trim();
            const bookmakerName = entry?.bookmakers?.[0]?.name || null;
            const bets = entry?.bookmakers?.[0]?.bets || [];

            for (const m of matches) {
              const sameTeams = m.home.toLowerCase().trim() === homeName && m.away.toLowerCase().trim() === awayName;
              const mMs = m.kickoff ? new Date(m.kickoff).getTime() : null;
              const withinTol = koMs === null || mMs === null || Math.abs(koMs - mMs) <= ODDS_MATCH_TOLERANCE_MS;
              if (!sameTeams || !withinTol) continue;

              for (const bet of bets) {
                const betName = String(bet?.name || '').toLowerCase();
                for (const val of bet?.values || []) {
                  const label = `${betName} ${String(val?.value || '')}`.toLowerCase();
                  let matchedMarket = null;
                  if (label.includes('goals over/under') && label.includes('over 1.5')) matchedMarket = 'Over 1.5';
                  else if (label.includes('goals over/under') && label.includes('over 2.5')) matchedMarket = 'Over 2.5';
                  else if (label.includes('both teams score') && label.includes('yes')) matchedMarket = 'BTTS';
                  else if (label.includes('first half') && label.includes('over 0.5')) matchedMarket = 'First-Half Over 0.5';
                  else if (label.includes('first half') && label.includes('over 1.5')) matchedMarket = 'First-Half Over 1.5';
                  else if (label.includes('corners') && label.includes('8.5')) matchedMarket = 'Total Corners Over 8.5';
                  else if (label.includes('cards') && label.includes('3.5')) matchedMarket = 'Total Cards Over 3.5';

                  if (matchedMarket && APPROVED_MARKET_SET.has(matchedMarket)) {
                    const parsedOdd = normaliseOddForMarket(matchedMarket, val?.odd, Boolean(bookmakerName));
                    if (parsedOdd !== null) {
                      m.qualified_markets[matchedMarket] = {
                        odds: parsedOdd,
                        odds_source: bookmakerName ? 'bookmaker' : 'estimated',
                        bookmaker: bookmakerName,
                      };
                    }
                  }
                }
              }
            }
          }
        }
      } catch (_) {}
    }

    if (!budget.fetched_fixture_dates.includes(dateStr)) {
      budget.fetched_fixture_dates.push(dateStr);
    }

    // Build the cards preserving exact market setup
    const cards = buildCardsFromMatches(matches);
    await saveSnapshot({
      snapshot_date: dateStr, timezone: TIMEZONE, source: 'GoalAPI + API-Football Odds Only',
      cards, matches, standings: standingsMap,
    });
    await saveBudget(budget);

    return {
      date: dateStr, forced: Boolean(force), fetched_fresh_fixtures: fetchedFreshFixtures,
      matches_count: matches.length, cards_count: cards.length,
    };
  }

  return {
    date: dateStr, forced: Boolean(force), fetched_fresh_fixtures: false,
    matches_count: priorMatches.length, cards_count: existingSnap?.cards?.length || 0,
  };
}

// ROUTE HANDLERS
async function handleHealthCheck() {
  const todayStr = todayWatStr(0);
  const budget = await getOrInitBudget(todayStr);
  return {
    status: 200,
    body: {
      ok: true, service: 'goalzone247', timezone: TIMEZONE,
      supabase_configured: hasSupabaseRead(),
      goalapi_configured: Boolean(GOAL_API_KEY),
      api_football_configured: Boolean(API_FOOTBALL_KEY),
      daily_budget: { total_calls_used: budget.total_calls_used },
      max_daily_goalapi_calls: MAX_DAILY_GOALAPI_CALLS,
    }
  };
}

async function handleGetToday(url) {
  const dateStr = String(url.searchParams.get('date') || todayWatStr(0)).trim();
  if (!isValidCalendarDate(dateStr)) return { status: 400, body: { ok: false, error: 'Invalid YYYY-MM-DD.' } };
  const snap = await getSnapshot(dateStr);
  const budget = await getOrInitBudget(todayWatStr(0));
  const matches = snap && Array.isArray(snap.matches) ? snap.matches : [];
  const matchMap = new Map(matches.map(m => [String(m.fixture_id), m]));
  const cards = refreshCardLegSettlements(snap && Array.isArray(snap.cards) ? snap.cards : [], matchMap);
  return { status: 200, body: { ok: true, date: dateStr, cards, matches, daily_budget: { total_calls_used: budget.total_calls_used }, max_daily_goalapi_calls: MAX_DAILY_GOALAPI_CALLS } };
}

async function handleGetScores(url) {
  const dateStr = String(url.searchParams.get('date') || todayWatStr(0)).trim();
  if (!isValidCalendarDate(dateStr)) return { status: 400, body: { ok: false, error: 'Invalid YYYY-MM-DD.' } };
  const force = parseForceFlag(url.searchParams.get('force'));
  const res = await runLiveScoreSync(dateStr, force);
  return { status: 200, body: { ok: true, date: dateStr, ...res } };
}

async function handleGetPicks(url) {
  const dateStr = String(url.searchParams.get('date') || todayWatStr(0)).trim();
  if (!isValidCalendarDate(dateStr)) return { status: 400, body: { ok: false, error: 'Invalid YYYY-MM-DD.' } };
  const snap = await getSnapshot(dateStr);
  return { status: 200, body: { ok: true, date: dateStr, cards: snap && Array.isArray(snap.cards) ? snap.cards : [] } };
}

async function handleGetWindowPicks(url, pathname) {
  const dateStr = String(url.searchParams.get('date') || todayWatStr(0)).trim();
  if (!isValidCalendarDate(dateStr)) return { status: 400, body: { ok: false, error: 'Invalid YYYY-MM-DD.' } };
  const winParam = pathname.split('/').pop();
  const rawWin = String(winParam || '').trim().toLowerCase().replace(/[-_\s]+/g, ' ');
  const snap = await getSnapshot(dateStr);
  const matchingCards = [];
  for (const c of snap && Array.isArray(snap.cards) ? snap.cards : []) {
    if (String(c.market || '').toLowerCase().includes(rawWin)) matchingCards.push(c);
  }
  return { status: 200, body: { ok: true, date: dateStr, window: winParam, cards: matchingCards } };
}

async function handleCron(req, bodyData) {
  const url = new URL(req.url, 'http://localhost');
  if (CRON_SECRET) {
    const provided = req.headers['x-cron-secret'] || (req.headers.authorization || '').replace(/^Bearer\s+/i, '') || url.searchParams.get('secret') || '';
    if (String(provided) !== CRON_SECRET) return { status: 401, body: { ok: false, error: 'Unauthorised cron request' } };
  }
  const dateStr = String(url.searchParams.get('date') || bodyData?.date || todayWatStr(0)).trim();
  if (!isValidCalendarDate(dateStr)) return { status: 400, body: { ok: false, error: 'Invalid YYYY-MM-DD.' } };
  const force = parseForceFlag(url.searchParams.get('force') ?? bodyData?.force);
  const summary = await runCronCollection(dateStr, force);
  return { status: 200, body: { ok: true, ...summary } };
}

async function handleGetHistory() {
  const dates = await getHistoryDates();
  return { status: 200, body: { ok: true, dates } };
}

// SERVERLESS EXPORT ENTRYPOINT
module.exports = async function handler(req, res) {
  const url = new URL(req.url, 'http://' + (req.headers.host || 'localhost'));
  const pathname = url.pathname;

  let bodyData = null;
  if ((req.method === 'POST' || req.method === 'PUT') && req.headers['content-type']?.includes('application/json')) {
    try {
      const buffers = [];
      for await (const chunk of req) buffers.push(chunk);
      bodyData = JSON.parse(Buffer.concat(buffers).toString());
    } catch (e) {
      bodyData = {};
    }
  }

  try {
    let result = { status: 404, body: { ok: false, error: 'Not Found' } };

    if (pathname === '/api/health' || pathname === '/health') {
      result = await handleHealthCheck();
    } else if (pathname === '/api/today') {
      result = await handleGetToday(url);
    } else if (pathname === '/api/scores') {
      result = await handleGetScores(url);
    } else if (pathname === '/api/picks') {
      result = await handleGetPicks(url);
    } else if (pathname.startsWith('/api/picks/window/')) {
      result = await handleGetWindowPicks(url, pathname);
    } else if (pathname === '/api/cron') {
      result = await handleCron(req, bodyData);
    } else if (pathname === '/api/history') {
      result = await handleGetHistory();
    }

    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.statusCode = result.status;
    res.end(JSON.stringify(result.body));
  } catch (err) {
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.statusCode = 500;
    res.end(JSON.stringify({ ok: false, error: err.message || 'Internal Server Error' }));
  }
};