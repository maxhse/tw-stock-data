"""個股本益比、殖利率、股價淨值比、當沖比率：整理成每檔一個檔，給網站「財報」「個股籌碼」讀。

來源：data/valuation（2020 起）、data/ohlcv 的成交量
輸出（site 分支的 val/）：
  h/<代號>.json  上個月底以前的歷史：{"t":[1970-01-01 起第幾天],"pe","dy","pb","dt":[…]}。一個月才變一次
  new.json       這個月的全部股票：{"built","cut":這個月的起點,"t":[…],"s":{代號:[pe,dy,pb,dt]}}；整列都沒有就寫 0
  網頁把兩段接起來。分兩段是因為全部重寫一天約 100 MB。
  pe 本益比、dy 殖利率 %、pb 淨值比＝官方數字；dt 當沖比率 %＝當沖成交股數 ÷ 當天成交股數（上市是官方全日量，上櫃官方只給一般交易，
     超過 100% 代表兩邊口徑對不起來，不給）
  沒有數字是 null：本益比虧損時官方不給。ETF 只有當沖。

用法：python publish/valuation.py <main 的資料夾> <輸出資料夾>
"""
from __future__ import annotations

import gzip
import json
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from common import save

EPOCH = date(1970, 1, 1)
KEYS = ("pe", "dy", "pb", "dt")


def read(p: Path) -> dict:
    with gzip.open(p) as f:
        return json.load(f)


def day(root: Path, f: Path) -> dict[str, list]:
    """一天全部股票的 [本益比, 殖利率, 淨值比, 當沖比率]"""
    v = read(f)
    p = root / "data/ohlcv" / f.parent.name / f.name
    px = read(p) if p.exists() else {}
    out = {}
    for m in ("twse", "tpex"):
        vol = px.get(m) or {}
        for code, (pe, dy, pb, sh, *_) in v[m].items():
            o = vol.get(code)
            dt = round(sh / o[4] * 100, 1) if sh is not None and o and o[4] else None
            r = [pe, dy, pb, dt if dt is None or dt <= 100 else None]
            if any(x is not None for x in r):
                out[code] = r
    return out


def main(root: Path, out: Path) -> None:
    files = sorted((root / "data/valuation").glob("20*/*.json.gz"))
    if not files:
        raise SystemExit("沒有 data/valuation")
    cut = files[-1].name[:8] + "01"
    hist: dict[str, list] = defaultdict(list)
    t, new = [], []
    for f in files:
        d, n = f.name[:10], (date.fromisoformat(f.name[:10]) - EPOCH).days
        rows = day(root, f)
        if d >= cut:
            t.append(n)
            new.append(rows)
        else:
            for c, r in rows.items():
                hist[c].append((n, *r))
    wrote = sum(save(out / f"val/h/{c}.json", dict(zip(("t", *KEYS), map(list, zip(*r))))) for c, r in hist.items())
    s = {}
    for c in sorted({c for r in new for c in r}):
        cols = [[r[c][i] if c in r else None for r in new] for i in range(4)]
        s[c] = [x if any(v is not None for v in x) else 0 for x in cols]
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    save(out / "val/new.json", {"built": now, "cut": cut, "t": t, "s": s}, "built")
    print(f"到 {files[-1].name[:10]}：歷史 {len(hist)} 檔（這次寫 {wrote}）、這個月 {len(t)} 天 {len(s)} 檔")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:3]))
