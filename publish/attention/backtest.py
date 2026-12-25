"""把自己算的結果跟官方公告逐日比對。

  python publish/attention/backtest.py data [起日，預設 2026-08-10 新制] [--days 明細天數]

三個層次：
  A. 處置規則：只用官方注意公告，推出哪天會公告處置、處置幾天、第幾次 → 對官方處置公告（2014 起都可驗）
  B. 注意標準：只用股價、量、本益比、當沖自己算款次 → 對官方注意公告
  C. 收盤後、官方還沒公告前：今天的款次用 B 自己算、以前的用官方 → 今天會不會公告處置
"""
from __future__ import annotations

import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import load as L  # noqa: E402
import rules as RU  # noqa: E402
from state import Book  # noqa: E402


NEW = "2026-08-10"      # 新制實施日


def pr(tp, fp, fn):
    return f"命中 {tp}、多報 {fp}、漏報 {fn}｜精確率 {tp / max(1, tp + fp):.1%}、抓到率 {tp / max(1, tp + fn):.1%}"


def level_a(bk: Book, start: str, verbose=True) -> dict:
    off = {(r["code"], r["announced"]): r for r in bk.disposals if r["announced"] >= start and r["announced"] <= bk.days[-1]}
    pred = {}
    for c, m in bk.marks.items():
        for j in m:
            if bk.days[j] >= start:
                h = bk.disposal_on(c, j)
                if h:
                    pred[(c, bk.days[j])] = h
    both = set(off) & set(pred)
    fp, fn = sorted(set(pred) - set(off)), sorted(set(off) - set(pred))
    nd = [k for k in both if str(pred[k]["days"]) != off[k]["days"]]
    nn = [k for k in both if str(pred[k]["nth"]) != off[k]["nth"]]
    en = [k for k in both if pred[k]["end"] and pred[k]["end"] != off[k]["end"]]
    if verbose:
        print(f"A 處置規則（{start} 起，官方 {len(off)} 件）：", pr(len(both), len(fp), len(fn)))
        print(f"  處置天數不同 {len(nd)} 件 {nd[:6]}；第幾次不同 {len(nn)} 件 {[(k, pred[k]['nth'], off[k]['nth']) for k in nn[:6]]}；結束日不同 {len(en)} 件 {[(k, pred[k]['end'], off[k]['end']) for k in en[:6]]}")
        print("  多報", fp[:15], "漏報", fn[:15])
    return dict(official=len(off), tp=len(both), fp=len(fp), fn=len(fn), days_wrong=len(nd), nth_wrong=len(nn))


def level_b(bk: Book, start: str, detail: int = 0) -> dict:
    out = {}
    for m, M in bk.ms.items():
        mine = bk.mine[m]
        days = [d for d in M.days if d >= start and {"pe", "dt"} <= M.has.get(d, set())]
        st = collections.defaultdict(lambda: [0, 0, 0])
        for d in days:
            i = bk.ix[d]
            off = {c: s for c, s in bk.on(m, i).items() if c in M.close.columns}
            mi = mine.get(i, {})
            for k in (1, 2, 3, 4, 6, 13):
                a, b = {c for c, s in mi.items() if k in s}, {c for c, s in off.items() if k in s}
                if k == 6:                       # 「可能」（要看券商集中度）的不算多報，只算有沒有抓到
                    may = {c for c, s in mi.items() if -6 in s}
                    st["6?"][0] += len(b & (a | may)); st["6?"][1] += len(may - b); st["6?"][2] += len(b - a - may)
                st[k][0] += len(a & b); st[k][1] += len(a - b); st[k][2] += len(b - a)
                if d in days[-detail:] and detail and k in (1, 2, 3, 4) and (a ^ b):
                    print("   ", m, d, RU.CN[k], "多報", sorted(a - b), "漏報", sorted(b - a))
            a, b = {c for c, s in mi.items() if s & RU.COUNT}, {c for c, s in off.items() if s & RU.COUNT}
            st["計入"][0] += len(a & b); st["計入"][1] += len(a - b); st["計入"][2] += len(b - a)
        print(f"B 注意標準 {'上市' if m == 'twse' else '上櫃'}（{days[0]}～{days[-1]}，{len(days)} 天）")
        for k, v in st.items():
            print(f"   {'第' + RU.CN[k] + '款' if isinstance(k, int) else {'6?': '第六款(含可能)', '計入': '任一計入款'}[k]}：", pr(*v))
        out[m] = {str(k): v for k, v in st.items()}
    return out


def level_c(bk: Book, start: str, verbose=True) -> dict:
    tp = fp = fn = 0
    F, G = [], []
    for m, M in bk.ms.items():
        off = {(r["code"], r["announced"]) for r in bk.disposals if r["market"] == m}
        for d in M.days:
            if d < start or not {"pe", "dt"} <= M.has.get(d, set()):
                continue
            i = bk.ix[d]
            mi = bk.mine[m].get(i, {})
            pred = {c for c, s in mi.items() if bk.disposal_on(c, i, {x for x in s if x > 0})}
            real = {c for c, dd in off if dd == d and c in M.close.columns}
            tp += len(pred & real); fp += len(pred - real); fn += len(real - pred)
            F += [(c, d) for c in pred - real]; G += [(c, d, sorted(bk.marks[c].get(i, ()))) for c in real - pred]
    if not verbose:
        return dict(tp=tp, fp=fp, fn=fn)
    print("C 收盤後就自己判斷今天誰會被公告處置：", pr(tp, fp, fn))
    print("  多報", F[-12:], "漏報", G[-12:])
    return dict(tp=tp, fp=fp, fn=fn)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    start = next((a for a in sys.argv[2:] if a[:2] == "20"), NEW)
    bk = Book(root)
    level_a(bk, bk.first_ok)
    level_a(bk, start)
    level_b(bk, start, 6)
    level_c(bk, start)
