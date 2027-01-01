"""集保大戶大增名單 → docs/chip/data/tdcc_up.json（網站「大戶持股」的兩個分頁，參考資料，不影響水位）。

全部上市櫃股票，每週找出 400／600／800／1,000 張以上任一級距：
  當週大增：持股比例比前一週多 4 個百分點以上
  連三週大增：連續三週每週都增加，三週合計多 5 個百分點以上
並附上同一段期間的漲跌幅（收盤到收盤，還原除權息、減資、變更面額）、類股整體漲跌、加權和櫃買漲跌。
門檻改這裡就好，網站讀 min1、min3。
"""
from __future__ import annotations
import csv, gzip, json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DIR = DATA / "market" / "tdcc"
OUT = ROOT / "docs" / "chip" / "data" / "tdcc_up.json"
FULL_FROM = "20261120"      # 這一週起才有全部股票，要和 engine/tdcc.py 一致
TIERS = ["p400", "p600", "p800", "p1000"]
MIN1, MIN3 = 4.0, 5.0
SHX = 4.0                   # 股數變動到這個 % 就可能光靠增資、減資、分割讓比例跳 4 個百分點：網站標出來、不算進平均
WEEK = 6                    # 相鄰兩份集保資料最多隔幾個交易日（2025-11 起一年平常 3～5，漏一週至少 7）
KEEP = 26                   # 網站可以往回選幾週


