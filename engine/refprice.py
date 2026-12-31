"""減資、變更面額、ETF 分割的「恢復買賣參考價」。日 K 的收盤價在恢復買賣那天會跳一大段（例：騰雲 2026-12-28 面額 10 元換 2.5 元，
531 → 119.5，看起來跌 77.5%，照參考價 132.75 是跌 10%），要用參考價才算得出當天真正的漲跌幅。

來源（都可查一段期間，公告後、恢復買賣前就查得到）：
  上市：減資 reducation/TWTAUU、變更面額 change/TWTB8U、ETF 分割（反分割）split/TWTCAU
  上櫃：減資 bulletin/revivt、變更面額 bulletin/pvChgRslt

輸出：data/ohlcv/ref.csv（整份，依日期、代號排序；放在 data/ohlcv 是因為日 K 的排程、下載範圍都已經包含這個資料夾）
  date,code,mkt,type,before,ref,reason
  date＝恢復買賣日；type＝減資／面額／分割；before＝停止買賣前收盤價；ref＝恢復買賣參考價；reason＝減資原因
  減資又同時現金增資的，ref 用「除權參考價」（交易所用它算漲跌停）。
除權息的參考價不在這裡，在 data/market/exright*.csv、exdiv.csv。

用法：
  python engine/refprice.py daily            補最近 40 天到未來 10 天（ohlcv.py daily 每天 15 點前那次會呼叫）
  python engine/refprice.py backfill 2014    從那年 1 月 1 日重抓到今天
"""
from __future__ import annotations

import csv
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402

OUT = MK.ROOT / "data" / "ohlcv" / "ref.csv"
COLS = ["date", "code", "mkt", "type", "before", "ref", "reason"]
TW, TP = "https://www.twse.com.tw/rwd/zh/", "https://www.tpex.org.tw/www/zh-tw/"
SOURCES = [("twse", "減資", "reducation/TWTAUU"), ("twse", "面額", "change/TWTB8U"), ("twse", "分割", "split/TWTCAU"),
           ("tpex", "減資", "bulletin/revivt"), ("tpex", "面額", "bulletin/pvChgRslt")]


def day(v) -> str:
    """'115/12/18'、'1151228' → '2026-12-18'"""
    s = str(v).strip()
    return MK.roc(s) if "/" in s else f"{int(s[:-4]) + 1911}-{s[-4:-2]}-{s[-2:]}"


def parse(mkt: str, typ: str, fields: list, rows: list) -> list[dict]:
    f = ["".join(str(x).split()) for x in fields]

    def at(*keys):
        i = next((i for i, x in enumerate(f) if any(k in x for k in keys)), None)
        if i is None:
            raise ValueError(f"{typ} 欄位對不上：{f}")
        return i
    di, ci, bi = at("恢復買賣日期"), at("代號"), at("收盤價格")
    ri = at("恢復買賣參考價", "恢復買賣開始參考價", "恢復買賣開始日參考價")
    xi, wi = (at("除權參考價"), at("減資原因")) if typ == "減資" else (None, None)
    out = []
    for r in rows:
        before, ref = MK.num(r[bi]), MK.num(r[ri])
        if xi is not None and MK.num(r[xi]):
            ref = MK.num(r[xi])
        if not before or not ref:
            print(f"  參考價空白，略過：{r[:5]}")
            continue
        out.append({"date": day(r[di]), "code": str(r[ci]).strip(), "mkt": mkt, "type": typ, "before": before, "ref": ref,
                    "reason": str(r[wi]).strip() if wi is not None else ""})
    return out


def fetch(a: date, b: date) -> list[dict]:
    """五個來源各查一次。失敗的略過，同一個網站剩下的也不查（多半是被擋），其他照存；明天會再查同一段期間"""
    out, bad = [], set()
    for mkt, typ, path in SOURCES:
        if mkt in bad:
            continue
        fmt = "%Y%m%d" if mkt == "twse" else "%Y/%m/%d"
        try:
            j = MK.jget(mkt, (TW if mkt == "twse" else TP) + path,
                        {"startDate": a.strftime(fmt), "endDate": b.strftime(fmt), "response": "json"})
            t = j if mkt == "twse" else (j.get("tables") or [{}])[0]
            out += parse(mkt, typ, t["fields"], t["data"]) if t.get("data") else []
        except Exception as e:  # noqa: BLE001
            print(f"參考價 {mkt} {typ} {a}～{b} 失敗：{e!r:.200}")
            bad.add(mkt)
    return out


def load() -> dict[tuple[str, str], dict]:
    if not OUT.exists():
        return {}
    with open(OUT, encoding="utf-8") as fh:
        return {(r["date"], r["code"]): r for r in csv.DictReader(fh)}


def merge(rows: list[dict]) -> int:
    """併進 ref.csv，回傳新增或改過幾筆；沒變就不寫檔"""
    book = load()
    n = 0
    for r in rows:
        r = {k: str(r[k]) for k in COLS}
        if book.get((r["date"], r["code"])) != r:
            book[r["date"], r["code"]] = r
            n += 1
    if n:
        with open(OUT, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=COLS, lineterminator="\n")
            w.writeheader()
            w.writerows(book[k] for k in sorted(book))
    return n


def daily():
    today = datetime.now(MK.TPE).date()
    rows = fetch(today - timedelta(days=40), today + timedelta(days=10))
    print(f"恢復買賣參考價：最近 40 天 {len(rows)} 筆，新增或更正 {merge(rows)} 筆")


def backfill(first: int):
    today = datetime.now(MK.TPE).date()
    for y in range(first, today.year + 1):
        rows = fetch(date(y, 1, 1), min(date(y, 12, 31), today + timedelta(days=10)))
        print(f"{y}：{len(rows)} 筆，新增或更正 {merge(rows)} 筆", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["backfill"]:
        backfill(int(sys.argv[2]) if len(sys.argv) > 2 else 2014)
    else:
        daily()
