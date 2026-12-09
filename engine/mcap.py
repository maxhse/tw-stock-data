"""個股發行股數、外資持股、市值（每天，2014 起）。產業指數加權、外資持股比率用。

來源（兩者每天都有每檔「發行股數」，查歷史日期也有）：
  上市：證交所 MI_QFIIS「外資及陸資投資持股統計」（2006 起都查得到；含 ETF、DR、特別股）
  上櫃：櫃買 insti/qfii「僑外資及陸資持股比例排行表」（2014-01 起查得到；不含 ETF）
市值＝發行股數 × 當天收盤價（data/ohlcv）；當天沒成交 → 用最近一次收盤（往前最多找 20 個交易日）。
交易所沒有公布「每檔每日市值」，大家（含指數公司）都是這樣算。

輸出（每天一檔、只增不改）：
  data/mcap/<年>/<日期>.json.gz
    {"date": "2026-12-08",
     "twse": {"2330": [發行股數, 外資及陸資持股數, 市值], ...},
     "tpex": {...}}
  單位：股、股、元（整數）。找不到收盤價、或外幣計價 ETF（代號最後一碼 K/M/S/C）→ 市值為 null。
  只收普通股、特別股、ETF、DR（與 ohlcv.py 相同）。特別股（例 2888A）是獨立代號、獨立市值。
  當天的日 K（data/ohlcv）還沒抓到 → 這天先不存，下次再補（所以 daily 要排在 ohlcv.py 之後）。

用法：
  python engine/mcap.py daily              補最近 20 天缺的日子
  python engine/mcap.py backfill 40        由新到舊回補 2014 起缺的日子，跑 40 分鐘為止
  python engine/mcap.py test 2026-12-08 2017-06-01 2014-01-03   只抓、印出檢查結果，不存檔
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
from ohlcv import CODE_OK, col, norm  # noqa: E402

OUT = MK.ROOT / "data" / "mcap"
OHLCV = MK.ROOT / "data" / "ohlcv"
FIRST = "2014-01-01"
FX_ETF = re.compile(r"00\d+[KMSC]")     # 外幣計價 ETF：收盤價不是台幣，不算市值


def _int(v) -> int | None:
    x = MK.num(v)
    return int(x) if x is not None else None


def _parse(fields, rows, code_k: str, shares_k: str, foreign_k: tuple[str, ...]) -> dict:
    f = [norm(x) for x in fields]
    ci, si, fi = col(f, code_k), col(f, shares_k), col(f, *foreign_k)
    if ci is None or si is None or fi is None:
        raise ValueError(f"欄位對不上：{f}")
    out = {}
    for r in rows:
        c = str(r[ci]).strip()
        if not CODE_OK.fullmatch(c):
            continue
        sh = _int(r[si])
        if not sh:
            continue
        out[c] = [sh, _int(r[fi]) or 0]
    return out


def twse(d: date) -> dict | None:
    j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS",
                {"date": f"{d:%Y%m%d}", "selectType": "ALLBUT0999", "response": "json"})
    if j.get("stat") != "OK" or not j.get("data"):
        return None
    # 2006–2013 欄名「全體外資持有股數」，之後「全體外資及陸資持有股數」
    return _parse(j["fields"], j["data"], "證券代號", "發行股數", ("全體外資及陸資持有股數", "全體外資持有股數"))


def tpex(d: date) -> dict | None:
    j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/insti/qfii",
                {"date": f"{d:%Y/%m/%d}", "response": "json"})
    t = next((t for t in j.get("tables") or [] if t.get("data")), None)
    if t is None:
        return None
    return _parse(t["fields"], t["data"], "代號", "發行股數", ("僑外資及陸資持有股數",))


# ---------------------------------------------------------------- 收盤價（讀本 repo 的日 K）
_ohlcv: dict[str, dict | None] = {}


def _ohlcv_day(ds: str) -> dict | None:
    if ds not in _ohlcv:
        p = OHLCV / ds[:4] / f"{ds}.json.gz"
        _ohlcv[ds] = json.load(gzip.open(p, "rt", encoding="utf-8")) if p.exists() else None
        if len(_ohlcv) > 60:                       # 回補時由新到舊，只留最近讀的
            _ohlcv.pop(next(iter(_ohlcv)))
    return _ohlcv[ds]


_cal: list[date] | None = None


def _prev_days(d: date, n: int) -> list[str]:
    global _cal
    if _cal is None:
        _cal = MK.trading_days(FIRST)
    prev = [x for x in _cal if x < d][-n:]
    return [f"{x:%Y-%m-%d}" for x in reversed(prev)]


def _close(ex: str, code: str, ds: str, d: date) -> float | None:
    for day in [ds] + _prev_days(d, 20):
        rec = _ohlcv_day(day)
        bar = ((rec or {}).get(ex) or {}).get(code)
        if bar and bar[3]:
            return bar[3]
    return None


# ---------------------------------------------------------------- 一天
def path(ds: str) -> Path:
    return OUT / ds[:4] / f"{ds}.json.gz"


def fetch_day(d: date) -> dict | None:
    ds = f"{d:%Y-%m-%d}"
    if _ohlcv_day(ds) is None:        # 當天日 K 還沒有：先不存（休市也是這樣）
        return None
    tw = twse(d)
    if tw is None:                    # 證交所查無資料：休市或尚未公布
        return None
    tp = tpex(d)
    if tp is None:                    # 櫃買尚未公布：整天先不存，下次再抓
        return None
    rec = {"date": ds}
    for ex, book in (("twse", tw), ("tpex", tp)):
        for c, v in book.items():
            px = None if FX_ETF.fullmatch(c) else _close(ex, c, ds, d)
            v.append(round(v[0] * px) if px else None)
        rec[ex] = book
    return rec


def save(rec: dict):
    p = path(rec["date"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def summary(rec: dict) -> str:
    tw = sum(v[2] or 0 for c, v in rec["twse"].items() if not c.startswith("0"))
    tp = sum(v[2] or 0 for c, v in rec["tpex"].items() if not c.startswith("0"))
    return (f"上市 {len(rec['twse'])} 檔（股票市值 {tw / 1e12:.2f} 兆）、"
            f"上櫃 {len(rec['tpex'])} 檔（股票市值 {tp / 1e12:.2f} 兆）")


def daily():
    today = datetime.now(MK.TPE).date()
    for d in MK.trading_days(f"{today - timedelta(days=20):%Y-%m-%d}"):
        ds = f"{d:%Y-%m-%d}"
        if path(ds).exists():
            continue
        try:
            rec = fetch_day(d)
        except Exception as e:  # noqa: BLE001
            print(ds, "失敗", repr(e)[:200])
            continue
        if rec is None:
            print(ds, "尚未公布（或休市／日 K 還沒抓到）")
            continue
        save(rec)
        print(ds, "市值：", summary(rec))


def backfill(minutes: float):
    t0 = time.time()
    today = datetime.now(MK.TPE).date()
    days = [d for d in MK.trading_days(FIRST) if d < today]
    todo = [d for d in reversed(days) if not path(f"{d:%Y-%m-%d}").exists()]
    print(f"市值回補：交易日 {len(days)} 天，尚缺 {len(todo)} 天")
    n = 0
    try:
        for d in todo:
            if time.time() - t0 > minutes * 60:
                break
            rec = fetch_day(d)
            if rec is None:
                print(f"  {d} 查無資料（休市？）")
                continue
            save(rec)
            n += 1
            if n % 50 == 0:
                print(f"  已補 {n} 天，最舊到 {d}")
    except MK.Blocked as e:
        print("疑似被封鎖：", e)
    print(f"本次補 {n} 天，尚缺 {len(todo) - n} 天")


def test(dates: list[str]):
    for ds in dates:
        d = datetime.strptime(ds, "%Y-%m-%d").date()
        rec = fetch_day(d)
        if rec is None:
            print(ds, "無資料")
            continue
        print(ds, summary(rec))
        for ex in ("twse", "tpex"):
            b = rec[ex]
            o = (_ohlcv_day(ds) or {}).get(ex) or {}
            no_px = [c for c, v in b.items() if v[2] is None and not FX_ETF.fullmatch(c)]
            miss = [c for c in o if c not in b and not c.startswith("0")]
            sample = {c: b[c] for c in ("2330", "2317", "2881", "2888A", "0050", "5347", "6488", "8299") if c in b}
            print(f"  {ex}: {len(b)} 檔；無收盤價 {len(no_px)} {no_px[:8]}；日 K 有、這裡沒有的股票 {len(miss)} {miss[:8]}")
            print("   ", sample)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if cmd == "daily":
        daily()
    elif cmd == "backfill":
        backfill(float(sys.argv[2]) if len(sys.argv) > 2 else 40)
    elif cmd == "test":
        test(sys.argv[2:])
