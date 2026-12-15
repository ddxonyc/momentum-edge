"""Public market-data bridge. Read-only; no account or strategy data."""
import datetime as dt
import json
import math
import pathlib
import re
import statistics
import sys
import time
import urllib.request
import urllib.error
import urllib.parse

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


RELAY = "https://momentum-edge-api.deidamarie.workers.dev/kline"
M = 60000
SYMBOL = "GUAUSDT"
ROOT = pathlib.Path("bridge/data") / SYMBOL
FIELDS = ("time", "open", "high", "low", "close", "baseVol", "quoteVol")

def now_ms():
    return int(time.time() * 1000)

def stamp(t):
    return dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).isoformat()

def fetch(url):
    try:
        with urllib.request.build_opener(NoRedirect()).open(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=15) as r:
            if r.geturl() != url:
                raise ValueError("Unexpected redirect")
            return json.load(r)
    except urllib.error.HTTPError as exc:
        # Preserve exchange/relay error classification without leaking response HTML.
        detail = "non-JSON or unspecified upstream response"
        try:
            payload = json.loads(exc.read(4096))
            stage = payload.get("stage")
            if stage in ("relay-validation", "exchange-http", "exchange-redirect", "exchange-response", "upstream-fetch"):
                detail = "stage=" + stage + "; upstreamStatus=" + str(payload.get("upstreamStatus", "unknown"))[:20]
        except (ValueError, AttributeError):
            pass
        raise ValueError(f"HTTP {exc.code}: {detail}") from exc

def normalize(raw):
    if any(raw.get(k) is None or raw.get(k) == "" for k in FIELDS):
        raise ValueError("Missing candle field")
    t, o, h, l, c, b, q = (float(raw[k]) for k in FIELDS)
    if not all(map(math.isfinite, (t,o,h,l,c,b,q))) or t != int(t) or t % M or not (0 < l <= min(o,c) <= max(o,c) <= h and b >= 0 and q >= 0):
        raise ValueError("Invalid OHLCV at " + str(raw.get("time")))
    return dict(zip(FIELDS, (int(t),o,h,l,c,b,q)))

def check(rows, start, end, step):
    if [r["time"] for r in rows] != list(range(start, end, step)):
        raise ValueError("Missing, duplicated, out-of-range or incomplete candles")
    return rows

def page(symbol, minutes, end, n, get=fetch):
    if not re.fullmatch(r"[A-Z0-9]{2,24}USDT",symbol):
        raise ValueError("Invalid symbol")
    url = RELAY + "?" + urllib.parse.urlencode(dict(symbol=symbol, interval=f"{minutes}m", endTime=end, limit=min(200,n+1), type="LAST_PRICE"))
    payload = get(url)
    if str(payload.get("code")) != "0" or not isinstance(payload.get("data"),list):
        raise ValueError("Relay/exchange rejected request: " + str(payload.get("msg",payload.get("error","unknown")))[:150])
    step = minutes*M
    # The relay may return the candle at endTime; it is not closed for this request.
    raw = payload["data"]
    times = [int(r["time"]) for r in raw]
    if len(times) != len(set(times)) or any(t > end or t % step for t in times):
        raise ValueError("Duplicate, future or misaligned candles")
    rows = sorted((normalize(r) for r in raw if int(r["time"]) < end),key=lambda r:r["time"])
    return check(rows[-n:], end-n*step, end, step)

