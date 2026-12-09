"""除權息明細（現金股利、配股、現增）→「不含息參考價」。產業指數（價格指數，跟加權指數算法一致）用。

為什麼另外抓：data/market/exright*.csv 只有除權息前收盤價與交易所參考價（現金股利也扣掉了）。
加權指數這類「價格指數」只調整配股、現增（股數變動），不調整現金股利（除息當天指數會跟著跌）。
要算一樣的指數，需要把現金股利從參考價裡加回去：

  交易所參考價 ref ＝ (除權息前收盤 − 現金股利 D ＋ 認購價 × 每股認購) ÷ F，F ＝ 1 ＋ 每股配股 ＋ 每股認購
  不含息參考價 ref_px ＝ ref ＋ D ÷ F   （＝只調整股數變動）
  只除息：ref_px ＝ 除權息前收盤；只除權：ref_px ＝ ref

來源：
  上市：證交所 TWT49U（期間清單：權／息／權息）＋ TWT49UDetail（權息才查：每股現金股利、配股、現增）
  上櫃：櫃買 bulletin/exDailyQ（清單就有現金股利、每仟股無償配股、現增認購價與比例）

輸出：data/market/exdiv.csv（整份，依日期、代號排序；daily 補最近 40 天）
  date,code,type,before,ref,cash,stock,sub,sub_px,ref_px
  type：息／權／權息；cash＝每股現金股利；stock＝每股無償配股；sub、sub_px＝每股現增認購股數、認購價
完成的年份記在 data/market/exdiv_done.json（backfill 用）。

用法：
  python engine/exdiv.py daily          補最近 40 天
  python engine/exdiv.py backfill 40    由新到舊補 2014 起還沒完成的年份，跑 40 分鐘為止
  python engine/exdiv.py test 2015-07   只抓一個月、印出來
"""
from __future__ import annotations

import csv
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402

OUT = MK.MKT / "exdiv.csv"
DONE = MK.MKT / "exdiv_done.json"
COLS = ["date", "code", "type", "before", "ref", "cash", "stock", "sub", "sub_px", "ref_px"]
FIRST_YEAR = 2014


def _n(v) -> float:
    return MK.num(str(v).split("元")[0].split("股")[0]) or 0.0


def ref_px(before, ref, cash, stock, sub, sub_px) -> float | None:
    if not before or not ref:
        return None
    if cash <= 0:
        return ref
    if stock <= 0 and sub <= 0:
        return before
    f = (before - cash + sub_px * sub) / ref     # 從交易所參考價反推 F（含四捨五入誤差最小）
    if not 0.5 < f < 5:
        f = 1 + stock + sub
    return round(ref + cash / f, 4)


def twse(start: date, end: date) -> list[dict]:
    j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/exRight/TWT49U",
                {"response": "json", "startDate": f"{start:%Y%m%d}", "endDate": f"{end:%Y%m%d}"})
    if j.get("stat") != "OK":
        return []
    f = j["fields"]
    out = []
    for r in j.get("data") or []:
        c = str(r[f.index("股票代號")]).strip()
        if not MK.is_stock(c):
            continue
        d = MK.roc(r[f.index("資料日期")])
        typ = str(r[f.index("權/息")]).strip()
        before, ref = MK.num(r[f.index("除權息前收盤價")]), MK.num(r[f.index("除權息參考價")])
        cash = stock = sub = sub_px = 0.0
        if typ == "息":
            cash = round((before or 0) - (ref or 0), 4)
        elif "權" in typ:
            x = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/exRight/TWT49UDetail",
                        {"STK_NO": c, "T1": d.replace("-", ""), "response": "json"})
            if x.get("stat", "").lower() == "ok" and x.get("data"):
                ff = [s.strip() for s in x["fields"]]
                row = x["data"][0]
                g = lambda key: row[next(i for i, s in enumerate(ff) if key in s)]  # noqa: E731
                cash = _n(g("現金股利"))
                stock = _n(g("每千股無償配股")) / 1000
                sub = _n(g("每千股認購")) / 1000
                sub_px = _n(g("每股認購金額"))
            elif typ == "權息":
                print(f"  {d} {c} 權息明細查不到，現金股利當 0")
        out.append({"date": d, "code": c, "type": typ, "before": before, "ref": ref, "cash": cash,
                    "stock": round(stock, 8), "sub": round(sub, 8), "sub_px": sub_px})
    return out


