"""個股日 K：開、高、低、收、成交股數、成交金額、成交筆數（證交所＋櫃買，2014 起，含已下市）。

來源與 market.py 相同（證交所 MI_INDEX、櫃買 afterTrading/otc），但另存一份，
不改 market.py 與它產出的檔案 → 水位模型讀的資料完全不受影響。

輸出（每天一檔、只增不改）：
  data/ohlcv/<年>/<日期>.json.gz
    {"date": "2026-12-01",
     "twse": {"2330": [開, 高, 低, 收, 成交股數, 成交金額(元), 成交筆數], ...},
     "tpex": {...}}
    沒有成交的欄位為 null。含普通股、特別股、ETF、DR；不含權證、牛熊證。
  data/ohlcv/ref.csv      減資、變更面額、ETF 分割的恢復買賣參考價（engine/refprice.py，daily 會一起更新）
  data/ohlcv/names.json   代號 → 名稱（每日更新覆蓋；回補只補沒有的，保留下市股名稱）

用法：
  python engine/ohlcv.py daily              補最近 20 天缺的日子（含今天）
  python engine/ohlcv.py backfill 40        由新到舊回補 2014 起缺的日子，跑 40 分鐘為止
  python engine/ohlcv.py test 2014-01-02 2026-11-30   只抓、印出筆數與範例，不存檔
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402  共用：請求節流、封鎖偵測、數字解析、交易日曆

OUT = MK.ROOT / "data" / "ohlcv"
NAMES = OUT / "names.json"
FIRST = "2014-01-01"
CODE_OK = re.compile(r"\d{4}[A-Z]?|00\d{2,4}[A-Z]?|91\d{4}")   # 普通股、特別股、ETF、DR


def norm(f) -> str:
    return "".join(str(f).replace("<br>", "").split())


def col(fields: list[str], *keys: str) -> int | None:
    """找第一個欄名包含 keys 之一的欄位（新舊格式欄名略有不同）"""
    for k in keys:
        for i, f in enumerate(fields):
            if k in f:
                return i
    return None


def rows_to_bars(fields, rows, code_k, name_k, keys) -> tuple[dict, dict]:
    fields = [norm(f) for f in fields]
    ci, ni = col(fields, *code_k), col(fields, *name_k)
    idx = [col(fields, *k) for k in keys]
    if ci is None or any(i is None for i in idx[:4]):
        raise ValueError(f"欄位對不上：{fields}")
    bars, names = {}, {}
    for r in rows:
        c = str(r[ci]).strip()
        if not CODE_OK.fullmatch(c):
            continue
        v = [MK.num(r[i]) if i is not None else None for i in idx]
        for j in (4, 5, 6):   # 股數、金額、筆數 → 整數
            v[j] = int(v[j]) if v[j] is not None else None
        bars[c] = v
        if ni is not None:
            names[c] = str(r[ni]).strip()
    return bars, names


def twse(d: date):
    j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX",
                {"response": "json", "type": "ALLBUT0999", "date": f"{d:%Y%m%d}"})
    if j.get("stat") != "OK":
        return None, {}
    for t in j.get("tables") or []:
        if "每日收盤行情" in (t.get("title") or ""):
            return rows_to_bars(t.get("fields") or [], t.get("data") or [], ("證券代號",), ("證券名稱",),
                                [("開盤價",), ("最高價",), ("最低價",), ("收盤價",),
                                 ("成交股數",), ("成交金額",), ("成交筆數",)])
    return None, {}


def tpex(d: date):
    j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/afterTrading/otc",
                {"date": f"{d:%Y/%m/%d}", "type": "EW", "response": "json"})
    t = (j.get("tables") or [{}])[0]
    if not t.get("data"):
        return None, {}
    return rows_to_bars(t["fields"], t["data"], ("代號",), ("名稱",),
                        [("開盤",), ("最高",), ("最低",), ("收盤",),
                         ("成交股數",), ("成交金額",), ("成交筆數",)])


def path(ds: str) -> Path:
    return OUT / ds[:4] / f"{ds}.json.gz"


def fetch_day(d: date):
    tw, n1 = twse(d)
    if tw is None:          # 證交所查無資料：休市或尚未公布
        return None, {}
    try:
        tp, n2 = tpex(d)
    except MK.Blocked:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"  {d} 櫃買失敗：{e!r:.120}")
        tp, n2 = None, {}
    if tp is None:          # 櫃買尚未公布：整天先不存，下次再抓（避免存成半天的檔）
        return None, {}
    return {"date": f"{d:%Y-%m-%d}", "twse": tw, "tpex": tp}, {**n2, **n1}


def save(rec: dict):
    p = path(rec["date"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def update_names(new: dict, overwrite: bool):
    cur = json.loads(NAMES.read_text(encoding="utf-8")) if NAMES.exists() else {}
    for c, n in new.items():
        if overwrite or c not in cur:
            cur[c] = n
    NAMES.parent.mkdir(parents=True, exist_ok=True)
    NAMES.write_text(json.dumps(dict(sorted(cur.items())), ensure_ascii=False, indent=0), encoding="utf-8")


def daily():
    """補最近 20 天缺的日子（含今天）：證交所當天沒回應時，下一次排程會自動補上"""
    today = datetime.now(MK.TPE).date()
    for d in MK.trading_days(f"{today - timedelta(days=20):%Y-%m-%d}"):
        ds = f"{d:%Y-%m-%d}"
        if path(ds).exists():
            continue
        try:
            rec, names = fetch_day(d)
        except Exception as e:  # noqa: BLE001
            print(ds, "失敗", repr(e)[:200])
            continue
        if rec is None:
            print(ds, "尚未公布（或休市）")
            continue
        save(rec)
        update_names(names, overwrite=True)
        print(f"{ds} 日 K：上市 {len(rec['twse'])} 檔、上櫃 {len(rec['tpex'])} 檔")
    if datetime.now(MK.TPE).hour < 15:      # 參考價在恢復買賣前就公告，一天查一次就夠
        try:
            import refprice
            refprice.daily()
        except Exception as e:  # noqa: BLE001
            print("恢復買賣參考價失敗，明天會再查", repr(e)[:200])


def backfill(minutes: float):
    t0 = time.time()
    today = datetime.now(MK.TPE).date()
    days = [d for d in MK.trading_days(FIRST) if d < today]
    todo = [d for d in reversed(days) if not path(f"{d:%Y-%m-%d}").exists()]
    print(f"日 K 回補：交易日 {len(days)} 天，尚缺 {len(todo)} 天")
    names, n = {}, 0
    try:
        for d in todo:
            if time.time() - t0 > minutes * 60:
                break
            rec, nm = fetch_day(d)
            if rec is None:
                print(f"  {d} 查無資料（休市？）")
                continue
            save(rec)
            for c, v in nm.items():
                names.setdefault(c, v)   # 由新到舊：保留較新的名稱
            n += 1
            if n % 50 == 0:
                print(f"  已補 {n} 天，最舊到 {d}")
    except MK.Blocked as e:
        print("疑似被封鎖：", e)
    finally:
        if names:
            update_names(names, overwrite=False)
    left = len(todo) - n
    print(f"本次補 {n} 天，尚缺 {left} 天")


def test(dates: list[str]):
    for ds in dates:
        d = datetime.strptime(ds, "%Y-%m-%d").date()
        rec, names = fetch_day(d)
        if rec is None:
            print(ds, "無資料")
            continue
        for ex in ("twse", "tpex"):
            b = rec[ex]
            sample = {c: b[c] for c in list(b)[:2]}
            print(ds, ex, len(b), "檔", sample, "2330" in b and b["2330"])
        print(ds, "名稱", len(names), list(names.items())[:3])


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if cmd == "daily":
        daily()
    elif cmd == "backfill":
        backfill(float(sys.argv[2]) if len(sys.argv) > 2 else 40)
    elif cmd == "test":
        test(sys.argv[2:])
