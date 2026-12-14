"""Public issuer snapshots and MOPS quarterly reported capital. No forward filling."""
import re, json, html, time, urllib.request, urllib.parse, hashlib
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path('data/short_cover/capital')
ROOT.mkdir(parents=True,exist_ok=True)
def get(url,form=None):
    for delay in [1.3,6,20]:
        time.sleep(delay)
        try:
            with urllib.request.urlopen(urllib.request.Request(url,urllib.parse.urlencode(form).encode() if form else None,headers={'User-Agent':'Mozilla/5.0'}),timeout=40) as r:
                raw=r.read()
                if len(raw)>30000:return raw
        except OSError as e:print(e,flush=True)
    raise ValueError((url,form))
def save(file,rows,source,**meta):
    if len(rows)<400:raise ValueError((file,len(rows)))
    file.write_text(json.dumps(dict(source=source,fetched=datetime.now(timezone.utc).isoformat(),**meta,rows=rows),ensure_ascii=False,separators=(',',':')),encoding='utf8')
    print(file,len(rows),flush=True)
for m,url,fields in [('twse','https://openapi.twse.com.tw/v1/opendata/t187ap03_L',['出表日期','公司代號','公司簡稱','普通股每股面額','實收資本額','已發行普通股數或TDR原股發行股數']),('tpex','https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O',['Date','SecuritiesCompanyCode','CompanyAbbreviation','ParValueOfCommonStock','Paidin.Capital.NTDollars','IssueShares'])]:
    rows=[[r[k] for k in fields] for r in json.loads(get(url))]
    ds=rows[0][0]
    if len({r[0] for r in rows})!=1 or not re.fullmatch(r'\d{7}',ds):raise ValueError(ds)
    file=ROOT/(m+'-'+str(int(ds[:3])+1911)+ds[3:]+'.json')
    if not file.exists():save(file,rows,url,columns=fields)
url='https://mopsov.twse.com.tw/mops/web/ajax_t163sb05'
for y in range(2019,2027):
 for q in range(1,5):
    if (y,q)<(2019,3) or (y,q)>(2026,3):continue
    for m,kind,label in [('twse','sii','上市'),('tpex','otc','上櫃')]:
        file=ROOT/f'{m}-{y}Q{q}.json'
        if file.exists():continue
        form=dict(encodeURIComponent=1,step=1,firstin=1,off=1,TYPEK=kind,year=y-1911,season=f'{q:02}')
        raw=get(url,form)
        s=raw.decode('utf8')
        if '單位：新台幣仟元' not in s or label+'公司' not in s:raise ValueError(form)
        rows={}
        col=None
        for tr in re.findall(r'<tr\b[^>]*>(.*?)</tr>',s,re.I|re.S):
            a=[html.unescape(re.sub('<[^>]+>','',v)).strip() for v in re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]>',tr,re.I|re.S)]
            if not a:continue
            if a[0]=='公司代號':
                col=a.index('股本') if '股本' in a else None
            elif col and len(a)>col and re.fullmatch('[0-9A-Z]{4,6}',a[0]):
                v=a[col].replace(',','')
                if v.isdigit():rows[a[0]]=[a[1],int(v)*1000]
        save(file,rows,url,request=form,period=f'{y}Q{q}',columns=['公司名稱','財報股本（新台幣元）'],sha256=hashlib.sha256(raw).hexdigest())
