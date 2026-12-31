"""產業指數：依產業標籤（官方產業別＋自訂產業鏈＋題材）算市值加權指數，給網站「產業」頁畫 K 線。

標籤定義（網站「產業」頁編輯，存檔就會自動重算）：data/industry/tags.json
  {"rev", "updated", "exclude": ["2330"],
   "tags": [{"id": "IC001", "name": "半導體", "parents": ["IC..."], "kind": "產業鏈|題材", "desc": ""}],
   "members": [{"code": "2383", "tag": "IC0xx", "purity": "核心|相關", "since": "", "src": "", "note": ""}]}
官方產業別：data/industry/official.csv，自動變成「官方·半導體業」（id IO24）等標籤。

指數算法（全部歷史每次重算，標籤改了下次執行就生效）：
  - 成分股：標籤本身＋所有下層標籤裡「核心」的個股；排除清單（預設台積電）不算；有起始日的從起始日開始算。
  - 權重：前一個交易日的市值（data/mcap，發行股數×收盤）。停牌期間用停牌前的市值（換股時官方股數先變、價格還沒變）。
  - 報酬：今天價格 ÷ 參考價。參考價＝前一日收盤；除權息日用「不含息參考價」（data/market/exdiv.csv
    的 ref_px：只調整配股、現增造成的股數變動，不加回現金股利）→ 這是「價格指數」，算法跟加權指數、櫃買指數一致，
    除息當天指數會跟著跌。exdiv.csv 沒有的除權息事件退回用交易所參考價（exright*.csv）。（12/9 Max 決定改不含息）
  - 指數_t ＝ 指數_{t-1} × Σ(權重 × 今天價格／參考價)。開、高、低、收各自這樣算（高低是近似：成分股不同時間到高低點）。
  - 減資、變更面額、分割恢復買賣那天：參考價用官方恢復買賣參考價（data/ohlcv/ref.csv，2026-12-31 起；之前當天報酬算 0）。
  - 單日漲跌超過漲跌幅限制（2015-06-01 前 7%、之後 10%）、不是上市前 5 天、又查不到參考價 → 當天報酬算 0。
  - 當天沒成交 → 報酬 0。
  - 基期：有市值資料的第一天（2014-01-02）＝ 100。量＝成分股成交金額合計（百萬元）。

輸出（site 分支的 ind/）：
  <id>.json      日 K {"t","o","h","l","c","v"}（t＝日期 00:00 當 UTC 的秒數）；週 K、月 K 由網頁用日 K 合併
  IB01.json      基準：全市場（官方產業別全部公司，排除清單外），算法同產業指數
  IB02.json      基準：加權指數（data/public/twii.csv；量＝證交所成交金額，百萬元）
  IB03.json      基準：櫃買指數（data/market/tpex_ohlc.csv；量＝上櫃個股成交金額合計，百萬元）
  members.json   每個標籤的成分股：[代號, 權重%, 1日%, 5日%, 20日%, 純度]（權重＝最新市值占比，只有核心）
  summary.json   每個標籤：名稱、上層、成分股數、最新收盤、1／5／20／60 日與今年漲跌、
                 rel20＝20 日漲幅 − 加權指數 20 日漲幅

用法：python publish/industry.py <repo 路徑> <輸出資料夾>
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import sys
import time
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from common import save

LIMIT_CHANGE = pd.Timestamp("2015-06-01")   # 漲跌幅 7% → 10%


# ---------------------------------------------------------------- 標籤定義
def validate(d: dict) -> list[str]:
    err, ids, names = [], set(), set()
    for t in d["tags"]:
        if t["id"] in ids:
            err.append(f"標籤 id 重複：{t['id']}")
        if t["name"] in names:
            err.append(f"標籤名稱重複：{t['name']}")
        ids.add(t["id"])
        names.add(t["name"])
    par = {t["id"]: t["parents"] for t in d["tags"]}
    for t in d["tags"]:
        for p in t["parents"]:
            if p not in par:
                err.append(f"「{t['name']}」的上層 {p} 不存在")
        seen, stack = set(), list(t["parents"])
        while stack:
            x = stack.pop()
            if x == t["id"]:
                err.append(f"「{t['name']}」上層形成循環")
                break
            if x not in seen:
                seen.add(x)
                stack += par.get(x, [])
    for m in d["members"]:
        if m["tag"] not in par:
            err.append(f"{m['code']} 掛的標籤 {m['tag']} 不存在")
    return err


def expand(tags: list, members: list) -> dict[str, dict[str, tuple[str, str]]]:
    """每個標籤 → {代號: (純度, 起始日)}，含所有下層。同一檔多處出現：核心優先、起始日取最早。"""
    par = {t["id"]: t["parents"] for t in tags}

    def ups(i, acc):
        for p in par.get(i, []):
            if p not in acc:
                acc.add(p)
                ups(p, acc)
        return acc

    out: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)
    for m in members:
        for t in {m["tag"]} | ups(m["tag"], set()):
            old = out[t].get(m["code"])
            new = (m["purity"], m.get("since") or "")
            if old:
                pur = "核心" if "核心" in (old[0], new[0]) else "相關"
                since = min(old[1], new[1]) if old[1] and new[1] else ""
                new = (pur, since)
            out[t][m["code"]] = new
    return out


def official(root: Path):
    rows = list(csv.DictReader(open(root / "data/industry/official.csv", encoding="utf-8")))
    tags = {}
    members = []
    for r in rows:
        i = f"IO{r['產業代碼']}"
        tags[i] = {"id": i, "name": f"官方·{r['產業']}", "parents": [], "kind": "官方", "desc": "證交所／櫃買產業別"}
        members.append({"code": r["代號"], "tag": i, "purity": "核心", "since": ""})
    return list(tags.values()), members


# ---------------------------------------------------------------- 市場資料
def load_market(root: Path):
    t0 = time.time()
    files = sorted((root / "data/ohlcv").glob("*/*.json.gz"))
    dates = [f.name[:10] for f in files]
    codes: dict[str, int] = {}
    tpex_codes: set[str] = set()
    days = []
    for f in files:
        d = json.load(gzip.open(f))
        bars = {}
        for ex in ("twse", "tpex"):
            for c, v in (d.get(ex) or {}).items():
                if v[3] is not None:
                    bars[c] = v
                    codes.setdefault(c, len(codes))
                    if ex == "tpex":
                        tpex_codes.add(c)
        days.append(bars)
    T, N = len(dates), len(codes)
    O, H, L, C, V = (np.full((T, N), np.nan, np.float64) for _ in range(5))
    for t, bars in enumerate(days):
        for c, v in bars.items():
            j = codes[c]
            C[t, j] = v[3]
            O[t, j] = v[0] if v[0] is not None else v[3]
            H[t, j] = v[1] if v[1] is not None else v[3]
            L[t, j] = v[2] if v[2] is not None else v[3]
            V[t, j] = v[5] or 0
    del days
    MC = np.full((T, N), np.nan, np.float64)
    pos = {d: i for i, d in enumerate(dates)}
    nm = 0
    for f in sorted((root / "data/mcap").glob("*/*.json.gz")):
        t = pos.get(f.name[:10])
        if t is None:
            continue
        d = json.load(gzip.open(f))
        nm += 1
        for ex in ("twse", "tpex"):
            for c, v in (d.get(ex) or {}).items():
                j = codes.get(c)
                if j is not None and v[2]:
                    MC[t, j] = v[2]
    # 停牌換股（變更面額、減資）期間，官方股數已經是新的、價格還是舊的，市值會差好幾倍 → 沒成交的日子沿用最後成交日的市值
    held = pd.DataFrame(np.where(np.isnan(C), np.nan, MC)).ffill().to_numpy()
    MC = np.where(np.isnan(C) & ~np.isnan(MC) & ~np.isnan(held), held, MC)
    # 除權息日碰到颱風假休市 → 順延到下一個交易日（最後一天之後的日子維持原樣，還用不到）
    on = lambda d: dates[bisect_left(dates, d)] if d <= dates[-1] else d      # noqa: E731
    ex = defaultdict(dict)
    for name in ("exright_hist.csv", "exright.csv"):
        p = root / "data/market" / name
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8")):
                if r["ref"]:
                    ex[on(r["date"])][r["code"]] = float(r["ref"])
    n_ex = sum(len(x) for x in ex.values())
    p = root / "data/market/exdiv.csv"        # 不含息參考價（沒有的退回交易所參考價）
    px = defaultdict(dict, {d: dict(m) for d, m in ex.items()})
    n_px = 0
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8")):
            if r.get("ref_px"):
                px[on(r["date"])][r["code"]] = float(r["ref_px"])
                ex[on(r["date"])].setdefault(r["code"], float(r["ref"]))
                n_px += 1
    p = root / "data/ohlcv/ref.csv"           # 減資、變更面額、ETF 分割：官方恢復買賣參考價
    if p.exists():
        for r in csv.DictReader(open(p, encoding="utf-8")):
            j, t = codes.get(r["code"]), bisect_left(dates, r["date"])
            hit = np.flatnonzero(~np.isnan(C[t:, j])) if j is not None else []
            if len(hit):                      # 恢復買賣當天沒成交 → 用在之後第一個有成交的日子
                d = dates[t + hit[0]]
                ex[d][r["code"]] = px[d][r["code"]] = float(r["ref"])
    # 基準指數日 K：加權＝data/public/twii.csv（開高低收）＋ turnover（成交金額）；櫃買＝data/market/tpex_ohlc.csv
    # ＋ 上櫃個股成交金額合計。沒有開高低收的日子退回只有收盤（day 檔、tpex_index*.csv）
    bench: dict[str, dict[str, list]] = {"taiex": {}, "tpex": {}}
    for f in sorted((root / "data/market/day").glob("*/*.json.gz")):
        j = json.load(gzip.open(f))
        if j.get("twse", {}).get("taiex"):
            v = j["twse"]["taiex"]
            bench["taiex"][f.name[:10]] = [v, v, v, v, None]
        if j.get("tpex", {}).get("index"):
            v = j["tpex"]["index"]
            bench["tpex"][f.name[:10]] = [v, v, v, v, None]
    for name in ("tpex_index_hist.csv", "tpex_index.csv"):
        p = root / "data/market" / name
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8")):
                if r.get("tpex_index"):
                    v = float(r["tpex_index"])
                    bench["tpex"].setdefault(r["date"], [v, v, v, v, None])
    for key, p in (("taiex", root / "data/public/twii.csv"), ("tpex", root / "data/market/tpex_ohlc.csv")):
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8")):
                try:
                    bench[key][r["date"]] = [float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), None]
                except (TypeError, ValueError):
                    pass
    for name in ("turnover_hist.csv", "turnover.csv"):
        p = root / "data/market" / name
        if p.exists():
            for r in csv.DictReader(open(p, encoding="utf-8")):
                if r["date"] in bench["taiex"] and r.get("turnover"):
                    bench["taiex"][r["date"]][4] = float(r["turnover"]) / 1e6
    tp_cols = [j for c, j in codes.items() if c in tpex_codes]
    tp_val = np.nansum(V[:, tp_cols], axis=1) / 1e6 if tp_cols else np.zeros(T)
    for t, d in enumerate(dates):
        if d in bench["tpex"]:
            bench["tpex"][d][4] = float(tp_val[t])
    print(f"市場資料：{T} 個交易日（{dates[0]}～{dates[-1]}）、{N} 檔、市值 {nm} 天、"
          f"除權息 {n_ex} 筆（其中 {n_px} 筆有不含息參考價），{time.time() - t0:.0f} 秒")
    return dates, codes, O, H, L, C, V, MC, (ex, px), bench


def returns(dates, codes, O, H, L, C, MC, refs):
    """各檔每天的 開／高／低／收 ÷ 參考價（不含息），以及權重（前一日市值）。
    漲跌幅檢查用交易所參考價（含息）算：大額除息當天價格跌超過 10% 是正常的，不能當成公司行動。"""
    ex, px = refs
    T, N = C.shape
    prevC = pd.DataFrame(C).ffill().shift(1).to_numpy().copy()
    pos = {d: i for i, d in enumerate(dates)}

    def ref_with(book):
        ref = prevC.copy()
        for d, m in book.items():
            t = pos.get(d)
            if t is None:
                continue
            for c, r in m.items():
                j = codes.get(c)
                if j is not None and r > 0:
                    ref[t, j] = r
        return ref

    ref = ref_with(px)
    ref_tr = ref_with(ex)
    with np.errstate(invalid="ignore", divide="ignore"):
        R = [np.where(np.isnan(X) | np.isnan(ref), 1.0, X / ref) for X in (O, H, L, C)]
        Rtr = np.where(np.isnan(C) | np.isnan(ref_tr), 1.0, C / ref_tr)
    traded = ~np.isnan(C)
    age = np.cumsum(traded, axis=0)                       # 上市後第幾個有成交的交易日
    thr = np.where(pd.to_datetime(dates) < LIMIT_CHANGE, 0.075, 0.105)[:, None]
    bad = (np.abs(Rtr - 1) > thr) & (age > 5)
    for X in R:
        X[bad] = 1.0
    W = pd.DataFrame(MC).ffill(limit=5).shift(1).to_numpy().copy()
    W[np.isnan(W) | np.isnan(prevC)] = 0.0
    print(f"報酬：疑似公司行動（超過漲跌幅）{int(bad.sum())} 筆當天報酬算 0")
    return R, W


def build(sel_w, R, V_sel):
    """sel_w：T×k 權重（已套用起始日、排除）→ 指數 OHLC、量"""
    den = sel_w.sum(1)
    started = np.cumsum(den > 0) > 0
    if not started.any():
        return None
    t1 = int(np.argmax(den > 0))
    ratio = []
    for X in R:
        with np.errstate(invalid="ignore", divide="ignore"):
            r = (sel_w * X).sum(1) / den
        r[den == 0] = 1.0
        ratio.append(r)
    T = len(den)
    c = np.full(T, np.nan)
    o, h, l = c.copy(), c.copy(), c.copy()
    b = t1 - 1                                            # 基期＝第一個有權重日的前一天
    o[b] = h[b] = l[b] = c[b] = 100.0
    c[t1:] = 100.0 * np.cumprod(ratio[3][t1:])
    prev = np.concatenate([[100.0], c[t1:-1]])
    o[t1:], h[t1:], l[t1:] = prev * ratio[0][t1:], prev * ratio[1][t1:], prev * ratio[2][t1:]
    h = np.fmax(h, np.fmax(o, c))
    l = np.fmin(l, np.fmin(o, c))
    v = V_sel.sum(1) / 1e6
    return b, o, h, l, c, v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("out")
    a = ap.parse_args()
    root, out = Path(a.root), Path(a.out) / "ind"

    names = json.loads((root / "data/ohlcv/names.json").read_text(encoding="utf-8"))
    for r in csv.DictReader(open(root / "data/industry/official.csv", encoding="utf-8")):
        names[r["代號"]] = r["名稱"]

    d = json.loads((root / "data/industry/tags.json").read_text(encoding="utf-8"))
    print(f"標籤定義：rev {d['rev']}，{d['updated']}")
    err = validate(d)
    for e in err:
        print("錯誤：", e)
    if err:
        sys.exit(1)

    otags, omem = official(root)
    tags = d["tags"] + otags
    exp = expand(tags, d["members"] + omem)
    exclude = set(d.get("exclude") or [])

    dates, codes, O, H, L, C, V, MC, refs, bench_px = load_market(root)
    R, W = returns(dates, codes, O, H, L, C, MC, refs)
    dt = pd.to_datetime(pd.Series(dates))
    files, items = {}, []

    def add_files(i, df):
        t = ((pd.to_datetime(df["date"]) - pd.Timestamp(0)) // pd.Timedelta(seconds=1)).astype(int).tolist()
        files[i] = {"t": t, **{k: [None if pd.isna(x) else round(float(x), 4) for x in df[k]] for k in "ohlc"},
                    "v": [int(round(x)) if not pd.isna(x) else 0 for x in df.v]}

    def pct(c, k):
        return None if len(c) <= k else round((c[-1] / c[-1 - k] - 1) * 100, 2)

    # 成分股表（產業頁右下）：最新權重、個股 1／5／20 日漲跌（不含息；只有 1 日在除權息當天和參考價比）
    CUM = np.cumprod(R[3], axis=0)
    MCL = pd.DataFrame(MC).ffill().to_numpy()[-1]
    tl = len(dates) - 1
    inv = {j: c for c, j in codes.items()}

    def stock_r(j, k):
        if tl - k < 0 or np.isnan(C[tl - k:, j]).all():
            return None
        a, b = CUM[tl, j], CUM[tl - k, j]
        return round((a / b - 1) * 100, 2) if b > 0 else None

    def member_rows(mem: dict, core_cols: list[int]) -> list:
        tot = sum(MCL[j] for j in core_cols if not np.isnan(MCL[j]))
        rows = []
        for c, (pur, _s) in mem.items():
            j = codes.get(c)
            core = pur == "核心" and c not in exclude
            w = (round(MCL[j] / tot * 100, 2) if core and j is not None and tot and not np.isnan(MCL[j])
                 and not np.isnan(C[max(0, tl - 20):, j]).all() else None)
            r = [stock_r(j, k) if j is not None else None for k in (1, 5, 20)]
            ref = refs[0].get(dates[tl], {}).get(c)       # 除權息當天：個股漲跌幅和參考價比（全站一致，Max 2026-12-31）
            if ref and j is not None and not np.isnan(C[tl, j]):
                r[0] = round((float(C[tl, j]) / ref - 1) * 100, 2)
            rows.append([c, w, *r, pur if c not in exclude else "排除"])
        rows.sort(key=lambda x: (x[5] != "核心", -(x[1] or 0), x[0]))
        return rows

    member_tab: dict[str, list] = {}

    # 基準指數：全市場（官方產業別全部公司，排除清單外），算法跟產業指數一樣 → 「相對大盤」用它比
    ex_names = "、".join(names.get(c, c) for c in sorted(exclude)) or "無"
    bench = {"id": "IB01", "name": f"全市場（除{ex_names}）" if exclude else "全市場", "kind": "基準", "parents": []}
    exp["IB01"] = {m["code"]: ("核心", "") for m in omem}
    closes: dict[str, pd.Series] = {}

    for tg in [bench] + tags:
        mem = exp.get(tg["id"], {})
        core = [(c, s) for c, (p, s) in mem.items() if p == "核心" and c not in exclude]
        cols = [codes[c] for c, _ in core if c in codes]
        info = {"id": tg["id"], "kind": "ind", "code": tg["id"], "name": tg["name"], "mkt": "ind",
                "type": tg["kind"], "parents": tg["parents"], "n": len(cols), "n_all": len(mem)}
        if tg["kind"] == "官方":
            info["members"] = sorted(mem)
        res = None
        if cols:
            w = W[:, cols].copy()
            vv = np.nan_to_num(V[:, cols]).copy()
            for k, (c, s) in enumerate([x for x in core if x[0] in codes]):
                if s:
                    cut = int(np.searchsorted(np.array(dates), s))
                    w[:cut, k] = 0.0
                    vv[:cut, k] = 0.0
            res = build(w, [X[:, cols] for X in R], vv)
        if res is None:
            info.update(first=None, last=None, bars=0)
            items.append(info)
            continue
        b, o, h, l, c, v = res
        df = pd.DataFrame({"date": dt[b:].dt.strftime("%Y-%m-%d").values, "o": o[b:], "h": h[b:], "l": l[b:],
                           "c": c[b:], "v": v[b:]})
        add_files(tg["id"], df)
        closes[tg["id"]] = df.set_index("date").c
        if tg["id"] != "IB01":
            member_tab[tg["id"]] = member_rows(mem, cols)
        cc = df.c.to_numpy()
        last = df.date.iloc[-1]
        ytd = df[df.date < last[:4]].c
        info.update(first=df.date.iloc[0], last=last, bars=len(df), c=round(float(cc[-1]), 2),
                    r1=pct(cc, 1), r5=pct(cc, 5), r20=pct(cc, 20), r60=pct(cc, 60),
                    ytd=round((cc[-1] / ytd.iloc[-1] - 1) * 100, 2) if len(ytd) else None)
        items.append(info)

    # 基準指數：加權指數、櫃買指數（只有收盤）
    pos_b = 1
    for bid, key, bname in (("IB02", "taiex", "加權指數"), ("IB03", "tpex", "櫃買指數")):
        src = bench_px[key]
        bd = pd.DataFrame({"date": [x for x in dates if x in src]})
        if not len(bd):
            continue
        for k, col in enumerate(("o", "h", "l", "c", "v")):
            bd[col] = [src[x][k] for x in bd.date]
        bd["v"] = bd["v"].fillna(0.0)
        add_files(bid, bd)
        closes[bid] = bd.set_index("date").c
        cc = bd.c.to_numpy()
        prev_y = bd[bd.date < bd.date.iloc[-1][:4]].c
        items.insert(pos_b, {"id": bid, "kind": "ind", "code": bid, "name": bname, "mkt": "ind", "type": "基準",
                             "parents": [], "n": 0, "n_all": 0, "first": bd.date.iloc[0], "last": bd.date.iloc[-1],
                             "bars": len(bd), "c": round(float(cc[-1]), 2), "r1": pct(cc, 1), "r5": pct(cc, 5),
                             "r20": pct(cc, 20), "r60": pct(cc, 60),
                             "ytd": round((cc[-1] / prev_y.iloc[-1] - 1) * 100, 2) if len(prev_y) else None})
        pos_b += 1

    # 相對大盤：20 日漲幅 − 加權指數 20 日漲幅（同一天比）。網頁另外用各期間自己算
    def rel(s: pd.Series, ref: pd.Series | None):
        if ref is None:
            return None
        ref = ref[ref.index <= s.index[-1]]
        a, bb = pct(s.to_numpy(), 20), pct(ref.to_numpy(), 20)
        return None if a is None or bb is None else round(a - bb, 2)

    for info in items:
        s = closes.get(info["id"])
        if s is not None:
            info["rel20"] = rel(s, closes.get("IB02")) if info["id"] != "IB02" else 0.0

    summary = {"updated": pd.Timestamp.now(tz="Asia/Taipei").strftime("%F %T"), "rev": d.get("rev"),
               "exclude": sorted(exclude), "base": "第一個有市值資料的交易日＝100（價格指數，不含息，同加權指數算法）",
               "items": items}
    print(f"指數：{sum(1 for x in items if x['bars'])} 個有資料、{sum(1 for x in items if not x['bars'])} 個沒有資料（沒有核心成分股或還沒有市值資料）")
    n = sum(save(out / f"{i}.json", x) for i, x in files.items())
    for p in out.glob("I[BCO]*.json"):          # 標籤刪掉了，或改到沒有核心成分股
        if p.stem not in files:
            p.unlink()
    save(out / "members.json", {"date": dates[-1], "cols": ["代號", "權重%", "1日%", "5日%", "20日%", "純度"], "items": member_tab})
    save(out / "summary.json", summary, "updated")
    print(f"完成：{n}／{len(files)} 個指數有變")


if __name__ == "__main__":
    main()
