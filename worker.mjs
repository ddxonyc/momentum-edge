// Read-only market data relay. No credentials, orders, arbitrary destinations or redirects.
const BASE = "https://fapi.bitunix.com/api/v1/futures/market/";
const ORIGIN = "https://ddxonyc.github.io";
function target(path, params) {
  if (path === "/tickers" || path === "/trading_pairs" || path === "/funding_rate/batch") {
    if ([...params.keys()].length) throw Error("Unexpected parameters");
    return BASE + path.slice(1);
  }
  if (path !== "/kline") throw Error("Unknown endpoint");
  const allowed = ["symbol","interval","endTime","limit","type"];
  for (const k of params.keys()) { if (!allowed.includes(k)) throw Error("Unsupported query parameter"); if (params.getAll(k).length !== 1) throw Error("Duplicate query parameter"); }
  const symbol=params.get("symbol"), interval=params.get("interval"), limit=params.get("limit")||"100", end=params.get("endTime"), type=params.get("type")||"LAST_PRICE";
  if (!/^[A-Z0-9]{2,30}USDT$/.test(symbol||"") || !["1m","5m","15m"].includes(interval) || !/^\d{1,3}$/.test(limit) || +limit<1 || +limit>200 || type!=="LAST_PRICE") throw Error("Invalid candle request");
  if (end!==null && (!/^\d{13}$/.test(end) || +end>Date.now()+60000)) throw Error("Invalid endTime");
  const q=new URLSearchParams({symbol,interval,limit,type}); if(end!==null)q.set("endTime",end);
  return BASE+"kline?"+q.toString();
}
function headers(origin) {
  const h={"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store","Vary":"Origin","X-Content-Type-Options":"nosniff"};
  if(origin===ORIGIN){h["Access-Control-Allow-Origin"]=ORIGIN;h["Access-Control-Allow-Methods"]="GET, OPTIONS";h["Access-Control-Max-Age"]="300";}
  return h;
}
async function handle(request, upstream=fetch) {
  const origin=request.headers.get("Origin"), h=headers(origin);
  const reply=(obj,status=200)=>new Response(JSON.stringify(obj),{status,headers:h});
  if(origin && origin!==ORIGIN)return reply({error:"Origin not allowed"},403);
  const u=new URL(request.url);
  if(request.method==="OPTIONS")return new Response(null,{status:204,headers:h});
  if(request.method!=="GET")return reply({error:"Read-only GET requests only"},405);
  if(u.pathname==="/" || u.pathname==="/health")return reply({ok:true,service:"momentum-edge-api",version:"1.3",mode:"read-only",note:"Relay health only; exchange access is tested separately"});
  const diagnostic=u.pathname==="/diagnose";
  let url;try{url=diagnostic?BASE+"kline?symbol=AIAUSDT&interval=5m&limit=2":target(u.pathname,u.searchParams)}catch(e){return reply({error:e.message,stage:"relay-validation"},400)}
  try {
    const r=await upstream(url,{method:"GET",redirect:"manual",headers:{Accept:"application/json"},signal:AbortSignal.timeout(9000)});
    // Do not retry, bypass, or obscure exchange access restrictions.
    if(r.status>=300 && r.status<400)return reply({error:"Bitunix redirect refused",stage:"exchange-redirect",upstreamStatus:r.status},502);
    if(!r.ok)return reply({error:"Bitunix upstream HTTP "+r.status,stage:"exchange-http",upstreamStatus:r.status},r.status);
    let data;try{data=await r.json()}catch{return reply({error:"Bitunix returned non-JSON",stage:"exchange-response",upstreamStatus:r.status},502)}
    if(!data || typeof data!=="object" || !("code" in data))return reply({error:"Unexpected Bitunix response"},502);
    if(diagnostic)return reply({ok:Number(data.code)===0,stage:"exchange-response",upstreamStatus:r.status,exchangeCode:data.code,exchangeMessage:String(data.msg||"").slice(0,100),candles:Array.isArray(data.data)?data.data.length:0});
    return reply(data);
  }catch(e){return reply({error:"Bitunix request failed",stage:"upstream-fetch",detail:String(e.message||e).slice(0,120)},502)}
}
// Cloudflare supplies (request, env, ctx), not the injectable upstream function.
export default {async fetch(request, env, ctx) { return handle(request); }};
