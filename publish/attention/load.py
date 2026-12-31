"""讀 data/ 的公開資料，整理成每個市場的矩陣（列＝營業日、欄＝代號）。"""
from __future__ import annotations

import csv
import glob
import gzip
import json
import re
from bisect import bisect_left
from pathlib import Path

import numpy as np
import pandas as pd

STOCK = re.compile(r"[1-9]\d{3}|91\d{4}")     # 普通股、TDR（不含 ETF、特別股）


def gz(p):
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def files(root: Path, sub: str, start: str, end: str) -> dict[str, str]:
    out = {}
    for p in sorted(glob.glob(str(root / sub / "*" / "*.json.gz"))):
        d = Path(p).name[:10]
        if start <= d <= end:
            out[d] = p
    return out


def rows(root: Path, kind: str) -> list[dict]:
    out = []
    for p in sorted(glob.glob(str(root / "attention" / kind / "*.csv"))):
        with open(p, encoding="utf-8") as f:
            out += list(csv.DictReader(f))
    return out


class Market:
    """一個市場的資料。close/vol/amt/shares 等為 DataFrame（index＝日期、columns＝代號）"""


def load(root: Path, start: str, end: str = "9999") -> dict[str, Market]:
    root = Path(root)
    px = files(root, "ohlcv", start, end)
    days = list(px)
    raw = {m: {k: {} for k in ("close", "open", "vol", "amt")} for m in ("twse", "tpex")}
    for d, p in px.items():
        j = gz(p)
        for m in raw:
            book = {c: v for c, v in j[m].items() if STOCK.fullmatch(c)}
            for k, i in (("close", 3), ("open", 0), ("vol", 4), ("amt", 5)):
                raw[m][k][d] = {c: v[i] for c, v in book.items()}
    names = json.load(open(root / "ohlcv" / "names.json", encoding="utf-8"))
    ind = {}
    for r in csv.DictReader(open(root / "industry" / "official.csv", encoding="utf-8")):
        ind[r["代號"]] = r["產業"]
    ref_ex = {}
    for f in ("exright_hist.csv", "exright.csv"):
        for r in csv.DictReader(open(root / "market" / f, encoding="utf-8")):
            if r["date"] >= start:
                ref_ex[(r["date"], r["code"])] = float(r["ref"])
    mc, dt = files(root, "mcap", start, end), files(root, "attention/day", start, end)
    out = {}
    for m, b in raw.items():
        M = Market()
        M.days, M.name, M.names, M.ind = days, m, names, ind
        close = pd.DataFrame.from_dict(b["close"], orient="index").reindex(days).astype(float)
        cols = M.codes = list(close.columns)
        M.vol = pd.DataFrame.from_dict(b["vol"], orient="index").reindex(index=days, columns=cols).astype(float)
        M.amt = pd.DataFrame.from_dict(b["amt"], orient="index").reindex(index=days, columns=cols).astype(float)
        # 停牌：當天沒有收盤、但平常有量 → 這天不算營業日；平常就沒量的 → 以前一價格替代（漲跌 0）
        usual = M.vol.rolling(40, min_periods=1).median()
        M.halt = close.isna() & (usual > 20000)
        M.raw_close = close
        M.close = close.ffill()
        ref = M.close.shift(1)
        for (d, c), v in ref_ex.items():
            k = bisect_left(days, d)               # 除權息日碰到颱風假休市 → 順延到下一個交易日
            if k < len(days) and c in ref.columns:
                ref.iat[k, ref.columns.get_loc(c)] = v
        M.ref = ref
        sh = pd.DataFrame.from_dict({d: {c: v[0] for c, v in gz(p)[m].items()} for d, p in mc.items()}, orient="index")
        M.shares = sh.reindex(index=days, columns=cols).astype(float).ffill().bfill(limit=5)
        keys = ("dt", "pe", "pb", "fin", "finl", "sht", "shtl")
        rec = {k: {} for k in keys}
        M.has = {}
        for d, p in dt.items():
            j = gz(p)
            M.has[d] = {x[5:] for x in j["has"] if x.startswith(m)}
            for i, k in enumerate(keys):
                rec[k][d] = {c: v[i] for c, v in j[m].items()}
        for k in keys:
            setattr(M, k, pd.DataFrame.from_dict(rec[k], orient="index").reindex(index=days, columns=cols).astype(float))
        # 當天的本益比、淨值比還沒公布 → 先用前一天的
        miss = [d for d in days if "pe" not in M.has.get(d, set())]
        for k in ("pe", "pb"):
            f = getattr(M, k)
            for d in miss[-1:]:
                i = days.index(d)
                if i:
                    f.iloc[i] = f.iloc[i - 1]
        out[m] = M
    return out


def trunc2(x):
    """無條件捨去到小數第二位（官方公告的漲跌幅就是每日這樣算再相加，已逐筆核對）"""
    return np.sign(x) * np.floor(np.abs(x) * 100 + 1e-6) / 100
