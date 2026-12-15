"""Official suspension history and daily margin balances. Run at repository root."""
import csv, gzip, json, re, time, http.client
from pathlib import Path
from datetime import date, datetime, timezone
from concurrent.futures import ThreadPoolExecutor

ROOT = Path("data/short_cover")
SOURCES = {
    "twse": ("www.twse.com.tw", "/rwd/zh/marginTrading/BFI84U2", "/rwd/zh/marginTrading/MI_MARGN"),
    "tpex": ("www.tpex.org.tw", "/www/zh-tw/margin/term", "/www/zh-tw/margin/balance")
}

def save(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(data, mtime=0) if path.suffix == ".gz" else data)
    tmp.replace(path)

def collect(market):
    tw = market == "twse"
    host, history, margin = SOURCES[market]
    def fetch(path):
        # 櫃買（Cloudflare）常回 522/525 或讀取逾時：每次重開連線、拉長逾時、多試幾次再放棄
        for delay in (1, 5, 15, 30, 60, 120):
            time.sleep(delay)
            conn = http.client.HTTPSConnection(host, timeout=60)
            try:
                conn.request("GET", path+"&response=json", headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
                res = conn.getresponse()
                body = res.read()
                if res.status != 200:
                    raise ValueError(res.status)
                return json.loads(body), dict(source="https://"+host+path+"&response=json", fetched=datetime.now(timezone.utc).isoformat())
            except (OSError, http.client.HTTPException, ValueError) as err:
                print(market, path, err, flush=True)
            finally:
                conn.close()
        raise RuntimeError(path)

    calendar = Path("data/public/twii.csv" if tw else "data/market/tpex_ohlc.csv")
    with calendar.open(encoding="utf-8-sig") as f:
        days = sorted({r["date"] for r in csv.DictReader(f) if r["open"] and r["close"]})
    end = days[-1]
    covers = set()
    for year in range(2020, int(end[:4])+1):
        start, stop = str(year)+"0101", min(str(year)+"1231", end.replace("-",""))
        file = ROOT/"events"/market/str(year)/"history.json"
        def fmt(d):
            return d if tw else d[:4]+"/"+d[4:6]+"/"+d[6:]
        if file.exists() and (old:=json.loads(file.read_bytes())).get("through")==stop:
            events = old["events"]
        else:
            x, meta = fetch(history+"?startDate="+fmt(start)+"&endDate="+fmt(stop))
            t = x if tw else x["tables"][0]
            if tw:
                valid = x["params"]["startDate"]==start and x["params"]["endDate"]==stop
            else:
                valid = x["date"]==start+"~"+stop
            if not valid or x["stat"].lower()!="ok" or t["fields"][2:5]!=["停券起日(最後回補日)","停券迄日","原因"] or not t["data"]:
                raise ValueError((market,year,t.get("fields")))
            events = []
            for row in t["data"]:
                code,name,roc,until,reason = [s.strip() for s in row[:5]]
                y,m,d = map(int,re.split("[./]",roc))
                cover = date(1911+y,m,d).isoformat()
                events.append(dict(market=market,code=code,name=name,cover=cover,until_roc=until,reason=reason,announcement_date=None))
            save(file,dict(**meta,through=stop,validated=True,events=events))
        covers.update(e["cover"] for e in events if "2020-01-01"<=e["cover"]<=end)
        print(market,year,len(events),flush=True)

    needed = {d for i,t in enumerate(days) if t in covers for d in days[i-20:i]}
    count = 0
    failed = []
    for d in sorted(needed, reverse=True):
        file = ROOT/"margin"/market/d[:4]/(d+".json.gz")
        if file.exists():
            continue
        att = Path("data/attention/day")/d[:4]/file.name
        if att.exists():
            a = json.loads(gzip.decompress(att.read_bytes()))
            if a.get("date")==d and market+"_mg" in a.get("has",[]) and len(a.get(market,{}))>400:
                continue
        stamp = d.replace("-","")
        try:
            x, meta = fetch(margin+"?date="+fmt(stamp)+("&selectType=ALL" if tw else ""))
        except RuntimeError:
            failed.append(d)  # 單日抓不到就先跳過，下次執行會自動補（已存在的檔案不會重抓）
            continue
        if x.get("date")!=stamp or x.get("stat","").lower()!="ok":
            raise ValueError((market,d,x.get("date"),x.get("stat")))
        t = max(x["tables"],key=lambda v:len(v.get("data",[])))
        fields = t["fields"]
        i,j = [k for k,v in enumerate(fields) if v=="今日餘額"] if tw else [fields.index("資餘額"),fields.index("券餘額")]
        balances = {}
        for row in t["data"]:
            code = row[0].strip()
            vals = [str(row[k]).strip().replace(",","") for k in (i,j)]
            if re.fullmatch("[0-9A-Z]+", code) and all(v.isdecimal() for v in vals):
                balances[code] = list(map(int,vals))
        if len(balances)<400:
            raise ValueError((market,d,len(balances)))
        save(file,dict(**meta,date=d,date_verified=True,unit="張",balances=balances))
        count += 1
        if count%50==1:
            print(market,d,count,len(needed),flush=True)
    print(market,"complete",len(needed),count,"failed",len(failed),failed,flush=True)
    if failed:
        raise RuntimeError((market,"failed dates",failed))

if __name__=="__main__":
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(collect,SOURCES))
