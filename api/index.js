const fs = require("fs");
const path = require("path");
const SUPABASE_URL = (process.env.SUPABASE_URL || "").trim().replace(/\/+$/, "");
const SUPABASE_SERVICE = (process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_ANON_KEY || "").trim();
const GOAL_API_KEY = (process.env.GOAL_API_KEY || "").trim();
const GOAL_API_BASE_URL = "https://api.goal-api.com/v1";
const API_FOOTBALL_KEY = (process.env.API_FOOTBALL_KEY || process.env.APIFOOTBALL_KEY || process.env.API_SPORTS_KEY || "").trim();
const APIFOOTBALL_BASE_URL = "https://v3.football.api-sports.io";
const REQUEST_TIMEOUT_MS = 12000;
const MAX_TOTAL_GOALAPI_CALLS_PER_DAY = 1000;
const LIVE_SCORE_INTERVAL_SEC = 300;
const MAX_LIVE_SCORE_CALLS_PER_DAY = 180;
const STANDINGS_CACHE_TTL_SEC = 72 * 3600;
const HISTORY_RETENTION_DAYS = 10;
const ODDS_MATCH_MAX_DIFF_HOURS = 2.5;
const CAPPED_148_MARKETS = new Set(["Over 2.5","BTTS","Home Over 1.5","Away Over 1.5","First-Half Over 1.5","Total Corners Over 8.5","Home Shots on Target Over 3.5","Total Shots Over 15.5","Total Cards Over 3.5"]);
const CAPPED_148_MIN = 1.30;
const CAPPED_148_MAX = 1.48;
const LIVE_STATUS_CODES = new Set(["1H","2H","HT","ET","LIVE","P","BT","IN_PROGRESS"]);
const FINISHED_STATUS_CODES = new Set(["FT","AET","PEN","PENS","PST","CANC","ABD","AWD","WO","FINAL","POSTPONED","CANCELED","CANCELLED"]);
const ALL_APPROVED_MARKETS = ["Over 1.5","Over 2.5","BTTS","Home Over 1.5","Away Over 1.5","First-Half Over 0.5","First-Half Over 1.5","Home Score Over 0.5","Away Score Over 0.5","Total Corners Over 8.5","Home Shots on Target Over 3.5","Total Shots Over 15.5","Total Cards Over 3.5"];
const MIX_ALLOWED_MARKETS = ["Over 1.5","Over 2.5","First-Half Over 1.5","First-Half Over 0.5","Home Score Over 0.5","Away Score Over 0.5","Total Corners Over 8.5","Home Shots on Target Over 3.5","Total Shots Over 15.5","Total Cards Over 3.5","BTTS"];
const TEAM_STOPWORDS = new Set(["fc","cf","sc","ac","as","afc","fk","sk","nk","bk","cd","sd","rc","ud","sv","bv","vfb","fsv","ssc","us","real","club","de","del","la","las","los","el","atletico","atl","balompie","sporting","inter","united","utd","city"]);
const CACHE = new Map();
function cacheGet(k){const it=CACHE.get(k);if(!it)return null;if(Date.now()>it.exp){CACHE.delete(k);return null;}return it.val;}
function cacheSet(k,val,ttlSec=86400){CACHE.set(k,{exp:Date.now()+ttlSec*1000,val});}
function lagosDateParts(dateObj=new Date()){
  const fmt=new Intl.DateTimeFormat("en-CA",{timeZone:"Africa/Lagos",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
  const parts={};for(const p of fmt.formatToParts(dateObj))parts[p.type]=p.value;
  const hour=parts.hour==="24"?"00":parts.hour;
  return {dateStr:parts.year+"-"+parts.month+"-"+parts.day,hour:parseInt(hour,10),isoLagos:parts.year+"-"+parts.month+"-"+parts.day+"T"+hour+":"+parts.minute+":"+parts.second+"+01:00"};
}
function localToday(){return lagosDateParts(new Date()).dateStr;}
function validDate(v){return /^\d{4}-\d{2}-\d{2}$/.test(String(v||""))&&!Number.isNaN(Date.parse(v+"T00:00:00Z"));}
function cleanGoalVal(val){if(typeof val==="boolean"||val===null||val===undefined||val==="")return null;const n=Number(val);return Number.isInteger(n)?n:null;}
function formatScore(hg,ag){const h=cleanGoalVal(hg);const a=cleanGoalVal(ag);return h!==null&&a!==null?h+" - "+a:"";}
async function fetchWithTimeout(url,options={},timeoutMs=REQUEST_TIMEOUT_MS){
  const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),timeoutMs);
  try{return await fetch(url,{...options,signal:controller.signal});}finally{clearTimeout(timer);}
}
function cleanSupabaseUrl(){return SUPABASE_URL.endsWith("/rest/v1")?SUPABASE_URL.slice(0,-8):SUPABASE_URL;}
function supabaseEnabled(){return Boolean(SUPABASE_URL&&SUPABASE_SERVICE);}
async function sbRequest(method,table,query="",data=null,prefer=null){
  if(!SUPABASE_URL||!SUPABASE_SERVICE)return {error:"Supabase not configured"};
  let url=cleanSupabaseUrl()+"/rest/v1/"+table;if(query)url+="?"+query;
  const headers={apikey:SUPABASE_SERVICE,Authorization:"Bearer "+SUPABASE_SERVICE,"Content-Type":"application/json"};
  if(prefer)headers.Prefer=prefer;
  let lastErr="";
  for(let attempt=0;attempt<3;attempt++){
    try{
      const resp=await fetchWithTimeout(url,{method,headers,body:data!==null?JSON.stringify(data):undefined});
      const text=await resp.text();
      if(resp.status>=400)return {error:"Supabase HTTP "+resp.status+": "+text};
      if(!text)return {ok:true,status:resp.status};
      try{return JSON.parse(text);}catch{return {ok:true,body:text,status:resp.status};}
    }catch(e){lastErr=String(e.message||e);if(attempt<2)await new Promise(r=>setTimeout(r,400*(attempt+1)));}
  }
  return {error:lastErr};
}
function defaultBudget(d){return {budget_date:d,fixture_calls_used:0,odds_pages_used:0,live_score_calls_used:0,total_calls_used:0,fetched_fixture_dates:[],odds_fetched_for_today:false,last_live_sync_at:"",updated_at:new Date().toISOString()};}
async function sbGetBudget(d,bypassCache=false){
  if(!bypassCache){const c=cacheGet("budget:"+d);if(c)return c;}
  if(supabaseEnabled()){
    const rows=await sbRequest("GET","goalzone_api_budget","budget_date=eq."+encodeURIComponent(d)+"&select=*&limit=1",null,"return=representation");
    if(Array.isArray(rows)&&rows.length){
      const r=rows[0];
      const b={budget_date:d,fixture_calls_used:Number(r.fixture_calls_used||0),odds_pages_used:Number(r.odds_pages_used||0),live_score_calls_used:Number(r.live_score_calls_used||0),total_calls_used:Number(r.fixture_calls_used||0)+Number(r.live_score_calls_used||0),fetched_fixture_dates:r.fetched_fixture_dates||[],odds_fetched_for_today:Boolean(Number(r.odds_pages_used||0)>0||r.odds_fetched_for_today),last_live_sync_at:r.last_live_sync_at||"",updated_at:r.updated_at||""};
      cacheSet("budget:"+d,b,60);return b;
    }
  }
  const fresh=defaultBudget(d);cacheSet("budget:"+d,fresh,30);return fresh;
}
async function sbSaveBudget(budget){
  budget.fixture_calls_used=Number(budget.fixture_calls_used||0);budget.live_score_calls_used=Number(budget.live_score_calls_used||0);budget.odds_pages_used=Number(budget.odds_pages_used||0);
  budget.odds_fetched_for_today=Boolean(budget.odds_pages_used>0||budget.odds_fetched_for_today);budget.total_calls_used=budget.fixture_calls_used+budget.live_score_calls_used;budget.updated_at=new Date().toISOString();
  cacheSet("budget:"+budget.budget_date,budget,60);
  if(supabaseEnabled()){const res=await sbRequest("POST","goalzone_api_budget","on_conflict=budget_date",budget,"resolution=merge-duplicates,return=minimal");if(res&&res.error)return String(res.error);}
  return null;
}
function remainingGoalApiBudget(b){return Math.max(0,MAX_TOTAL_GOALAPI_CALLS_PER_DAY-Number(b.fixture_calls_used||0)-Number(b.live_score_calls_used||0));}
function remainingLiveScoreBudget(b){return Math.max(0,MAX_LIVE_SCORE_CALLS_PER_DAY-Number(b.live_score_calls_used||0));}
async function getCachedStandings72h(leagueId){
  const ck="std72:"+leagueId;const mem=cacheGet(ck);if(mem)return mem;
  if(!supabaseEnabled())return null;
  const rows=await sbRequest("GET","goalzone_standings_cache","league_id=eq."+encodeURIComponent(String(leagueId))+"&select=standings,updated_at&limit=1",null,"return=representation");
  if(Array.isArray(rows)&&rows.length){const row=rows[0];if(row.updated_at&&row.standings){const ageSec=Math.max(0,(Date.now()-Date.parse(row.updated_at))/1000);if(ageSec<STANDINGS_CACHE_TTL_SEC){cacheSet(ck,row.standings,Math.floor(STANDINGS_CACHE_TTL_SEC-ageSec));return row.standings;}}}
  return null;
}
async function saveCachedStandings72h(leagueId,standingsData){if(!standingsData)return;cacheSet("std72:"+leagueId,standingsData,STANDINGS_CACHE_TTL_SEC);if(!supabaseEnabled())return;await sbRequest("POST","goalzone_standings_cache","on_conflict=league_id",{league_id:String(leagueId),standings:standingsData,updated_at:new Date().toISOString()},"resolution=merge-duplicates,return=minimal");}
function sanitizeSnapshotMatches(matches,cards){
  const clean=[];const smap=new Map();
  for(const m of matches||[]){const item={...m};const hg=cleanGoalVal(item.home_goals);const ag=cleanGoalVal(item.away_goals);item.home_goals=hg;item.away_goals=ag;item.score=formatScore(hg,ag);clean.push(item);if(item.fixture_id)smap.set(String(item.fixture_id),[hg,ag,item.score]);}
  const cleanCards=[];
  for(const c of cards||[]){const cp={...c};cp.legs=(cp.legs||[]).map(leg=>{const lc={...leg};const fid=String(lc.fixture_id||"");let hg,ag,sc;if(fid&&smap.has(fid)){const v=smap.get(fid);hg=v[0];ag=v[1];sc=v[2];}else{hg=cleanGoalVal(lc.home_goals);ag=cleanGoalVal(lc.away_goals);sc=formatScore(hg,ag);}lc.home_goals=hg;lc.away_goals=ag;lc.score=sc;return lc;});cleanCards.push(cp);}
  return [clean,cleanCards];
}
async function pruneOldSnapshots10Days(ref){if(!supabaseEnabled()||!validDate(ref))return;const dt=new Date(ref+"T00:00:00Z");dt.setUTCDate(dt.getUTCDate()-(HISTORY_RETENTION_DAYS-1));const cutoff=dt.toISOString().slice(0,10);await sbRequest("DELETE","goalzone_daily_snapshots","snapshot_date=lt."+encodeURIComponent(cutoff),null,"return=minimal");}
async function sbListHistoryDates(limit=HISTORY_RETENTION_DAYS){if(!supabaseEnabled())return [];const lim=Math.max(1,Math.min(limit,30));const rows=await sbRequest("GET","goalzone_daily_snapshots","select=snapshot_date&order=snapshot_date.desc&limit="+lim,null,"return=representation");if(Array.isArray(rows))return rows.map(r=>String(r.snapshot_date)).filter(Boolean).slice(0,HISTORY_RETENTION_DAYS);return [];}
async function sbUpsertSnapshot(dateStr,payload){const sc=sanitizeSnapshotMatches(payload.matches||[],payload.cards||[]);const cm=sc[0];const cc=sc[1];const sp={...payload,matches:cm,cards:cc};CACHE.delete("snapshot:"+dateStr);cacheSet("snapshot:"+dateStr,sp,86400);if(!supabaseEnabled())return "Supabase env vars missing";const row={snapshot_date:dateStr,timezone:sp.timezone||"Africa/Lagos",source:sp.source||"GoalAPI + API-Football Odds Only",cards:cc,matches:cm,standings:{},updated_at:new Date().toISOString()};const res=await sbRequest("POST","goalzone_daily_snapshots","on_conflict=snapshot_date",row,"resolution=merge-duplicates,return=minimal");if(res&&res.error)return String(res.error);await pruneOldSnapshots10Days(dateStr);return null;}
async function sbGetSnapshot(dateStr){const cached=cacheGet("snapshot:"+dateStr);if(cached&&Array.isArray(cached.matches)&&cached.matches.length){const sc=sanitizeSnapshotMatches(cached.matches,cached.cards||[]);return {...cached,matches:sc[0],cards:sc[1]};}if(!supabaseEnabled())return cached||null;const rows=await sbRequest("GET","goalzone_daily_snapshots","snapshot_date=eq."+encodeURIComponent(dateStr)+"&select=*&limit=1",null,"return=representation");if(Array.isArray(rows)&&rows.length){const r=rows[0];const sc=sanitizeSnapshotMatches(r.matches||[],r.cards||[]);const snap={date:String(r.snapshot_date||dateStr),timezone:r.timezone||"Africa/Lagos",source:r.source||"Supabase",cards:sc[1],matches:sc[0],standings:{}};cacheSet("snapshot:"+dateStr,snap,3600);return snap;}return null;}

