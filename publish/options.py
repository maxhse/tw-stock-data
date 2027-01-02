"""期權籌碼：期貨、選擇權三大法人未平倉，和台指選擇權每個履約價的未平倉，給網站「籌碼 › 期權籌碼」讀。

來源：finmind-data 分支（期交所的政府開放資料，FinMind 整理；說明在那個分支的 README.md）、data/public/twii.csv
輸出（site 分支的 opt/）：
  inst.json  2020 起每個交易日：{"built","days":[日期],"tw":[加權收盤],
               "fut":{商品:{"start":從第幾天開始有,"f"|"i"|"d":[[多方未平倉口數],[空方]]}},        f 外資、i 投信、d 自營商
               "opt":{"c"|"p":{"f"|"i"|"d":[[買方未平倉口數],[賣方],[買方契約金額，百萬元],[賣方]]}}}   c 買權、p 賣權
  oi.json    最近 KEEP 天：{"built","days":[{"d":日期,"tw":加權收盤,"x":[{"id":契約,"exp":到期日,"k":[履約價],"c":[買權未平倉],"p":[賣權未平倉]}]}]}
             x 依到期日排；已經到期的不放；兩邊都是 0 的履約價不放

注意：
  - 未平倉只有日盤那列有，夜盤列一律是 0。夜盤的日期是下一個交易日，所以最新的檔可能只有夜盤，要略過。
  - 到期當天，期交所還會列出那個契約的未平倉，但已經結算，不能算。認法和 P/C ratio 一樣：日盤全部履約價的結算價都是 0。

用法：python publish/options.py <main 的資料夾> <finmind-data 的資料夾> <輸出資料夾>
"""
from __future__ import annotations

import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from common import save

SINCE = "2020-01-01"
KEEP = 21                     # 畫面最多往回選 20 天，再多一天算增減
FUT = ("TX", "MTX", "TMF", "TE", "TF")
WHO = {"外資": "f", "投信": "i", "自營商": "d"}
OI = ["long_open_interest_balance_volume", "short_open_interest_balance_volume"]
AMT = ["long_open_interest_balance_amount", "short_open_interest_balance_amount"]


def expiry(cid: str, off: set[str], cal: set[str]) -> str:
    """契約代號 → 到期日。202701＝第三個星期三；W＝第幾個星期三；F＝第幾個星期五；遇休市順延。
    已經過去的日子看實際有沒有交易（cal；颱風停市不在休市日表），之後的看休市日表"""
    m = re.fullmatch(r"(\d{4})(\d\d)(?:([WF])(\d))?", cid)
    if not m:
        raise ValueError(f"看不懂的契約代號 {cid}")
    first = date(int(m[1]), int(m[2]), 1)
    wd, n = (4 if m[3] == "F" else 2), int(m[4] or 3)
    d = first + timedelta(days=(wd - first.weekday()) % 7 + 7 * (n - 1))
    while (d.isoformat() not in cal) if d.isoformat() <= max(cal) else (d.weekday() > 4 or d.isoformat() in off):
        d += timedelta(days=1)
    return d.isoformat()


def holidays(root: Path) -> set[str]:
    h = pd.read_csv(root / "data/attention/holidays.csv", dtype=str)
    return set(h[~h.name.str.contains("開始交易|最後交易")].date)


def closes(root: Path) -> dict[str, float]:
    d = pd.read_csv(root / "data/public/twii.csv")
    return d.set_index("date").close.dropna().to_dict()


def table(d: pd.DataFrame, col: str, days: list[str]) -> list[int]:
    s = d.set_index("date")[col].reindex(days)
    if s.isna().any():
        raise SystemExit(f"{col} 缺 {s[s.isna()].index[:5].tolist()}")
    return s.astype(int).tolist()


def inst(fm: Path, tw: dict[str, float]) -> dict:
    fut = {p: pd.read_csv(fm / f"fut_inst/{p}.csv").query("date >= @SINCE") for p in FUT}
    opt = pd.read_csv(fm / "opt_inst/TXO.csv").query("date >= @SINCE")
    # 期貨、選擇權、三種法人都有的日子才算；只抓到一部分的最後一天等下次
    full = lambda d, n: {x for x, k in d.groupby("date").size().items() if k == n}
    # 每種商品從上市那天起都要齊（FinMind 各商品分開抓，可能只有某一種沒更新到）
    good, seen = full(opt, 6), set(opt.date)
    for d in fut.values():
        ok, first = full(d, 3), d.date.min()
        good = {x for x in good if x in ok or x < first}
        seen |= set(d.date)
    days = sorted(good & set(tw))
    if miss := sorted((seen & set(tw)) - good):
        print(f"三大法人沒抓齊、先不放的日子：{miss[-5:]}（共 {len(miss)} 天）")
    out = {"days": days, "tw": [round(tw[d], 2) for d in days], "fut": {}, "opt": {}}
    for p, d in fut.items():
        have = [x for x in days if x >= d.date.min()]
        out["fut"][p] = {"start": len(days) - len(have)} | {
            k: [table(d[d.institutional_investors == n], c, have) for c in OI] for n, k in WHO.items()}
    for side, s in (("買權", "c"), ("賣權", "p")):
        d = opt[opt.call_put == side]
        out["opt"][s] = {k: [table(d[d.institutional_investors == n], c, days) for c in OI]
                         + [[round(x / 1000) for x in table(d[d.institutional_investors == n], c, days)] for c in AMT] for n, k in WHO.items()}
    return out


def strikes(f: Path, off: set[str], cal: set[str]) -> list[dict]:
    """一天每個契約、每個履約價的未平倉；只有夜盤的檔回傳空的"""
    d = pd.read_parquet(f)
    d = d[d.trading_session == "position"]
    live = d.groupby("contract_date").settlement_price.transform("max") > 0
    out = []
    for cid, g in d[live].groupby("contract_date"):
        t = g.pivot_table(index="strike_price", columns="call_put", values="open_interest", aggfunc="sum", fill_value=0).reindex(columns=["call", "put"], fill_value=0)
        t = t[(t.call > 0) | (t.put > 0)].sort_index()
        if len(t):
            out.append({"id": str(cid), "exp": expiry(str(cid), off, cal), "k": [int(k) if k == int(k) else float(k) for k in t.index],
                        "c": t.call.astype(int).tolist(), "p": t.put.astype(int).tolist()})
    return sorted(out, key=lambda x: (x["exp"], x["id"]))


def main(root: Path, fm: Path, out: Path) -> None:
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    tw, off = closes(root), holidays(root)
    a = inst(fm, tw)
    save(out / "opt/inst.json", {"built": now} | a, "built")
    days = []
    for f in sorted((fm / "txo").glob("*/*.parquet"), reverse=True):
        x = strikes(f, off, set(tw)) if f.stem in tw else []
        if x:
            days.append({"d": f.stem, "tw": round(tw[f.stem], 2), "x": x})
        if len(days) == KEEP:
            break
    if not days:
        raise SystemExit("沒有台指選擇權的未平倉")
    save(out / "opt/oi.json", {"built": now, "days": days[::-1]}, "built")
    print(f"三大法人到 {a['days'][-1]}（{len(a['days'])} 天），各履約價到 {days[0]['d']}（{len(days)} 天）")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:4]))
