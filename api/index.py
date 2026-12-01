<!DOCTYPE html>
<html lang="en" class="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>GOALZONE247 — The Ultimate Goal Market Zone</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          colors: {
            surface: '#0b0f14',
            card: '#121821',
            cardAlt: '#17202c',
            accent: '#10b981',
          }
        }
      }
    };
  </script>
</head>
<body class="bg-surface text-slate-100 min-h-screen antialiased pb-20 text-[13px]">
  <div id="topAnchor"></div>

  <header class="sticky top-0 z-30 bg-surface/95 backdrop-blur border-b border-slate-800 px-3 py-2">
    <div class="max-w-5xl mx-auto flex flex-wrap items-center justify-between gap-2">
      <div>
        <div class="flex items-center gap-1.5">
          <span class="text-base font-extrabold tracking-tight text-white">GOALZONE247</span>
          <span class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
            WAT Live
          </span>
        </div>
        <p class="text-[11px] text-slate-400">The Ultimate Goal Market Zone • 20m Live Sync</p>
      </div>
      <div class="flex items-center gap-1.5">
        <input id="dateInput" type="date"
          class="bg-card border border-slate-700 rounded-md px-2 py-1 text-[11px] text-white" />
        <button id="syncBtn" onclick="syncScoresNow(true)"
          class="px-2.5 py-1 rounded-md bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-bold text-[11px] transition">
          Sync 20m
        </button>
      </div>
    </div>
    <div id="syncBanner" class="max-w-5xl mx-auto mt-1 text-[10px] text-slate-400 flex items-center justify-between gap-2">
      <span id="syncStatusText">Ready</span>
      <span id="countdownText">Next auto-sync: 20:00</span>
    </div>
  </header>

  <div id="toastBanner"
    class="fixed bottom-20 left-1/2 -translate-x-1/2 z-50 hidden px-3.5 py-1.5 rounded-lg bg-emerald-500 text-slate-950 font-bold text-xs shadow-lg">
  </div>

  <!-- Compact Up & Down Floating Navigation Buttons -->
  <div
    id="floatingNavGroup"
    aria-label="Scroll Up or Down"
    class="fixed bottom-2.5 right-2.5 z-40 flex flex-col gap-1"
  >
    <button
      id="scrollTopBtn"
      type="button"
      onclick="scrollToTopPage()"
      title="Scroll to Top"
      aria-label="Scroll to Top"
      class="w-7 h-7 rounded-full bg-emerald-500/85 hover:bg-emerald-400 active:scale-95 text-slate-950 font-extrabold text-xs shadow-md border border-emerald-300/40 flex items-center justify-center transition"
    >
      ↑
    </button>
    <button
      id="scrollBottomBtn"
      type="button"
      onclick="scrollToBottomPage()"
      title="Scroll to Bottom"
      aria-label="Scroll to Bottom"
      class="w-7 h-7 rounded-full bg-cardAlt/85 hover:bg-slate-700 active:scale-95 text-emerald-300 font-extrabold text-xs shadow-md border border-emerald-500/40 flex items-center justify-center transition"
    >
      ↓
    </button>
  </div>

  <main class="max-w-5xl mx-auto px-2.5 pt-3 space-y-4">
    <!-- Section 1: 2.50 Rollover -->
    <section class="bg-card border border-slate-800/90 rounded-xl p-2.5 space-y-2">
      <div class="flex flex-wrap items-center justify-between gap-1.5">
        <h2 class="text-sm font-bold text-white">2.50 Rollover Challenge</h2>
        <div class="flex gap-1.5">
          <button id="tabMorning" onclick="setRollSession('Morning')"
            class="px-2.5 py-1 rounded-md text-[11px] font-semibold bg-emerald-500 text-slate-950">
            Morning Rollover
          </button>
          <button id="tabEvening" onclick="setRollSession('Evening')"
            class="px-2.5 py-1 rounded-md text-[11px] font-semibold bg-cardAlt text-slate-300 border border-slate-700">
            Evening Rollover
          </button>
        </div>
      </div>
      <div class="flex gap-1.5">
        <button id="tabCard1" onclick="setRollSlot('1')"
          class="flex-1 py-1 rounded-md text-[11px] font-semibold border border-amber-400/60 bg-amber-400/10 text-amber-200">
          Card 1
        </button>
        <button id="tabCard2" onclick="setRollSlot('2')"
          class="flex-1 py-1 rounded-md text-[11px] font-semibold border border-slate-700 bg-cardAlt text-slate-300">
          Card 2
        </button>
      </div>
      <div id="rolloverContainer"></div>
    </section>

    <!-- Section 2: Time-Windowed & Mega Mix Accumulators -->
    <section class="space-y-2">
      <div>
        <h2 class="text-sm font-bold text-white">Time-Windowed &amp; Mega Mix Accumulators</h2>
        <p class="text-[11px] text-slate-400">
          Balanced mixed goal &amp; result markets (BTTS &ge; Over 2.5 &ge; Over 1.5) • Home/Away Over 1.5 stay on individual cards only.
        </p>
      </div>
      <div id="mixCardsContainer" class="grid grid-cols-1 md:grid-cols-2 gap-2.5"></div>
    </section>

    <!-- Section 3: Individual Market Accumulator Cards -->
    <section class="space-y-2">
      <div>
        <h2 class="text-sm font-bold text-white">Individual Market Cards</h2>
        <p class="text-[11px] text-slate-400">Dedicated slips per approved market with live minutes, scores &amp; settlement.</p>
      </div>
      <div id="marketCardsContainer" class="grid grid-cols-1 md:grid-cols-2 gap-2.5"></div>
    </section>

    <!-- Section 4: All Fixtures & Per-Market Settlement -->
    <section class="space-y-2">
      <div class="flex items-center justify-between">
        <h2 class="text-sm font-bold text-white">All Fixtures &amp; Market Settlement</h2>
        <span id="fixtureCountBadge" class="text-[11px] text-emerald-300 font-semibold">0 fixtures</span>
      </div>
      <div id="matchesContainer" class="space-y-2"></div>
    </section>
  </main>

  <div id="bottomAnchor" class="h-2"></div>

  <script>
    const TWENTY_MIN_MS = 20 * 60 * 1000;
    let currentData = { cards: [], matches: [] };
    const cardRegistry = new Map();
    let rollSession = 'Morning';
    let rollSlot = '1';
    let nextSyncAt = Date.now() + TWENTY_MIN_MS;

    function scrollToTopPage() {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }

    function scrollToBottomPage() {
      window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'smooth' });
    }

    function showToast(msg) {
      const el = document.getElementById('toastBanner');
      el.textContent = msg;
      el.classList.remove('hidden');
      clearTimeout(showToast._t);
      showToast._t = setTimeout(() => el.classList.add('hidden'), 2400);
    }

    function getDefaultDate() {
      const now = new Date();
      const lagos = new Date(now.toLocaleString('en-US', { timeZone: 'Africa/Lagos' }));
      const y = lagos.getFullYear();
      const m = String(lagos.getMonth() + 1).padStart(2, '0');
      const d = String(lagos.getDate()).padStart(2, '0');
      return `${y}-${m}-${d}`;
    }

    function formatDateAndTimeWAT(isoStr, fallbackDate) {
      if (!isoStr) return fallbackDate ? `${fallbackDate} • --:--` : '--:--';
      const dt = new Date(isoStr);
      if (isNaN(dt.getTime())) return String(isoStr);
      const datePart = dt.toLocaleDateString('en-GB', {
        timeZone: 'Africa/Lagos',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
      });
      const timePart = dt.toLocaleTimeString('en-GB', {
        timeZone: 'Africa/Lagos',
        hour: '2-digit',
        minute: '2-digit',
      });
      return `${datePart} • ${timePart} WAT`;
    }

    function oddSourceTag(src) {
      return src === 'bookmaker' ? '(Real)' : '(Est.)';
    }

    function isFinished(statusShort, statusLong) {
      const s = String(statusShort || statusLong || '').toUpperCase();
      return ['FT', 'AET', 'PEN', 'FINISHED', 'PST', 'CANC', 'ABD', 'AWD', 'WO'].includes(s);
    }

    function isLive(statusShort, statusLong) {
      const s = String(statusShort || statusLong || '').toUpperCase();
      return ['1H', '2H', 'HT', 'ET', 'LIVE', 'P', 'BT'].includes(s);
    }

    /**
     * Sort bucket order:
     * 0 = Live (top)
     * 1 = Upcoming (middle)
     * 2 = Finished (bottom)
     */
    function statusSortRank(item) {
      const sShort = item.status_short || '';
      const sLong = item.status || '';
      const badge = String(item.minute_badge || '').toUpperCase();

      if (isLive(sShort, sLong) || badge === 'HT' || badge === 'LIVE' || /^\d+'$/.test(badge)) {
        return 0;
      }
      if (isFinished(sShort, sLong) || badge === 'FT') {
        return 2;
      }
      return 1;
    }

    function compareMatchOrLegByStatus(a, b) {
      const rankDiff = statusSortRank(a) - statusSortRank(b);
      if (rankDiff !== 0) return rankDiff;

      const tA = a.kickoff_lagos || a.kickoff ? new Date(a.kickoff_lagos || a.kickoff).getTime() : 0;
      const tB = b.kickoff_lagos || b.kickoff ? new Date(b.kickoff_lagos || b.kickoff).getTime() : 0;
      if (tA !== tB) return tA - tB;

      return String(a.home || '').localeCompare(String(b.home || ''));
    }

    function minuteDisplay(item) {
      if (item.minute_badge) return item.minute_badge;
      const s = String(item.status_short || item.status || '').toUpperCase();
      if (isFinished(s, item.status)) return ['FT', 'AET', 'PEN'].includes(s) ? 'FT' : s;
      if (s === 'HT') return 'HT';
      if (isLive(s, item.status)) return item.elapsed != null ? `${item.elapsed}'` : 'LIVE';
      return 'Upcoming';
    }

    function settleMarket(marketName, hg, ag, statusShort, statusLong) {
      if (hg == null || ag == null) {
        return {
          label: isFinished(statusShort, statusLong) ? 'Finished' : minuteDisplay({ status_short: statusShort, status: statusLong }),
          cls: 'bg-slate-800 text-slate-300 border-slate-700',
        };
      }
      const h = Number(hg);
      const a = Number(ag);
      const tot = h + a;
      const finished = isFinished(statusShort, statusLong);

      let won = null;
      if (marketName === 'Over 1.5') won = tot >= 2 ? true : (finished ? false : null);
      else if (marketName === 'Over 2.5') won = tot >= 3 ? true : (finished ? false : null);
      else if (marketName === 'BTTS') won = (h >= 1 && a >= 1) ? true : (finished ? false : null);
      else if (marketName === 'Home Over 1.5') won = h >= 2 ? true : (finished ? false : null);
      else if (marketName === 'Away Over 1.5') won = a >= 2 ? true : (finished ? false : null);
      else if (marketName === 'Home Score Over 0.5') won = h >= 1 ? true : (finished ? false : null);
      else if (marketName === 'Away Score Over 0.5') won = a >= 1 ? true : (finished ? false : null);
      else if (marketName === 'First-Half Over 0.5') won = tot >= 1 ? true : (finished ? false : null);
      else if (marketName === 'Home Win (1)') won = finished ? (h > a) : (h > a ? true : null);
      else if (marketName === 'Away Win (2)') won = finished ? (a > h) : (a > h ? true : null);

      if (won === true) {
        return { label: 'Won', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' };
      }
      if (won === false) {
        return { label: 'Lost', cls: 'bg-rose-500/20 text-rose-300 border-rose-500/40'