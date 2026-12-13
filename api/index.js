const express = require('express');
const path = require('path');

const app = express();
const PORT = process.env.PORT || 3000;

const SUPABASE_URL = String(process.env.SUPABASE_URL || '').replace(/\/+$/, '');
const SUPABASE_KEY = String(
  process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_ANON_KEY || ''
);

const CACHE_TTL_SEC = 300; // 5 minutes
const MAX_DAILY_GOALAPI_CALLS = 1000;

app.use(express.json());
app.use(express.static(__dirname));

function todayWatStr() {
  const parts = {};
  for (const p of new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Africa/Lagos',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date())) {
    parts[p.type] = p.value;
  }
  return `${parts.year}-${parts.month}-${parts.day}`;
}

function computeMinuteBadge(statusShort, status, elapsed) {
  const sUp = String(statusShort || status || '').toUpperCase();
  if (['FT', 'AET', 'PEN', 'PENS', 'FINISHED', 'FINAL'].includes(sUp)) return 'FT';
  if (['PST', 'CANC', 'CANCELED', 'CANCELLED', 'ABD', 'POSTPONED'].includes(sUp)) return sUp;
  if (sUp === 'HT') return 'HT';
  if (['1H', '2H', 'ET', 'LIVE', 'P', 'BT', 'IN_PROGRESS'].includes(sUp)) {
    return elapsed !== null && elapsed !== undefined ? `${elapsed}'` : 'LIVE';
  }
  return 'Upcoming';
}

function hasSupabase() {
  return Boolean(SUPABASE_URL && SUPABASE_KEY);
}

async function sbRequest(endpoint, { method = 'GET', body = null, prefer = '' } = {}) {
  if (!hasSupabase()) return null;
  const headers = {
    apikey: SUPABASE_KEY,
    Authorization: `Bearer ${SUPABASE_KEY}`,
    'Content-Type': 'application/json',
  };
  if (prefer) headers.Prefer = prefer;

  const res = await fetch(`${SUPABASE_URL}/rest/v1/${endpoint}`, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    const txt = await res.text().catch(() => '');
    throw new Error(`Supabase ${method} ${endpoint} failed (${res.status}): ${txt}`);
  }
  if (res.status === 204) return [];
  const text = await res.text();
  return text ? JSON.parse(text) : [];
}

async function getBudgetInfo(todayStr) {
  if (!hasSupabase()) return { total_calls_used: 0 };
  const rows = await sbRequest(
    `sync_state?snapshot_date=eq.${encodeURIComponent(todayStr)}&select=calls_date,daily_calls_used`
  );
  const row = Array.isArray(rows) && rows[0] ? rows[0] : null;
  const used = row && row.calls_date === todayStr ? Number(row.daily_calls_used || 0) : 0;
  return { total_calls_used: used };
}

async function fetchLiveScoreItems(dateStr) {
  if (!hasSupabase()) return { items: [], upstreamCalled: false };
  const rows = await sbRequest(
    `live_scores?snapshot_date=eq.${encodeURIComponent(dateStr)}&select=*`
  );
  const items = (Array.isArray(rows) ? rows : []).map((r) => ({
    fixture_id: r.fixture_id,
    home: r.home,
    away: r.away,
    home_goals: r.home_goals,
    away_goals: r.away_goals,
    score: r.score || '',
    ht_home_goals: r.ht_home_goals,
    ht_away_goals: r.ht_away_goals,
    ht_score: r.ht_score,
    ft_score: r.ft_score,
    status: r.status,
    status_short: r.status_short,
    elapsed: r.elapsed,
    minute_badge:
      r.minute_badge || computeMinuteBadge(r.status_short, r.status, r.elapsed),
    statistics:
      r.statistics_json && typeof r.statistics_json === 'object' ? r.statistics_json : {},
    settlement_result: r.settlement_result,
  }));
  return { items, upstreamCalled: false };
}

async function persistLiveItems(dateStr, items) {
  if (!hasSupabase() || !Array.isArray(items) || !items.length) return;
  const nowIso = new Date().toISOString();
  const payload = items
    .map((it) => {
      const fid = String(it.fixture_id || `${it.home || ''}_${it.away || ''}`).trim();
      if (!fid) return null;
      const hg = it.home_goals ?? null;
      const ag = it.away_goals ?? null;
      const score = it.score || (hg !== null && ag !== null ? `${hg} - ${ag}` : '');
      const badge =
        it.minute_badge || computeMinuteBadge(it.status_short, it.status, it.elapsed);
      return {
        snapshot_date: dateStr,
        fixture_id: fid,
        home: String(it.home || ''),
        away: String(it.away || ''),
        home_goals: hg,
        away_goals: ag,
        score,
        ht_home_goals: it.ht_home_goals ?? null,
        ht_away_goals: it.ht_away_goals ?? null,
        ht_score: it.ht_score ?? null,
        ft_score: it.ft_score ?? null,
        status: it.status ?? null,
        status_short: it.status_short ?? null,
        elapsed: it.elapsed ?? null,
        minute_badge: badge,
        statistics_json:
          it.statistics && typeof it.statistics === 'object' ? it.statistics : {},
        settlement_result: it.settlement_result ?? null,
        updated_at: nowIso,
      };
    })
    .filter(Boolean);

  if (payload.length) {
    await sbRequest('live_scores?on_conflict=snapshot_date,fixture_id', {
      method: 'POST',
      body: payload,
      prefer: 'resolution=merge-duplicates,return=minimal',
    });
  }
}

