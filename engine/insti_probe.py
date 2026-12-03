"""臨時：看證交所 T86、櫃買 dailyTrade 各年份的欄位格式（用完刪除）"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import market as MK
for ds in sys.argv[1:]:
    y, m, d = ds.split("-")
    try:
        j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/fund/T86", {"date": f"{y}{m}{d}", "selectType": "ALLBUT0999", "response": "json"})
        print(ds, "TWSE stat", j.get("stat"), "fields", j.get("fields"))
        row = next((r for r in j.get("data") or [] if str(r[0]).strip() == "2330"), None)
        print(ds, "TWSE 2330", row, "rows", len(j.get("data") or []))
    except Exception as e:
        print(ds, "TWSE ERR", repr(e)[:200])
    try:
        j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade", {"type": "Daily", "sect": "EW", "date": f"{y}/{m}/{d}", "response": "json"})
        for t in j.get("tables") or []:
            print(ds, "TPEX table", t.get("title"), "fields", t.get("fields"), "rows", len(t.get("data") or []))
            row = next((r for r in t.get("data") or [] if str(r[0]).strip() in ("6488", "5347")), None)
            print(ds, "TPEX sample", row)
    except Exception as e:
        print(ds, "TPEX ERR", repr(e)[:200])