async function goalApiRequestEnvelope(endpointPath){
  if(!GOAL_API_KEY) return [null,null,"GOAL_API_KEY is not set."];
  const fullUrl=GOAL_API_BASE_URL+"/"+endpointPath.replace(/^\/+/,"");
  try{
    const resp=await fetchWithTimeout(fullUrl,{headers:{"x-api-key":GOAL_API_KEY,Authorization:"Bearer "+GOAL_API_KEY,Accept:"application/json"}});
    const text=await resp.text();
    if(resp.status>=400) return [null,null,"GoalAPI HTTP "+resp.status+" on "+fullUrl+": "+text.replace(/\n/g," ").slice(0,140)];
    const jdata=JSON.parse(text);
    if(jdata&&typeof jdata==="object"&&!Array.isArray(jdata)){
      if(jdata.error) return [null,null,String(jdata.error)];
      let rows = jdata;
      if(Array.isArray(jdata.data)) rows = jdata.data;
      let pagination = null;
      if(jdata.pagination&&typeof jdata.pagination==="object") pagination = jdata.pagination;
      return [rows,pagination,null];
    }
    return [jdata,null,null];
  }catch(e){ return [null,null,"GoalAPI error on "+fullUrl+": "+(e.message||e)]; }
}
async function goalApiGet(endpointPath){ const out=await goalApiRequestEnvelope(endpointPath); return [out[0],out[2]]; }
async function goalApiFetchAllPages(basePath,budget,counterField="fixture_calls_used",maxPages=15,pageSize=100){
  const collected=[]; const seenIds=new Set(); const sep=basePath.includes("?")?"&":"?"; let offset=0; let callsMade=0;
  for(let pageIdx=0;pageIdx<maxPages;pageIdx++){
    if(remainingGoalApiBudget(budget)<=0) break;
    const pagedPath=basePath+sep+"offset="+offset;
    const out=await goalApiRequestEnvelope(pagedPath); const rows=out[0]; const pagination=out[1]; const err=out[2];
    budget[counterField]=Number(budget[counterField]||0)+1; callsMade+=1;
    if(err) return [collected,callsMade,err];
    if(!Array.isArray(rows)||rows.length===0) return [collected,callsMade,null];
    let added=0; for(const item of rows){ const id=item&&item.id!==undefined&&item.id!==null?String(item.id):null; if(id&&seenIds.has(id)) continue; if(id) seenIds.add(id); collected.push(item); added+=1; }
    if(added===0) break;
    if(pagination&&typeof pagination==="object"){ if(pagination.hasMore===false) break; const total=Number(pagination.total); const nextOffset=offset+rows.length; if(Number.isFinite(total)&&total>0&&nextOffset>=total) break; if(pagination.hasMore!==true&&rows.length<pageSize) break; offset=nextOffset; }
    else { if(rows.length<pageSize) break; offset+=rows.length; }
  }
  return [collected,callsMade,null];
}
function mapGoalStatus(raw){
  const st=String(raw.matchStatus||"").toUpperCase(); const live=String(raw.matchLive||"0")==="1"; const period=String(raw.matchPeriod||"").toUpperCase();
  if(["FINISHED","FT","FULL_TIME","FULLTIME","MATCH_FINISHED"].includes(st)) return "FT";
  if(st==="HALF_TIME"||st==="HT") return "HT";
  if(live){ if(period.includes("SECOND")||period==="2H") return "2H"; return "1H"; }
  if(["NOT_STARTED","SCHEDULED","NS","TBD","UPCOMING"].includes(st)) return "NS";
  return "NS";
}
function normalizeGoalFixture(raw){
  const homeObj=raw.homeTeam&&typeof raw.homeTeam==="object"?raw.homeTeam:{}; const awayObj=raw.awayTeam&&typeof raw.awayTeam==="object"?raw.awayTeam:{}; const leagueObj=raw.league&&typeof raw.league==="object"?raw.league:{};
  const scObj=raw.score&&typeof raw.score==="object"?raw.score:{};
  return {
    league:{id:raw.leagueId||leagueObj.id,name:raw.leagueName||leagueObj.name||"",country:raw.countryName||(raw.country&&raw.country.name)||""},
    fixture:{id:raw.id,date:raw.kickoffUtc||(raw.matchDate+"T"+(raw.matchTime||"00:00")+":00.000Z"),status:{short:mapGoalStatus(raw),long:String(raw.matchStatus||""),elapsed:raw.matchElapsed!==undefined?raw.matchElapsed:(raw.elapsed!==undefined?raw.elapsed:null)}},
    teams:{home:{name:raw.homeTeamName||homeObj.name||""},away:{name:raw.awayTeamName||awayObj.name||""}},
    goals:{home:raw.homeTeamScore!==undefined?raw.homeTeamScore:raw.homeScore,away:raw.awayTeamScore!==undefined?raw.awayTeamScore:raw.awayScore},
    _htHome: cleanGoalVal(raw.homeTeamHalftimeScore),
    _htAway: cleanGoalVal(raw.awayTeamHalftimeScore),
    _htRaw: (raw.homeTeamHalftimeScore!==null&&raw.homeTeamHalftimeScore!==undefined&&raw.awayTeamHalftimeScore!==null&&raw.awayTeamHalftimeScore!==undefined) ? (String(raw.homeTeamHalftimeScore)+" - "+String(raw.awayTeamHalftimeScore)) : (scObj.halftime || null),
    _ftRaw: scObj.fulltime || raw.fulltimeScore || raw.ftScore || raw.fullTimeScore || null,
    _league_id: raw.leagueId||leagueObj.id,
    _standings: raw._standings||[],
  };
}
function normalizeGoalStandings(rows){
  const arr=Array.isArray(rows)?rows:(rows&&Array.isArray(rows.standings)?rows.standings:[]);
  return arr.map(r=>{
    const teamName=String(r.teamName||r.team_name||(r.team&&r.team.name)||r.name||"");
    const played=Number(r.played!==undefined?r.played:(r.matches_played!==undefined?r.matches_played:(r.games!==undefined?r.games:(r.mp||0))));
    const gf=Number(r.goalsFor!==undefined?r.goalsFor:(r.goals_for!==undefined?r.goals_for:(r.gf!==undefined?r.gf:((r.goals&&r.goals.for)||0))));
    const ga=Number(r.goalsAgainst!==undefined?r.goalsAgainst:(r.goals_against!==undefined?r.goals_against:(r.ga!==undefined?r.ga:((r.goals&&r.goals.against)||0))));
    const home=r.home||{}; const away=r.away||{};
    return {team:{name:teamName},rank:Number(r.position!==undefined?r.position:(r.rank||0))||null,position:Number(r.position!==undefined?r.position:(r.rank||0))||null,played,goals_for:gf,goals_against:ga,gf,ga,home:{played:Number(home.played!==undefined?home.played:played),goals_for:Number(home.goalsFor!==undefined?home.goalsFor:(home.gf!==undefined?home.gf:gf)),goals_against:Number(home.goalsAgainst!==undefined?home.goalsAgainst:(home.ga!==undefined?home.ga:ga))},away:{played:Number(away.played!==undefined?away.played:played),goals_for:Number(away.goalsFor!==undefined?away.goalsFor:(away.gf!==undefined?away.gf:gf)),goals_against:Number(away.goalsAgainst!==undefined?away.goalsAgainst:(away.ga!==undefined?away.ga:ga))}};
  });
}
async function goalApiFetchAllForDate(dateStr,budget){
  const out=await goalApiFetchAllPages("fixtures?from="+encodeURIComponent(dateStr)+"&to="+encodeURIComponent(dateStr),budget,"fixture_calls_used",15,50);
  const goalFixtures=out[0]; const fixtureCalls=out[1]; const err=out[2];
  let callsMade=fixtureCalls;
  if(err&&!goalFixtures.length){ await sbSaveBudget(budget); return [[],[err],callsMade]; }
  const leagueIds=[]; for(const f of goalFixtures){ const lid=f.leagueId||(f.league&&f.league.id); if(lid&&!leagueIds.includes(lid)) leagueIds.push(lid); }
  const standingsByLeague={}; const uncachedIds=[];
  for(const lid of leagueIds){ const cachedStd=await getCachedStandings72h(String(lid)); if(cachedStd) standingsByLeague[String(lid)]=cachedStd; else uncachedIds.push(lid); }
  for(let i=0;i<uncachedIds.length;i+=8){
    if(remainingGoalApiBudget(budget)<=0) break;
    const batch=uncachedIds.slice(i,i+8);
    const results=await Promise.all(batch.map(async(lid)=>{
      let callsForLid=0; const g1=await goalApiGet("leagues/"+lid+"/standings"); let rows=g1[0]; callsForLid+=1;
      if(!rows||(Array.isArray(rows)&&!rows.length)){ const g2=await goalApiGet("standings/"+lid); callsForLid+=1; rows=g2[0]; }
      return [lid,normalizeGoalStandings(rows),callsForLid];
    }));
    for(const res of results){ const lid=res[0]; const rows=res[1]; const callsForLid=res[2]; callsMade+=callsForLid; budget.fixture_calls_used=Number(budget.fixture_calls_used||0)+callsForLid; if(rows&&rows.length){ standingsByLeague[String(lid)]=rows; await saveCachedStandings72h(String(lid),rows); } }
  }
  const fixtures=goalFixtures.map(f=>{ const n=normalizeGoalFixture(f); n._standings=standingsByLeague[String(n._league_id)]||[]; return n; });
  const fetched=Array.isArray(budget.fetched_fixture_dates)?[...budget.fetched_fixture_dates]:[]; if(!fetched.includes(dateStr)&&fixtures.length) fetched.push(dateStr); budget.fetched_fixture_dates=fetched; await sbSaveBudget(budget);
  return [fixtures,err?[err]:[],callsMade];
}
async function apifootballGetOddsForDate(dateStr,budget){
  if(!API_FOOTBALL_KEY) return [{byKey:{},entries:[]},"API_FOOTBALL_KEY is not set."];
  const byKey={}; const entries=[]; let page=1;
  while(page<=20){
    try{
      const resp=await fetchWithTimeout(APIFOOTBALL_BASE_URL+"/odds?date="+encodeURIComponent(dateStr)+"&page="+page,{headers:{"x-apisports-key":API_FOOTBALL_KEY}});
      if(resp.status>=400){ const txt=await resp.text(); return [{byKey,entries},"API-Football odds HTTP "+resp.status+": "+txt.slice(0,160)]; }
      const payload=await resp.json(); const rows=payload.response||[]; budget.odds_pages_used=Number(budget.odds_pages_used||0)+1; if(!rows.length) break;
      for(const item of rows){
        const teams=item.teams||(item.fixture&&item.fixture.teams)||{}; const h=String((teams.home&&teams.home.name)||""); const a=String((teams.away&&teams.away.name)||""); if(!h||!a) continue;
        const hn=normTeamKey(h); const an=normTeamKey(a); const kickoffIso=String((item.fixture&&item.fixture.date)||""); let kickoffMs=null; let lagosDate=dateStr;
        if(kickoffIso&&!Number.isNaN(Date.parse(kickoffIso))){ const dt=new Date(kickoffIso); kickoffMs=dt.getTime(); lagosDate=lagosDateParts(dt).dateStr; }
        const key=hn+"|"+an+"|"+lagosDate; const marketMap={};
        for(const bm of item.bookmakers||[]){ for(const bet of bm.bets||[]){ const label=String(bet.name||"").toLowerCase(); for(const v of bet.values||[]){ const val=String(v.value||""); const oddF=parseFloat(v.odd); if(!Number.isFinite(oddF)||oddF<=1.0) continue; let mkt=null; if(label.includes("over/under")||label.includes("goals over/under")){ if(val==="Over 1.5") mkt="Over 1.5"; else if(val==="Over 2.5") mkt="Over 2.5"; } else if(label.includes("both teams to score")||label.includes("btts")){ if(val.toLowerCase()==="yes") mkt="BTTS"; } else if(label.includes("home team total")||label.includes("home over")){ if(val==="Over 1.5") mkt="Home Over 1.5"; } else if(label.includes("away team total")||label.includes("away over")){ if(val==="Over 1.5") mkt="Away Over 1.5"; } if(mkt&&marketMap[mkt]===undefined) marketMap[mkt]=oddF; } } }
        if(Object.keys(marketMap).length){ byKey[key]={...(byKey[key]||{}),...marketMap}; entries.push({hNorm:hn,aNorm:an,hTokens:new Set(hn.split(" ").filter(Boolean)),aTokens:new Set(an.split(" ").filter(Boolean)),lagosDate,kickoffMs,markets:marketMap}); }
      }
      const paging=payload.paging||{}; const total=Number(paging.total||1); const current=Number(paging.current||page); if(current>=total) break; page+=1;
    }catch(e){ return [{byKey,entries},"API-Football odds error: "+(e.message||e)]; }
  }
  return [{byKey,entries},null];
}
function singleSideSimilarity(targetNorm,targetTokens,candNorm,candTokens){
  if(!targetNorm||!candNorm) return 0; if(targetNorm===candNorm) return 3;
  const overlap=[...targetTokens].filter(t=>candTokens.has(t)).length; const minLen=Math.min(targetTokens.size,candTokens.size);
  if(minLen>=2&&overlap>=2) return 2+overlap*0.25; if(minLen===1&&overlap===1) return 1.5; return 0;
}
function resolveRealOddsForGoalMatch(oddsStore,homeName,awayName,dateStr,kickoffMs){
  if(!oddsStore||typeof oddsStore!=="object") return {}; const byKey=oddsStore.byKey||{}; const entries=oddsStore.entries||[];
  const hn=normTeamKey(homeName); const an=normTeamKey(awayName); if(!hn||!an) return {};
  const exact=byKey[hn+"|"+an+"|"+dateStr]; if(exact&&Object.keys(exact).length) return exact;
  const ht=new Set(hn.split(" ").filter(Boolean)); const at=new Set(an.split(" ").filter(Boolean)); let best=null; let bestScore=0; let tied=false;
  for(const e of entries){ if(e.lagosDate!==dateStr) continue; if(kickoffMs&&e.kickoffMs){ const dh=Math.abs(kickoffMs-e.kickoffMs)/3600000; if(dh>ODDS_MATCH_MAX_DIFF_HOURS) continue; } const hSim=singleSideSimilarity(hn,ht,e.hNorm,e.hTokens); const aSim=singleSideSimilarity(an,at,e.aNorm,e.aTokens); if(hSim<1.5||aSim<1.5) continue; let score=hSim+aSim; if(kickoffMs&&e.kickoffMs){ const dh=Math.abs(kickoffMs-e.kickoffMs)/3600000; score+=Math.max(0,1-dh/ODDS_MATCH_MAX_DIFF_HOURS); } if(score>bestScore+0.01){ bestScore=score; best=e.markets; tied=false; } else if(Math.abs(score-bestScore)<=0.01){ tied=true; } }
  if(tied) return {}; return best||{};
}

