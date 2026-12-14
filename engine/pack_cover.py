"""Pack local downloads into reproducible public archives. No third party packages."""
from pathlib import Path
import json,lzma,gzip,csv,sys,collections
R=Path('data/short_cover')
dest=R/'public'
def save(f,x):
    f.parent.mkdir(parents=True,exist_ok=True)
    s=json.dumps(x,ensure_ascii=False,separators=(',',':')).encode()
    b=lzma.compress(s,preset=3)
    assert lzma.decompress(b)==s
    tmp=f.with_suffix(".tmp")
    tmp.write_bytes(b)
    tmp.replace(f)
def load(p):
    return json.loads(gzip.decompress(p.read_bytes()) if p.suffix=='.gz' else p.read_bytes())
def run(through):
    dates=collections.defaultdict(list)
    with open('data/market/tpex_ohlc.csv',encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            d=r['date']
            if "2020-01-01"<=d<=through and r["open"] and r["close"]:dates[d[:7]].append(d)
    if (R/'observations.json').exists():
        save(dest/'observations.json.xz',load(R/'observations.json'))
    for m in ['twse','tpex']:
        capital={p.stem:load(p) for p in sorted((R/'capital').glob(m+'-*.json'))}
        save(dest/f'capital/{m}.json.xz',capital)
        for y in sorted(set(k[:4] for k in dates)):
            fees={p.name[:7]:load(p) for p in sorted((R/'fees'/m/y).glob('*.json.gz'))}
            save(dest/f'fees/{m}/{y}.json.xz',fees)
        for ym,days in dates.items():
            target=dest/'flows'/m/(ym+'.json.xz')
            files=[R/'flows'/m/d[:4]/(d+'.json.gz') for d in days]
            if not all(p.exists() for p in files):continue
            if target.exists() and all(p.stat().st_mtime<=target.stat().st_mtime for p in files):continue
            data={}
            for p,d in zip(files,days):
                a=load(p)
                assert a['queried']==d and len(a['rows'])>400
                data[d]=a
            save(target,data)
    print(len(list(dest.glob('flows/*/*.xz'))),'months')
if __name__=='__main__':run(sys.argv[1])
