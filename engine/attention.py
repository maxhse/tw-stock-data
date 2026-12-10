"""注意股、處置股官方公告，以及計算注意標準要用的個股資料（當沖量、本益比、淨值比、融資融券）。

tw-terminal 的「處置股預測」用；水位模型不讀。只存公開資料，不放計算規則。

來源：
  注意公告：證交所 announcement/notice、櫃買 bulletin/attention（可查一段期間）
  處置公告：證交所 announcement/punish、櫃買 bulletin/disposal（可查一段期間）
  當沖量：證交所 dayTrading/TWTB4U、櫃買 intraday/stat
  本益比、股價淨值比：證交所 BWIBBU_d、櫃買 peQryDate
  融資融券餘額與限額：證交所 MI_MARGN、櫃買 margin/balance

輸出：
  data/attention/notice/<年>.csv     date,market,code,name,clauses,text,close,pe
      clauses＝款次，用 / 分隔（例 1/4）；14＝其他（原文沒有寫款次）
  data/attention/disposal/<年>.csv   announced,market,code,name,start,end,days,match_min,nth,condition
      days＝公告的營業日數；match_min＝約每幾分鐘撮合；nth＝1 第一次、2 第二次以上
  data/attention/day/<年>/<日期>.json.gz
      {"date","has":[已抓到的部分],"twse":{代號:[當沖股數,本益比,淨值比,融資餘額,融資限額,融券餘額,融券限額]},"tpex":{...}}
      本益比 null＝負值或無（交易所顯示 - 或 N/A）；餘額、限額單位張
  data/attention/holidays.csv        date,name  證交所公告的休市日
  只收普通股、特別股、ETF、DR（代號規則與 ohlcv.py 相同）；不含權證、可轉債。

用法：
  python engine/attention.py daily                        公告重抓最近 45 天；個股資料補最近 10 天缺的
  python engine/attention.py lists 2014-01-01             公告由新到舊回補到指定日
  python engine/attention.py days 2026-07-01 60           個股資料由新到舊補到指定日，最多跑 60 分鐘
"""
from __future__ import annotations

import csv
import gzip
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402  共用：請求節流、封鎖偵測、數字解析、交易日曆
from ohlcv import CODE_OK, norm  # noqa: E402

OUT = MK.ROOT / "data" / "attention"
TW, TP = "https://www.twse.com.tw/rwd/zh/", "https://www.tpex.org.tw/www/zh-tw/"
N_COLS = ["date", "market", "code", "name", "clauses", "text", "close", "pe"]
D_COLS = ["announced", "market", "code", "name", "start", "end", "days", "match_min", "nth", "condition"]
CN = {c: i + 1 for i, c in enumerate("一二三四五六七八九十")} | {"十一": 11, "十二": 12, "十三": 13, "十四": 14}
CN_MIN = {"二": 2, "五": 5, "十": 10, "二十": 20, "二十五": 25, "四十五": 45, "六十": 60, "九十": 90}
CN_DAY = {"五": 5, "七": 7, "十": 10, "十二": 12}
PARTS = ["twse_dt", "twse_pe", "twse_mg", "tpex_dt", "tpex_pe", "tpex_mg"]


def roc(s: str) -> str:
    """115.12.09、115/12/09 → 2026-12-09"""
    y, m, d = re.findall(r"\d+", s)[:3]
    return f"{int(y) + 1911}-{int(m):02d}-{int(d):02d}"


def clean(s) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(s))).strip()


def clauses(text: str) -> str:
    out = sorted({CN[x] for x in re.findall(r"第([一二三四五六七八九十]+)款", text) if x in CN})
    return "/".join(map(str, out)) or "14"


def rows(j) -> list:
    ts = j.get("tables") or [j]
    return next((t["data"] for t in ts if t.get("data")), [])


# ---------------------------------------------------------------- 公告
def notices(a: date, b: date) -> list[dict]:
    out = []
    j = MK.jget("twse", TW + "announcement/notice", {"startDate": f"{a:%Y%m%d}", "endDate": f"{b:%Y%m%d}", "response": "json"})
    for r in rows(j):
        out.append(("twse", r))
    j = MK.jget("tpex", TP + "bulletin/attention", {"startDate": f"{a:%Y/%m/%d}", "endDate": f"{b:%Y/%m/%d}", "response": "json"})
    for r in rows(j):
        out.append(("tpex", r))
    res = []
    for m, r in out:
        c = str(r[1]).strip()
        if CODE_OK.fullmatch(c):
            t = clean(r[4])
            res.append({"date": roc(r[5]), "market": m, "code": c, "name": clean(r[2]), "clauses": clauses(t), "text": t,
                        "close": MK.num(r[6]), "pe": MK.num(r[7])})
    return res


