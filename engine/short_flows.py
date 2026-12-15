"""TWSE/TPEx daily short flows and monthly day-trade lending fees, 2020 onward."""
import csv, json, gzip, time, re, sys, http.client
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, date
ROOT=Path("data/short_cover")
def number(v):
    s=str(v).replace(",","").strip()
    return int(s) if re.fullmatch(r"-?\d+",s) else None

def run(m):
    tw=m=="twse"
    host="www.twse.com.tw" if tw else "www.tpex.org.tw"
    conn=http.client.HTTPSConnection(host,timeout=28)
    with open('data/public/twii.csv' if tw else 'data/market/tpex_ohlc.csv',encoding='utf-8-sig') as f:
        dates={r["date"] for r in csv.DictReader(f) if r["date"]>="2020-01-01" and r["open"] and r["close"]}
    dates.add("2021-04-06")
    fails=[]
    for kind in (sys.argv[1:] or ("fees","flows")):
        if kind not in ("fees","flows"):raise ValueError(kind)
        monthly=kind=="fees"
        periods=sorted({d[:7] if monthly else d for d in dates},reverse=True)
        for i,k in enumerate(periods):
            d=max(x for x in dates if x.startswith(k)) if monthly else k
            out=ROOT/kind/m/k[:4]/(k+".json.gz")
            if out.exists() and (not monthly or (d!=max(dates) and json.loads(gzip.decompress(out.read_bytes()))['queried']==d)):continue
            ds=d.replace("-","" if tw else "/")
            path=("/exchangeReport/BFIF8U" if monthly else "/rwd/zh/marginTrading/TWT93U") if tw else ("/www/zh-tw/intraday/fee" if monthly else "/www/zh-tw/margin/sbl")
            path+="?date="+ds+"&response=json"
            for delay in (.85,5,25):
                time.sleep(delay)
                try:
                    conn.request("GET",path,headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
                    res=conn.getresponse()
                    raw=res.read()
                    if res.status!=200:raise ValueError(res.status)
                    x=json.loads(raw)
                    if x.get("date")!=d.replace("-","") or x["stat"].lower()!="ok":raise ValueError((x.get("date"),x.get("stat")))
                    t=x.get("tables",[x])[0]
                    f=t["fields"]
                    record=dict(source="https://"+host+path,queried=d,fetched=datetime.now(timezone.utc).isoformat(),fields=f)
                    if not monthly and not t.get("data") and d==max(dates):
                        print(m,d,"latest pending",flush=True)
                        break
                    if monthly:
                        if f[0]!="券差日期" or "費率" not in f[4]:raise ValueError(f)
                        rows=[]
                        blanks=[]
                        for r in t["data"]:
                            y,mo,day=map(int,re.split("[./-]",r[0].strip()))
                            stamp=date(y+1911 if y<1911 else y,mo,day).isoformat()
                            if stamp[:7]!=k:raise ValueError(stamp)
                            if r[1].strip() in ("","-","--") and r[4].strip()=="-":
                                blanks.append(stamp)
                                continue
                            rows.append([stamp,r[1].strip(),r[2].strip(),number(r[3]),None if r[4].strip()=="-" else float(r[4].strip().rstrip("%"))])
                        if not rows and not blanks:raise ValueError("empty")
                        record.update(no_records=blanks,rows=rows,units=["date","code","name","shares","percent"])
                    else:
                        if f[3:6]!=["賣出","買進","現券"] or f[12]!="當日餘額" or "限額" not in f[7]:raise ValueError(f)
                        rows={}
                        for r in t["data"]:
                            code=r[0].strip()
                            if not re.fullmatch("[0-9A-Z]+",code):continue
                            vals=[number(s) for s in r[2:14]]
                            short,limit=vals[4:6]
                            rate=round(100*short/limit,6) if limit and limit>0 and short is not None else None
                            rows[code]=vals+[rate]
                        if len(rows)<400:raise ValueError(len(rows))
                        record.update(rows=rows,unit="shares",columns=f[2:14]+["融券餘額占報表限額百分比"])
                    out.parent.mkdir(parents=True,exist_ok=True)
                    tmp=out.with_suffix(".tmp")
                    tmp.write_bytes(gzip.compress(json.dumps(record,ensure_ascii=False,separators=(",",":")).encode(),compresslevel=5,mtime=0))
                    tmp.replace(out)
                    if i%100==0:print(m,kind,i,k,len(rows),flush=True)
                    break
                except Exception as e:
                    conn.close()
                    print(m,k,str(e)[:180],flush=True)
            else:
                fails.append(k)
                if len(fails)>=4:raise RuntimeError(fails)
        print(m,kind,"done",len(periods),fails,flush=True)
    if fails:raise RuntimeError(fails)
if __name__=="__main__":
    with ThreadPoolExecutor(2) as p:list(p.map(run,["twse","tpex"]))
