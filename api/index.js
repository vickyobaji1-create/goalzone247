const fs=require("fs");const path=require("path");
const SUPABASE_URL=(process.env.SUPABASE_URL||"").trim().replace(/\/+$/,"");
const SUPABASE_SERVICE=(process.env.SUPABASE_SERVICE_ROLE_KEY||process.env.SUPABASE_ANON_KEY||"").trim();
const GOAL_API_KEY=(process.env.GOAL_API_KEY||"").trim();
const GOAL_API_BASE_URL="https://api.goal-api.com/v1";
const API_FOOTBALL_KEY=(process.env.API_FOOTBALL_KEY||process.env.APIFOOTBALL_KEY||process.env.API_SPORTS_KEY||"").trim();
const APIFOOTBALL_BASE_URL="https://v3.football.api-sports.io";
const REQUEST_TIMEOUT_MS=12000;
const MAX_TOTAL_GOALAPI_CALLS_PER_DAY=800;
const LIVE_SCORE_INTERVAL_SEC=300;
const MAX_LIVE_SCORE_CALLS_PER_DAY=500;
const STATS_MAX_PER_RUN=40;
const STANDINGS_CACHE_TTL_SEC=72*3600;
const HISTORY_RETENTION_DAYS=10;
let LAST_FT_CHECK_MS=0;
const CAPPED_148_MARKETS=new Set(["Over 2.5","BTTS","Home Over 1.5","Away Over 1.5","First-Half Over 1.5","Total Corners Over 8.5","Home Shots on Target Over 3.5","Total Shots Over 15.5","Total Cards Over 3.5"]);
const LIVE_STATUS_CODES=new Set(["1H","2H","HT","ET","LIVE","P","BT","IN_PROGRESS"]);
const FINISHED_STATUS_CODES=new Set(["FT","AET","PEN","PENS","PST","CANC","ABD","AWD","WO","FINAL","POSTPONED","CANCELED","CANCELLED"]);
const ALL_APPROVED_MARKETS=["Over 1.5","Over 2.5","BTTS","Home Over 1.5","Away Over 1.5","First-Half Over 0.5","First-Half Over 1.5","Home Score Over 0.5","Away Score Over 0.5","Total Corners Over 8.5","Home Shots on Target Over 3.5","Total Shots Over 15.5","Total Cards Over 3.5","Both Teams to Receive a Card"];
const MIX_ALLOWED_MARKETS=["Over 1.5","Over 2.5","First-Half Over 1.5","First-Half Over 0.5","Home Score Over 0.5","Away Score Over 0.5","Total Corners Over 8.5","Home Shots on Target Over 3.5","Total Shots Over 15.5","Total Cards Over 3.5","BTTS"];
const TEAM_STOPWORDS=new Set(["fc","cf","sc","ac","as","afc","fk","sk","nk","bk","cd","sd","rc","ud","sv","bv","vfb","fsv","ssc","us","real","club","de","del","la","las","los","el","atletico","atl","balompie","sporting","inter","united","utd","city"]);
const CACHE=new Map();
function cacheGet(k){const it=CACHE.get(k);if(!it)return null;if(Date.now()>it.exp){CACHE.delete(k);return null;}return it.val;}
function cacheSet(k,val,ttlSec=86400){CACHE.set(k,{exp:Date.now()+ttlSec*1000,val});}
function lagosDateParts(d=new Date()){const fmt=new Intl.DateTimeFormat("en-CA",{timeZone:"Africa/Lagos",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});const p={};for(const x of fmt.formatToParts(d))p[x.type]=x.value;const h=p.hour==="24"?"00":p.hour;return{dateStr:p.year+"-"+p.month+"-"+p.day,hour:parseInt(h,10),isoLagos:p.year+"-"+p.month+"-"+p.day+"T"+h+":"+p.minute+":"+p.second+"+01:00"};}
function localToday(){return lagosDateParts().dateStr;}
function validDate(v){return/^\d{4}-\d{2}-\d{2}$/.test(String(v||""))&&!Number.isNaN(Date.parse(v+"T00:00:00Z"));}
function cleanGoalVal(v){if(typeof v==="boolean"||v===null||v===undefined||v==="")return null;const n=Number(v);return Number.isInteger(n)?n:null;}
function formatScore(h,a){h=cleanGoalVal(h);a=cleanGoalVal(a);return h!==null&&a!==null?h+" - "+a:"";}
async function fetchWithTimeout(url,options={},ms=REQUEST_TIMEOUT_MS){const c=new AbortController();const t=setTimeout(()=>c.abort(),ms);try{return await fetch(url,{...options,signal:c.signal});}finally{clearTimeout(t);}}
function cleanSupabaseUrl(){return SUPABASE_URL.endsWith("/rest/v1")?SUPABASE_URL.slice(0,-8):SUPABASE_URL;}
function supabaseEnabled(){return Boolean(SUPABASE_URL&&SUPABASE_SERVICE);}
async function sbRequest(method,table,query="",data=null,prefer=null){
  if(!supabaseEnabled())return{error:"Supabase not configured"};
  let url=cleanSupabaseUrl()+"/rest/v1/"+table;if(query)url+="?"+query;
  const headers={apikey:SUPABASE_SERVICE,Authorization:"Bearer "+SUPABASE_SERVICE,"Content-Type":"application/json"};
  if(prefer)headers.Prefer=prefer;
  let last="";
  for(let i=0;i<3;i++){try{const r=await fetchWithTimeout(url,{method,headers,body:data!==null?JSON.stringify(data):undefined});const text=await r.text();if(r.status>=400)return{error:"Supabase HTTP "+r.status+": "+text};if(!text)return{ok:true,status:r.status};try{return JSON.parse(text);}catch{return{ok:true,body:text,status:r.status};}}catch(e){last=String(e.message||e);if(i<2)await new Promise(r=>setTimeout(r,400*(i+1)));}}
  return{error:last};
}
function defaultBudget(d){return{budget_date:d,fixture_calls_used:0,odds_pages_used:0,live_score_calls_used:0,total_calls_used:0,fetched_fixture_dates:[],odds_fetched_for_today:false,last_live_sync_at:"",updated_at:new Date().toISOString()};}
async function sbGetBudget(d,bypass=false){
  if(!bypass){const c=cacheGet("budget:"+d);if(c)return c;}
  if(supabaseEnabled()){const rows=await sbRequest("GET","goalzone_api_budget","budget_date=eq."+encodeURIComponent(d)+"&select=*&limit=1",null,"return=representation");
    if(Array.isArray(rows)&&rows.length){const r=rows[0];const b={budget_date:d,fixture_calls_used:Number(r.fixture_calls_used||0),odds_pages_used:Number(r.odds_pages_used||0),live_score_calls_used:Number(r.live_score_calls_used||0),total_calls_used:Number(r.fixture_calls_used||0)+Number(r.live_score_calls_used||0),fetched_fixture_dates:r.fetched_fixture_dates||[],odds_fetched_for_today:Boolean(Number(r.odds_pages_used||0)>0||r.odds_fetched_for_today),last_live_sync_at:r.last_live_sync_at||"",updated_at:r.updated_at||""};cacheSet("budget:"+d,b,60);return b;}}
  const f=defaultBudget(d);cacheSet("budget:"+d,f,30);return f;
}
async function sbSaveBudget(b){b.fixture_calls_used=Number(b.fixture_calls_used||0);b.live_score_calls_used=Number(b.live_score_calls_used||0);b.odds_pages_used=Number(b.odds_pages_used||0);b.odds_fetched_for_today=Boolean(b.odds_pages_used>0||b.odds_fetched_for_today);b.total_calls_used=b.fixture_calls_used+b.live_score_calls_used;b.updated_at=new Date().toISOString();cacheSet("budget:"+b.budget_date,b,60);if(supabaseEnabled()){const r=await sbRequest("POST","goalzone_api_budget","on_conflict=budget_date",b,"resolution=merge-duplicates,return=minimal");if(r&&r.error)return String(r.error);}return null;}
function remainingGoalApiBudget(b){return Math.max(0,MAX_TOTAL_GOALAPI_CALLS_PER_DAY-Number(b.fixture_calls_used||0)-Number(b.live_score_calls_used||0));}
function remainingLiveScoreBudget(b){return Math.max(0,MAX_LIVE_SCORE_CALLS_PER_DAY-Number(b.live_score_calls_used||0));}
async function getCachedStandings72h(id){const ck="std72:"+id;const m=cacheGet(ck);if(m)return m;if(!supabaseEnabled())return null;const rows=await sbRequest("GET","goalzone_standings_cache","league_id=eq."+encodeURIComponent(String(id))+"&select=standings,updated_at&limit=1",null,"return=representation");if(Array.isArray(rows)&&rows.length&&rows[0].updated_at&&rows[0].standings){const age=(Date.now()-Date.parse(rows[0].updated_at))/1000;if(age<STANDINGS_CACHE_TTL_SEC&&Array.isArray(rows[0].standings)&&rows[0].standings.some(r=>Number(r.played||0)>0)){cacheSet(ck,rows[0].standings,Math.floor(STANDINGS_CACHE_TTL_SEC-age));return rows[0].standings;}}return null;}
async function saveCachedStandings72h(id,data){if(!data)return;cacheSet("std72:"+id,data,STANDINGS_CACHE_TTL_SEC);if(supabaseEnabled())await sbRequest("POST","goalzone_standings_cache","on_conflict=league_id",{league_id:String(id),standings:data,updated_at:new Date().toISOString()},"resolution=merge-duplicates,return=minimal");}
function sanitizeSnapshotMatches(matches,cards){
  const clean=[];const smap=new Map();
  for(const m of matches||[]){const it={...m};it.home_goals=cleanGoalVal(it.home_goals);it.away_goals=cleanGoalVal(it.away_goals);it.score=formatScore(it.home_goals,it.away_goals);clean.push(it);if(it.fixture_id)smap.set(String(it.fixture_id),it);}
  clean.sort((a,b)=>(FINISHED_STATUS_CODES.has(String(a.status_short||"").toUpperCase())?1:0)-(FINISHED_STATUS_CODES.has(String(b.status_short||"").toUpperCase())?1:0));
  const cc=(cards||[]).map(c=>{const legs=(c.legs||[]).map(leg=>{const lc={...leg};const src=smap.get(String(lc.fixture_id||""));if(src){lc.home_goals=src.home_goals;lc.away_goals=src.away_goals;lc.score=src.score;lc.status_short=src.status_short;lc.status=src.status;lc.minute_badge=src.minute_badge;lc.elapsed=src.elapsed;lc.ht_score=src.ht_score||lc.ht_score||"";lc.ft_score=src.ft_score||src.score;if(src.stats){lc.stats=src.stats;const sm={"Total Corners Over 8.5":[src.stats.corners,src.stats.corners_home,src.stats.corners_away],"Total Cards Over 3.5":[src.stats.cards,src.stats.cards_home,src.stats.cards_away],"Total Shots Over 15.5":[src.stats.shots,src.stats.shots_home,src.stats.shots_away],"Home Shots on Target Over 3.5":[src.stats.sot,src.stats.sot_home,src.stats.sot_away]}[lc.market];if(sm){lc.stats_value=sm[0]??lc.stats_value??0;lc.stats_home=sm[1]??lc.stats_home??0;lc.stats_away=sm[2]??lc.stats_away??0;}}}else{lc.home_goals=cleanGoalVal(lc.home_goals);lc.away_goals=cleanGoalVal(lc.away_goals);lc.score=formatScore(lc.home_goals,lc.away_goals);}return lc;});legs.sort((a,b)=>(FINISHED_STATUS_CODES.has(String(a.status_short||"").toUpperCase())?1:0)-(FINISHED_STATUS_CODES.has(String(b.status_short||"").toUpperCase())?1:0));return{...c,legs};});
  return[clean,cc];
}
async function pruneOld(ref){if(!supabaseEnabled()||!validDate(ref))return;const dt=new Date(ref+"T00:00:00Z");dt.setUTCDate(dt.getUTCDate()-(HISTORY_RETENTION_DAYS-1));await sbRequest("DELETE","goalzone_daily_snapshots","snapshot_date=lt."+encodeURIComponent(dt.toISOString().slice(0,10)),null,"return=minimal");}
async function sbListHistoryDates(limit=HISTORY_RETENTION_DAYS){if(!supabaseEnabled())return[];const rows=await sbRequest("GET","goalzone_daily_snapshots","select=snapshot_date&order=snapshot_date.desc&limit="+Math.max(1,Math.min(limit,30)),null,"return=representation");return Array.isArray(rows)?rows.map(r=>String(r.snapshot_date)).filter(Boolean).slice(0,HISTORY_RETENTION_DAYS):[];}
async function sbUpsertSnapshot(dateStr,payload){const sc=sanitizeSnapshotMatches(payload.matches||[],payload.cards||[]);const sp={...payload,matches:sc[0],cards:sc[1]};cacheSet("snapshot:"+dateStr,sp,3600);if(!supabaseEnabled())return"Supabase env vars missing";const row={snapshot_date:dateStr,timezone:sp.timezone||"Africa/Lagos",source:sp.source||"GoalAPI + API-Football Odds Only",cards:sc[1],matches:sc[0],standings:{},updated_at:new Date().toISOString()};const r=await sbRequest("POST","goalzone_daily_snapshots","on_conflict=snapshot_date",row,"resolution=merge-duplicates,return=minimal");if(r&&r.error)return String(r.error);await pruneOld(dateStr);return null;}
async function sbGetSnapshot(dateStr){const c=cacheGet("snapshot:"+dateStr);if(c&&Array.isArray(c.matches)&&c.matches.length){const sc=sanitizeSnapshotMatches(c.matches,c.cards||[]);return{...c,matches:sc[0],cards:sc[1]};}if(!supabaseEnabled())return c||null;const rows=await sbRequest("GET","goalzone_daily_snapshots","snapshot_date=eq."+encodeURIComponent(dateStr)+"&select=*&limit=1",null,"return=representation");if(Array.isArray(rows)&&rows.length){const r=rows[0];const sc=sanitizeSnapshotMatches(r.matches||[],r.cards||[]);const snap={date:String(r.snapshot_date||dateStr),timezone:r.timezone||"Africa/Lagos",source:r.source||"Supabase",cards:sc[1],matches:sc[0],standings:{}};cacheSet("snapshot:"+dateStr,snap,3600);return snap;}return null;}
async function goalApiEnvelope(p){
  if(!GOAL_API_KEY)return[null,null,"GOAL_API_KEY is not set."];
  const url=GOAL_API_BASE_URL+"/"+p.replace(/^\/+/,"");
  try{const r=await fetchWithTimeout(url,{headers:{"x-api-key":GOAL_API_KEY,Authorization:"Bearer "+GOAL_API_KEY,Accept:"application/json"}});const text=await r.text();
    if(r.status>=400)return[null,null,"GoalAPI HTTP "+r.status+" on "+url+": "+text.replace(/\n/g," ").slice(0,140)];
    const j=JSON.parse(text);
    if(j&&typeof j==="object"&&!Array.isArray(j)){if(j.error)return[null,null,String(j.error)];if(j.success===false)return[null,null,String(j.error||"GoalAPI error")];let rows=j;if(Array.isArray(j.data))rows=j.data;else if(j.data&&typeof j.data==="object")rows=j.data;return[rows,j.pagination||null,null];}
    return[j,null,null];
  }catch(e){return[null,null,"GoalAPI error on "+url+": "+(e.message||e)];}
}
async function goalApiGet(p){const o=await goalApiEnvelope(p);return[o[0],o[2]];}
async function goalApiFetchAllPages(base,budget,field="fixture_calls_used",maxPages=15,pageSize=50){
  const out=[];const seen=new Set();const sep=base.includes("?")?"&":"?";let offset=0;let calls=0;
  for(let i=0;i<maxPages;i++){
    if(remainingGoalApiBudget(budget)<=0)break;
    if(field==="live_score_calls_used"&&remainingLiveScoreBudget(budget)<=0)break;
    const o=await goalApiEnvelope(base+sep+"offset="+offset);budget[field]=Number(budget[field]||0)+1;calls++;
    if(o[2])return[out,calls,o[2]];
    const rows=o[0];if(!Array.isArray(rows)||!rows.length)return[out,calls,null];
    let added=0;for(const it of rows){const id=it&&it.id!=null?String(it.id):null;if(id&&seen.has(id))continue;if(id)seen.add(id);out.push(it);added++;}
    if(!added)break;
    const pg=o[1];
    if(pg&&typeof pg==="object"){if(pg.hasMore===false)break;const total=Number(pg.total);const next=offset+rows.length;if(Number.isFinite(total)&&total>0&&next>=total)break;if(pg.hasMore!==true&&rows.length<pageSize)break;offset=next;}
    else{if(rows.length<pageSize)break;offset+=rows.length;}
  }
  return[out,calls,null];
}
function mapGoalStatus(raw){
  const st=String(raw.matchStatus||"").toUpperCase();const period=String(raw.matchPeriod||"").toUpperCase();
  const live=String(raw.matchLive||"0")==="1"||raw.matchLive===1||raw.matchLive===true||["LIVE","IN_PLAY","IN_PROGRESS"].includes(st);
  if(["FINISHED","FT","FULL_TIME","FULLTIME","MATCH_FINISHED"].includes(st))return"FT";
  if(st==="HALF_TIME"||st==="HT"||period==="HALF_TIME")return"HT";
  if(live)return period.includes("SECOND")||period==="2H"?"2H":"1H";
  return"NS";
}
function normalizeGoalFixture(raw){
  const leagueObj=raw.league&&typeof raw.league==="object"?raw.league:{};
  const homeObj=raw.homeTeam&&typeof raw.homeTeam==="object"?raw.homeTeam:{};
  const awayObj=raw.awayTeam&&typeof raw.awayTeam==="object"?raw.awayTeam:{};
  return{
    league:{id:raw.leagueId||leagueObj.id,name:raw.leagueName||leagueObj.name||"",country:raw.countryName||(leagueObj.country&&leagueObj.country.name)||""},
    fixture:{id:raw.id,date:raw.kickoffUtc||(raw.matchDate+"T"+(raw.matchTime||"00:00")+":00.000Z"),status:{short:mapGoalStatus(raw),long:String(raw.matchStatus||""),elapsed:raw.matchElapsed!==undefined?raw.matchElapsed:(raw.elapsed!==undefined?raw.elapsed:null)}},
    teams:{home:{name:raw.homeTeamName||homeObj.name||""},away:{name:raw.awayTeamName||awayObj.name||""}},
    goals:{home:raw.homeTeamScore!==undefined?raw.homeTeamScore:raw.homeScore,away:raw.awayTeamScore!==undefined?raw.awayTeamScore:raw.awayScore},
    _htRaw:(raw.homeTeamHalftimeScore!=null&&raw.awayTeamHalftimeScore!=null)?String(raw.homeTeamHalftimeScore)+" - "+String(raw.awayTeamHalftimeScore):null,
    _league_id:raw.leagueId||leagueObj.id,_standings:raw._standings||[]
  };
}
function normalizeGoalStandings(rows){
  const arr=Array.isArray(rows)?rows:(rows&&Array.isArray(rows.standings)?rows.standings:(rows&&Array.isArray(rows.data)?rows.data:[]));
  return arr.map(r=>{const name=String(r.teamName||r.team_name||(r.team&&r.team.name)||r.name||"");const played=Number(r.overallLeaguePlayed??r.played??r.matches_played??r.games??r.mp??0);const gf=Number(r.overallLeagueGF??r.goalsFor??r.goals_for??r.gf??0);const ga=Number(r.overallLeagueGA??r.goalsAgainst??r.goals_against??r.ga??0);const home=r.home||{};const away=r.away||{};
    return{team:{name},rank:Number(r.overallLeaguePosition??r.position??r.rank??0)||null,position:Number(r.overallLeaguePosition??r.position??r.rank??0)||null,played,goals_for:gf,goals_against:ga,gf,ga,
    home:{played:Number(r.homeLeaguePlayed??home.played??played),goals_for:Number(r.homeLeagueGF??home.goalsFor??home.gf??gf),goals_against:Number(r.homeLeagueGA??home.goalsAgainst??home.ga??ga)},
    away:{played:Number(r.awayLeaguePlayed??away.played??played),goals_for:Number(r.awayLeagueGF??away.goalsFor??away.gf??gf),goals_against:Number(r.awayLeagueGA??away.goalsAgainst??away.ga??ga)}};});}
   async function goalApiFetchAllForDate(dateStr,budget){
  const o=await goalApiFetchAllPages("fixtures/date/"+encodeURIComponent(dateStr),budget,"fixture_calls_used",15,50);
  let fixturesRaw=o[0];let calls=o[1];let err=o[2];
  if(err&&!fixturesRaw.length){const o2=await goalApiFetchAllPages("fixtures?from="+encodeURIComponent(dateStr)+"&to="+encodeURIComponent(dateStr),budget,"fixture_calls_used",15,50);fixturesRaw=o2[0];calls+=o2[1];err=o2[2];}
  if(err&&!fixturesRaw.length){await sbSaveBudget(budget);return[[],[err],calls];}
  const leagueIds=[];for(const f of fixturesRaw){const id=f.leagueId||(f.league&&f.league.id);if(id&&!leagueIds.includes(id))leagueIds.push(id);}
  const byLeague={};const uncached=[];
  for(const id of leagueIds){const c=await getCachedStandings72h(String(id));if(c)byLeague[String(id)]=c;else uncached.push(id);}
  for(let i=0;i<uncached.length;i+=8){
    if(remainingGoalApiBudget(budget)<=0)break;
    const batch=uncached.slice(i,i+8);
    const results=await Promise.all(batch.map(async id=>{let n=0;let g=await goalApiGet("leagues/"+id+"/standings");n++;let rows=g[0];if(!rows||(Array.isArray(rows)&&!rows.length)){g=await goalApiGet("standings/"+id);n++;rows=g[0];}return[id,normalizeGoalStandings(rows),n];}));
    for(const[id,rows,n]of results){calls+=n;budget.fixture_calls_used=Number(budget.fixture_calls_used||0)+n;if(rows&&rows.length){byLeague[String(id)]=rows;await saveCachedStandings72h(String(id),rows);}}
  }
  const fixtures=fixturesRaw.map(f=>{const n=normalizeGoalFixture(f);n._standings=byLeague[String(n._league_id)]||[];return n;});
  const fetched=Array.isArray(budget.fetched_fixture_dates)?[...budget.fetched_fixture_dates]:[];if(!fetched.includes(dateStr)&&fixtures.length)fetched.push(dateStr);budget.fetched_fixture_dates=fetched;await sbSaveBudget(budget);
  return[fixtures,err?[err]:[],calls];
}
function normTeamKey(name){const ALIAS={utd:"united",man:"manchester",wolves:"wolverhampton",inter:"internazionale",spurs:"tottenham",psg:"paris",atleti:"atletico",depor:"deportivo",gladbach:"monchengladbach"};const ascii=String(name||"").normalize("NFKD").replace(/[\u0300-\u036f]/g,"").toLowerCase().replace(/[^a-z0-9\s]/g," ");let t=ascii.split(/\s+/).filter(x=>x&&!TEAM_STOPWORDS.has(x)&&x.length>1);if(!t.length)t=ascii.split(/\s+/).filter(x=>x&&!TEAM_STOPWORDS.has(x));t=t.map(x=>ALIAS[x]||x);return t.length?t.join(" "):ascii.trim().replace(/\s+/g," ");}
async function apifootballGetOddsForDate(dateStr,budget){
  if(!API_FOOTBALL_KEY)return[{byKey:{},entries:[]},"API_FOOTBALL_KEY is not set."];
  const byKey={};const entries=[];let page=1;const teamMap={};
  try{const fr=await fetchWithTimeout(APIFOOTBALL_BASE_URL+"/fixtures?date="+encodeURIComponent(dateStr),{headers:{"x-apisports-key":API_FOOTBALL_KEY}});if(fr.status<400){const fp=await fr.json();for(const f of fp.response||[]){if(f.fixture&&f.teams)teamMap[String(f.fixture.id)]=f.teams;}}}catch(e){}
  while(page<=3){try{
    const r=await fetchWithTimeout(APIFOOTBALL_BASE_URL+"/odds?date="+encodeURIComponent(dateStr)+"&page="+page,{headers:{"x-apisports-key":API_FOOTBALL_KEY}});
    if(r.status>=400)return[{byKey,entries},"API-Football odds HTTP "+r.status+": "+(await r.text()).slice(0,160)];
    const payload=await r.json();if(payload.errors&&Object.keys(payload.errors).length)return[{byKey,entries},"API-Football odds error: "+JSON.stringify(payload.errors).slice(0,200)];
    const rows=payload.response||[];budget.odds_pages_used=Number(budget.odds_pages_used||0)+1;if(!rows.length)break;
    for(const item of rows){const teams=item.teams||teamMap[String(item.fixture&&item.fixture.id)]||{};
      const h=String((teams.home&&teams.home.name)||"");const a=String((teams.away&&teams.away.name)||"");if(!h||!a)continue;
      const hn=normTeamKey(h);const an=normTeamKey(a);const kickoffIso=String((item.fixture&&item.fixture.date)||"");let kickoffMs=null;let lagosDate=dateStr;
      if(kickoffIso&&!Number.isNaN(Date.parse(kickoffIso))){kickoffMs=Date.parse(kickoffIso);lagosDate=lagosDateParts(new Date(kickoffMs)).dateStr;}
      const markets={};const _arr={};
      for(const bm of item.bookmakers||[])for(const bet of bm.bets||[]){const label=String(bet.name||"").toLowerCase().trim();if(label.includes("half"))continue;for(const v of bet.values||[]){const val=String(v.value||"");const odd=parseFloat(v.odd);if(!Number.isFinite(odd)||odd<=1)continue;let m=null;
        if(label==="goals over/under"||label==="over/under"){if(val==="Over 1.5")m="Over 1.5";else if(val==="Over 2.5")m="Over 2.5";}
        else if(label==="corners over under"||label==="corners over/under"){if(val==="Over 8.5")m="Total Corners Over 8.5";}
       else if(label==="cards over/under"||label==="cards over under"){if(val==="Over 3.5")m="Total Cards Over 3.5";}
        else if(label==="both teams to receive a card"||label==="both teams receive a card"||label==="both teams to get a card"){if(val.toLowerCase()==="yes")m="Both Teams to Receive a Card";}
    else if(label==="both teams score"||label==="both teams to score"||label==="btts"){if(val.toLowerCase()==="yes")m="BTTS";}
  else if(label==="total - home"||label==="home team total goals"||label==="home team total") {if(val==="Over 1.5")m="Home Over 1.5";}
   else if(label==="total - away"||label==="away team total goals"||label==="away team total") {if(val==="Over 1.5")m="Away Over 1.5";}
        
if(m){(_arr[m]=_arr[m]||[]).push(odd);}}}
      
for(const k in _arr){const s=_arr[k].sort((x,y)=>x-y);markets[k]=s[Math.floor(s.length/2)];}if(Object.keys(markets).length){byKey[hn+"|"+an+"|"+lagosDate]={...(byKey[hn+"|"+an+"|"+lagosDate]||{}),...markets};entries.push({hNorm:hn,aNorm:an,hTokens:new Set(hn.split(" ").filter(Boolean)),aTokens:new Set(an.split(" ").filter(Boolean)),lagosDate,kickoffMs,markets});}}
    const paging=payload.paging||{};if(Number(paging.current||page)>=Number(paging.total||1))break;page++;
  }catch(e){return[{byKey,entries},"API-Football odds error: "+(e.message||e)];}}
  return[{byKey,entries},null];
}
function resolveRealOdds(store,home,away,dateStr,kickoffMs){
  if(!store)return{};const hn=normTeamKey(home);const an=normTeamKey(away);if(!hn||!an)return{};
  const exact=(store.byKey||{})[hn+"|"+an+"|"+dateStr];if(exact&&Object.keys(exact).length)return exact;
  const ht=new Set(hn.split(" ").filter(Boolean));const at=new Set(an.split(" ").filter(Boolean));let best=null;let bestScore=0;let tied=false;
  const sim=(n,t,cn,ct)=>{if(n===cn)return 3;const ov=[...t].filter(x=>ct.has(x)).length;const pre=[...t].some(x=>x.length>=4&&[...ct].some(y=>y.length>=4&&(y.startsWith(x)||x.startsWith(y))));const mn=Math.min(t.size,ct.size);if(mn>=2&&ov>=2)return 2+ov*0.25;if(ov>=1)return 1.5;if(pre)return 1.2;return 0;};
  for(const e of store.entries||[]){if(e.lagosDate!==dateStr)continue;if(kickoffMs&&e.kickoffMs&&Math.abs(kickoffMs-e.kickoffMs)/3600000>2.5)continue;const hs=sim(hn,ht,e.hNorm,e.hTokens);const as=sim(an,at,e.aNorm,e.aTokens);if(hs<1.2||as<1.2||hs+as<3)continue;let score=hs+as;if(score>bestScore+0.01){bestScore=score;best=e.markets;tied=false;}else if(Math.abs(score-bestScore)<=0.01)tied=true;}
  return tied?{}:(best||{});
}
function parseKickoff(s){const raw=String(s||"").trim();if(/^\d+$/.test(raw)){let ts=Number(raw);if(ts>10000000000)ts=Math.floor(ts/1000);return new Date(ts*1000);}const d=new Date(/[zZ]|[+-]\d{2}:?\d{2}$/.test(raw)?raw:raw+"Z");if(Number.isNaN(d.getTime()))throw new Error("Invalid kickoff");return d;}
function lagosWindowName(h){if(h<6)return"midnight";if(h<13)return"morning";if(h<17)return"afternoon";if(h<22)return"evening";return"late_night";}
function poissonOver(exp,line){const lam=Math.max(exp,0.2);const kmax=Math.floor(line);let term=Math.exp(-lam);let cdf=term;for(let k=1;k<=kmax;k++){term=term*lam/k;cdf+=term;}return Math.round(Math.max(0,Math.min(1,1-cdf))*10000)/10000;}
function simpleHash(s){let h=0;for(let i=0;i<s.length;i++)h=(Math.imul(31,h)+s.charCodeAt(i))|0;return Math.abs(h);}
function estimatedOdd(mkt,prob,seed,floor,cap){const lo=CAPPED_148_MARKETS.has(mkt)?1.30:floor;const hi=CAPPED_148_MARKETS.has(mkt)?Math.min(1.48,cap):cap;if(hi<=lo)return Math.round(lo*100)/100;const p=Math.max(0.35,Math.min(0.95,prob));const pf=Math.max(0,Math.min(1,(0.85-p)/0.5));const jit=((Math.abs(seed)%100)/100)*0.35;const blend=Math.max(0,Math.min(1,0.65*pf+0.35*jit));return Math.round(Math.max(lo,Math.min(hi,lo+blend*(hi-lo)))*100)/100;}
function formatMinuteBadge(st,elapsed){const s=String(st||"").toUpperCase();if(FINISHED_STATUS_CODES.has(s))return["FT","AET","PEN","PENS","FINAL"].includes(s)?"FT":s;if(s==="HT")return"HT";if(LIVE_STATUS_CODES.has(s))return elapsed!=null?elapsed+"'":"LIVE";if(["NS","TBD","SCHEDULED"].includes(s))return"NS";return s||"Upcoming";}
function hasActiveOrPending(matches,now=Date.now()){for(const m of matches||[]){const st=String(m.status_short||"").toUpperCase();if(LIVE_STATUS_CODES.has(st))return true;if(FINISHED_STATUS_CODES.has(st))continue;try{const k=parseKickoff(m.kickoff_lagos||m.kickoff).getTime();const dh=(now-k)/3600000;if(dh>=-3&&dh<=3)return true;if(st==="NS"&&k<now)return true;}catch{}}return false;}
function standingsLookup(rows,home,away){const flat=Array.isArray(rows)?rows:[];const find=name=>{const nk=normTeamKey(name);for(const r of flat){if(normTeamKey((r.team&&r.team.name)||r.name||"")===nk)return r;}for(const r of flat){const tk=normTeamKey((r.team&&r.team.name)||r.name||"");if(nk&&tk&&(nk.includes(tk)||tk.includes(nk)))return r;}return null;};return[find(home),find(away)];}
function teamStats(row){if(!row)return null;const num=(...v)=>{for(const x of v)if(x!=null&&x!==""&&!Number.isNaN(Number(x)))return Number(x);return 0;};const played=num(row.played);const gf=num(row.goals_for,row.gf);const ga=num(row.goals_against,row.ga);const home=row.home||{};const away=row.away||{};const hPlayed=num(home.played)||played;const aPlayed=num(away.played)||played;return{played:Math.max(played,hPlayed,aPlayed),gf,ga,hPlayed,aPlayed,hGf:num(home.goals_for,home.gf,played?(gf/played)*hPlayed:0),hGa:num(home.goals_against,home.ga,played?(ga/played)*hPlayed:0),aGf:num(away.goals_for,away.gf,played?(gf/played)*aPlayed:0),aGa:num(away.goals_against,away.ga,played?(ga/played)*aPlayed:0),rank:num(row.rank,row.position)||null};}
function evaluateGoalMatch(raw,oddsStore,seedOffset=0){
  const league=raw.league||{};const fixture=raw.fixture||{};const teams=raw.teams||{};const goals=raw.goals||{};
  const comp=String(league.name||"Football");const country=String(league.country||"International");
  const home=String((teams.home&&teams.home.name)||"");const away=String((teams.away&&teams.away.name)||"");if(!home||!away)return null;
  let dt;try{dt=parseKickoff(fixture.date);}catch{return null;}
  const lagos=lagosDateParts(dt);const fid=String(fixture.id||(comp+"-"+lagos.dateStr+"-"+home+"-"+away));
  const stShort=String((fixture.status&&fixture.status.short)||"NS").toUpperCase();
  const elapsed=fixture.status?fixture.status.elapsed:null;
  let htH=null,htA=null;if(raw._htRaw&&String(raw._htRaw).includes("-")){const p=String(raw._htRaw).split("-").map(x=>cleanGoalVal(x.trim()));htH=p[0]??null;htA=p[1]??null;}
  let hg=cleanGoalVal(goals.home);let ag=cleanGoalVal(goals.away);if(stShort==="NS"){hg=null;ag=null;}
  const[hRow,aRow]=standingsLookup(raw._standings||[],home,away);const hs=teamStats(hRow);const as=teamStats(aRow);
  const seed=simpleHash(home)*7+simpleHash(away)*13+seedOffset;
  let expHome=1.35,expAway=1.15,note="Standings missing - league average used";
  if(hs&&as&&(hs.played>=1||as.played>=1)){
    const hw=Math.min(1,(hs.played||0)/5);const aw=Math.min(1,(as.played||0)/5);
    const hAtt=hs.hPlayed?hs.hGf/hs.hPlayed:1.35;const hCon=hs.hPlayed?hs.hGa/hs.hPlayed:1.15;
    const aAtt=as.aPlayed?as.aGf/as.aPlayed:1.15;const aCon=as.aPlayed?as.aGa/as.aPlayed:1.25;
    expHome=Math.round(Math.max(0.55,Math.min(3.6,1.35*(1-hw)+(hAtt*0.55+aCon*0.45)*hw))*100)/100;
    expAway=Math.round(Math.max(0.45,Math.min(3.4,1.15*(1-aw)+(aAtt*0.55+hCon*0.45)*aw))*100)/100;
    note="Table "+(hs.rank?"#"+hs.rank:"N/A")+" vs "+(as.rank?"#"+as.rank:"N/A");
  }
  const expTotal=Math.round((expHome+expAway)*100)/100;
  const pO15=poissonOver(expTotal,1.5),pO25=poissonOver(expTotal,2.5);
  const pBtts=Math.round((1-Math.exp(-expHome))*(1-Math.exp(-expAway))*10000)/10000;
  const pHO15=poissonOver(expHome,1.5),pAO15=poissonOver(expAway,1.5);
  const pHO05=Math.round((1-Math.exp(-expHome))*10000)/10000,pAO05=Math.round((1-Math.exp(-expAway))*10000)/10000;
  const pFhO05=Math.round(Math.min(0.94,poissonOver(expTotal*0.45,0.5))*10000)/10000;
  const real=resolveRealOdds(oddsStore,home,away,lagos.dateStr,dt.getTime());
  const q={};const add=(m,prob,floor,cap,reason)=>{const has=real[m]!==undefined;q[m]={confidence:prob,odds:has?Number(real[m]):estimatedOdd(m,prob,seed+m.length*7,floor,cap),odds_source:has?"bookmaker":"estimated",reason};};
  if(pO15>=0.55&&expTotal>=1.8)add("Over 1.5",pO15,1.15,1.35,note);
  if(pO25>=0.40&&expTotal>=2.2)add("Over 2.5",Math.max(0.55,pO25),1.30,1.48,note);
  if(pBtts>=0.42&&expHome>=0.9&&expAway>=0.85)add("BTTS",Math.max(0.56,pBtts),1.30,1.48,note);
  if(expHome>=1.2)add("Home Over 1.5",Math.max(0.58,pHO15),1.30,1.48,"Home exp "+expHome);
  if(expAway>=1.0)add("Away Over 1.5",Math.max(0.56,pAO15),1.30,1.48,"Away exp "+expAway);
  if(pFhO05>=0.55)add("First-Half Over 0.5",pFhO05,1.15,1.32,"1H flow");
  if(pHO05>=0.60)add("Home Score Over 0.5",pHO05,1.08,1.22,"Home exp "+expHome);
  if(pAO05>=0.58)add("Away Score Over 0.5",pAO05,1.12,1.28,"Away exp "+expAway);
  if(hs&&as&&hs.played>=3&&as.played>=3){
    const fhH=Math.round(Math.max(0.2,Math.min(2.2,(hs.hPlayed?hs.hGf/hs.hPlayed:0)*0.48+(as.aPlayed?as.aGa/as.aPlayed:0)*0.52))*100)/100;
    const fhA=Math.round(Math.max(0.15,Math.min(2.0,(as.aPlayed?as.aGf/as.aPlayed:0)*0.46+(hs.hPlayed?hs.hGa/hs.hPlayed:0)*0.54))*100)/100;
    const fhT=fhH+fhA;const p=poissonOver(fhT,1.5);
    if(fhT>=1.2&&fhH>=0.55&&fhA>=0.45&&p>=0.52)add("First-Half Over 1.5",Math.max(0.60,p),1.30,1.48,"FH exp "+fhT.toFixed(2));
  }
  const expCorners=expTotal*4.2;if(expTotal>=2.2&&poissonOver(expCorners,8.5)>=0.55)add("Total Corners Over 8.5",Math.max(0.56,poissonOver(expCorners,8.5)),1.30,1.48,"Exp corners "+expCorners.toFixed(1));
  const expHomeSOT=expHome*2.8;if(expHome>=1.5&&poissonOver(expHomeSOT,3.5)>=0.55)add("Home Shots on Target Over 3.5",Math.max(0.58,poissonOver(expHomeSOT,3.5)),1.30,1.48,"Exp home SOT "+expHomeSOT.toFixed(1));
  const expShots=expTotal*8.5;if(expTotal>=2.3&&poissonOver(expShots,15.5)>=0.52)add("Total Shots Over 15.5",Math.max(0.56,poissonOver(expShots,15.5)),1.30,1.48,"Exp shots "+expShots.toFixed(1));
  const expCards=expTotal*1.85;if(expTotal>=2.2&&poissonOver(expCards,3.5)>=0.50)add("Total Cards Over 3.5",Math.max(0.56,poissonOver(expCards,3.5)),1.30,1.48,"Exp cards "+expCards.toFixed(1));
  const pBothCard=Math.pow(1-Math.exp(-expCards/2),2);if(expTotal>=2.0&&pBothCard>=0.60)add("Both Teams to Receive a Card",Math.max(0.58,pBothCard),1.30,1.48,"Exp cards "+expCards.toFixed(1));
  if(!Object.keys(q).length)add("Over 1.5",0.60,1.15,1.35,"Baseline");
  const bestName=Object.keys(q).reduce((a,b)=>q[a].confidence>=q[b].confidence?a:b);const best=q[bestName];
  const marketOdds={};for(const k of Object.keys(q))marketOdds[k]=q[k].odds;
  return{fixture_id:fid,league_slug:String(league.id||comp),competition:comp,league:comp,country,tier:1,kickoff:fixture.date,kickoff_lagos:lagos.isoLagos,lagos_hour:lagos.hour,lagos_window:lagosWindowName(lagos.hour),home,away,home_team:home,away_team:away,home_rank:hRow?hRow.rank||null:null,away_rank:aRow?aRow.rank||null:null,status:FINISHED_STATUS_CODES.has(stShort)?"Match Finished":LIVE_STATUS_CODES.has(stShort)?"In Progress":"Not Started",status_short:stShort,minute_badge:formatMinuteBadge(stShort,elapsed),elapsed:elapsed??null,home_goals:hg,away_goals:ag,score:formatScore(hg,ag),ht_home_goals:htH,ht_away_goals:htA,ht_score:formatScore(htH,htA),ft_score:formatScore(hg,ag),selected_market:bestName,confidence:best.confidence,capability_score:best.confidence,reason:best.reason,qualified_markets:q,market_odds:marketOdds,stats:{corners:0,corners_home:0,corners_away:0,cards:0,cards_home:0,cards_away:0,shots:0,shots_home:0,shots_away:0,sot:0,sot_home:0,sot_away:0}};
}
function buildLeg(m,mkt){const q=m.qualified_markets[mkt];const isStat=["Total Corners Over 8.5","Total Cards Over 3.5","Total Shots Over 15.5","Home Shots on Target Over 3.5","Both Teams to Receive a Card"].includes(mkt);return{fixture_id:m.fixture_id,league_slug:m.league_slug,home:m.home,away:m.away,home_rank:m.home_rank,away_rank:m.away_rank,country:m.country,league:m.league,kickoff:m.kickoff_lagos,market:mkt,odds:Number(q.odds),odds_source:String(q.odds_source||"estimated"),confidence:Number(q.confidence),status:m.status,status_short:m.status_short,minute_badge:m.minute_badge,elapsed:m.elapsed,home_goals:cleanGoalVal(m.home_goals),away_goals:cleanGoalVal(m.away_goals),score:formatScore(m.home_goals,m.away_goals),ht_score:m.ht_score||"",ft_score:m.ft_score||formatScore(m.home_goals,m.away_goals),ht_home_goals:m.ht_home_goals??null,ht_away_goals:m.ht_away_goals??null,stats_value:isStat?0:null,stats_home:isStat?0:null,stats_away:isStat?0:null};}