def tpex(start: date, end: date) -> list[dict]:
    j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ",
                {"startDate": f"{start:%Y/%m/%d}", "endDate": f"{end:%Y/%m/%d}", "response": "json"})
    t = (j.get("tables") or [{}])[0]
    if not t.get("data"):
        return []
    f = ["".join(str(x).split()) for x in t["fields"]]
    k = lambda key: next(i for i, x in enumerate(f) if x.startswith(key))  # noqa: E731
    out = []
    for r in t["data"]:
        c = str(r[f.index("代號")]).strip()
        if not MK.is_stock(c):
            continue
        typ = str(r[k("權/息")]).replace("除", "").strip()
        out.append({"date": MK.roc(r[k("除權息日期")]), "code": c, "type": typ,
                    "before": MK.num(r[k("除權息前收盤價")]), "ref": MK.num(r[k("除權息參考價")]),
                    "cash": MK.num(r[k("現金股利")]) or 0.0,
                    "stock": round((MK.num(r[k("每仟股無償配股")]) or 0) / 1000, 8),
                    "sub": round((MK.num(r[k("按持股比例仟股認購")]) or 0) / 1000, 8),
                    "sub_px": MK.num(r[k("現金增資認購價")]) or 0.0})
    return out


def fetch(start: date, end: date) -> list[dict]:
    rows = twse(start, end) + tpex(start, end)
    for r in rows:
        r["ref_px"] = ref_px(r["before"], r["ref"], r["cash"], r["stock"], r["sub"], r["sub_px"])
    return rows


def load() -> dict[tuple[str, str], dict]:
    if not OUT.exists():
        return {}
    return {(r["date"], r["code"]): r for r in csv.DictReader(open(OUT, encoding="utf-8"))}


def save(book: dict):
    with open(OUT, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for k in sorted(book):
            w.writerow({c: book[k].get(c, "") for c in COLS})


def merge(rows: list[dict]) -> int:
    book = load()
    n = 0
    for r in rows:
        key = (r["date"], r["code"])
        if key not in book:
            n += 1
        book[key] = r
    save(book)
    return n


def daily():
    today = datetime.now(MK.TPE).date()
    rows = fetch(today - timedelta(days=40), today + timedelta(days=10))
    print(f"除權息明細：最近 40 天 {len(rows)} 筆，新增 {merge(rows)} 筆")


def backfill(minutes: float):
    t0 = time.time()
    done = set(json.loads(DONE.read_text())) if DONE.exists() else set()
    this = datetime.now(MK.TPE).year
    for y in range(this, FIRST_YEAR - 1, -1):  # 今年也補一次（之後靠 daily 的最近 40 天）
        if str(y) in done:
            continue
        if time.time() - t0 > minutes * 60:
            break
        rows = []
        for q in range(4):  # 一季一季抓（證交所一次期間不要太長）
            s = date(y, q * 3 + 1, 1)
            e = (date(y, q * 3 + 4, 1) if q < 3 else date(y + 1, 1, 1)) - timedelta(days=1)
            rows += fetch(s, e)
        n = merge(rows)
        done.add(str(y))
        DONE.write_text(json.dumps(sorted(done)))
        print(f"  {y}：{len(rows)} 筆（新增 {n}），權息查明細 {sum(1 for r in rows if r['type'] == '權息')} 筆")
    left = [y for y in range(FIRST_YEAR, this + 1) if str(y) not in done]
    print(f"除權息明細回補：尚缺 {len(left)} 年")


def test(ym: str):
    y, m = map(int, ym.split("-"))
    s = date(y, m, 1)
    e = (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
    rows = fetch(s, e)
    for r in rows:
        if r["type"] != "息" or r["code"] in ("2330", "2881", "2412"):
            print(r)
    print(len(rows), "筆")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if cmd == "daily":
        daily()
    elif cmd == "backfill":
        backfill(float(sys.argv[2]) if len(sys.argv) > 2 else 40)
    elif cmd == "test":
        test(sys.argv[2])