function normTeamKey(name){
  const ascii=String(name||"").normalize("NFKD").replace(/[\u0300-\u036f]/g,"").toLowerCase().replace(/[^a-z0-9\s]/g," ");
  let tokens=ascii.split(/\s+/).filter(t=>t&&!TEAM_STOPWORDS.has(t)&&t.length>1); if(!tokens.length) tokens=ascii.split(/\s+/).filter(t=>t&&!TEAM_STOPWORDS.has(t)); return tokens.length?tokens.join(" "):ascii.trim().replace(/\s+/g," ");
}
function parseKickoffDate(s){ const raw=String(s||"").trim(); if(/^\d+$/.test(raw)){ let ts=Number(raw); if(ts>10000000000) ts=Math.floor(ts/1000); return new Date(ts*1000); } const normalized=/[zZ]|[+-]\d{2}:?\d{2}$/.test(raw)?raw:raw+"Z"; const d=new Date(normalized); if(Number.isNaN(d.getTime())) throw new Error("Invalid kickoff"); return d; }
function lagosWindowName(hour){ if(hour>=0&&hour<6) return "midnight"; if(hour>=6&&hour<13) return "morning"; if(hour>=13&&hour<17) return "afternoon"; if(hour>=17&&hour<22) return "evening"; return "late_night"; }
function poissonOverProb(exp,line){ const lam=Math.max(exp,0.2); const kmax=Math.floor(line); let term=Math.exp(-lam); let cdf=term; for(let k=1;k<=kmax;k++){ term=(term*lam)/k; cdf+=term; } return Math.round(Math.max(0,Math.min(1,1-cdf))*10000)/10000; }
function simpleHash(str){ let h=0; for(let i=0;i<str.length;i++){ h=(Math.imul(31,h)+str.charCodeAt(i))|0; } return Math.abs(h); }
function estimatedOdd(mkt,prob,seed,floor,cap){ const lo=CAPPED_148_MARKETS.has(mkt)?CAPPED_148_MIN:floor; const hi=CAPPED_148_MARKETS.has(mkt)?Math.min(CAPPED_148_MAX,cap,1.48):cap; if(hi<=lo) return Math.round(lo*100)/100; const p=Math.max(0.35,Math.min(0.95,prob)); const pf=Math.max(0,Math.min(1,(0.85-p)/0.5)); const jit=((Math.abs(seed)%100)/100)*0.35; const blend=Math.max(0,Math.min(1,0.65*pf+0.35*jit)); return Math.round(Math.max(lo,Math.min(hi,lo+blend*(hi-lo)))*100)/100; }
function formatMinuteBadge(st,elapsed){ const s=String(st||"").toUpperCase(); if(FINISHED_STATUS_CODES.has(s)) return ["FT","AET","PEN","PENS","FINAL"].includes(s)?"FT":s; if(s==="HT") return "HT"; if(LIVE_STATUS_CODES.has(s)) return elapsed!==null&&elapsed!==undefined?elapsed+"'":"LIVE"; if(["NS","TBD","SCHEDULED"].includes(s)) return "NS"; return s||"Upcoming"; }
function isEligible(m,nowMs=Date.now()){ const st=String(m.status_short||"").toUpperCase(); if(LIVE_STATUS_CODES.has(st)||FINISHED_STATUS_CODES.has(st)) return false; const raw=m.kickoff_lagos||m.kickoff; if(!raw) return false; try{ return parseKickoffDate(raw).getTime()>nowMs; }catch{ return false; } }
function hasActiveOrPendingMatches(matches,nowMs=Date.now()){ if(!matches||!matches.length) return false; for(const m of matches){ const st=String(m.status_short||"").toUpperCase(); if(LIVE_STATUS_CODES.has(st)) return true; if(FINISHED_STATUS_CODES.has(st)) continue; const raw=m.kickoff_lagos||m.kickoff; if(!raw) continue; try{ const kickMs=parseKickoffDate(raw).getTime(); const dh=(nowMs-kickMs)/3600000; if(dh>=-3&&dh<=3) return true; if(st==="NS"&&kickMs<nowMs) return true; }catch{} } return false; }
function standingsLookup(standings,homeName,awayName){
  let rows=[]; if(standings&&typeof standings==="object"&&!Array.isArray(standings)){ if(Array.isArray(standings.standings)) rows=standings.standings; else if(Array.isArray(standings.table)) rows=standings.table; else if(standings.league&&Array.isArray(standings.league.standings)) rows=standings.league.standings; } else if(Array.isArray(standings)) rows=standings;
  const flat=[]; for(const r of rows){ if(r&&Array.isArray(r.standings)) flat.push(...r.standings); else if(r&&Array.isArray(r.table)) flat.push(...r.table); else flat.push(r); }
  const find=(name)=>{ const nk=normTeamKey(name); for(const r of flat){ if(!r||typeof r!=="object") continue; const tname=String((r.team&&r.team.name)||r.team_name||(typeof r.team==="string"?r.team:"")||r.name||""); if(normTeamKey(tname)===nk) return r; } for(const r of flat){ if(!r||typeof r!=="object") continue; const tname=String((r.team&&r.team.name)||r.team_name||(typeof r.team==="string"?r.team:"")||r.name||""); const tk=normTeamKey(tname); if(nk&&(nk.includes(tk)||tk.includes(nk))) return r; } return null; };
  return [find(homeName),find(awayName)];
}
function teamStats(row){
  if(!row||typeof row!=="object") return null; const allS=(row.all&&typeof row.all==="object")?row.all:row; const home=(row.home&&typeof row.home==="object")?row.home:{}; const away=(row.away&&typeof row.away==="object")?row.away:{};
  const num=(...vals)=>{ for(const v of vals){ if(v!==undefined&&v!==null&&v!==""&&!Number.isNaN(Number(v))) return Number(v); } return 0; };
  const played=num(allS.played,allS.matches_played,allS.games,allS.mp,row.played,row.matches_played,row.games,row.mp);
  let gf=num(allS.goals_for,allS.gf,allS.goals_scored,allS.scored,(allS.goals&&typeof allS.goals==="object"?allS.goals.for:null),row.goals_for,row.gf,row.goals_scored,row.scored);
  let ga=num(allS.goals_against,allS.ga,allS.goals_conceded,allS.conceded,(allS.goals&&typeof allS.goals==="object"?allS.goals.against:null),row.goals_against,row.ga,row.goals_conceded,row.conceded);
  const hPlayed=num(home.played,home.matches_played,home.games,home.mp)||played; const aPlayed=num(away.played,away.matches_played,away.games,away.mp)||played;
  const hGf=num(home.goals_for,home.gf,home.goals_scored,home.scored,(home.goals&&typeof home.goals==="object"?home.goals.for:null),played>0?(gf/played)*hPlayed:0);
  const hGa=num(home.goals_against,home.ga,home.goals_conceded,home.conceded,(home.goals&&typeof home.goals==="object"?home.goals.against:null),played>0?(ga/played)*hPlayed:0);
  const aGf=num(away.goals_for,away.gf,away.goals_scored,away.scored,(away.goals&&typeof away.goals==="object"?away.goals.for:null),played>0?(gf/played)*aPlayed:0);
  const aGa=num(away.goals_against,away.ga,away.goals_conceded,away.conceded,(away.goals&&typeof away.goals==="object"?away.goals.against:null),played>0?(ga/played)*aPlayed:0);
  const effPlayed=Math.max(played,hPlayed,aPlayed); if(!gf&&(hGf||aGf)) gf=hGf+aGf; if(!ga&&(hGa||aGa)) ga=hGa+aGa;
  const rank=num(row.rank,row.position,allS.rank,allS.position)||null;
  return {played:effPlayed,gf,ga,hPlayed,aPlayed,hGf,hGa,aGf,aGa,rank};
}
function evaluateGoalMatch(raw,oddsStore,seedOffset=0){
  const league=raw.league&&typeof raw.league==="object"?raw.league:{}; const fixture=raw.fixture&&typeof raw.fixture==="object"?raw.fixture:{}; const teams=raw.teams&&typeof raw.teams==="object"?raw.teams:{}; const goals=raw.goals&&typeof raw.goals==="object"?raw.goals:{}; const scoreObj=raw.score&&typeof raw.score==="object"?raw.score:{};
  const comp=String(league.name||raw.league_name||raw.competition||"Football"); const country=String(league.country||raw.country||raw.country_name||"International");
  const homeName=String((teams.home&&teams.home.name)||raw.home_team||raw.home||""); const awayName=String((teams.away&&teams.away.name)||raw.away_team||raw.away||""); if(!homeName||!awayName) return null;
  const startRaw=String(fixture.date||raw.datetime||raw.date||raw.start_time||raw.kickoff||""); if(!startRaw) return null;
  let dtObj; try{ dtObj=parseKickoffDate(startRaw); }catch{ return null; }
  const lagos=lagosDateParts(dtObj);
  const fid=String(fixture.id||raw.fixture_id||raw.id||(comp+"-"+lagos.dateStr+"-"+homeName+"-"+awayName));
  const statusObj=fixture.status&&typeof fixture.status==="object"?fixture.status:{}; const stRaw=String(statusObj.short||raw.status_short||raw.status||"NS").toUpperCase(); const stShort=stRaw==="SCHEDULED"?"NS":stRaw;
  const statusLongTxt=String(statusObj.long||raw.status_long||(FINISHED_STATUS_CODES.has(stShort)?"Match Finished":LIVE_STATUS_CODES.has(stShort)?"In Progress":"Not Started"));
  const elapsed=statusObj.elapsed!==undefined?statusObj.elapsed:(raw.minute!==undefined?raw.minute:raw.elapsed);
  function readScorePair(v){ if(!v) return [null,null]; if(typeof v==="string"&&v.includes("-")){ const p=v.split("-").map(s=>cleanGoalVal(s.trim())); return [p[0]!==undefined?p[0]:null,p[1]!==undefined?p[1]:null]; } if(typeof v==="object"){ const h=cleanGoalVal(v.home!==undefined?v.home:(v.homeTeamScore!==undefined?v.homeTeamScore:(v.home_score!==undefined?v.home_score:v.h))); const a=cleanGoalVal(v.away!==undefined?v.away:(v.awayTeamScore!==undefined?v.awayTeamScore:(v.away_score!==undefined?v.away_score:v.a))); return [h,a]; } return [null,null]; }
  const htPair=readScorePair(raw._htRaw); const htHg=htPair[0]; const htAg=htPair[1]; const htScore=formatScore(htHg,htAg);
  let hg=cleanGoalVal(goals.home!==undefined?goals.home:(scoreObj.fulltime&&scoreObj.fulltime.home)); let ag=cleanGoalVal(goals.away!==undefined?goals.away:(scoreObj.fulltime&&scoreObj.fulltime.away));
  if(hg===null) hg=cleanGoalVal(raw.home_score); if(ag===null) ag=cleanGoalVal(raw.away_score);
  if(stShort==="NS"){ hg=null; ag=null; } // GOAL API sends 0-0 before match - must show blank, not 0-0
  const look=standingsLookup(raw._standings||[],homeName,awayName); const hRow=look[0]; const aRow=look[1];
  const hs=teamStats(hRow); const as_=teamStats(aRow);
  const seed=simpleHash(homeName)*7+simpleHash(awayName)*13+seedOffset;
  let expHome=1.35; let expAway=1.15; let standingsNote="Standings missing - league average used";
  if(hs&&as_&&(hs.played>=1||as_.played>=1)){
    const hWeight=Math.min(1,(hs.played||0)/5); const aWeight=Math.min(1,(as_.played||0)/5);
    const hAttackRate=hs.hPlayed>0?hs.hGf/hs.hPlayed:(hs.played>0?hs.gf/hs.played:1.35); const hConcedeRate=hs.hPlayed>0?hs.hGa/hs.hPlayed:(hs.played>0?hs.ga/hs.played:1.15);
    const aAttackRate=as_.aPlayed>0?as_.aGf/as_.aPlayed:(as_.played>0?as_.gf/as_.played:1.15); const aConcedeRate=as_.aPlayed>0?as_.aGa/as_.aPlayed:(as_.played>0?as_.ga/as_.played:1.25);
    const rawHomeExp=hAttackRate*0.55+aConcedeRate*0.45; const rawAwayExp=aAttackRate*0.55+hConcedeRate*0.45;
    expHome=Math.round(Math.max(0.55,Math.min(3.6,1.35*(1-hWeight)+rawHomeExp*hWeight))*100)/100; expAway=Math.round(Math.max(0.45,Math.min(3.4,1.15*(1-aWeight)+rawAwayExp*aWeight))*100)/100;
    const hPos=hs.rank?("#"+hs.rank):"N/A"; const aPos=as_.rank?("#"+as_.rank):"N/A";
    standingsNote="Table "+hPos+" vs "+aPos+" | H GF/GA "+hs.hGf+"/"+hs.hGa+" ("+hAttackRate.toFixed(2)+"/"+hConcedeRate.toFixed(2)+") vs A GF/GA "+as_.aGf+"/"+as_.aGa+" ("+aAttackRate.toFixed(2)+"/"+aConcedeRate.toFixed(2)+")";
  }
  const expTotal=Math.round((expHome+expAway)*100)/100;
  const pO15=poissonOverProb(expTotal,1.5); const pO25=poissonOverProb(expTotal,2.5);
  const pBtts=Math.round((1-Math.exp(-expHome))*(1-Math.exp(-expAway))*10000)/10000;
  const pHO15=poissonOverProb(expHome,1.5); const pAO15=poissonOverProb(expAway,1.5);
  const pHO05=Math.round((1-Math.exp(-expHome))*10000)/10000; const pAO05=Math.round((1-Math.exp(-expAway))*10000)/10000;
  const pFhO05=Math.round(Math.min(0.94,poissonOverProb(expTotal*0.45,0.5))*10000)/10000;
  const realOdds=resolveRealOddsForGoalMatch(oddsStore,homeName,awayName,lagos.dateStr,dtObj.getTime());
  const qualified={};
  const add=(mkt,prob,floor,cap,reason)=>{ const hasReal=realOdds[mkt]!==undefined; const odd=hasReal?Number(realOdds[mkt]):estimatedOdd(mkt,prob,seed+mkt.length*7,floor,cap); qualified[mkt]={confidence:prob,odds:odd,odds_source:hasReal?"bookmaker":"estimated",reason}; };
  if(pO15>=0.55&&expTotal>=1.80) add("Over 1.5",pO15,1.15,1.35,standingsNote+" | P(O1.5)="+Math.round(pO15*100)+"%");
  if(pO25>=0.40&&expTotal>=2.20) add("Over 2.5",Math.max(0.55,pO25),1.30,1.48,standingsNote+" | P(O2.5)="+Math.round(pO25*100)+"%");
  if(pBtts>=0.42&&expHome>=0.90&&expAway>=0.85) add("BTTS",Math.max(0.56,pBtts),1.30,1.48,standingsNote+" | P(BTTS)="+Math.round(pBtts*100)+"%");
  if(expHome>=1.20) add("Home Over 1.5",Math.max(0.58,pHO15),1.30,1.48,"Home exp "+expHome.toFixed(2)+" | P="+Math.round(pHO15*100)+"%");
  if(expAway>=1.00) add("Away Over 1.5",Math.max(0.56,pAO15),1.30,1.48,"Away exp "+expAway.toFixed(2)+" | P="+Math.round(pAO15*100)+"%");
  if(pFhO05>=0.55) add("First-Half Over 0.5",pFhO05,1.15,1.32,"1H flow "+(expTotal*0.45).toFixed(2));
  if(pHO05>=0.60) add("Home Score Over 0.5",pHO05,1.08,1.22,"Home exp "+expHome.toFixed(2));
  if(pAO05>=0.58) add("Away Score Over 0.5",pAO05,1.12,1.28,"Away exp "+expAway.toFixed(2));
  let fhExpHome=0; let fhExpAway=0; let fhQualified=false; let fhReason="";
  if(hs&&as_&&hs.played>=3&&as_.played>=3){
    const hHomeGFRate=hs.hPlayed>0?hs.hGf/hs.hPlayed:0; const hHomeGARate=hs.hPlayed>0?hs.hGa/hs.hPlayed:0;
    const aAwayGFRate=as_.aPlayed>0?as_.aGf/as_.aPlayed:0; const aAwayGARate=as_.aPlayed>0?as_.aGa/as_.aPlayed:0;
    fhExpHome=(hHomeGFRate*0.48)+(aAwayGARate*0.52);
    fhExpAway=(aAwayGFRate*0.46)+(hHomeGARate*0.54);
    const bothAttack=(hHomeGFRate+aAwayGFRate)/2; const bothConcede=(hHomeGARate+aAwayGARate)/2;
    const fhBoost=Math.max(-0.10,Math.min(0.15,(bothAttack-1.30)*0.10+(bothConcede-1.10)*0.08));
    fhExpHome=Math.round(Math.max(0.20,Math.min(2.20,fhExpHome+fhBoost))*100)/100;
    fhExpAway=Math.round(Math.max(0.15,Math.min(2.00,fhExpAway+fhBoost))*100)/100;
  }
  const fhExpTotal=Math.round((fhExpHome+fhExpAway)*100)/100;
  const pFhO15=fhExpTotal>0?poissonOverProb(fhExpTotal,1.5):0;
  if(hs&&as_&&hs.played>=3&&as_.played>=3&&fhExpTotal>=1.20&&fhExpHome>=0.55&&fhExpAway>=0.45&&pFhO15>=0.52&&hs.hGa>=1&&as_.aGa>=1){
    fhQualified=true; fhReason="FH Only Calc | H FH Exp "+fhExpHome.toFixed(2)+" + A FH Exp "+fhExpAway.toFixed(2)+" = Total FH "+fhExpTotal.toFixed(2)+" | P(FH O1.5)="+Math.round(pFhO15*100)+"% | Both score early";
  }
  if(fhQualified) add("First-Half Over 1.5",Math.max(0.60,pFhO15),1.30,1.48,fhReason);
  const expCorners=Math.round(expTotal*4.2*100)/100; const pCorners=poissonOverProb(expCorners,8.5);
  if(expTotal>=2.20&&pCorners>=0.55) add("Total Corners Over 8.5",Math.max(0.56,pCorners),1.30,1.48,"Exp Corners "+expCorners.toFixed(1)+" | Exp Goals "+expTotal.toFixed(2)+" | P="+Math.round(pCorners*100)+"%");
  const expHomeSOT=Math.round(expHome*2.8*100)/100; const pHomeSOT=poissonOverProb(expHomeSOT,3.5);
  if(expHome>=1.50&&pHomeSOT>=0.55) add("Home Shots on Target Over 3.5",Math.max(0.58,pHomeSOT),1.30,1.48,"Home exp "+expHome.toFixed(2)+" | Exp Home SOT "+expHomeSOT.toFixed(1)+" | P="+Math.round(pHomeSOT*100)+"%");
  const expTotalShots=Math.round(expTotal*8.5*100)/100; const pTotalShots=poissonOverProb(expTotalShots,15.5);
  if(expTotal>=2.30&&pTotalShots>=0.52) add("Total Shots Over 15.5",Math.max(0.56,pTotalShots),1.30,1.48,"Exp Total Shots "+expTotalShots.toFixed(1)+" | Exp Goals "+expTotal.toFixed(2)+" | P="+Math.round(pTotalShots*100)+"%");
  const expTotalCards=Math.round(expTotal*1.85*100)/100; const pCards=poissonOverProb(expTotalCards,3.5);
  if(expTotal>=2.20&&pCards>=0.50) add("Total Cards Over 3.5",Math.max(0.56,pCards),1.30,1.48,"Exp Cards "+expTotalCards.toFixed(1)+" | Exp Goals "+expTotal.toFixed(2)+" | P="+Math.round(pCards*100)+"%");
  if(!Object.keys(qualified).length) add("Over 1.5",0.60,1.15,1.35,"Baseline | "+comp);
  const bestName=Object.keys(qualified).reduce((a,b)=>(qualified[a].confidence>=qualified[b].confidence?a:b)); const best=qualified[bestName];
  const marketOdds={}; for(const k of Object.keys(qualified)) marketOdds[k]=qualified[k].odds;
  return {
    fixture_id:fid,league_slug:String(league.id||raw.league_id||comp),competition:comp,league:comp,country,tier:1,
    kickoff:startRaw,kickoff_lagos:lagos.isoLagos,lagos_hour:lagos.hour,lagos_window:lagosWindowName(lagos.hour),
    home:homeName,away:awayName,home_team:homeName,away_team:awayName,
    home_rank:hRow?hRow.rank||hRow.position||null:null,away_rank:aRow?aRow.rank||aRow.position||null:null,
    status:statusLongTxt,status_short:stShort,minute_badge:formatMinuteBadge(stShort,elapsed),elapsed:elapsed!==undefined?elapsed:null,
    home_goals:hg,away_goals:ag,score:formatScore(hg,ag),
    ht_home_goals:htHg,ht_away_goals:htAg,ht_score:htScore,ft_score:formatScore(hg,ag),
    selected_market:bestName,confidence:best.confidence,capability_score:Math.round(best.confidence*10000)/10000,reason:best.reason,
    qualified_markets:qualified,market_odds:marketOdds,
  };
}

