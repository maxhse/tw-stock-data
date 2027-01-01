"""個股本益比、殖利率、股價淨值比、當沖量與金額（上市＋上櫃，2020 起）。回測用，水位模型不讀。

和 data/attention/day 的差別：那邊 2026-08 起、給處置股預測用、沒有殖利率和當沖金額；這裡從 2020 起、給選股和回測用。

來源：證交所 BWIBBU_d、dayTrading/TWTB4U；櫃買 afterTrading/peQryDate、intraday/stat
輸出：data/valuation/<年>/<日期>.json.gz
  {"date","has":[已抓到的部分],"twse":{代號:[本益比,殖利率,淨值比,當沖股數,當沖買進金額,當沖賣出金額]},"tpex":{...}}
  本益比 null＝虧損或沒有；殖利率單位 %；金額單位元。本益比類只有普通股，當沖含 ETF。

用法：
  python engine/valuation.py daily           補最近 12 天缺的
  python engine/valuation.py backfill 300    由新到舊補到 2020，最多跑 300 分鐘
"""
from __future__ import annotations

import gzip
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402
from attention import TP, TW, _tab  # noqa: E402
from ohlcv import CODE_OK  # noqa: E402

OUT = MK.ROOT / "data" / "valuation"
SINCE = "2020-01-01"
PE, DT = ["本益比", "殖利率(%)", "股價淨值比"], ["當日沖銷交易成交股數", "當日沖銷交易買進成交金額", "當日沖銷交易賣出成交金額"]
PARTS = {   # 名稱 → 網站、網址、參數、欄位、從第幾格開始放
    "twse_pe": ("twse", TW + "afterTrading/BWIBBU_d", {"selectType": "ALL"}, PE, 0),
    "tpex_pe": ("tpex", TP + "afterTrading/peQryDate", {}, PE, 0),
    "twse_dt": ("twse", TW + "dayTrading/TWTB4U", {"selectType": "All"}, DT, 3),
    "tpex_dt": ("tpex", TP + "intraday/stat", {"type": "Daily"}, DT, 3),
}


def part(name: str, d: date) -> dict[str, list]:
    """{代號: 三個數字}；還沒公布、日期不對、只公布一部分 → 空的"""
    site, url, extra, want, _ = PARTS[name]
    j = MK.jget(site, url, {"date": f"{d:%Y%m%d}" if site == "twse" else f"{d:%Y/%m/%d}", "response": "json"} | extra)
    t = _tab(j, want[0])
    if t is None or str(j.get("date")) != f"{d:%Y%m%d}":
        return {}
    cols = [t[0].index(w) for w in want]
    out = {c: [MK.num(r[i]) for i in cols] for r in t[1] if CODE_OK.fullmatch(c := str(r[0]).strip())}
    if want is DT:
        out = {c: [int(x) if x is not None else None for x in v] for c, v in out.items()}
    return out if len(out) >= 400 else {}      # 2020 起每一種都在 660 檔以上


def day(d: date) -> tuple[bool, bool]:
    """補這一天還缺的部分；一個來源失敗，其他的照樣存。回傳（是否已齊全、這次有沒有抓到東西）"""
    p = OUT / f"{d:%Y}" / f"{d}.json.gz"
    rec = json.load(gzip.open(p, "rt", encoding="utf-8")) if p.exists() else {"date": f"{d}", "has": [], "twse": {}, "tpex": {}}
    need = [n for n in PARTS if n not in rec["has"]]
    for n in need:
        try:
            got = part(n, d)
        except Exception as e:  # noqa: BLE001
            print(d, n, "失敗", repr(e)[:200], flush=True)
            continue
        if got:
            at = PARTS[n][4]
            for c, v in got.items():
                rec[n[:4]].setdefault(c, [None] * 6)[at:at + 3] = v
            rec["has"] = sorted([*rec["has"], n])
    new = len(need) > len(PARTS) - len(rec["has"])
    if new:
        p.parent.mkdir(parents=True, exist_ok=True)
        # mtime 固定，內容一樣時檔案就完全一樣
        p.write_bytes(gzip.compress(json.dumps(rec, separators=(",", ":"), sort_keys=True).encode(), 9, mtime=0))
        print(d, " ".join(rec["has"]), flush=True)
    return len(rec["has"]) == len(PARTS), new


def run(since: str, minutes: float) -> int:
    t0, today, left, fails = time.time(), datetime.now(MK.TPE).date(), 0, 0
    full = {p.name[:10] for p in OUT.glob("????/*.json.gz") if len(json.load(gzip.open(p))["has"]) == len(PARTS)}
    todo = [d for d in reversed(MK.trading_days(since)) if d <= today and f"{d}" not in full]
    for i, d in enumerate(todo):
        if time.time() - t0 > minutes * 60:
            left += len(todo) - i
            break
        ok, new = day(d)
        left += not ok
        fails = 0 if new else fails + 1
        if fails == 3:              # 連三天什麼都沒抓到：多半被擋或來源改版，不要一直敲
            print("連續失敗，先停")
            left += len(todo) - i - 1
            break
    print(f"尚缺 {left} 天")
    return left


if __name__ == "__main__":
    if sys.argv[1] == "daily":
        run(f"{datetime.now(MK.TPE).date() - timedelta(days=12)}", 8)
    else:
        run(SINCE, float(sys.argv[2]))