def disposals(a: date, b: date) -> list[dict]:
    res = []
    j = MK.jget("twse", TW + "announcement/punish", {"startDate": f"{a:%Y%m%d}", "endDate": f"{b:%Y%m%d}", "response": "json"})
    src = [("twse", r[1], r[2], r[3], r[5], r[6], r[7], r[8]) for r in rows(j)]
    j = MK.jget("tpex", TP + "bulletin/disposal", {"startDate": f"{a:%Y/%m/%d}", "endDate": f"{b:%Y/%m/%d}", "response": "json"})
    src += [("tpex", r[1], r[2], re.sub(r"\(\.\..*", "", str(r[3])), r[6], r[5], r[7], r[8]) for r in rows(j)]
    for m, ann, code, name, cond, period, nth, body in src:
        code, body = str(code).strip(), clean(body)
        if not CODE_OK.fullmatch(code):
            continue
        s, e = re.split(r"[～~]", str(period))[:2]
        g = re.search(r"﹝([一二三四五六七八九十]+)個營業日", body)
        h = re.search(r"起(\d+)個營業日", body)
        days = CN_DAY.get(g[1]) if g else int(h[1]) if h else None
        g = re.search(r"約每([一二三四五六七八九十]+|\d+)分鐘", body)
        mm = (int(g[1]) if g[1].isdigit() else CN_MIN.get(g[1])) if g else None
        res.append({"announced": roc(ann), "market": m, "code": code, "name": clean(name), "start": roc(s), "end": roc(e),
                    "days": days, "match_min": mm, "nth": 1 if "第一次" in str(nth) else 2, "condition": clean(cond)})
    return res