function buildLeg(m,mkt){
  const q=m.qualified_markets[mkt]; const hg=cleanGoalVal(m.home_goals); const ag=cleanGoalVal(m.away_goals);
  return {fixture_id:m.fixture_id,league_slug:m.league_slug,home:m.home,away:m.away,home_rank:m.home_rank,away_rank:m.away_rank,country:m.country,league:m.league,kickoff:m.kickoff_lagos,market:mkt,odds:Number(q.odds),odds_source:String(q.odds_source||"estimated"),confidence:Number(q.confidence),status:m.status,status_short:m.status_short,minute_badge:m.minute_badge||formatMinuteBadge(m.status_short,m.elapsed),elapsed:m.elapsed,home_goals:hg,away_goals:ag,score:formatScore(hg,ag),ht_score:m.ht_score||"",ft_score:m.ft_score||formatScore(hg,ag),ht_home_goals:m.ht_home_goals!==undefined?m.ht_home_goals:null,ht_away_goals:m.ht_away_goals!==undefined?m.ht_away_goals:null};
}
function buildTargetCard(title,targetLabel,minOdds,minLegs,maxLegs,candidates,marketOrder,usedFids,strictUnique=true,requireTarget=true,usedFixtureMarkets=null,usedFixtureCount=null,forceSingleMarket=false){
  const legs=[]; let running=1.0; const pickedLocal=new Set(); const pickedMarketPairs=[];
  const MAX_CARDS_PER_MATCH=2; const MAX_BTTS_PER_CARD=1; const MAX_FH_O15_PER_CARD=2;
  const MAX_PER_LEAGUE_PER_CARD=2; // No card may have 4 or 5 legs from one league. Max 2 per league per card - forces different leagues.
  const leagueCountInThisCard=new Map();
  let bttsCountInThisCard=0; let fhO15CountInThisCard=0; const marketsUsedInThisCard=new Set();
  for(const m of candidates){
    if(running>=minOdds&&legs.length>=minLegs) break;
    const fid=String(m.fixture_id||""); if(!fid||pickedLocal.has(fid)) continue;
    // DIVERSITY: max 2 legs per league per card (league = league + country, so Zambia Super League and Rwanda Premier League are different)
    const leagueKey=String((m.league||"")+"|"+(m.country||"")).toLowerCase();
    if((leagueCountInThisCard.get(leagueKey)||0)>=MAX_PER_LEAGUE_PER_CARD) continue; if(strictUnique&&usedFids.has(fid)) continue;
    if(usedFixtureCount){ const cnt=usedFixtureCount.get(fid)||0; if(cnt>=MAX_CARDS_PER_MATCH) continue; }
    const q=m.qualified_markets||{}; const alreadyUsedForMatch=usedFixtureMarkets?usedFixtureMarkets.get(fid)||new Set():new Set();
    let chosen=null;
    if(forceSingleMarket){ const onlyMarket=marketOrder[0]; if(onlyMarket in q&&!alreadyUsedForMatch.has(onlyMarket)) chosen=onlyMarket; else continue; }
    else {
      // BEST-ODDS FIRST
      const sortedMk=[...marketOrder].sort((a,b)=>(Number(q[b]?.odds||0)-Number(q[a]?.odds||0)));
      for(const mk of sortedMk){ if(mk==="BTTS"&&bttsCountInThisCard>=MAX_BTTS_PER_CARD) continue; if(mk==="First-Half Over 1.5"&&fhO15CountInThisCard>=MAX_FH_O15_PER_CARD) continue; if(marketsUsedInThisCard.has(mk)) continue; if(mk in q&&!alreadyUsedForMatch.has(mk)){ chosen=mk; break; } }
      if(!chosen){ for(const mk of sortedMk){ if(mk==="BTTS"&&bttsCountInThisCard>=MAX_BTTS_PER_CARD) continue; if(mk==="First-Half Over 1.5"&&fhO15CountInThisCard>=MAX_FH_O15_PER_CARD) continue; if(mk in q&&!alreadyUsedForMatch.has(mk)){ chosen=mk; break; } } }
      if(!chosen) continue;
    }
    leagueCountInThisCard.set(leagueKey,(leagueCountInThisCard.get(leagueKey)||0)+1);
    legs.push(buildLeg(m,chosen)); marketsUsedInThisCard.add(chosen); if(chosen==="BTTS") bttsCountInThisCard+=1; if(chosen==="First-Half Over 1.5") fhO15CountInThisCard+=1; pickedLocal.add(fid); pickedMarketPairs.push([fid,chosen]); running*=Number(q[chosen].odds); if(legs.length>=maxLegs) break;
  }
  const reachedTarget=running>=minOdds&&legs.length>=minLegs;
  if(reachedTarget||(!requireTarget&&legs.length>=minLegs)){
    if(strictUnique) pickedLocal.forEach(id=>usedFids.add(id));
    if(usedFixtureMarkets){ for(const pair of pickedMarketPairs){ const fid=pair[0]; const mk=pair[1]; if(!usedFixtureMarkets.has(fid)) usedFixtureMarkets.set(fid,new Set()); usedFixtureMarkets.get(fid).add(mk); } }
    if(usedFixtureCount){ for(const pair of pickedMarketPairs){ const fid=pair[0]; usedFixtureCount.set(fid,(usedFixtureCount.get(fid)||0)+1); } }
    return {market:title,target:targetLabel,total_odds:Math.round(running*100)/100,legs};
  }
  return null;
}