def rows(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def iso(w: str) -> str:
    return f"{w[:4]}-{w[4:6]}-{w[6:]}"


class Price:
    """每檔收盤價與還原：某天的參考價和前一次收盤不同（除權息、減資、變更面額），報酬要乘上 前收÷參考價。"""
    def __init__(self, start: str):
        files = [f for f in sorted((DATA / "ohlcv").glob("*/*.json.gz")) if f.name[:10] >= start]
        self.dates = [f.name[:10] for f in files]
        self.close: dict[str, list[tuple[str, float]]] = defaultdict(list)
        for f in files:
            with gzip.open(f) as g:
                d = json.load(g)
            for mk in ("twse", "tpex"):
                for c, v in (d.get(mk) or {}).items():
                    if v[3]:
                        self.close[c].append((f.name[:10], v[3]))
        self.ref: dict[str, dict[str, float]] = defaultdict(dict)
        m = DATA / "market"
        for p in (m / "exright_hist.csv", m / "exright.csv", m / "exdiv.csv", DATA / "ohlcv" / "ref.csv"):   # 後面的優先
            for r in rows(p):
                if r["date"] > start and r.get("ref"):
                    self.ref[r["code"]][r["date"]] = float(r["ref"])

    def chg(self, code: str, a: str, b: str) -> float | None:
        """a 日收盤到 b 日收盤的漲跌幅 %（當天沒成交就用之前最近一次收盤）。"""
        s = self.close.get(code)
        if not s:
            return None
        ds = [x[0] for x in s]
        i, j = bisect_right(ds, a) - 1, bisect_right(ds, b) - 1
        if i < 0 or i == j:          # 整段都沒成交（停牌換股票、冷門股）：沒有漲跌可算，不要寫成 0%
            return None
        k = s[j][1] / s[i][1]
        for d, ref in self.ref.get(code, {}).items():
            t = bisect_left(ds, d)              # 參考價用在那天或之後第一個有成交的日子（颱風停市、恢復買賣當天沒成交）
            if i < t <= j and ref > 0:
                k *= s[t - 1][1] / ref
        return round((k - 1) * 100, 2)


def index_close() -> dict[str, dict[str, float]]:
    tw = {r["date"]: float(r["close"]) for r in rows(DATA / "public" / "twii.csv") if r.get("close")}
    tp = {r["date"]: float(r["close"]) for r in rows(DATA / "market" / "tpex_ohlc.csv") if r.get("close")}
    return {"twse": tw, "tpex": tp}


def span(m: dict[str, float], a: str, b: str) -> float | None:
    x, y = (max((d for d in m if d <= z), default=None) for z in (a, b))
    return round((m[y] / m[x] - 1) * 100, 2) if x and y and y > a else None


def num(r: dict | None, k: str) -> float | None:
    return float(r[k]) if r and r.get(k) not in (None, "") else None


def main():
    weeks = sorted(p.stem for p in DIR.glob("*.csv") if p.stem >= FULL_FROM)[-(KEEP + 3):]
    if len(weeks) < 2:
        print("tdcc_up：整週資料不到兩週"); return
    W = {w: {r["code"]: r for r in rows(DIR / f"{w}.csv")} for w in weeks}
    names = json.loads((DATA / "market" / "names.json").read_text(encoding="utf-8"))
    ind = {r["代號"]: r["產業"] for r in rows(DATA / "industry" / "official.csv")}
    px, idx = Price((datetime.strptime(weeks[0], "%Y%m%d") - timedelta(days=20)).strftime("%Y-%m-%d")), index_close()

    out = []
    for n in range(1, len(weeks)):
        w, a1, a3 = weeks[n], weeks[n - 1], weeks[n - 3] if n >= 3 else None
        # 抓漏一週時兩份資料之間會超過 WEEK 個交易日，不能當成一週；用交易日算，春節那種整週休市的才不會被誤判
        one = [sum(iso(x) < d <= iso(y) for d in px.dates) <= WEEK for x, y in zip(weeks[max(0, n - 3):n], weeks[max(0, n - 3) + 1:n + 1])]
        ok1, ok3 = one[-1], len(one) == 3 and all(one)
        now, r1, r3, grp = W[w], {}, {}, defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
        for c in names:
            if c not in now:
                continue
            r1[c] = px.chg(c, iso(a1), iso(w))
            r3[c] = px.chg(c, iso(a3), iso(w)) if a3 else None
            for k, (a, r) in enumerate(((a1, r1[c]), (a3, r3[c]))):      # 類股整體：期初市值加權
                sh = num(W[a].get(c), "shares") if a else None
                s = [v for d, v in px.close.get(c, []) if d <= iso(a)] if a else []
                if sh and s and r is not None and c in ind:
                    grp[ind[c]][k * 2] += sh * s[-1]; grp[ind[c]][k * 2 + 1] += sh * s[-1] * r
        lst = []
        for c, nm in names.items():
            if c not in now:
                continue
            path = [W[x].get(c) for x in weeks[max(0, n - 3):n + 1]]
            d1, d3, hit1, hit3 = [], [], False, False
            for t in TIERS:
                v = [num(r, t) for r in path]
                x = round(v[-1] - v[-2], 2) if None not in v[-2:] else None
                y = round(v[-1] - v[0], 2) if len(v) == 4 and None not in v else None
                run = y is not None and v[0] < v[1] < v[2] < v[3]        # 三週每週都增加
                d1.append(x); d3.append([y, run] if y is not None else None)
                hit1 |= ok1 and x is not None and x >= MIN1
                hit3 |= ok3 and run and y >= MIN3
            if not (hit1 or hit3):
                continue
            sh = [num(r, "shares") for r in path]
            last = [v for d, v in px.close.get(c, []) if d <= iso(w)]
            schg = lambda a: round((sh[-1] / a - 1) * 100, 1) if a else None      # noqa: E731
            lst.append({"code": c, "name": nm[0], "mkt": nm[1], "ind": ind.get(c, "未分類"),
                        "cap": round(sh[-1] * last[-1] / 1e8, 1) if last else None,
                        "v": [num(now[c], t) for t in TIERS], "d1": d1, "d3": d3, "h1": hit1, "h3": hit3,
                        "r1": r1[c], "r3": r3[c], "sh1": schg(sh[-2]), "sh3": schg(sh[0]) if len(sh) == 4 else None})
        out.append({"w": w, "w1": a1, "w3": a3, "ok1": ok1, "ok3": ok3,
                    "twse": [span(idx["twse"], iso(a1), iso(w)), span(idx["twse"], iso(a3), iso(w)) if a3 else None],
                    "tpex": [span(idx["tpex"], iso(a1), iso(w)), span(idx["tpex"], iso(a3), iso(w)) if a3 else None],
                    "n": sum(c in now for c in names),
                    "tiers": [sum(num(now.get(c), t) is not None and num(W[a1].get(c), t) is not None for c in names) for t in TIERS],
                    "ind": {g: [round(x[1] / x[0], 2) if x[0] else None, round(x[3] / x[2], 2) if x[2] else None]
                            for g, x in sorted(grp.items()) if any(r["ind"] == g for r in lst)},
                    "rows": lst})
    tz = timezone(timedelta(hours=8))
    OUT.write_text(json.dumps({"built_at": datetime.now(tz).strftime("%Y-%m-%d %H:%M"), "min1": MIN1, "min3": MIN3, "shx": SHX,
                               "weeks": out[-KEEP:]}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    L = out[-1]
    print(f"tdcc_up.json：{len(out)} 週；{L['w']} 當週大增 {sum(r['h1'] for r in L['rows'])} 檔、連三週大增 {sum(r['h3'] for r in L['rows'])} 檔，"
          f"有資料的股票數 {dict(zip(TIERS, L['tiers']))}")


if __name__ == "__main__":
    main()
