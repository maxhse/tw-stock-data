"""櫃買指數日 K（開、高、低、收）。產業頁的櫃買指數 K 線用。

加權指數的日 K 已經有：data/public/twii.csv（fetch_public.py，開高低收）。
櫃買指數原本只存收盤（data/market/tpex_index*.csv，market.py 供水位模型用，不動它），這裡另外存一份開高低收。

來源：櫃買 indexInfo/inx（每月一次查詢，欄位 日期／開市／最高／最低／收市／漲跌），2014 起。
輸出：data/market/tpex_ohlc.csv  date,open,high,low,close

用法：
  python engine/index_ohlc.py daily      重抓最近 2 個月
  python engine/index_ohlc.py backfill   檔案沒有的月份全部補（2014 起）
"""
from __future__ import annotations

import csv
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402

OUT = MK.MKT / "tpex_ohlc.csv"
COLS = ["date", "open", "high", "low", "close"]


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


def load() -> dict[str, dict]:
    if not OUT.exists():
        return {}
    return {r["date"]: r for r in csv.DictReader(open(OUT, encoding="utf-8"))}


def save(book: dict):
    with open(OUT, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for k in sorted(book):
            w.writerow({c: book[k][c] for c in COLS})


def run(months: list[date]):
    book = load()
    n = 0
    for m in months:
        for r in month(m):
            n += r["date"] not in book
            book[r["date"]] = r
    save(book)
    print(f"櫃買指數日 K：查 {len(months)} 個月，新增 {n} 天，共 {len(book)} 天")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    today = datetime.now(MK.TPE).date()
    if cmd == "daily":
        run(MK.months_between(today - timedelta(days=35), today))
    elif cmd == "backfill":
        have = {k[:7] for k in load()}
        run([m for m in MK.months_between(date(2014, 1, 1), today) if f"{m:%Y-%m}" not in have or m.year == today.year and m.month == today.month])