// ---- LEAGUE FILTER: female + lower-tier removed, big leagues first ----
function isFemaleLeague(m){
  const s=((m.league||"")+" | "+(m.country||"")).toLowerCase();
  if(/women|womens|female|femenil|femenina|femenino|ladies|dames|femmes|girls|damallsvenskan|frauen/.test(s)) return true;
  if(s.includes("première ligue")||s.includes("premiere ligue")) return true;
  if(s.includes("serie a women")||s.includes("primera división femenina")||s.includes("liga mx femenil")) return true;
  if(/\sW\s|\sW$/.test(" "+(m.home||""))||/\sW\s|\sW$/.test(" "+(m.away||""))) return true;
  return false;
}
function isLowerTierLeague(m){
  const s=(m.league||"").toLowerCase();
  if(/u21|u19|u23|u18|u17|youth|reserve|amateur|tercera|rfef|second amateur|first amateur|challenge league|division di honor|3\. liga|third division|fourth division|national league|league two|league 2\b/.test(s)) return true;
  if(/tt premier|suriname major|premier division/.test(s) && /antigua|trinidad|aruba|surinam|barbuda/.test((m.country||"").toLowerCase())) return true;
  return false;
}
function leaguePriority(m){
  const s=(m.league||"").toLowerCase();
  const top=["premier league","la liga","serie a","bundesliga","ligue 1","primeira liga","eredivisie","super league","champions league","liga profesional","brasileirao","saudi pro","mls","major league soccer","botola pro","super lig","ekstraklasa","superliga","all svenskan","eliteserien"];
  for(const k of top){ if(s.includes(k)) return 3; }
  if(/championship|ligue 2|serie b|2\. bundesliga|segunda|liga 2|j1 league|k league|liga mx/.test(s)) return 2;
  return 1;
}
function isCardEligible(m){ return !isFemaleLeague(m) && !isLowerTierLeague(m); }

