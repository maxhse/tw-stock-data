"""Exchange par-value changes plus public first-observation times. Run from repo root."""
from pathlib import Path
import re, json, subprocess, urllib.request, sys
from datetime import date,datetime,timedelta,timezone
root=Path('data/short_cover')
def save(name,x):
    (root/name).write_text(json.dumps(x,ensure_ascii=False,separators=(',',':')),encoding='utf8')
def get(url):
    return json.load(urllib.request.urlopen(url,timeout=32))
def roc(s):
    y,m,d=map(int,re.split('[./-]',s))
    return date(y+1911,m,d).isoformat()
end=sys.argv[2]
url='https://www.twse.com.tw/rwd/zh/change/TWTB8U?startDate=20190909&endDate='+end.replace('-','')+'&response=json'
a=get(url)
assert a['stat']=='OK' and '面額' in a['title']
rows=[]
for r in a['data']:
    rows.append([roc(r[0]),r[1],r[2].strip(),r[3],r[4],r[8]])
save('capital/twse-changes.json',dict(source=url,columns=['恢復日','代號','名稱','停前收盤','恢復參考價','明細鍵'],rows=rows))
url='https://www.tpex.org.tw/www/zh-tw/bulletin/pvChgRslt?startDate=2019/09/09&endDate='+end.replace('-','/')+'&response=json'
a=get(url)
assert a['stat']=='ok' and a['date'].endswith(end.replace('-',''))
rows=[]
for r in a['tables'][0]['data']:
    s=re.sub('<[^>]*>',' ',r[-1])
    vals=[float(re.search(label+r'[:：]\s*([0-9.]+)',s)[1]) for label in ['變更前股票面額','變更後股票面額']]
    ds=r[0].replace('/','')
    rows.append([roc(ds[:3]+'/'+ds[3:5]+'/'+ds[5:]),r[1],r[2].strip(),*vals])
save('capital/tpex-changes.json',dict(source=url,columns=['恢復日','代號','名稱','變更前面額','變更後面額'],rows=rows))
def git(*args):
    return subprocess.check_output(['git','-C',sys.argv[1],*args])
p='docs/data/latest.json'
tz=timezone(timedelta(hours=8))
seen={}
count=0
for line in git('log','--reverse','--format=%H %cI','--',p).decode().splitlines():
    sha,ts=line.split()
    obj=json.loads(git('show',sha+':'+p))
    if not obj.get('generated_at'):continue
    stamp=max(datetime.fromisoformat(x).astimezone(tz) for x in [ts,obj['generated_at']]).isoformat()
    count+=1
    for r in obj['rows']:
        if not re.fullmatch(r'\d{2,3}[./-]\d{1,2}[./-]\d{1,2}',str(r[2])):continue
        key=(str(r[0]),roc(r[2]),str(r[4]))
        if key not in seen or stamp<seen[key][0]:seen[key]=[stamp,sha]
save('observations.json',dict(source='https://github.com/maxhse/data_update',snapshots=count,market='twse',columns=['code','cover','reason','first_observed_not_announcement','commit'],rows=[list(k)+v for k,v in sorted(seen.items())]))
print(count,len(seen))
