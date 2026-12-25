"""財報三表：整理成「每家公司一個檔」，給網站「財報」頁用。

正本在 data/fin/，欄位、單位、金融業的陷阱看那邊的 README.md。這裡只換格式，不推算數字：
單季、近四季、比率都由網頁算（tw-terminal 的 web/src/fund/calc.ts），規則只寫在一個地方。

輸出（site 分支；金額單位「千元」，每股盈餘是元；陣列都和 q 對齊，null＝沒有）：
  fin/index.json       {"updated","last":最新一季,"items":[[代號, 名稱, 市場, 產業別 sec, 最後一季]]}
  fin/<代號>.json      常用科目：{"code","name","mkt","sec","q":[季],"kind":[合併 cr／個別 ir／個體 er],
                        "seen":{季:哪天看得到},"v":{科目:[期末或年初累計]},"s":{科目:[申報的單季，只有損益]}}
  fin_all/<代號>.json  全部科目：{"q","kind","BS"|"IS"|"CF":[{"c":代號,"n":名稱,"v":[…],"s":[…]}]}，照財報上的順序

用法：python publish/fin.py <repo 路徑> <輸出資料夾> [--co 2330,2881]
"""
import argparse
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from common import save

CHUNKS = 6  # 全部科目分幾批整理（一次全讀約要 5 GB 記憶體）
PER_SHARE = {"eps", "eps_diluted"}
# 損益以外的科目在 core 沒有 _q 欄；所得稅的會計代號（各產業別），全部科目檔要用 core 統一過正負號的數字
TAX = {"ci": "7950", "bd": "701000", "basi": "61003", "fh": "61003", "ins": "63000", "mim": "6200"}
TAX_NAME = "所得稅費用（利益）"
# 換過意思的會計代號：2018 前後、2026（IFRS 17）前後同一個代號放不同科目，要分成兩列，不能接在一起
REUSED = {("ci", "BS"): {"1140", "1141", "1142", "2130"},
          ("ci", "IS"): {"8310", "8315", "8320", "8325", "8360", "8372", "8373", "8374", "8375", "8376", "8377", "8378"},
          ("fh", "IS"): {"69591"}, ("ins", "IS"): {"83100", "83250", "83900"}, ("mim", "IS"): {"6610", "6650"}}


def norm(s):
    """科目名稱去掉括號、合計這類字，用來判斷是不是同一個科目"""
    s = re.sub(r"（[^）]*）|\([^)]*\)", "", s.replace("－", "-").replace("—", "-"))
    return re.sub(r"(合計|總計|總額|淨額|淨)$", "", s.strip())


def quarters(root):
    return sorted(p.name[:6] for p in (root / "core").glob("*.csv.gz"))


def nums(a, per_share=False):
    """元 → 千元的整數；每股盈餘照原樣；NaN → None"""
    a = np.asarray(a, dtype=float)
    bad = np.isnan(a)
    x = np.where(bad, 0, a)
    out = np.round(x, 2).tolist() if per_share else np.rint(x / 1000).astype(np.int64).tolist()
    for j in np.flatnonzero(bad):
        out[j] = None
    return out


def load_core(root, qs, only):
    c = pd.concat([pd.read_csv(root / "core" / f"{q}.csv.gz", dtype={"co": str}).assign(q=q) for q in qs])
    m = pd.concat([pd.read_csv(root / "meta" / f"{q}.csv.gz", dtype=str).assign(q=q) for q in qs])
    m = m[m.main == "1"]
    if only:
        c, m = c[c.co.isin(only)], m[m.co.isin(only)]
    return c, m[["co", "q", "name", "market", "sec", "kind"]]


def names(root):
    p = root.parent / "ohlcv" / "names.json"
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return {k: v if isinstance(v, str) else (v or {}).get("name", "") for k, v in d.items()}


def short(s):
    return re.sub(r"(股份有限公司|有限公司)$", "", s)


def core_files(c, m, nm, seen):
    """每家公司的基本資料與常用科目"""
    is_q = [x for x in c.columns if x.endswith("_q")]
    base = [x for x in c.columns if x != "co" and x != "q" and x not in is_q and pd.api.types.is_numeric_dtype(c[x])]
    c = c.sort_values(["co", "q"])
    info = {k: g for k, g in m.sort_values(["co", "q"]).groupby("co")}
    out = {}
    for co, g in c.groupby("co", sort=True):
        i = info[co]
        last = lambda k: next((x for x in reversed(i[k].tolist()) if isinstance(x, str) and x), "")  # noqa: E731
        o = {"code": co, "name": nm.get(co) or short(last("name")), "mkt": last("market"), "sec": last("sec"),
             "q": g.q.tolist(), "kind": i.set_index("q").kind.reindex(g.q).tolist()}
        if co in seen:
            o["seen"] = seen[co]
        o["v"] = {k: nums(g[k], k in PER_SHARE) for k in base if g[k].notna().any()}
        o["s"] = {k[:-2]: nums(g[k], k[:-2] in PER_SHARE) for k in is_q if g[k].notna().any()}
        out[co] = o
    return out


def order(keys):
    """科目順序：keys＝[(列, 前一個科目的列)]，由新到舊。以最新一季為主，只出現在舊財報的科目插在它原本前一個科目後面"""
    out = []
    for k, prev in keys:
        out.insert(out.index(prev) + 1 if prev >= 0 else 0, k)
    return out