function buildCardsFromMatches(evaluated,nowMs=Date.now()){
    const pool=[...evaluated].filter(isCardEligible).sort((a,b)=>(leaguePriority(b)-leaguePriority(a))||(b.capability_score-a.capability_score));
  // BALANCE: spread same-league matches out so one card cannot eat all big leagues and last card is not left with only Zambia+Rwanda
  const byLeague=new Map(); for(const mm of pool){ const k=String((mm.league||"")+"|"+(mm.country||"")).toLowerCase(); if(!byLeague.has(k)) byLeague.set(k,[]); byLeague.get(k).push(mm); }
  const balanced=[]; let idx2=0; let added=true; while(added){ added=false; for(const arr of byLeague.values()){ if(idx2<arr.length){ balanced.push(arr[idx2]); added=true; } } idx2++; }
  pool.length=0; pool.push(...balanced);
  const usedFids=new Set(); const usedFixtureMarkets=new Map(); const usedFixtureCount=new Map(); const cards=[];
  const midnightPool=pool.filter(m=>m.lagos_window==="midnight"); const morningPool=pool.filter(m=>m.lagos_window==="morning"); const afternoonPool=pool.filter(m=>m.lagos_window==="afternoon"); const eveningPool=pool.filter(m=>m.lagos_window==="evening"); const lateNightPool=pool.filter(m=>m.lagos_window==="late_night");
  const ROLLOVER_ORDER=["Over 1.5","Home Score Over 0.5","Away Score Over 0.5","First-Half Over 0.5","Home Over 1.5"]; // ROLLOVER SAFEST ONLY
  function isRolloverTight(m){ if(!m||!m.qualified_markets) return false; if((m.capability_score||0)<0.62) return false; const safe=["Over 1.5","Home Score Over 0.5","Away Score Over 0.5","First-Half Over 0.5","Home Over 1.5"]; for(const s of safe){ const q=m.qualified_markets[s]; if(q&&Number(q.confidence||0)>=0.65) return true; } return false; }
  function rolloverPoolFor(a,b){ const full=pool.filter(m=>m.lagos_hour>=a&&m.lagos_hour<=b); const tight=full.filter(isRolloverTight); return tight.length>=4?tight:full; }
  const morningRolloverPool=rolloverPoolFor(6,14);
  const eveningRolloverPool=rolloverPoolFor(15,23);
  const rollSpecs=[["2.50 rollover - Morning card 1",morningRolloverPool,ROLLOVER_ORDER],["2.50 rollover - Morning card 2",[...morningRolloverPool].reverse(),ROLLOVER_ORDER],["2.50 rollover - Evening card 1",eveningRolloverPool,ROLLOVER_ORDER],["2.50 rollover - Evening card 2",[...eveningRolloverPool].reverse(),ROLLOVER_ORDER]];
  for(const spec of rollSpecs){ const c=buildTargetCard(spec[0],"2.50+",2.50,4,6,spec[1],spec[2],usedFids,true,false,usedFixtureMarkets,usedFixtureCount,false); if(c) cards.push(c); }
  const windowSpecs=[["Midnight Accumulator","12.00+",12.00,3,25,midnightPool],["Morning Accumulator","12.00+",12.00,3,25,morningPool],["Afternoon Accumulator","12.00+",12.00,3,25,afternoonPool],["Evening Accumulator","12.00+",12.00,3,25,eveningPool],["Late Night Accumulator","12.00+",12.00,3,25,lateNightPool]];
  for(const spec of windowSpecs){ if(spec[5].length<3) continue; const c=buildTargetCard(spec[0],spec[1],spec[2],spec[3],spec[4],spec[5],MIX_ALLOWED_MARKETS,usedFids,false,false,usedFixtureMarkets,usedFixtureCount,false); if(c) cards.push(c); }
  const mixSpecs=[["Mega Mix Accumulator (12.00+)","12.00+",12.00,4,30,pool],["Mega Mix Accumulator (30.00+)","30.00+",30.00,5,30,pool]];
  for(const spec of mixSpecs){ const c=buildTargetCard(spec[0],spec[1],spec[2],spec[3],spec[4],spec[5],MIX_ALLOWED_MARKETS,usedFids,false,false,usedFixtureMarkets,usedFixtureCount,false); if(c) cards.push(c); }
  for(const mkt of ALL_APPROVED_MARKETS){
    const mktMatches=pool.filter(m=>m.qualified_markets&&mkt in m.qualified_markets);
    if(mktMatches.length>=2){ const c=buildTargetCard(mkt+" Accumulator","12.00+",12.00,2,16,mktMatches,[mkt],usedFids,false,false,usedFixtureMarkets,usedFixtureCount,true); if(c) cards.push(c); }
  }
  return cards;
}
function buildPayloadForDate(dateStr,rawFixtures,oddsStore,apiErr,budget){
  const seen=new Set(); const evaluated=[];
  rawFixtures.forEach((raw,idx)=>{ const ev=evaluateGoalMatch(raw,oddsStore,idx); if(!ev) return; if(!String(ev.kickoff_lagos).startsWith(dateStr)) return; const fid=String(ev.fixture_id); if(seen.has(fid)) return; seen.add(fid); evaluated.push(ev); });
  evaluated.sort((a,b)=>b.capability_score-a.capability_score); const cards=buildCardsFromMatches(evaluated,Date.now());
  return {date:dateStr,timezone:"Africa/Lagos",source:"GoalAPI Fixtures + Standings + Live Scores + API-Football Odds Only",all_fixtures_on_date_count:rawFixtures.length,raw_fixtures_count:evaluated.length,api_error:apiErr,daily_budget:budget,cards,matches:evaluated,standings:{}};
}
async function runDailyCron(forceRefresh=false){
  const today=localToday(); const budget=await sbGetBudget(today,true); const existing=await sbGetSnapshot(today);
  if(!forceRefresh&&existing&&Array.isArray(existing.matches)&&existing.matches.length) return {today,cached:true,calls_made_now:0,daily_budget:budget,errors:[]};
  if(!forceRefresh&&Number(budget.fixture_calls_used||0)>=MAX_TOTAL_GOALAPI_CALLS_PER_DAY) return {today,cached:true,calls_made_now:0,daily_budget:budget,errors:["Daily GoalAPI budget already used."]};
  const callsBefore=Number(budget.fixture_calls_used||0)+Number(budget.live_score_calls_used||0);
  const cr=await goalApiFetchAllForDate(today,budget); const raw=cr[0]; const errors=cr[1];
  const od=await apifootballGetOddsForDate(today,budget); const oddsStore=od[0]; const oddsErr=od[1]; if(oddsErr) errors.push(oddsErr); if(!oddsErr&&API_FOOTBALL_KEY) budget.odds_fetched_for_today=true; await sbSaveBudget(budget);
  const payload=buildPayloadForDate(today,raw,oddsStore,errors.length?errors.join("; "):null,{...budget});
  // FIX: cron must settle stat legs too - before this, stats were only settled in /api/today live-sync, so force=1 left Corners/Shots/Cards = Pending
  try{ const sr=await applyStatsToSnapshot(today,payload,budget); payload.matches=sr[0].matches; payload.cards=sr[0].cards; }catch(e){ errors.push("Stats settle error: "+String(e.message||e)); }
  const sbErr=await sbUpsertSnapshot(today,payload); if(sbErr) errors.push("Snapshot save error: "+sbErr);
  const callsNow=Number(budget.fixture_calls_used||0)+Number(budget.live_score_calls_used||0)-callsBefore;
  return {today,cached:false,calls_made_now:callsNow,daily_budget:budget,errors:[...new Set(errors)]};
}

