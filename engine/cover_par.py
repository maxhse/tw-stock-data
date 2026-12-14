"""Download dated TWSE par value details and cross-check against suspension dates."""
import csv,datetime as dt,json,urllib.request,time
from pathlib import Path
R=Path('data/short_cover')
dates=sorted(r['date'].replace('-','') for r in csv.DictReader(open('data/market/tpex_ohlc.csv',encoding='utf-8-sig')))
changes=json.loads((R/'capital/twse-changes.json').read_bytes())['rows']
rows=[]
for resume,code,name,_,_,key in changes:
    stock,stop,start=key.split(',')
    assert code==stock and start==resume.replace('-','')
    for filed in sorted((d for d in dates if d<=stop),reverse=True)[:12]:
        url=f'https://www.twse.com.tw/rwd/zh/change/TWTB7UDetail?STK_NO={code}&FILE_DATE={filed}&response=json'
        time.sleep(1.3)
        x=json.load(urllib.request.urlopen(url,timeout=25))
        if x.get("stat")=="OK" and x.get("data"):break
    if x.get('stat')!='OK' or not x.get('data'):print('missing',key);continue
    r=x['data'][0]
    assert x['fields'][4:6]==['變更前面額','變更後面額'] and r[0].strip()==code
    y,m,d=map(int,r[2].split('/'))
    assert dt.date(y+1911,m,d).strftime('%Y%m%d')==stop
    before,after=[float(v.split()[0]) for v in r[4:6]]
    assert abs(before/after-float(r[3].split()[0]))<.0001
    rows.append([resume,code,name,before,after,url])
    print(code,before,after,flush=True)
assert len(rows)==len(changes)
(R/'twse-par-details.json').write_text(json.dumps(dict(columns=['恢復日','代號','名稱','變更前面額','變更後面額','資料來源'],rows=rows),ensure_ascii=False,indent=1),encoding='utf8')