function buildTargetCard(title,target,minOdds,minLegs,maxLegs,candidates,order,usedFids,strictUnique,requireTarget,usedMarkets,usedCount,forceSingle){
  const legs=[];let running=1;const picked=new Set();const pairs=[];const leagueCount=new Map();let btts=0,fh=0;const usedInCard=new Set();
  for(const m of candidates){
    if(running>=minOdds&&legs.length>=minLegs)break;
    const fid=String(m.fixture_id||"");if(!fid||picked.has(fid))continue;
    const lk=String((m.league||"")+"|"+(m.country||"")).toLowerCase();if((leagueCount.get(lk)||0)>=2)continue;
    if(strictUnique&&usedFids.has(fid))continue;
    if(usedCount&&(usedCount.get(fid)||0)>=3)continue;
    const q=m.qualified_markets||{};const already=usedMarkets?usedMarkets.get(fid)||new Set():new Set();let chosen=null;
    if(forceSingle){const only=order[0];if(only in q&&!already.has(only))chosen=only;else continue;}
    else{const sorted=[...order].sort((a,b)=>Number(q[b]?.odds||0)-Number(q[a]?.odds||0));
      for(const mk of sorted){if(mk==="BTTS"&&btts>=1)continue;if(mk==="First-Half Over 1.5"&&fh>=2)continue;if(usedInCard.has(mk))continue;if(mk in q&&!already.has(mk)){chosen=mk;break;}}
      if(!chosen)for(const mk of sorted){if(mk==="BTTS"&&btts>=1)continue;if(mk==="First-Half Over 1.5"&&fh>=2)continue;if(mk in q&&!already.has(mk)){chosen=mk;break;}}
      if(!chosen)continue;}
    leagueCount.set(lk,(leagueCount.get(lk)||0)+1);legs.push(buildLeg(m,chosen));usedInCard.add(chosen);if(chosen==="BTTS")btts++;if(chosen==="First-Half Over 1.5")fh++;picked.add(fid);pairs.push([fid,chosen]);running*=Number(q[chosen].odds);if(legs.length>=maxLegs)break;
  }
  if((running>=minOdds&&legs.length>=minLegs)||(!requireTarget&&legs.length>=minLegs)){
    if(strictUnique)picked.forEach(id=>usedFids.add(id));
    if(usedMarkets)for(const[fid,mk]of pairs){if(!usedMarkets.has(fid))usedMarkets.set(fid,new Set());usedMarkets.get(fid).add(mk);}
    if(usedCount)for(const[fid]of pairs)usedCount.set(fid,(usedCount.get(fid)||0)+1);
    return{market:title,target,total_odds:Math.round(running*100)/100,legs};
  }
  return null;
}
function isFemale(m){const s=((m.league||"")+" | "+(m.country||"")).toLowerCase();return/women|womens|female|femenil|femenina|ladies|dames|femmes|girls|damallsvenskan|frauen/.test(s);}
function isLower(m){return/u21|u19|u23|u18|u17|youth|reserve|amateur|tercera|rfef|challenge league|3\. liga|third division|fourth division|national league|league two/.test((m.league||"").toLowerCase());}
function isBadAfrican(m){
  const c=String(m.country||"").toLowerCase().trim();const l=String(m.league||"").toLowerCase();
  const africa=["nigeria","ghana","kenya","zambia","angola","tanzania","uganda","ethiopia","cameroon","senegal","mali","ivory coast","cote d'ivoire","dr congo","congo","mozambique","zimbabwe","botswana","namibia","rwanda","burundi","sudan","libya","mauritania","guinea","benin","togo","gabon","malawi","madagascar","sierra leone","liberia","gambia","burkina faso","niger","chad","eritrea","somalia","djibouti","eswatini","lesotho","south sudan"];
  if(africa.includes(c))return true;
  if(c==="south africa")return!/premier division|premiership|betway premiership/.test(l);
  if(c==="egypt")return!/premier league/.test(l);
  if(c==="morocco")return!/botola pro(?!.*2)|botola 1/.test(l)||/botola 2|amateur/.test(l);
  if(c==="algeria")return!/ligue 1/.test(l);
  if(c==="tunisia")return!/ligue 1|ligue professionnelle 1/.test(l);
  return false;
}
function leaguePriority(m){const s=(m.league||"").toLowerCase();const top=["premier league","la liga","serie a","bundesliga","ligue 1","primeira liga","eredivisie","champions league","brasileirao","saudi pro","mls","botola pro","super lig"];for(const k of top)if(s.includes(k))return 3;if(/championship|ligue 2|serie b|segunda|j1 league|k league|liga mx/.test(s))return 2;return 1;}