// ---- STATS SETTLEMENT for 4 markets: Corners / Cards / Total Shots / Shots on Target ----
function parseGoalStats(raw){
  // PROVEN 2026-12-16: GET /fixtures/{id}/statistics -> {success,fixtureId,data:{match:{fullTime:[{type:"Corners",home,away},{type:"On Target",...},{type:"Off Target",...}], firstHalf:[...]}}}
  // There is NO "Total Shots" row and NO cards row in statistics. Total Shots = On Target total + Off Target total. Cards come from GET /fixtures/{id} -> data.cards[]
  let corners=null, cards=null, shots=null, sot=null, homeSot=null;
  let arr=[];
  if(Array.isArray(raw)) arr=raw;
  else if(raw&&Array.isArray(raw.statistics)) arr=raw.statistics;
  else if(raw&&raw.data&&raw.data.match&&Array.isArray(raw.data.match.fullTime)) arr=raw.data.match.fullTime;
  else if(raw&&raw.match&&Array.isArray(raw.match.fullTime)) arr=raw.match.fullTime;
  else if(raw&&Array.isArray(raw.data)) arr=raw.data;
  const getVal=(v)=>{ if(v===null||v===undefined) return null; const n=Number(String(v).replace(/[^0-9.-]/g,"")); return Number.isFinite(n)?n:null; };
  let onTargetTotal=null, offTargetTotal=null;
  for(const st of arr){
    if(!st||typeof st!=="object") continue;
    const name=String(st.type||st.stat||st.name||"").toLowerCase();
    const h=getVal(st.home!==undefined?st.home:(st.homeTeam!==undefined?st.homeTeam:st.value_home));
    const a=getVal(st.away!==undefined?st.away:(st.awayTeam!==undefined?st.awayTeam:st.value_away));
    const tot=(h!==null&&a!==null)?h+a:(h!==null?h:(a!==null?a:null));
    if(/corner/.test(name)) corners=tot;
    else if(/on target/.test(name)){ onTargetTotal=tot; if(h!==null) homeSot=h; sot=tot; }
    else if(/off target/.test(name)) offTargetTotal=tot;
    else if(/yellow|red|card/.test(name)) cards=tot;
    else if(name==="shots"||/total shots/.test(name)) shots=tot;
  }
  // Total Shots is NOT a row: compute it
  if(shots===null&&onTargetTotal!==null&&offTargetTotal!==null) shots=onTargetTotal+offTargetTotal;
  else if(shots===null&&onTargetTotal!==null&&offTargetTotal===null) shots=onTargetTotal;
  // Home Shots on Target = HOME value of "On Target", not the total
  if(homeSot!==null) sot=homeSot;
  // Cards: if raw carries cards[] (from GET /fixtures/{id}), count them
  const cardsArr = raw&&Array.isArray(raw.cards) ? raw.cards : (raw&&raw.data&&Array.isArray(raw.data.cards) ? raw.data.cards : null);
  if(cardsArr) cards=cardsArr.length;
  return {corners, cards, shots, sot};
}
function settleStatLeg(leg, stats){
  const mkt=String(leg.market||"");
  let val=null, threshold=null;
  if(mkt==="Total Corners Over 8.5"){ val=stats.corners; threshold=8.5; }
  else if(mkt==="Total Cards Over 3.5"){ val=stats.cards; threshold=3.5; }
  else if(mkt==="Total Shots Over 15.5"){ val=stats.shots; threshold=15.5; }
  else if(mkt==="Home Shots on Target Over 3.5"){ val=stats.sot; threshold=3.5; }
  else return null;
  if(val===null||val===undefined) return {settlement:"VOID", stats_value:null};
  return {settlement: val>threshold?"WON":"LOST", stats_value:val};
}
async function applyStatsToSnapshot(dateStr, snap, budget){
  // Only for FINISHED matches, max 120 stats calls per run (stats+detail = 2 per match)
  const matches=snap.matches||[]; const cards=snap.cards||[];
  const finished=matches.filter(m=>FINISHED_STATUS_CODES.has(String(m.status_short||"").toUpperCase()));
  if(!finished.length) return [snap,0];
  let calls=0; let changed=false;
  for(const m of finished){
    if(m.stats_settled && m.stats && (m.stats.corners!==null||m.stats.cards!==null||m.stats.shots!==null||m.stats.sot!==null)) continue;
    if(calls>=120) break;
    const fid=String(m.fixture_id||"");
    if(!fid) continue;
    try{
      const res=await goalApiGet("fixtures/"+encodeURIComponent(fid)+"/statistics");
      const raw=res[0]; calls+=1;
      let stats=parseGoalStats(raw);
      // Cards are NOT in statistics: fetch detail -> data.cards[]
      try{
        const det=await goalApiGet("fixtures/"+encodeURIComponent(fid));
        calls+=1;
        const detRaw=det[0];
        const cardsArr = detRaw&&Array.isArray(detRaw.cards) ? detRaw.cards : (detRaw&&detRaw.data&&Array.isArray(detRaw.data.cards) ? detRaw.data.cards : (detRaw&&detRaw.fixture&&Array.isArray(detRaw.fixture.cards) ? detRaw.fixture.cards : null));
        if(cardsArr) stats={...stats, cards:cardsArr.length};
      }catch(e){}
      // parseGoalStats already merges cards[] if present in raw
      // If GOAL API returns nothing at all, mark VOID - do NOT guess from goals
      const hasAny = stats.corners!==null||stats.cards!==null||stats.shots!==null||stats.sot!==null;
      m.stats=stats; m.stats_settled=true; changed=true;
      // Apply to all legs of this fixture in all cards
      for(const c of cards){
        for(const leg of c.legs||[]){
          if(String(leg.fixture_id||"")!==fid) continue;
          const s=settleStatLeg(leg, stats);
          if(s){ leg.settlement=s.settlement; leg.stats_value=s.stats_value; }
          // Goal markets settle from FT score
          if(!s || s.settlement==="VOID"){
            // keep goal-market settlement from score below (handled by frontend), do not overwrite stat VOID for goal markets
            if(s && ["Total Corners Over 8.5","Total Cards Over 3.5","Total Shots Over 15.5","Home Shots on Target Over 3.5"].includes(String(leg.market||""))){
              // already set VOID above
            }
          }
        }
      }
      if(!hasAny){
        // No stats at all: all 4 stat legs for this fixture become VOID
        for(const c of cards){
          for(const leg of c.legs||[]){
            if(String(leg.fixture_id||"")===fid && ["Total Corners Over 8.5","Total Cards Over 3.5","Total Shots Over 15.5","Home Shots on Target Over 3.5"].includes(String(leg.market||""))){
              leg.settlement="VOID"; leg.stats_value=null;
            }
          }
        }
      }
    }catch(e){ /* stats missing for this match - leave as Pending, do not guess */ }
  }
  if(changed) await sbUpsertSnapshot(dateStr, {...snap, matches, cards});
  return [{...snap, matches, cards}, calls];
}