def merge(kind: str, cols: list[str], new: list[dict], a: str, b: str):
    """注意公告：把 [a, b] 這段期間換成最新抓到的（官方可能事後更正）。
    處置公告：只新增或覆蓋、不刪除——官方查詢是用「處置期間」篩選，不是公告日，
    所以查詢區間尾端當天公告、隔天才開始的處置不會出現，刪掉就會漏。"""
    key = cols[0]
    have: dict[tuple, dict] = {}
    for p in sorted((OUT / kind).glob("*.csv")):
        for r in csv.DictReader(open(p, encoding="utf-8")):
            have[(r[key], r["market"], r["code"])] = r
    got = {m for m in ("twse", "tpex") if kind == "notice" and any(r["market"] == m for r in new)}
    for k in [k for k in have if a <= k[0] <= b and k[1] in got]:
        del have[k]
    for r in new:
        k = (r[key], r["market"], r["code"])
        r = {c: "" if r[c] is None else str(r[c]) for c in cols}
        if kind == "notice" and k in have and have[k]["text"] != r["text"] and a <= k[0] <= b:
            # 同一天同一檔拆成兩列公告：合併款次與文字
            r["text"] = have[k]["text"] + " " + r["text"]
            r["clauses"] = clauses(r["text"])
        have[k] = r
    by: dict[str, list] = {}
    for k in sorted(have):
        by.setdefault(k[0][:4], []).append(have[k])
    (OUT / kind).mkdir(parents=True, exist_ok=True)
    for y, rs in by.items():
        with open(OUT / kind / f"{y}.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rs)


def lists(a: date, b: date):
    n, d = notices(a, b), disposals(a, b + timedelta(days=15))   # 多查 15 天：當天公告的處置，期間從隔天起
    merge("notice", N_COLS, n, f"{a}", f"{b}")
    merge("disposal", D_COLS, d, f"{a}", f"{b}")
    last = max((r["date"] for r in n), default="—")
    print(f"{a}～{b}：注意 {len(n)} 筆（最新 {last}）、處置 {len(d)} 筆", flush=True)


# ---------------------------------------------------------------- 個股資料（每天一檔）
def _tab(j, must: str):
    for t in j.get("tables") or [j]:
        f = [norm(x) for x in t.get("fields") or []]
        if any(must in x for x in f) and t.get("data"):
            return f, t["data"]
    return None


def part(name: str, d: date) -> dict | None:
    """回傳 {代號: {欄位序: 值}}；還沒公布 → None"""
    q1, q2 = {"date": f"{d:%Y%m%d}", "response": "json"}, {"date": f"{d:%Y/%m/%d}", "response": "json"}
    if name.endswith("_dt"):
        j = (MK.jget("twse", TW + "dayTrading/TWTB4U", q1 | {"selectType": "All"}) if name[:4] == "twse"
             else MK.jget("tpex", TP + "intraday/stat", q2 | {"type": "Daily"}))
        t = _tab(j, "證券代號")
        idx = {0: lambda f: f.index("當日沖銷交易成交股數")}
    elif name.endswith("_pe"):
        j = (MK.jget("twse", TW + "afterTrading/BWIBBU_d", q1 | {"selectType": "ALL"}) if name[:4] == "twse"
             else MK.jget("tpex", TP + "afterTrading/peQryDate", q2))
        t = _tab(j, "股價淨值比")
        idx = {1: lambda f: f.index("本益比"), 2: lambda f: f.index("股價淨值比")}
    elif name == "twse_mg":
        t = _tab(MK.jget("twse", TW + "marginTrading/MI_MARGN", q1 | {"selectType": "ALL"}), "次一營業日限額")
        nth = lambda k, i: lambda f: [x for x, v in enumerate(f) if v == k][i]  # noqa: E731
        idx = {3: nth("今日餘額", 0), 4: nth("次一營業日限額", 0), 5: nth("今日餘額", 1), 6: nth("次一營業日限額", 1)}
    else:
        t = _tab(MK.jget("tpex", TP + "margin/balance", q2), "資限額")
        idx = {3: lambda f: f.index("資餘額"), 4: lambda f: f.index("資限額"),
               5: lambda f: f.index("券餘額"), 6: lambda f: f.index("券限額")}
    if t is None:
        return None
    f, data = t
    cols = {k: g(f) for k, g in idx.items()}
    out = {}
    for r in data:
        c = str(r[0]).strip()
        if CODE_OK.fullmatch(c):
            v = {k: MK.num(r[i]) for k, i in cols.items()}
            out[c] = {k: int(x) if x is not None and k not in (1, 2) else x for k, x in v.items()}
    return out


def dpath(ds: str) -> Path:
    return OUT / "day" / ds[:4] / f"{ds}.json.gz"


def day(d: date) -> bool:
    """補這一天還缺的部分；有新增就存檔。回傳是否已齊全。"""
    ds, p = f"{d:%Y-%m-%d}", dpath(f"{d:%Y-%m-%d}")
    rec = json.load(gzip.open(p, "rt", encoding="utf-8")) if p.exists() else {"date": ds, "has": [], "twse": {}, "tpex": {}}
    changed = False
    for name in PARTS:
        if name in rec["has"]:
            continue
        got = part(name, d)
        if not got:
            continue
        book = rec[name[:4]]
        for c, v in got.items():
            row = book.setdefault(c, [None] * 7)
            for k, x in v.items():
                row[k] = x
        rec["has"].append(name)
        changed = True
    if changed:
        p.parent.mkdir(parents=True, exist_ok=True)
        rec["has"].sort()
        with gzip.open(p, "wt", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        print(ds, "個股資料：", " ".join(rec["has"]), flush=True)
    return len(rec["has"]) == len(PARTS)


def days(a: str, minutes: float):
    t0 = time.time()
    today = datetime.now(MK.TPE).date()
    for d in reversed([x for x in MK.trading_days(a) if x <= today]):
        if time.time() - t0 > minutes * 60:
            print("時間到，停在", d)
            return
        try:
            day(d)
        except MK.Blocked as e:
            print("疑似被封鎖：", e)
            return
        except Exception as e:  # noqa: BLE001
            print(d, "失敗", repr(e)[:200])


def holidays():
    """證交所公告的休市日（今年、明年）→ data/attention/holidays.csv，推算處置起訖日用"""
    today, got = datetime.now(MK.TPE).date(), {}
    p = OUT / "holidays.csv"
    if p.exists():
        got = {r["date"]: r["name"] for r in csv.DictReader(open(p, encoding="utf-8"))}
    n0 = len(got)
    for y in (today.year, today.year + 1):
        if y == today.year and any(d.startswith(str(y)) for d in got) and today.day != 1:
            continue
        j = MK.jget("twse", TW + "holidaySchedule/holidaySchedule", {"date": f"{y}0101", "queryYear": y - 1911, "response": "json"})
        for r in j.get("data") or []:
            t = " ".join(map(str, r))
            m = re.search(r"(\d{4})-(\d\d)-(\d\d)", t)
            if m and not re.search(r"開始交易|最後交易", t):
                got[m[0]] = clean(r[1] if m[0] in str(r[0]) else r[0])
    if len(got) != n0:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["date", "name"])
            w.writerows(sorted(got.items()))
    print("休市日", len(got), "筆，最晚", max(got, default="—"))


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    today = datetime.now(MK.TPE).date()
    if cmd == "daily":
        lists(today - timedelta(days=45), today)
        days(f"{today - timedelta(days=10)}", 5)
        try:
            holidays()
        except Exception as e:  # noqa: BLE001
            print("休市日抓取失敗，沿用既有", repr(e)[:200])
    elif cmd == "lists":
        stop, b = date.fromisoformat(sys.argv[2]), today
        while b >= stop:
            a = max(stop, b - timedelta(days=60))
            lists(a, b)
            b = a - timedelta(days=1)
    elif cmd == "days":
        days(sys.argv[2], float(sys.argv[3]))


if __name__ == "__main__":
    main()