async function mergeLiveScoresIntoSnapshot(dateStr, cards, matches) {
  if (!hasSupabase()) return { cards, matches };
  const rows = await sbRequest(
    `live_scores?snapshot_date=eq.${encodeURIComponent(dateStr)}&select=*`
  );
  if (!Array.isArray(rows) || !rows.length) return { cards, matches };

  const byId = new Map();
  const byPair = new Map();

  for (const r of rows) {
    const rec = {
      fixture_id: r.fixture_id,
      home_goals: r.home_goals,
      away_goals: r.away_goals,
      score: r.score || '',
      ht_home_goals: r.ht_home_goals,
      ht_away_goals: r.ht_away_goals,
      ht_score: r.ht_score,
      ft_score: r.ft_score,
      status: r.status,
      status_short: r.status_short,
      elapsed: r.elapsed,
      minute_badge: r.minute_badge,
      statistics:
        r.statistics_json && typeof r.statistics_json === 'object' ? r.statistics_json : {},
      settlement_result: r.settlement_result,
    };
    byId.set(String(r.fixture_id), rec);
    byPair.set(`${r.home}||${r.away}`, rec);
  }

  function applyRec(obj) {
    if (!obj || typeof obj !== 'object') return;
    const fid =
      obj.fixture_id !== undefined && obj.fixture_id !== null
        ? String(obj.fixture_id).trim()
        : '';
    const rec = (fid && byId.get(fid)) || byPair.get(`${obj.home || ''}||${obj.away || ''}`);
    if (!rec) return;
    for (const [k, v] of Object.entries(rec)) {
      if (v !== null && v !== undefined && k !== 'fixture_id') {
        obj[k] = v;
      }
    }
  }

  for (const m of matches) applyRec(m);
  for (const c of cards) {
    for (const leg of c.legs || []) applyRec(leg);
  }

  return { cards, matches };
}

app.get('/', (_req, res) => {
  res.sendFile(path.join(__dirname, 'index.html'));
});

app.get('/api/history', async (_req, res) => {
  try {
    if (!hasSupabase()) return res.json({ dates: [] });
    const rows = await sbRequest(
      'daily_snapshots?select=snapshot_date&order=snapshot_date.desc&limit=30'
    );
    const dates = (Array.isArray(rows) ? rows : []).map((r) => r.snapshot_date);
    res.json({ dates });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message, dates: [] });
  }
});

app.get('/api/today', async (req, res) => {
  const dateStr = String(req.query.date || todayWatStr()).trim();
  const todayStr = todayWatStr();
  try {
    let cards = [];
    let matches = [];
    if (hasSupabase()) {
      const rows = await sbRequest(
        `daily_snapshots?snapshot_date=eq.${encodeURIComponent(dateStr)}&select=cards_json,matches_json`
      );
      const snap = Array.isArray(rows) && rows[0] ? rows[0] : null;
      if (snap) {
        cards = Array.isArray(snap.cards_json) ? snap.cards_json : [];
        matches = Array.isArray(snap.matches_json) ? snap.matches_json : [];
      }
    }
    const merged = await mergeLiveScoresIntoSnapshot(dateStr, cards, matches);
    const budget = await getBudgetInfo(todayStr);
    res.json({
      ok: true,
      date: dateStr,
      cards: merged.cards,
      matches: merged.matches,
      daily_budget: budget,
      max_daily_goalapi_calls: MAX_DAILY_GOALAPI_CALLS,
    });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.get('/api/scores', async (req, res) => {
  const dateStr = String(req.query.date || todayWatStr()).trim();
  const force = ['1', 'true', 'yes'].includes(String(req.query.force || '').toLowerCase());
  const nowSec = Date.now() / 1000;
  const todayStr = todayWatStr();

  try {
    let state = null;
    if (hasSupabase()) {
      const rows = await sbRequest(
        `sync_state?snapshot_date=eq.${encodeURIComponent(dateStr)}&select=last_sync_epoch,calls_date,daily_calls_used`
      );
      state = Array.isArray(rows) && rows[0] ? rows[0] : null;
    }

    const lastSync = state ? Number(state.last_sync_epoch || 0) : 0;
    const elapsedSinceSync = nowSec - lastSync;
    const isFresh = !force && lastSync > 0 && elapsedSinceSync < CACHE_TTL_SEC;

    let items = [];
    let nextUpdateInSec = CACHE_TTL_SEC;
    let cached = false;

    if (isFresh) {
      const out = await fetchLiveScoreItems(dateStr);
      items = out.items;
      nextUpdateInSec = Math.max(5, Math.floor(CACHE_TTL_SEC - elapsedSinceSync));
      cached = true;
    } else {
      const out = await fetchLiveScoreItems(dateStr);
      items = out.items;
      await persistLiveItems(dateStr, items);

      const prevUsed =
        state && state.calls_date === todayStr ? Number(state.daily_calls_used || 0) : 0;
      const newUsed = prevUsed + (out.upstreamCalled ? 1 : 0);

      if (hasSupabase()) {
        await sbRequest('sync_state?on_conflict=snapshot_date', {
          method: 'POST',
          body: [
            {
              snapshot_date: dateStr,
              last_sync_epoch: nowSec,
              calls_date: todayStr,
              daily_calls_used: newUsed,
            },
          ],
          prefer: 'resolution=merge-duplicates,return=minimal',
        });
      }

      nextUpdateInSec = CACHE_TTL_SEC;
      cached = false;
    }

    const budget = await getBudgetInfo(todayStr);
    res.json({
      ok: true,
      date: dateStr,
      cached,
      next_update_in_sec: nextUpdateInSec,
      items,
      daily_budget: budget,
      max_daily_goalapi_calls: MAX_DAILY_GOALAPI_CALLS,
    });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.listen(PORT, '0.0.0.0', () => {
  console.log(`GOALZONE247 Node.js server listening on ${PORT}`);
});
