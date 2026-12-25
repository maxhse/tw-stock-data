"""每日產出「處置」頁的資料（latest.json），並把預測記下來供之後對答案。

  python publish/attention/build.py data --out <輸出>/attention.json [--asof 2026-12-09] [--log <輸出>/attention_history.csv]

  --asof：假裝今天是那一天（只用那天以前的資料），跟別的網站比對、補歷史預測用。
官方當天的注意公告還沒出來時，今天的款次先用自己算的（est=true），公告出來後下次執行自動換成官方的。
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(1, str(Path(__file__).parent.parent))
import backtest as BT  # noqa: E402
import rules as RU  # noqa: E402
from common import save  # noqa: E402
from state import Book  # noqa: E402

TPE = timezone(timedelta(hours=8))


def tick(p: float) -> float:
    return 0.01 if p < 10 else 0.05 if p < 50 else 0.1 if p < 100 else 0.5 if p < 500 else 1 if p < 1000 else 5


def snap(p: float, up: bool) -> float:
    t = tick(p)
    return round((math.ceil if up else math.floor)(round(p / t, 6)) * t, 2)


def triggers(M, c: str, new: bool = True) -> list[dict]:
    """下一個營業日收盤到哪裡（配合多少量）會被列入注意。只算計入處置的款次。
    與大盤、同類股的差距：假設明天大盤和類股平盤。
    量比、週轉率與全體平均的差距：假設明天的全體平均跟今天一樣（比用近 5 日、20 日平均準）。
    new：下一個營業日已是 115/12/18 新制（第一款 35%、差幅 30、沒有價差那條；上櫃其他款與上市相同）。"""
    k = M.calc
    r = k.RN if new else k.R
    close = M.close[c].iloc[-1]
    ret = k.ret[c][~M.halt[c]]
    if len(ret) < 6 or ret.iloc[-5:].isna().any() or not close:
        return []
    s5 = ret.iloc[-5:].sum()
    r5 = k.ret.iloc[-5:].sum()                                  # 明天平盤時的大盤、類股 6 日平均 ≈ 最近 5 日合計
    cap = k.cap.iloc[-1]
    av = r5.mean() if M.name == "twse" else (r5.mean() + (r5 * cap).sum() / cap[r5.notna()].sum()) / 2
    X = k.new if new else k.old
    avi = r5[k.ind == k.ind.get(c)].mean() if bool(X.useind[c].iloc[-1]) else None
    small = bool(X.small[c].iloc[-1])
    start = k.add[c][~M.halt[c]].iloc[-5] - k.gain[c].iloc[-1]    # 明天往前第 6 個營業日的價格（換算成除權息後）
    lim = {1: snap(close * 1.1, False), -1: snap(close * 0.9, True)}
    out = []

    def gap_x(s, gp=20):
        g = [] if small else [av + s * gp] + ([avi + s * gp] if avi is not None else [])
        return max([s * (x - s5) for x in g], default=-99)         # 往 s 方向至少要動多少 %

    def price(s, th, gp=20):
        """累積漲跌幅超過 th、差幅達 gp 需要的收盤價（每日漲跌幅捨去到 0.01%，所以要多 0.01）"""
        x = max(th - s * s5 + 0.01, gap_x(s, gp))
        return snap(close * (1 + s * x / 100), s > 0), x

    sh = k.M.shares[c].iloc[-1]
    v = k.lots[c][~M.halt[c]].iloc[-59:].fillna(0)
    lots = {}                                                     # 款次 → 需要的張數
    if sh == sh:
        need = sh * r["c4_to"] / 1e5
        lots[4] = max(math.ceil(need) if r["c4_to_ge"] else math.floor(need) + 1, math.ceil(sh * (M.av_to + r["c4_togap"]) / 1e5))
    if len(v) >= 20:
        x = max(r["c3_x"], M.av_x + r["c3_xgap"])                  # 量要到 60 日均量（含明天）的幾倍
        lots[3] = max(math.ceil(x * v.sum() / (len(v) + 1 - x)), r["c3_lots"], math.ceil(sh * r["c3_to"] / 1e5) if sh == sh else 0)
    kv = min(lots, key=lots.get) if lots else 0
    for s in (1, -1):
        if new:
            p, _ = price(s, r["c1n"], r["c1n_gap"])
        else:
            p1, _ = price(s, r["c1a"])
            pb, _ = price(s, r["c1b"])
            pb = max(pb, snap(start + r["c1_px"], True)) if s > 0 else min(pb, snap(start - r["c1_px"], False))
            p = min(p1, pb) if s > 0 else max(p1, pb)
        ok = (p <= lim[1]) if s > 0 else (p >= lim[-1])
        if ok and p >= r["c1_min_close"]:
            p = max(p, lim[-1]) if s > 0 else min(p, lim[1])       # 低於跌停價也會達標 → 明天怎麼收都會列入
            out.append({"k": 1, "dir": s, "px": p, "pct": round((p / close - 1) * 100, 2)})
        p4, _ = price(s, r["c4"])
        ok4 = (p4 <= lim[1]) if s > 0 else (p4 >= lim[-1])
        if ok4 and lots:
            p4 = max(p4, lim[-1]) if s > 0 else min(p4, lim[1])
            if not (ok and (p4 >= p if s > 0 else p4 <= p)):
                out.append({"k": kv, "dir": s, "px": p4, "pct": round((p4 / close - 1) * 100, 2), "lots": int(lots[kv])})
    # 第二款（漲幅）
    cl = M.close[c][~M.halt[c]]
    g = k.gain[c][~M.halt[c]]
    had1 = bool(M.had1[c].iloc[-1])
    best = None
    for n, (th, gp) in r["c2"].items():
        if len(cl) < n:
            continue
        if r["c2_low"] and close < 5:
            th = r["c2_low"][n]
        f = cl.iloc[-(n - 1)]
        avn = M.span_av[n]
        if not (f == f and avn == avn):
            continue
        p = f * (1 + max(th + 0.01, (avn + gp) if not small else 0) / 100) - (g.iloc[-1] - g.iloc[-(n - 1)])
        p = snap(max(p, close + tick(close)), True)
        if had1:
            p = max(p, price(1, r["c2_ex1"][0])[0])
        if p <= lim[1] and (best is None or p < best[0]):
            best = (p, n)
    if best:
        up1 = [t["px"] for t in out if t["k"] == 1 and t["dir"] == 1]
        if not up1 or best[0] < up1[0]:
            out.append({"k": 2, "dir": 1, "px": best[0], "pct": round((best[0] / close - 1) * 100, 2), "n": best[1]})
    # 第六款：本益比、淨值比已達標，只差量
    if bool(k.pb_base[c].iloc[-1]) and sh == sh:
        need = max(math.ceil(sh * r["c6_to"] / 100 / 1000), r["c6_lots"])
        sure = bool(M.pb[c].iloc[-1] >= r["c6_ind"] * k.ipb[c].iloc[-1])
        out.append({"k": 6, "dir": 0, "lots": int(need), "sure": sure})
    return out


def hit_rates(bk: Book, start: str) -> dict:
    """歷史上「最快 1／2 個營業日後」的股票，後來真的被公告處置的比例"""
    H: dict[str, list[int]] = {}
    for c, mk in bk.marks.items():
        for j in {j + x for j in mk for x in range(9)}:
            if j >= len(bk.days) - 2 or bk.days[j] < start or bk.disposal_on(c, j):
                continue
            w = bk.window(c, j)
            k = RU.days_to(w, 2)
            if not k:
                continue
            p = RU.progress(w)
            key = ("1a" if p["s1"] == 2 else "1b") if k == 1 else ("2a" if p["s1"] == 1 else "2b")
            hit = any(bk.disposal_on(c, j + x) for x in range(1, k + 1))
            h = H.setdefault(key, [0, 0])
            h[0] += bool(hit); h[1] += 1
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--out", required=True)
    ap.add_argument("--asof", default="")
    ap.add_argument("--log", default="")
    a = ap.parse_args()
    bk = Book(Path(a.root), start="2023-10-01", calc_from="2026-01-02", asof=a.asof)
    i = len(bk.days) - 1
    today = bk.days[i]
    for M in bk.ms.values():
        M.av_x = float((M.calc.lots / M.calc.v60).iloc[-1].mean())    # 今天全體平均的量比（當日量 ÷ 60 日均量）、週轉率
        M.av_to = float(M.calc.to.iloc[-1].mean())
        M.span_av = {}
        for n in M.calc.R["c2"]:
            M.span_av[n] = float(M.calc._avg(M.calc.span(n))[0].iloc[-1])
    est = {m: not bk.on(m, i) for m in bk.ms}                      # 官方今天還沒公告 → 用自己算的
    codes = {c for c, mk in bk.marks.items() if any(j > i - 31 for j in mk)}
    for m in bk.ms:
        if est[m]:
            codes |= {c for c, s in bk.mine[m].get(i, {}).items() if s & RU.COUNT}
    risk, new = [], []
    for c in sorted(codes):
        m = bk.market.get(c) or next((x for x, M in bk.ms.items() if c in M.close.columns), None)
        M = bk.ms.get(m)
        if M is None or c not in M.close.columns or M.raw_close[c].iloc[-5:].isna().all():
            continue                                               # 已下市、長期停牌
        td = {x for x in bk.mine[m].get(i, {}).get(c, set()) if x > 0} if est[m] else None
        w = bk.window(c, i, td)
        px, ref = float(M.close[c].iloc[-1]), float(M.ref[c].iloc[-1])
        cur = next((r for r in reversed(bk.disp.get(c, [])) if r["start"] <= today <= bk.real_end(r)), None)
        row = {"c": c, "n": M.names.get(c, bk.name.get(c, c)), "m": m, "px": px, "chg": round((px / ref - 1) * 100, 2) if ref else None,
               "lots": int((M.vol[c].iloc[-1] or 0) / 1000) if M.vol[c].iloc[-1] == M.vol[c].iloc[-1] else 0,
               "marks": [[bk.days[j], sorted(s)] for j, s in sorted(bk.marks.get(c, {}).items()) if j > i - 30]
               + ([[today, sorted(td)]] if td else []),
               "cnt": RU.progress(w), "est": bool(est[m] and td)}
        if cur:
            row["now"] = {"end": bk.real_end(cur)}
        h = bk.disposal_on(c, i, td)
        if h:
            new.append(row | {"std": h["std"], "days": h["days"], "nth": h["nth"], "start": bk.after(i, 1), "end": h["end"],
                              "official": any(r["announced"] == today for r in bk.disp.get(c, []))})
            continue
        k = RU.days_to(w, 2)
        if not k:
            continue
        w2 = w + [{1}] * k
        std = RU.hits(w2)
        risk.append(row | {"need": k, "ann": bk.after(i, k), "start": bk.after(i, k + 1), "std": std, "days": RU.length(std, w2),
                           "nth": 2 if any(r["announced"] >= bk.days[max(0, i + k - 29)] for r in bk.disp.get(c, [])) else 1,
                           "any": bool(RU.hits(w + [{4}] * k)),
                           "trig": triggers(M, c, bk.after(i, 1) >= RU.NEW2) + ([{"k": 8, "dir": 1}] if any(8 in s for s in w[-6:]) else [])})
    risk.sort(key=lambda r: (r["need"], -max([0] + [10 - abs(t.get("pct", 10)) for t in r["trig"] if t["k"] == 1]), r["c"]))
    act, out5 = [], []
    for c, ds in bk.disp.items():
        for r in ds[-1:]:
            e = bk.real_end(r)
            if e < bk.days[max(0, i - 5)]:
                continue
            M = bk.ms[r["market"]]
            if c not in M.close.columns or r["announced"] > today:
                continue
            px, ref = float(M.close[c].iloc[-1]), float(M.ref[c].iloc[-1])
            x = {"c": c, "n": r["name"], "m": r["market"], "px": px, "chg": round((px / ref - 1) * 100, 2), "start": r["start"], "end": e,
                 "days": int(r["days"] or 0), "nth": int(r["nth"]), "min": int(r["match_min"] or 0), "cond": r["condition"],
                 "ann": r["announced"], "back": bk.next_after(e)}
            j0 = bk.ix.get(r["announced"], i)
            base = M.close[c].get(r["announced"])
            x["since"] = round((px / base - 1) * 100, 1) if base == base and base else None
            x["day"] = i - j0
            (act if e > today or r["start"] > today or e == today else out5).append(x)
    act.sort(key=lambda r: (r["end"], r["c"]))
    out5.sort(key=lambda r: (r["end"], r["c"]), reverse=True)
    stats = {}
    if not a.asof:
        st = BT.NEW
        stats = {"since": st, "a": BT.level_a(bk, st, False), "a2": BT.level_a(bk, bk.first_ok, False) | {"since": bk.first_ok},
                 "c": BT.level_c(bk, st, False), "rate": hit_rates(bk, bk.first_ok)}
    res = {"asof": today, "next": bk.after(i, 1), "generated": f"{datetime.now(TPE):%Y-%m-%d %H:%M}", "est": [m for m in est if est[m]],
           "new": new, "risk": risk, "active": act, "exited": out5, "stats": stats}

    def clean(o):
        if isinstance(o, dict):
            return {k: clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        if isinstance(o, (np.floating, float)):
            return None if o != o else float(o)
        if isinstance(o, np.integer):
            return int(o)
        return o
    save(a.out, clean(res), "generated")
    print(f"{today}：今天公告處置 {[(r['c'], r['n']) for r in new]}")
    for k in (1, 2):
        print(f"  最快 {k} 天：", [(r["c"], r["n"], "/".join(r["std"]), f"第{r['nth']}次") for r in risk if r["need"] == k])
    print(f"  處置中 {len(act)}、剛出關 {len(out5)}；自己算（官方未公告）：{res['est'] or '無'}")
    if a.log and not res["est"]:                                   # 官方公告齊了才記，之後對答案用
        lp = Path(a.log)
        old = [r for r in csv.DictReader(open(lp, encoding="utf-8"))] if lp.exists() else []
        cols = ["asof", "code", "name", "need", "announce", "start", "std", "nth", "days"]
        old = [r for r in old if r["asof"] != today] + [dict(zip(cols, map(str, (today, r["c"], r["n"], r["need"], r["ann"], r["start"], "/".join(r["std"]), r["nth"], r["days"])))) for r in risk]
        old.sort(key=lambda r: r["asof"])
        lp.parent.mkdir(parents=True, exist_ok=True)
        with open(lp, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, cols, lineterminator="\n"); w.writeheader(); w.writerows(old)


if __name__ == "__main__":
    main()