def history(symbol, minutes, end, n, get=fetch, old=()):
    step=minutes*M
    start=end-n*step
    # Cache only a verified contiguous suffix. Never silently fill a gap.
    rows=[normalize(r) for r in old if start <= r["time"] < end]
    if rows:
        check(rows,rows[0]["time"],rows[-1]["time"]+step,step)
    if not rows or rows[0]["time"] != start:
        rows=[]
        cursor=end
        while cursor>start:
            count=min(199,(cursor-start)//step)
            rows=page(symbol,minutes,cursor,count,get)+rows
            cursor-=count*step
            if cursor>start: time.sleep(0.35)
    else:
        cursor=rows[-1]["time"]+step
        while cursor<end:
            count=min(199,(end-cursor)//step)
            rows+=page(symbol,minutes,cursor+count*step,count,get)
            cursor+=count*step
            if cursor<end: time.sleep(0.35)
    return check(rows,start,end,step)

def aggregate(rows, minutes):
    span=minutes*M
    groups={}
    for row in rows:
        groups.setdefault(row["time"]//span*span,[]).append(row)
    out=[]
    for t, g in sorted(groups.items()):
        if len(g)!=minutes: continue
        check(g,t,t+span,M)
        out.append(dict(time=t,open=g[0]["open"],high=max(r["high"] for r in g),low=min(r["low"] for r in g),close=g[-1]["close"],baseVol=sum(r["baseVol"] for r in g),quoteVol=sum(r["quoteVol"] for r in g)))
    return out

def ema(values,n):
    if len(values)<n: return []
    result=[statistics.mean(values[:n])]
    for v in values[n:]: result.append(result[-1]+2/(n+1)*(v-result[-1]))
    return result

def rsi(values,n):
    if len(values)<=n: return None
    d=[b-a for a,b in zip(values,values[1:])]
    g=statistics.mean(max(0,x) for x in d[:n]); l=statistics.mean(max(0,-x) for x in d[:n])
    for x in d[n:]:
        g=(g*(n-1)+max(0,x))/n; l=(l*(n-1)+max(0,-x))/n
    return 50 if g==l==0 else 100 if l==0 else 100-100/(1+g/l)

def metrics(rows,minutes):
    c=[r["close"] for r in rows]
    e={str(n):(ema(c,n) or [None])[-1] for n in (9,21,50,200)}
    f,s=ema(c,12),ema(c,26)
    line=[a-b for a,b in zip(f[-len(s):],s)] if s else []
    sig=ema(line,9)
    baseline=statistics.mean(r["quoteVol"] for r in rows[-21:-1]) if len(rows)>=21 else 0
    prior=rows[-11:-1]
    return dict(barCloseUtc=stamp(rows[-1]["time"]+minutes*M),close=c[-1],ema=e,rsi={str(n):rsi(c,n) for n in (6,12,24)},macd=dict(line=line[-1] if line else None,signal=sig[-1] if sig else None,histogram=line[-1]-sig[-1] if sig else None),relativeQuoteVolume20=rows[-1]["quoteVol"]/baseline if baseline else None,prior10Low=min(r["low"] for r in prior),prior10High=max(r["high"] for r in prior),bars=len(rows),tradeCount=None)

def build(symbol, at, get=fetch, previous=None):
    old=previous or {}
    end=at//M*M
    minute=history(symbol,1,end,  630,get,old.get("candles",{}).get("1m",[]))
    frames={"1m":minute,"3m":aggregate(minute,3)}
    for m in (5,15):
        boundary=at//(m*M)*(m*M)
        frames[f"{m}m"]=history(symbol,m,boundary,200,get,old.get("candles",{}).get(f"{m}m",[]))
    return dict(schema="momentum-edge-bridge-v1",venue="Bitunix futures",source=RELAY,symbol=symbol,observedUtc=stamp(at),closedOnly=True,quality="validated_contiguous_ohlcv",researchOnly=True,liveConfirmationAllowed=False,tradeCounts="unavailable",timeframeMetrics={k:metrics(v,int(k[:-1])) for k,v in frames.items()},candles=frames)

def write(path,payload):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload,allow_nan=False,separators=(",",":"))+"\n")
    temp.replace(path)

def main():
    at=now_ms()
    try:
        old=json.loads((ROOT/"latest.json").read_text()) if (ROOT/"latest.json").exists() else None
        health=fetch(RELAY.rsplit("/",1)[0]+"/health")
        if not isinstance(health,dict) or health.get("ok") is not True:
            raise ValueError("Relay health check did not pass")
        snapshot=build(SYMBOL,at,previous=old)
        write(ROOT/"latest.json",snapshot)
        write(ROOT/"summary.json",{k:v for k,v in snapshot.items() if k!="candles"})
        write(ROOT/"status.json",dict(ok=True,symbol=SYMBOL,observedUtc=stamp(at),quality=snapshot["quality"],note="Research only. Read timestamps before analysis."))
        return 0
    except Exception as exc:
        write(ROOT/"status.json",dict(ok=False,symbol=SYMBOL,observedUtc=stamp(at),quality="failed",error=str(exc)[:300],note="Prior snapshot, if present, is historical and not current confirmation."))
        print("Bridge failed:",str(exc),file=sys.stderr)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
