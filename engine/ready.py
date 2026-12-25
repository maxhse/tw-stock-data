"""最新交易日「水位模型 v9 要用的資料」到齊了沒？印出 yes／no／late，由 daily.yml 放進通知，tw-terminal 的 regime.yml 到齊才重算。

v9 每天讀的資料與大約公布時間：
  加權、漲跌家數、櫃買收盤（14:30）、上市成交金額、外資買賣超、台幣匯率（15:30，匯率 17:30 還會改一次）、上市融資餘額（21:30）
  yes  ＝全部到齊
  no   ＝還有缺，先不要重算
  late ＝已經過 22 點、今天還是有缺 → 不再等，用現有資料算一次（隔天資料補到時會再算）

用法：python engine/ready.py [資料夾，預設 data]
"""
from __future__ import annotations

import csv
import gzip
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

NEED = {"twse_insti": "foreign", "taifex_tx": "net_oi_lots", "twse_margin": "balance"}   # data/daily/<日期>.json


def rows(p: Path) -> dict[str, dict]:
    if not p.exists():
        return {}
    with open(p, encoding="utf-8-sig", newline="") as f:
        return {r["date"]: r for r in csv.DictReader(f)}


def missing(root: Path) -> tuple[str, list[str]]:
    """（最新交易日, 還缺哪些）。最新交易日以加權指數日線為準。"""
    day = max(rows(root / "public" / "twii.csv"))
    p = root / "daily" / f"{day}.json"
    rec = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    out = [k for k, sub in NEED.items() if (rec.get(k) or {}).get(sub) is None]
    mk = rows(root / "public" / "market.csv").get(day, {})
    out += [f"market.{k}" for k in ("up", "turnover", "tpex_close") if not mk.get(k)]
    # market.csv 是上市、上櫃合併的數字，其中一個市場沒抓到也會有值 → 看原始日檔兩邊個股收盤都在不在（櫃買來源本來就沒有漲跌家數）
    p = root / "market" / "day" / day[:4] / f"{day}.json.gz"
    raw = json.loads(gzip.decompress(p.read_bytes())) if p.exists() else {}
    out += [f"day.{m}" for m in ("twse", "tpex") if not (raw.get(m) or {}).get("close")]
    if not rows(root / "public" / "fx.csv").get(day, {}).get("usdtwd"):
        out.append("fx")
    return day, out


def verdict(root: Path, now: datetime) -> str:
    day, miss = missing(root)
    v = "yes" if not miss else "late" if day == f"{now:%Y-%m-%d}" and now.hour >= 22 else "no"
    print(f"{day} {v}" + (f"，還缺：{'、'.join(miss)}" if miss else ""), file=sys.stderr)
    return v


if __name__ == "__main__":
    print(verdict(Path(sys.argv[1] if len(sys.argv) > 1 else "data"), datetime.now(timezone(timedelta(hours=8)))))
