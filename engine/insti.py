"""個股三大法人買賣超（股數）：外資、投信、自營商、三大法人合計。上市 2014 起，上櫃 2014-12-01 起。

來源：證交所 T86（依欄位名稱取值；2014、2014-12 起、2017-12-18 起三種格式）、
      櫃買 insti/dailyTrade（2017 以前有欄位名稱；2018 起欄位名稱重複，只能依官方固定順序取值）。
櫃買這個查詢 2014-12-01 以前沒有資料（2026-12 實測），所以上櫃從 2014-12-01 開始。

輸出（每天一檔、只增不改；K 線副圖用，水位模型不讀）：
  data/insti/<年>/<日期>.json.gz
    {"date": "2026-12-02",
     "twse": {"2330": [外資, 投信, 自營商, 三大法人合計], ...},   單位：股（買賣超）
     "tpex": {...}}           上櫃 2014-12-01 以前為 null
  外資＝外陸資（不含外資自營商）＋外資自營商；自營商＝自行買賣＋避險。
  只收普通股、特別股、ETF、DR（與 ohlcv.py 相同）。

用法：
  python engine/insti.py daily              補最近 20 天缺的日子（含今天）
  python engine/insti.py backfill 40        由新到舊回補 2014 起缺的日子，跑 40 分鐘為止
  python engine/insti.py test 2026-12-02 2017-06-01 2014-01-03   只抓、印出檢查結果，不存檔
"""
from __future__ import annotations

import gzip
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402  共用：請求節流、封鎖偵測、數字解析、交易日曆
from ohlcv import CODE_OK, norm  # noqa: E402

OUT = MK.ROOT / "data" / "insti"
FIRST = "2014-01-01"
TPEX_FIRST = date(2014, 12, 1)


def _idx(fields: list[str], name: str, exclude: tuple = ()) -> int | None:
    for i, f in enumerate(fields):
        if f == name and not any(x in f for x in exclude):
            return i
    return None


def _int(v) -> int:
    x = MK.num(v)
    return int(x) if x is not None else 0


def twse(d: date) -> dict | None:
    j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/fund/T86",
                {"date": f"{d:%Y%m%d}", "selectType": "ALLBUT0999", "response": "json"})
    if j.get("stat") != "OK" or not j.get("data"):
        return None
    f = [norm(x) for x in j["fields"]]
    ci = _idx(f, "證券代號")
    fi_new = _idx(f, "外陸資買賣超股數(不含外資自營商)")
    fdi = _idx(f, "外資自營商買賣超股數")
    fi_old = _idx(f, "外資買賣超股數")
    ti, di, si = _idx(f, "投信買賣超股數"), _idx(f, "自營商買賣超股數"), _idx(f, "三大法人買賣超股數")
    if ci is None or ti is None or di is None or si is None or (fi_new is None and fi_old is None):
        raise ValueError(f"T86 欄位對不上：{f}")
    out = {}
    for r in j["data"]:
        c = str(r[ci]).strip()
        if not CODE_OK.fullmatch(c):
            continue
        fnet = _int(r[fi_new]) + (_int(r[fdi]) if fdi is not None else 0) if fi_new is not None else _int(r[fi_old])
        out[c] = [fnet, _int(r[ti]), _int(r[di]), _int(r[si])]
    return out


def tpex(d: date) -> dict | None:
    j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade",
                {"type": "Daily", "sect": "EW", "date": f"{d:%Y/%m/%d}", "response": "json"})
    t = next((t for t in j.get("tables") or [] if t.get("data")), None)
    if t is None:
        return None
    f = [norm(x) for x in t["fields"]]
    named = _idx(f, "外資及陸資淨買股數")
    out = {}
    for r in t["data"]:
        c = str(r[0]).strip()
        if not CODE_OK.fullmatch(c):
            continue
        if named is not None:                 # 2017 以前：有欄位名稱
            v = [_int(r[named]), _int(r[_idx(f, "投信淨買股數")]),
                 _int(r[_idx(f, "自營淨買股數")]), _int(r[_idx(f, "三大法人買賣超股數")])]
        elif len(f) == 24:                    # 2018 起：7 組「買進／賣出／買賣超」＋合計，依官方順序
            x = r[2:]
            v = [_int(x[8]), _int(x[11]), _int(x[20]), _int(x[21])]
        else:
            raise ValueError(f"櫃買欄位格式未知（{len(f)} 欄）：{f}")
        out[c] = v
    return out


def path(ds: str) -> Path:
    return OUT / ds[:4] / f"{ds}.json.gz"


def fetch_day(d: date) -> dict | None:
    tw = twse(d)
    if tw is None:            # 證交所查無資料：休市或尚未公布
        return None
    tp = None
    if d >= TPEX_FIRST:
        tp = tpex(d)
        if tp is None:        # 櫃買尚未公布：整天先不存，下次再抓
            return None
    return {"date": f"{d:%Y-%m-%d}", "twse": tw, "tpex": tp}


def save(rec: dict):
    p = path(rec["date"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def summary(rec: dict) -> str:
    tp = rec["tpex"]
    return f"上市 {len(rec['twse'])} 檔、上櫃 {'—' if tp is None else len(tp)} 檔"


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
            print(ds, "尚未公布（或休市）")
            continue
        save(rec)
        print(ds, "法人：", summary(rec))


def backfill(minutes: float):
    t0 = time.time()
    today = datetime.now(MK.TPE).date()
    days = [d for d in MK.trading_days(FIRST) if d < today]
    todo = [d for d in reversed(days) if not path(f"{d:%Y-%m-%d}").exists()]
    print(f"法人回補：交易日 {len(days)} 天，尚缺 {len(todo)} 天")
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
        for ex in ("twse", "tpex"):
            b = rec[ex]
            if b is None:
                print(ds, ex, "（2014-12-01 以前無資料）")
                continue
            bad = sum(1 for v in b.values() if v[0] + v[1] + v[2] != v[3])
            sample = {c: b[c] for c in ("2330", "2317", "5347", "6488") if c in b}
            print(ds, ex, len(b), "檔", "外資+投信+自營≠合計：", bad, "檔", sample)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if cmd == "daily":
        daily()
    elif cmd == "backfill":
        backfill(float(sys.argv[2]) if len(sys.argv) > 2 else 40)
    elif cmd == "test":
        test(sys.argv[2:])