function buildCards(evaluated){
  const hasReal=m=>Object.values(m.qualified_markets||{}).some(q=>q.odds_source==="bookmaker")?1:0;let pool=[...evaluated].filter(m=>!isFemale(m)&&!isLower(m)&&!isBadAfrican(m)).sort((a,b)=>(hasReal(b)-hasReal(a))||(leaguePriority(b)-leaguePriority(a))||(b.capability_score-a.capability_score));
  const byLeague=new Map();for(const m of pool){const k=String((m.league||"")+"|"+(m.country||"")).toLowerCase();if(!byLeague.has(k))byLeague.set(k,[]);byLeague.get(k).push(m);}
  const balanced=[];let idx=0,added=true;while(added){added=false;for(const arr of byLeague.values())if(idx<arr.length){balanced.push(arr[idx]);added=true;}idx++;}
  pool=balanced;
  const usedFids=new Set(),usedMarkets=new Map(),usedCount=new Map(),cards=[];
   const ROLLOVER=["Over 1.5","Over 2.5"];
  const tight=m=>(m.capability_score||0)>=0.62&&ROLLOVER.some(s=>m.qualified_markets[s]&&Number(m.qualified_markets[s].confidence||0)>=0.65);
  const rPool=(a,b)=>{const full=pool.filter(m=>m.lagos_hour>=a&&m.lagos_hour<=b);const t=full.filter(tight);return t.length>=4?t:full;};
  const morningR=rPool(6,14),eveningR=rPool(15,23);
  for(const[title,p]of[["2.50 rollover - Morning card 1",morningR],["2.50 rollover - Morning card 2",[...morningR].reverse()],["2.50 rollover - Evening card 1",eveningR],["2.50 rollover - Evening card 2",[...eveningR].reverse()]]){
    const c=buildTargetCard(title,"2.50+",2.50,4,6,p,ROLLOVER,usedFids,true,false,usedMarkets,usedCount,false);if(c)cards.push(c);}
  const singleMarkets=[...ALL_APPROVED_MARKETS].map(mkt=>[mkt,pool.filter(m=>m.qualified_markets&&mkt in m.qualified_markets)]).filter(x=>x[1].length>=2).sort((a,b)=>a[1].length-b[1].length);
  for(const[mkt,p]of singleMarkets){const c=buildTargetCard(mkt+" Accumulator","12.00+",12,2,16,p,[mkt],usedFids,false,false,usedMarkets,usedCount,true);if(c)cards.push(c);}
  for(const[title,win]of[["Midnight Accumulator","midnight"],["Morning Accumulator","morning"],["Afternoon Accumulator","afternoon"],["Evening Accumulator","evening"],["Late Night Accumulator","late_night"]]){
    const p=pool.filter(m=>m.lagos_window===win);if(p.length<3)continue;const c=buildTargetCard(title,"12.00+",12,3,25,p,MIX_ALLOWED_MARKETS,usedFids,false,false,usedMarkets,usedCount,false);if(c)cards.push(c);}
  for(const[title,target,odds,min]of[["Mega Mix Accumulator (12.00+)","12.00+",12,4],["Mega Mix Accumulator (30.00+)","30.00+",30,5]]){
    const c=buildTargetCard(title,target,odds,min,30,pool,MIX_ALLOWED_MARKETS,usedFids,false,false,usedMarkets,usedCount,false);if(c)cards.push(c);}
  return cards;
}
function buildPayload(dateStr,raw,oddsStore,apiErr,budget){
  const byKey=new Map();const evaluated=[];
  raw.forEach((r,i)=>{const ev=evaluateGoalMatch(r,oddsStore,i);if(!ev)return;if(!String(ev.kickoff_lagos).startsWith(dateStr))return;const k=normTeamKey(ev.home)+"|"+normTeamKey(ev.away)+"|"+String(ev.kickoff_lagos).slice(0,16);const old=byKey.get(k);const score=x=>(FINISHED_STATUS_CODES.has(x.status_short)?3:LIVE_STATUS_CODES.has(x.status_short)?2:1);if(!old||score(ev)>score(old))byKey.set(k,ev);});
  byKey.forEach(ev=>evaluated.push(ev));
  const oddsMatched=evaluated.filter(m=>Object.values(m.qualified_markets||{}).some(q=>q.odds_source==="bookmaker")).length;
  evaluated.sort((a,b)=>b.capability_score-a.capability_score);
  return{date:dateStr,timezone:"Africa/Lagos",source:"GoalAPI Fixtures + Standings + Live Scores + API-Football Odds Only",all_fixtures_on_date_count:raw.length,raw_fixtures_count:evaluated.length,odds_matched_count:oddsMatched,api_error:apiErr,daily_budget:budget,cards:buildCards(evaluated),matches:evaluated,standings:{}};
}
function parseGoalStats(raw){
  let corners=null,cards=null,shots=null,sot=null,homeSot=null,awaySot=null,onTotal=null,offTotal=null;
  let cornersHome=null,cornersAway=null,cardsHome=null,cardsAway=null,shotsHome=null,shotsAway=null,onHome=null,onAway=null,offHome=null,offAway=null;
  let arr=[];
  if(Array.isArray(raw))arr=raw;
  else if(raw&&Array.isArray(raw.statistics))arr=raw.statistics.filter(s=>!s.half||s.half==="full");
  else if(raw&&raw.data&&raw.data.match&&Array.isArray(raw.data.match.fullTime))arr=raw.data.match.fullTime;
  else if(raw&&Array.isArray(raw.data))arr=raw.data;
  const val=v=>{if(v==null)return null;const n=Number(String(v).replace(/[^0-9.-]/g,""));return Number.isFinite(n)?n:null;};
  for(const st of arr){if(!st||typeof st!=="object")continue;const name=String(st.type||st.name||"").toLowerCase();const h=val(st.home);const a=val(st.away);const tot=h!==null&&a!==null?h+a:(h??a);
    if(/corner/.test(name)){corners=tot;cornersHome=h;cornersAway=a;}
    else if(/on target/.test(name)){onTotal=tot;homeSot=h;awaySot=a;onHome=h;onAway=a;}
    else if(/off target/.test(name)){offTotal=tot;offHome=h;offAway=a;}
    else if(/yellow|red|card/.test(name)){cards=(cards||0)+(tot||0);cardsHome=(cardsHome||0)+(h||0);cardsAway=(cardsAway||0)+(a||0);}
    else if(name==="shots"||/total shots/.test(name)){shots=tot;shotsHome=h;shotsAway=a;}}
  if(shots===null&&onTotal!==null&&offTotal!==null){shots=onTotal+offTotal;shotsHome=(onHome||0)+(offHome||0);shotsAway=(onAway||0)+(offAway||0);}
  else if(shots===null&&onTotal!==null){shots=onTotal;shotsHome=onHome;shotsAway=onAway;}
  sot=homeSot;
  const cardsArr=raw&&Array.isArray(raw.cards)?raw.cards:(raw&&raw.data&&Array.isArray(raw.data.cards)?raw.data.cards:null);
  if(cardsArr&&cardsArr.length){cards=cardsArr.length;if(cardsHome===null){cardsHome=0;cardsAway=0;}}
  return{corners,corners_home:cornersHome,corners_away:cornersAway,cards,cards_home:cardsHome,cards_away:cardsAway,shots,shots_home:shotsHome,shots_away:shotsAway,sot,sot_home:homeSot,sot_away:awaySot};
}
function settleStatLeg(leg,stats){
  const map={"Total Corners Over 8.5":[stats.corners,8.5,stats.corners_home,stats.corners_away],"Total Cards Over 3.5":[stats.cards,3.5,stats.cards_home,stats.cards_away],"Total Shots Over 15.5":[stats.shots,15.5,stats.shots_home,stats.shots_away],"Home Shots on Target Over 3.5":[stats.sot,3.5,stats.sot_home,stats.sot_away],"Both Teams to Receive a Card":[Math.min(stats.cards_home??0,stats.cards_away??0),0.5,stats.cards_home,stats.cards_away]};
  const e=map[String(leg.market||"")];if(!e)return null;
  if(e[0]===null||e[0]===undefined)return{settlement:"VOID",stats_value:null,stats_home:e[2]??null,stats_away:e[3]??null};
  return{settlement:e[0]>e[1]?"WON":"LOST",stats_value:e[0],stats_home:e[2]??0,stats_away:e[3]??0};
}
async function applyStatsToSnapshot(dateStr,snap,budget){
  const matches=snap.matches||[];const cards=snap.cards||[];
  const finished=matches.filter(m=>FINISHED_STATUS_CODES.has(String(m.status_short||"").toUpperCase())&&!m.stats_settled);
  if(!finished.length)return[snap,0];
  let calls=0,changed=false;
  for(const m of finished){
    if(calls>=STATS_MAX_PER_RUN||remainingGoalApiBudget(budget)<=0)break;
    const fid=String(m.fixture_id||"");if(!fid)continue;
    const det=await goalApiGet("fixtures/"+encodeURIComponent(fid));
    calls++;budget.fixture_calls_used=Number(budget.fixture_calls_used||0)+1;
    const raw=det[0];if(!raw)continue;
    const stats=parseGoalStats(raw);
    m.stats=stats;m.stats_settled=true;changed=true;
    for(const c of cards)for(const leg of c.legs||[]){if(String(leg.fixture_id||"")!==fid)continue;const s=settleStatLeg(leg,stats);if(s){leg.settlement=s.settlement;leg.stats_value=s.stats_value;leg.stats_home=s.stats_home;leg.stats_away=s.stats_away;leg.stats=stats;}}
  }
  if(calls>0)await sbSaveBudget(budget);
  if(changed)await sbUpsertSnapshot(dateStr,{...snap,matches,cards});
  return[{...snap,matches,cards},calls];
}
async function runDailyCron(force=false){
  const today=localToday();const budget=await sbGetBudget(today,true);const existing=await sbGetSnapshot(today);
  if(!force&&existing&&existing.matches&&existing.matches.length)return{today,cached:true,calls_made_now:0,daily_budget:budget,errors:[]};
  if(remainingGoalApiBudget(budget)<=0)return{today,cached:true,calls_made_now:0,daily_budget:budget,errors:["Daily GoalAPI budget used."]};
  const before=Number(budget.fixture_calls_used||0)+Number(budget.live_score_calls_used||0);
  const cr=await goalApiFetchAllForDate(today,budget);const raw=cr[0];const errors=[...cr[1]];
  const od=await apifootballGetOddsForDate(today,budget);if(od[1])errors.push(od[1]);if(!od[1]&&API_FOOTBALL_KEY)budget.odds_fetched_for_today=true;await sbSaveBudget(budget);
  const payload=buildPayload(today,raw,od[0],errors.length?errors.join("; "):null,{...budget});
  try{const sr=await applyStatsToSnapshot(today,payload,budget);payload.matches=sr[0].matches;payload.cards=sr[0].cards;}catch(e){errors.push("Stats: "+(e.message||e));}
  const sbErr=await sbUpsertSnapshot(today,payload);if(sbErr)errors.push("Snapshot: "+sbErr);
  return{today,cached:false,calls_made_now:Number(budget.fixture_calls_used||0)+Number(budget.live_score_calls_used||0)-before,daily_budget:budget,errors:[...new Set(errors)]};
}
async function applyLiveScoresToSnapshot(dateStr,snap,budget,force=false){
  const sc=sanitizeSnapshotMatches(snap.matches||[],snap.cards||[]);const matches=sc[0];const cards=sc[1];
  let elapsed=LIVE_SCORE_INTERVAL_SEC+1;const last=String(budget.last_live_sync_at||"");
  if(last&&!Number.isNaN(Date.parse(last)))elapsed=Math.max(0,(Date.now()-Date.parse(last))/1000);
  const hasActive=hasActiveOrPending(matches);
  const hasUnsettled=matches.some(m=>FINISHED_STATUS_CODES.has(String(m.status_short||"").toUpperCase())&&!m.stats_settled);
  if(!matches.length||!GOAL_API_KEY||remainingLiveScoreBudget(budget)<=0||remainingGoalApiBudget(budget)<=0||(!hasActive&&!hasUnsettled&&!force)||(elapsed<LIVE_SCORE_INTERVAL_SEC&&!force))
    return[{...snap,matches,cards},false,0,null];
  const lv=await goalApiFetchAllPages("fixtures/live",budget,"live_score_calls_used",2,100);
  let callsMade=lv[1];const err=lv[2];
  budget.last_live_sync_at=new Date().toISOString();await sbSaveBudget(budget);
  const entries=[];
  for(const raw of lv[0]||[]){
    const item=normalizeGoalFixture(raw);const st=item.fixture.status.short;const el=item.fixture.status.elapsed;
    const hg=cleanGoalVal(item.goals.home);const ag=cleanGoalVal(item.goals.away);
    let htH=null,htA=null;if(item._htRaw&&item._htRaw.includes("-")){const p=item._htRaw.split("-").map(x=>cleanGoalVal(x.trim()));htH=p[0]??null;htA=p[1]??null;}
    const hn=normTeamKey(item.teams.home.name);const an=normTeamKey(item.teams.away.name);if(!hn||!an)continue;
    const stText=(st==='FT'?'Match Finished':((st==='1H'||st==='2H'||st==='HT')?'In Progress':'Not Started'));
    const d={};d.status_short=st;d.status=stText;d.elapsed=(el===undefined?null:el);d.minute_badge=formatMinuteBadge(st,el);d.home_goals=hg;d.away_goals=ag;d.score=formatScore(hg,ag);d.ht_home_goals=htH;d.ht_away_goals=htA;d.ht_score=formatScore(htH,htA);d.ft_score=formatScore(hg,ag);
    entries.push({fid:String(item.fixture.id||""),hNorm:hn,aNorm:an,data:d});
  }
  const find=(fid,h,a)=>{if(fid){const by=entries.find(e=>e.fid&&e.fid===fid);if(by)return by.data;}const hn=normTeamKey(h),an=normTeamKey(a);const ex=entries.find(e=>e.hNorm===hn&&e.aNorm===an);return ex?ex.data:null;};
  let updated=false;
  for(const m of matches){const u=find(String(m.fixture_id||""),m.home,m.away);if(u){Object.assign(m,u);updated=true;}}
  for(const c of cards)for(const leg of c.legs||[]){const u=find(String(leg.fixture_id||""),leg.home,leg.away);if(u)Object.assign(leg,u);}
  if(Date.now()-LAST_FT_CHECK_MS>=15*60*1000&&remainingLiveScoreBudget(budget)>0&&remainingGoalApiBudget(budget)>0){
    LAST_FT_CHECK_MS=Date.now();
    try{
      const ft=await goalApiFetchAllPages("fixtures/date/"+encodeURIComponent(dateStr),budget,"live_score_calls_used",6,50);
      callsMade+=ft[1];
      for(const raw of ft[0]||[]){const item=normalizeGoalFixture(raw);const st=item.fixture.status.short;if(!FINISHED_STATUS_CODES.has(st))continue;
        const fid=String(item.fixture.id||"");const hg=cleanGoalVal(item.goals.home);const ag=cleanGoalVal(item.goals.away);
        const hn=normTeamKey(item.teams.home.name);const an=normTeamKey(item.teams.away.name);
        const upd={status_short:st,status:"Match Finished",minute_badge:"FT",elapsed:null,home_goals:hg,away_goals:ag,score:formatScore(hg,ag),ft_score:formatScore(hg,ag)};
        for(const m of matches)if(String(m.fixture_id||"")===fid||(normTeamKey(m.home)===hn&&normTeamKey(m.away)===an)){Object.assign(m,upd);updated=true;}
        for(const c of cards)for(const leg of c.legs||[])if(String(leg.fixture_id||"")===fid||(normTeamKey(leg.home)===hn&&normTeamKey(leg.away)===an))Object.assign(leg,upd);}
      await sbSaveBudget(budget);
    }catch(e){}
  }
  try{
    const statMkts=new Set(["Total Corners Over 8.5","Total Cards Over 3.5","Total Shots Over 15.5","Home Shots on Target Over 3.5","Both Teams to Receive a Card"]);
    const legMap=new Map();
    for(const c of cards)for(const leg of c.legs||[]){if(!statMkts.has(leg.market))continue;if(!LIVE_STATUS_CODES.has(String(leg.status_short||"").toUpperCase()))continue;const fid=String(leg.fixture_id||"");if(!fid)continue;if(!legMap.has(fid))legMap.set(fid,[]);legMap.get(fid).push(leg);}
    let statCalls=0;
    for(const fid of [...legMap.keys()].slice(0,40)){
      if(remainingGoalApiBudget(budget)<=0)break;
      const det=await goalApiGet("fixtures/"+encodeURIComponent(fid));
      budget.fixture_calls_used=Number(budget.fixture_calls_used||0)+1;statCalls++;
      if(!det[0])continue;
      const stats=parseGoalStats(det[0]);
      for(const leg of legMap.get(fid)){const s=settleStatLeg(leg,stats);if(s){leg.stats_value=s.stats_value??0;leg.stats_home=s.stats_home??0;leg.stats_away=s.stats_away??0;leg.stats=stats;if(s.settlement==="WON")leg.settlement="WON";}}
      for(const m of matches)if(String(m.fixture_id||"")===fid)m.stats=stats;
    }
    if(statCalls>0){callsMade+=statCalls;updated=true;await sbSaveBudget(budget);}
  }catch(e){}
  try{const sr=await applyStatsToSnapshot(dateStr,{...snap,matches,cards},budget);callsMade+=sr[1];if(sr[1]>0)updated=true;}catch(e){}
  const sc2=sanitizeSnapshotMatches(matches,cards);
  const next={...snap,matches:sc2[0],cards:sc2[1]};if(updated)await sbUpsertSnapshot(dateStr,next);
  return[next,updated,callsMade,err];
}
async function readOnlyDayPayload(dateStr){const snap=await sbGetSnapshot(dateStr);const budget=await sbGetBudget(localToday());if(snap){const sc=sanitizeSnapshotMatches(snap.matches||[],snap.cards||[]);return{...snap,matches:sc[0],cards:sc[1],daily_budget:budget};}return{date:dateStr,timezone:"Africa/Lagos",source:"Read-Only Cache/Supabase (No API Call)",daily_budget:budget,cards:[],matches:[],standings:{}};}
function locateRootIndexHtml(){for(const p of[path.join(process.cwd(),"index.html"),path.join(__dirname,"..","index.html"),path.join(__dirname,"index.html")])if(fs.existsSync(p)&&fs.statSync(p).isFile())return p;return null;}
module.exports=async function handler(req,res){
  const parsed=new URL(req.url||"/","http://"+(req.headers.host||"localhost"));const pathname=parsed.pathname||"";
  const query=Object.fromEntries(parsed.searchParams.entries());const method=(req.method||"GET").toUpperCase();
  const sendJson=(status,body)=>{res.statusCode=status;res.setHeader("Content-Type","application/json; charset=utf-8");res.end(JSON.stringify(body));};
  if(method==="OPTIONS")return sendJson(200,{ok:true});
  if(pathname==="/health"||pathname==="/api/health"){const b=await sbGetBudget(localToday(),true);return sendJson(200,{ok:true,status:"ok",runtime:"Node.js",brand:"GOALZONE247",provider:"GoalAPI (Fixtures + Standings + Live) + API-Football (Odds Only)",goal_api_base_url:GOAL_API_BASE_URL,timezone:"Africa/Lagos",max_daily_goalapi_calls:MAX_TOTAL_GOALAPI_CALLS_PER_DAY,remaining_goalapi_budget:remainingGoalApiBudget(b),live_score_interval_sec:LIVE_SCORE_INTERVAL_SEC,standings_cache_ttl_sec:STANDINGS_CACHE_TTL_SEC,max_daily_live_score_calls:MAX_LIVE_SCORE_CALLS_PER_DAY,remaining_live_score_budget:remainingLiveScoreBudget(b),history_retention_days:HISTORY_RETENTION_DAYS,daily_budget:b,supabase_configured:supabaseEnabled(),goal_api_key_configured:Boolean(GOAL_API_KEY),api_football_key_configured:Boolean(API_FOOTBALL_KEY),root_index_found:locateRootIndexHtml()!==null});}
  if(pathname==="/api/cron"){try{const force=["1","true","yes"].includes(String(query.force||"").toLowerCase());const s=await runDailyCron(force);const snap=(await sbGetSnapshot(localToday()))||{};return sendJson(200,{ok:true,status:"ok",cron:"/api/cron",timezone:"Africa/Lagos",cached:s.cached,calls_made_now:s.calls_made_now,daily_budget:s.daily_budget,errors:s.errors,today_matches_count:(snap.matches||[]).length,today_cards_count:(snap.cards||[]).length,today_odds_matched_count:snap.odds_matched_count||0});}catch(e){return sendJson(200,{ok:false,status:"error",cron:"/api/cron",error:String(e.message||e)});}}
  if(pathname==="/api/today"){const dateStr=query.date||localToday();if(!validDate(dateStr))return sendJson(400,{error:"Invalid date"});const b=await sbGetBudget(localToday(),true);const snap=(await sbGetSnapshot(dateStr))||{matches:[],cards:[]};const lv=await applyLiveScoresToSnapshot(dateStr,snap,b,false);return sendJson(200,{...lv[0],daily_budget:b});}
  if(pathname==="/api/history"){const dates=await sbListHistoryDates();const dateStr=query.date||dates[0]||localToday();if(!validDate(dateStr))return sendJson(400,{error:"Invalid date"});const snap=(await sbGetSnapshot(dateStr))||{};const sc=sanitizeSnapshotMatches(snap.matches||[],snap.cards||[]);return sendJson(200,{date:dateStr,dates,retention_days:HISTORY_RETENTION_DAYS,cards:sc[1],matches:sc[0],source:"supabase - no API call"});}
  if(pathname==="/api/scores"){const dateStr=query.date||localToday();if(!validDate(dateStr))return sendJson(400,{error:"Invalid date"});const force=["1","true","yes"].includes(String(query.force||"").toLowerCase());const b=await sbGetBudget(localToday(),true);const snap=(await sbGetSnapshot(dateStr))||{matches:[],cards:[]};const lv=await applyLiveScoresToSnapshot(dateStr,snap,b,force);const items=(lv[0].matches||[]).map(m=>({fixture_id:m.fixture_id,home:m.home,away:m.away,status:m.status,status_short:m.status_short,minute_badge:m.minute_badge,home_goals:cleanGoalVal(m.home_goals),away_goals:cleanGoalVal(m.away_goals),score:formatScore(m.home_goals,m.away_goals),ht_score:m.ht_score||"",ft_score:m.ft_score||formatScore(m.home_goals,m.away_goals),stats:m.stats||null}));return sendJson(200,{ok:true,date:dateStr,timezone:"Africa/Lagos",items,cached:!lv[1],interval_sec:LIVE_SCORE_INTERVAL_SEC,synced_at:b.last_live_sync_at||"",next_update_in_sec:LIVE_SCORE_INTERVAL_SEC,max_daily_goalapi_calls:MAX_TOTAL_GOALAPI_CALLS_PER_DAY,daily_budget:b,error:lv[3]});}
  if(pathname==="/api/picks"){const dateStr=query.date||localToday();const limit=Number(query.limit||8);const data=await readOnlyDayPayload(dateStr);const picks=(data.matches||[]).slice(0,limit);return sendJson(200,{timezone:"Africa/Lagos",date:dateStr,count:picks.length,picks});}
  if(pathname.startsWith("/api/picks/window/")){const wn=pathname.split("/api/picks/window/")[1].replace(/^\/+|\/+$/g,"");if(!["midnight","morning","afternoon","evening","late_night"].includes(wn))return sendJson(400,{error:"Invalid window"});const dateStr=query.date||localToday();const data=await readOnlyDayPayload(dateStr);const picks=(data.matches||[]).filter(p=>p.lagos_window===wn).slice(0,Number(query.limit||6));return sendJson(200,{timezone:"Africa/Lagos",window:wn,date:dateStr,count:picks.length,picks});}
  if(pathname==="/"){const hp=locateRootIndexHtml();if(hp){res.statusCode=200;res.setHeader("Content-Type","text/html; charset=utf-8");res.end(fs.readFileSync(hp,"utf-8"));return;}return sendJson(500,{error:"index.html could not be loaded"});}
  return sendJson(404,{error:"Not found",path:pathname});
};