async function applyLiveScoresToSnapshot(dateStr,snap,budget,force=false){
  const sc=sanitizeSnapshotMatches(snap.matches||[],snap.cards||[]); const matches=sc[0]; const cards=sc[1];
  const last=String(budget.last_live_sync_at||""); let elapsed=LIVE_SCORE_INTERVAL_SEC+1; if(last&&!Number.isNaN(Date.parse(last))) elapsed=Math.max(0,(Date.now()-Date.parse(last))/1000);
  const liveUsed=Number(budget.live_score_calls_used||0); const remaining=Math.max(0,MAX_LIVE_SCORE_CALLS_PER_DAY-liveUsed); const hasActive=hasActiveOrPendingMatches(matches,Date.now());
  const hasUnsettledFinished=matches.some(m=>FINISHED_STATUS_CODES.has(String(m.status_short||'').toUpperCase())&&!m.stats_settled);
  if(!matches.length||!GOAL_API_KEY||remaining<=0||(!hasActive&&!hasUnsettledFinished&&!force)||(elapsed<LIVE_SCORE_INTERVAL_SEC&&!force&&!hasUnsettledFinished)) return [{...snap,matches,cards},false,0,null];
  const lv=await goalApiFetchAllPages("fixtures/live",budget,"live_score_calls_used",5,100); const goalLive=lv[0]; const callsMade=lv[1]; const err=lv[2];
  const liveRows=(Array.isArray(goalLive)?goalLive:[]).map(normalizeGoalFixture);
  budget.last_live_sync_at=new Date().toISOString(); await sbSaveBudget(budget);
  if(err&&!liveRows.length) return [{...snap,matches,cards},false,callsMade,err];
  const liveEntries=[];
  for(const item of Array.isArray(liveRows)?liveRows:[]){
    const teams=item.teams||{}; const goals=item.goals||{}; const fixture=item.fixture||{}; const status=item.fixture&&item.fixture.status?item.fixture.status:{};
    const hName=String((teams.home&&teams.home.name)||item.home_team||item.home||""); const aName=String((teams.away&&teams.away.name)||item.away_team||item.away||"");
    const hn=normTeamKey(hName); const an=normTeamKey(aName); if(!hn||!an) continue;
    const stRaw=String(status.short||item.status_short||item.status||"NS").toUpperCase(); const st=stRaw==="SCHEDULED"?"NS":stRaw;
    const el=status.elapsed!==undefined?status.elapsed:(item.minute!==undefined?item.minute:item.elapsed);
    const hg=cleanGoalVal(goals.home!==undefined?goals.home:item.home_score); const ag=cleanGoalVal(goals.away!==undefined?goals.away:item.away_score);
    let htH=null; let htA=null;
    const hv=item._htRaw;
    if(hv){ if(typeof hv==="string"&&hv.includes("-")){ const p=hv.split("-").map(s=>cleanGoalVal(s.trim())); htH=p[0]!==undefined?p[0]:null; htA=p[1]!==undefined?p[1]:null; } else if(typeof hv==="object"){ htH=cleanGoalVal(hv.home!==undefined?hv.home:hv.h); htA=cleanGoalVal(hv.away!==undefined?hv.away:hv.a); } }
    const longTxt=String(status.long || (FINISHED_STATUS_CODES.has(st) ? "Match Finished" : LIVE_STATUS_CODES.has(st) ? "In Progress" : "Not Started"));
    const entryData = {};
    entryData.status_short = st;
    entryData.status = longTxt;
    entryData.elapsed = el!==undefined?el:null;
    entryData.minute_badge = formatMinuteBadge(st,el);
    entryData.home_goals = hg;
    entryData.away_goals = ag;
    entryData.score = formatScore(hg,ag);
    entryData.ht_home_goals = htH;
    entryData.ht_away_goals = htA;
    entryData.ht_score = formatScore(htH,htA);
    entryData.ft_score = formatScore(hg,ag);
    liveEntries.push({fid:String(fixture.id||item.fixture_id||item.id||""),hNorm:hn,aNorm:an,hTokens:new Set(hn.split(" ")),aTokens:new Set(an.split(" ")),data:entryData});
  }
  const matchLive=(fid,h,a)=>{ if(fid){ const byId=liveEntries.find(e=>e.fid&&e.fid===fid); if(byId) return byId.data; } const hn=normTeamKey(h); const an=normTeamKey(a); const exact=liveEntries.find(e=>e.hNorm===hn&&e.aNorm===an); if(exact) return exact.data; let best=null; let bs=0; const ht=new Set(hn.split(" ")); const at=new Set(an.split(" ")); for(const e of liveEntries){ const hInter=[...ht].filter(t=>e.hTokens.has(t)).length; const aInter=[...at].filter(t=>e.aTokens.has(t)).length; const ho=hn.includes(e.hNorm)||e.hNorm.includes(hn)||hInter>=Math.min(2,ht.size,e.hTokens.size); const ao=an.includes(e.aNorm)||e.aNorm.includes(an)||aInter>=Math.min(2,at.size,e.aTokens.size); if(ho&&ao&&hInter+aInter>bs){ bs=hInter+aInter; best=e.data; } } return best; };
  let updated=false; for(const m of matches){ const upd=matchLive(String(m.fixture_id||""),String(m.home||""),String(m.away||"")); if(upd){ Object.assign(m,upd); updated=true; } }
  for(const c of cards){ for(const leg of c.legs||[]){ const upd=matchLive(String(leg.fixture_id||""),String(leg.home||""),String(leg.away||"")); if(upd) Object.assign(leg,upd); } }
  // ALSO fetch today's fixtures to catch FINISHED matches that live feed no longer includes (e.g. Zambia/Rwanda already FT but still NS in snapshot)
  try{
    const cr2=await goalApiFetchAllForDate(dateStr,budget); const dayRows=(Array.isArray(cr2[0])?cr2[0]:[]).map(normalizeGoalFixture);
    for(const item of dayRows){
      const stRaw=String((item.fixture&&item.fixture.status&&item.fixture.status.short)||item.status_short||item.status||"NS").toUpperCase(); const st=stRaw==="SCHEDULED"?"NS":stRaw;
      if(!FINISHED_STATUS_CODES.has(st)) continue;
      const goals=item.goals||{}; const hg=cleanGoalVal(goals.home!==undefined?goals.home:item.home_score); const ag=cleanGoalVal(goals.away!==undefined?goals.away:item.away_score);
      const fid=String((item.fixture&&item.fixture.id)||item.fixture_id||item.id||"");
      const target=matches.find(m=>String(m.fixture_id||"")===fid) || matches.find(m=>normTeamKey(m.home)===normTeamKey(String((item.teams&&item.teams.home&&item.teams.home.name)||item.home_team||item.home||""))&&normTeamKey(m.away)===normTeamKey(String((item.teams&&item.teams.away&&item.teams.away.name)||item.away_team||item.away||"")));
      if(target){ target.status_short=st; target.status="Match Finished"; target.minute_badge="FT"; target.home_goals=hg; target.away_goals=ag; target.score=formatScore(hg,ag); target.ft_score=formatScore(hg,ag); updated=true; }
      for(const c of cards){ for(const leg of c.legs||[]){ if(String(leg.fixture_id||"")===fid){ leg.status_short=st; leg.status="Match Finished"; leg.minute_badge="FT"; leg.home_goals=hg; leg.away_goals=ag; leg.score=formatScore(hg,ag); leg.ft_score=formatScore(hg,ag); } } }
    }
  }catch(e){}
  // STATS: settle 4 markets for finished matches
  try{ const sr=await applyStatsToSnapshot(dateStr, {...snap,matches,cards}, budget); const sSnap=sr[0]; callsMade+=sr[1]; matches.length=0; matches.push(...sSnap.matches); cards.length=0; cards.push(...sSnap.cards); }catch(e){}
  const nextSnap={...snap,matches,cards}; if(updated) await sbUpsertSnapshot(dateStr,nextSnap); return [nextSnap,updated,callsMade,err];
}
async function readOnlyDayPayload(dateStr){ const snap=await sbGetSnapshot(dateStr); const budget=await sbGetBudget(localToday()); if(snap){ const sc=sanitizeSnapshotMatches(snap.matches||[],snap.cards||[]); return {...snap,matches:sc[0],cards:sc[1],daily_budget:budget}; } return {date:dateStr,timezone:"Africa/Lagos",source:"Read-Only Cache/Supabase (No API Call)",daily_budget:budget,cards:[],matches:[],standings:{}}; }
function locateRootIndexHtml(){ const cands=[path.join(process.cwd(),"index.html"),path.join(__dirname,"..","index.html"),path.join(__dirname,"index.html")]; for(const p of cands){ if(fs.existsSync(p)&&fs.statSync(p).isFile()) return p; } return null; }
module.exports=async function handler(req,res){
  const parsedUrl=new URL(req.url||"/","http://"+(req.headers.host||"localhost")); const pathname=parsedUrl.pathname||""; const query=Object.fromEntries(parsedUrl.searchParams.entries()); const method=(req.method||"GET").toUpperCase();
  const sendJson=(status,body)=>{ res.statusCode=status; res.setHeader("Content-Type","application/json; charset=utf-8"); res.end(JSON.stringify(body)); };
  if(method==="OPTIONS") return sendJson(200,{ok:true});
  if(pathname==="/health"||pathname==="/api/health"){ const b=await sbGetBudget(localToday(),true); return sendJson(200,{ok:true,status:"ok",runtime:"Node.js",brand:"GOALZONE247",provider:"GoalAPI (Fixtures + Standings + Live) + API-Football (Odds Only)",goal_api_base_url:GOAL_API_BASE_URL,timezone:"Africa/Lagos",max_daily_goalapi_calls:MAX_TOTAL_GOALAPI_CALLS_PER_DAY,remaining_goalapi_budget:remainingGoalApiBudget(b),live_score_interval_sec:LIVE_SCORE_INTERVAL_SEC,standings_cache_ttl_sec:STANDINGS_CACHE_TTL_SEC,max_daily_live_score_calls:MAX_LIVE_SCORE_CALLS_PER_DAY,remaining_live_score_budget:remainingLiveScoreBudget(b),history_retention_days:HISTORY_RETENTION_DAYS,daily_budget:b,supabase_configured:supabaseEnabled(),goal_api_key_configured:Boolean(GOAL_API_KEY),api_football_key_configured:Boolean(API_FOOTBALL_KEY),root_index_found:locateRootIndexHtml()!==null}); }
  if(pathname==="/api/cron"){ try{ const force=["1","true","yes"].includes(String(query.force||"").toLowerCase()); const summary=await runDailyCron(force); const snap=(await sbGetSnapshot(localToday()))||{}; return sendJson(200,{ok:true,status:"ok",cron:"/api/cron",provider:"GoalAPI + API-Football Odds Only",timezone:"Africa/Lagos",cached:summary.cached,calls_made_now:summary.calls_made_now,daily_budget:summary.daily_budget,errors:summary.errors,today_matches_count:(snap.matches||[]).length,today_cards_count:(snap.cards||[]).length}); }catch(exc){ return sendJson(200,{ok:false,status:"error",cron:"/api/cron",error:String(exc.message||exc)}); } }
  if(pathname==="/api/today"){ const dateStr=query.date||localToday(); if(!validDate(dateStr)) return sendJson(400,{error:"Invalid date"}); const b2=await sbGetBudget(localToday(),true); const snap2=(await sbGetSnapshot(dateStr))||{matches:[],cards:[]}; const lv2=await applyLiveScoresToSnapshot(dateStr,snap2,b2,false); return sendJson(200,{...lv2[0],daily_budget:b2}); }
  if(pathname==="/api/history"){ const dates=await sbListHistoryDates(HISTORY_RETENTION_DAYS); const dateStr=query.date||(dates[0]||localToday()); if(!validDate(dateStr)) return sendJson(400,{error:"Invalid date"}); const snap=(await sbGetSnapshot(dateStr))||{}; const sc=sanitizeSnapshotMatches(snap.matches||[],snap.cards||[]); return sendJson(200,{date:dateStr,dates,retention_days:HISTORY_RETENTION_DAYS,cards:sc[1],matches:sc[0],source:"supabase - no API call"}); }
  if(pathname==="/api/scores"){ const dateStr=query.date||localToday(); if(!validDate(dateStr)) return sendJson(400,{error:"Invalid date"}); const forceLive=["1","true","yes"].includes(String(query.force||"").toLowerCase()); const budget=await sbGetBudget(localToday(),true); const snap=(await sbGetSnapshot(dateStr))||{matches:[],cards:[]}; const lv=await applyLiveScoresToSnapshot(dateStr,snap,budget,forceLive); const updatedSnap=lv[0]; const didPoll=lv[1]; const liveErr=lv[3]; const items=(updatedSnap.matches||[]).map(m=>({fixture_id:m.fixture_id,home:m.home,away:m.away,status:m.status,status_short:m.status_short,minute_badge:m.minute_badge,home_goals:cleanGoalVal(m.home_goals),away_goals:cleanGoalVal(m.away_goals),score:formatScore(m.home_goals,m.away_goals),ht_score:m.ht_score||"",ft_score:m.ft_score||formatScore(m.home_goals,m.away_goals)})); return sendJson(200,{ok:true,date:dateStr,timezone:"Africa/Lagos",items,cached:!didPoll,interval_sec:LIVE_SCORE_INTERVAL_SEC,synced_at:budget.last_live_sync_at||"",next_update_in_sec:LIVE_SCORE_INTERVAL_SEC,max_daily_goalapi_calls:MAX_TOTAL_GOALAPI_CALLS_PER_DAY,daily_budget:budget,error:liveErr}); }
  if(pathname==="/api/picks"){ const dateStr=query.date||localToday(); const limit=Number(query.limit||8); const dataset=await readOnlyDayPayload(dateStr); const picks=(dataset.matches||[]).slice(0,limit); return sendJson(200,{timezone:"Africa/Lagos",date:dateStr,count:picks.length,picks}); }
  if(pathname.startsWith("/api/picks/window/")){ const wn=pathname.split("/api/picks/window/")[1].replace(/^\/+|\/+$/g,""); const valid=new Set(["midnight","morning","afternoon","evening","late_night"]); if(!valid.has(wn)) return sendJson(400,{error:"Invalid window '"+wn+"'"}); const dateStr=query.date||localToday(); const limit=Number(query.limit||6); const dataset=await readOnlyDayPayload(dateStr); const wp=(dataset.matches||[]).filter(p=>p.lagos_window===wn).slice(0,limit); return sendJson(200,{timezone:"Africa/Lagos",window:wn,date:dateStr,count:wp.length,picks:wp}); }
  if(pathname==="/"){ const hp=locateRootIndexHtml(); if(hp){ res.statusCode=200; res.setHeader("Content-Type","text/html; charset=utf-8"); res.end(fs.readFileSync(hp,"utf-8")); return; } return sendJson(500,{error:"index.html could not be loaded"}); }
  return sendJson(404,{error:"Not found",path:pathname});
};