def full_files(root, qs, cos, core, m, items):
    """全部科目。cos＝這一批公司"""
    kinds = m[m.co.isin(cos)][["co", "q", "kind", "sec"]]
    kinds = kinds[kinds.sec == kinds.co.map({x: core[x]["sec"] for x in cos})]  # 換過產業別的公司，舊的科目表接不起來，只留現在這一種
    fs = []
    for j, q in enumerate(qs):
        f = pd.read_parquet(root / "full" / f"{q}.parquet", filters=[("co", "in", list(cos))]).rename(columns={"q": "one"})
        f = f.astype({k: str for k in ("co", "kind", "stmt", "code", "item")})
        f["n"] = np.arange(len(f))
        fs.append(f.merge(kinds[kinds.q == q], on=["co", "kind"]).assign(j=j))
    f = pd.concat(fs, ignore_index=True).merge(items, on=["sec", "stmt", "code", "item"], how="left")
    f["zh"] = f.zh.fillna(f["item"])
    f = f[~f.zh.str.contains("股數")]  # 庫藏股股數這類不是金額
    f["alt"] = np.where(f.split.eq(True), f.nm, "")
    # 一列＝一家公司的一個科目；由新到舊排，名稱和位置都用最新的
    f = f.sort_values(["co", "stmt", "j", "n"], ascending=[True, True, False, True], ignore_index=True)
    f["g"] = f.groupby(["co", "stmt", "code", "alt"], sort=False).ngroup()
    f["prev"] = f.groupby(["co", "stmt", "j"], sort=False).g.shift(fill_value=-1)
    V, S = (np.full((f.g.max() + 1, len(qs)), np.nan) for _ in range(2))
    V[f.g, f.j], S[f.g, f.j] = f.v, f.one
    head = f.drop_duplicates("g")
    have = {co: np.unique(x) for co, x in f.groupby("co").j}
    out = {}
    for co, h in head.groupby("co", sort=True):
        c, js = core[co], have[co]
        ix = [c["q"].index(qs[j]) for j in js]
        o = {"q": [qs[j] for j in js], "kind": [c["kind"][i] for i in ix]}
        for st, r in h.groupby("stmt"):
            info = {g: (code, zh) for g, code, zh in zip(r.g, r.code, r.zh)}
            res = []
            for g in order(zip(r.g, r.prev)):
                code, zh = info[g]
                v, one = V[g, js], S[g, js]
                if not (np.nan_to_num(v).any() or np.nan_to_num(one).any()):
                    continue           # 每一季都是 0
                ps = "每股盈餘" in zh or "每股虧損" in zh
                x = {"c": code, "n": zh, "v": nums(v, ps)}
                if ps:
                    x["ps"] = 1
                if st == "IS":
                    x["s"] = nums(one, ps)
                    if code == TAX[c["sec"]] and "tax" in c["v"]:
                        x["n"] = TAX_NAME
                        x["v"] = [c["v"]["tax"][i] for i in ix]
                        x["s"] = [c["s"].get("tax", [None] * len(c["q"]))[i] for i in ix]
                res.append(x)
            o[st] = res
        out[co] = o
    return out


def load_items(root):
    """科目字典；split＝這個代號換過意思，不同名稱要分成不同列"""
    d = pd.read_csv(root / "items.csv", dtype=str)[["sec", "stmt", "code", "item", "zh"]].drop_duplicates(["sec", "stmt", "code", "item"])
    d["nm"] = d.zh.fillna("").map(norm)
    d["split"] = [code in REUSED.get((sec, st), ()) for sec, st, code in zip(d.sec, d.stmt, d.code)]
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("out")
    ap.add_argument("--co", default="", help="只做這幾家（測試用，不寫搜尋清單）")
    a = ap.parse_args()
    root, out = Path(a.root) / "data" / "fin", Path(a.out)

    qs = quarters(root)
    c, m = load_core(root, qs, set(a.co.split(",")) if a.co else None)
    seen = {}
    s = pd.read_csv(root / "seen.csv", dtype=str)
    for r in s[s.what == "new"].itertuples() if len(s) else ():
        seen.setdefault(r.co, {})[r.q] = r.date
    items = load_items(root)
    core = core_files(c, m, names(root), seen)
    print(f"{len(qs)} 季（{qs[0]}～{qs[-1]}）、{len(core)} 家公司", flush=True)

    n = 0
    cos = sorted(core)
    for i in range(CHUNKS):
        part = cos[i::CHUNKS]
        if not part:
            continue
        n += sum(save(out / "fin" / f"{x}.json", core[x]) for x in part)
        n += sum(save(out / "fin_all" / f"{x}.json", o) for x, o in full_files(root, qs, set(part), core, m, items).items())
        print(f"第 {i + 1}/{CHUNKS} 批：{len(part)} 家", flush=True)
    if not a.co:
        idx = [[x, o["name"], o["mkt"], o["sec"], o["q"][-1]] for x, o in sorted(core.items())]
        save(out / "fin" / "index.json", {"updated": pd.Timestamp.now(tz="Asia/Taipei").strftime("%F %T"), "last": qs[-1], "items": idx}, "updated")
    print(f"完成：{n} 個檔有變")


if __name__ == "__main__":
    main()
