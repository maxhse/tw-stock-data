"""櫃買指數日 K（開、高、低、收、成交金額）。產業頁、K 線頁的櫃買指數用。

加權指數的日 K 已經有：data/public/twii.csv（fetch_public.py，開高低收）。
櫃買指數原本只存收盤（data/market/tpex_index*.csv，market.py 供水位模型用，不動它），這裡另外存一份開高低收。

來源：櫃買 indexInfo/inx（每月一次查詢，欄位 日期／開市／最高／最低／收市／漲跌），2014 起。
成交金額：櫃買 afterTrading/tradingIndex（每月一次查詢，等價＋零股＋盤後定價的上櫃股票，不含鉅額；原始單位仟元）。
輸出：data/market/tpex_ohlc.csv  date,open,high,low,close,turnover（元；還沒公布時留白，下次排程補）

用法：
  python engine/index_ohlc.py daily      重抓最近 2 個月
  python engine/index_ohlc.py backfill   檔案沒有、或缺成交金額的月份全部補（2014 起）
"""
from __future__ import annotations

import csv
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402

OUT = MK.MKT / "tpex_ohlc.csv"
COLS = ["date", "open", "high", "low", "close", "turnover"]


def month(d: date) -> list[dict]:
    j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/indexInfo/inx", {"date": f"{d:%Y/%m}/01", "response": "json"})
    t = (j.get("tables") or [{}])[0]
    if not t.get("data"):
        return []
    f = t["fields"]
    k = {c: f.index(n) for c, n in (("open", "開市"), ("high", "最高"), ("low", "最低"), ("close", "收市"))}
    out = []
    for r in t["data"]:
        row = {"date": MK.roc(r[0]), **{c: MK.num(r[i]) for c, i in k.items()}}
        if row["close"]:
            out.append(row)
    return out


def turnover(d: date) -> dict[str, int]:
    """整個月每天的上櫃成交金額（元）。抓不到不影響指數日 K，回空的。"""
    try:
        j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingIndex", {"date": f"{d:%Y/%m}/01", "response": "json"})
        t = (j.get("tables") or [{}])[0]
        if not t.get("data"):
            return {}
        k = next(i for i, n in enumerate(t["fields"]) if n.startswith("金額") and "仟元" in n)
        return {MK.roc(r[0]): int(v * 1000) for r in t["data"] if (v := MK.num(r[k]))}
    except Exception as e:  # noqa: BLE001
        print(f"櫃買成交金額 {d:%Y-%m} 抓取失敗：{e}")
        return {}


def load() -> dict[str, dict]:
    if not OUT.exists():
        return {}
    return {r["date"]: r for r in csv.DictReader(open(OUT, encoding="utf-8"))}


def save(book: dict):
    with open(OUT, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for k in sorted(book):
            w.writerow({c: book[k].get(c) or "" for c in COLS})


def run(months: list[date]):
    book = load()
    n = 0
    for m in months:
        rows, amt = month(m), turnover(m)
        for r in rows:
            old = book.get(r["date"])
            n += old is None
            r["turnover"] = amt.get(r["date"]) or (old or {}).get("turnover")   # 沒抓到就留舊的
            book[r["date"]] = r
        save(book)      # 每個月存一次，回補中斷也不會白抓
    print(f"櫃買指數日 K：查 {len(months)} 個月，新增 {n} 天，共 {len(book)} 天（{sum(not r.get('turnover') for r in book.values())} 天沒有成交金額）")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    today = datetime.now(MK.TPE).date()
    if cmd == "daily":
        run(MK.months_between(today - timedelta(days=35), today))
    elif cmd == "backfill":
        book = load()
        have = {k[:7] for k in book} - {k[:7] for k, r in book.items() if not r.get("turnover")}
        run([m for m in MK.months_between(date(2014, 1, 1), today) if f"{m:%Y-%m}" not in have or m.year == today.year and m.month == today.month])
