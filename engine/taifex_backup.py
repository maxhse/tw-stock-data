"""期交所抓不到或漏掉某一天時的備援：改向 FinMind（整理自期交所）拿同一天的數字。

只補缺的日子，而且記下是哪幾天補的；期交所恢復後，那幾天會重抓、用官方數字蓋掉。
2026 下半年逐筆和期交所比對過：台指期日線 500 筆、P/C 56 天（含 23 個到期日）、外資未平倉 113 天，全部相同。
這幾種都是政府開放資料（政府資料開放授權條款第 1 版），可以放在公開 repo，出處寫在 README.md「資料授權」。
**FinMind 的其他資料不能直接搬進來**（條款：不得對外再散布），要加新的先查授權，已經查過的在 docs/finmind.md。

  data/public/backup.json    {資料名稱: [目前是用備援補的日期]}
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from us_common import finmind_rows

ROOT = Path(__file__).resolve().parents[1]
MARKS = ROOT / "data" / "public" / "backup.json"
NAME = "FinMind"


def trade_days(n: int = 20) -> list[str]:
    """最近 n 個交易日，由舊到新：以個股日 K 的檔名為準，颱風休市不會列進來"""
    y = datetime.now(timezone(timedelta(hours=8))).year
    return sorted(p.name[:10] for k in (y - 1, y) for p in (ROOT / "data" / "ohlcv" / str(k)).glob("????-??-??.json.gz"))[-n:]


def marked(name: str, path: Path = MARKS) -> set[str]:
    return set(json.loads(path.read_text(encoding="utf-8")).get(name, [])) if path.exists() else set()


def set_marks(name: str, days: set[str], path: Path = MARKS) -> None:
    """內容有變才寫檔"""
    if days == marked(name, path):
        return
    j = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    j[name] = sorted(days)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({k: j[k] for k in sorted(j) if j[k]}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def rows(dataset: str, code: str, d: str) -> list[dict]:
    return [r for r in finmind_rows(dataset, code, d, tries=6, end=d) if r["date"] == d]


def tx(d: str) -> list[dict]:
    """台指期最近兩個月份的日盤、夜盤，格式同 tx_raw.csv。還沒公布完整就回傳空的"""
    px = lambda v: float(v) if v else ""          # 價格 0＝沒有成交
    got = [r for r in rows("TaiwanFuturesDaily", "TX", d) if len(r["contract_date"]) == 6 and r["contract_date"].isdigit()]
    day = {r["contract_date"]: r for r in got if r["trading_session"] == "position"}
    two = sorted(day)[:2]
    # 結算日當天，到期的月份沒有結算價，所以看第二個月份
    if len(two) < 2 or not (day[two[1]]["settlement_price"] and all(day[c]["volume"] and day[c]["open_interest"] for c in two)):
        return []
    out = []
    for r in got:
        if r["contract_date"] in two:
            is_day = r["trading_session"] == "position"
            out.append({"date": d, "contract": r["contract_date"], "session": "day" if is_day else "night",
                        "open": px(r["open"]), "high": px(r["max"]), "low": px(r["min"]), "close": px(r["close"]), "volume": float(r["volume"]),
                        "oi": float(r["open_interest"]) if is_day else "", "settle": float(r["settlement_price"]) if is_day else ""})
    return out


def pcratio(d: str) -> dict | None:
    """用選擇權每日行情算買賣權比，格式同 pcratio.csv。還沒公布完整就回傳 None
    成交量：日盤＋夜盤。未平倉：期交所不算當天到期的合約（當天到期的全部履約價都沒有結算價）。"""
    got = rows("TaiwanOptionDaily", "TXO", d)
    settle, vol, oi = Counter(), Counter(), Counter()
    for r in got:
        if r["trading_session"] == "position":
            settle[r["contract_date"]] += r["settlement_price"]
    live = {c for c, v in settle.items() if v}
    if len(live) < 4 or len(settle) - len(live) > 2:      # 平常 9～10 個到期月份，一天最多到期一個；結算價沒出來時會全部是 0
        return None
    for r in got:
        vol[r["call_put"]] += r["volume"]
        if r["contract_date"] in live:
            oi[r["call_put"]] += r["open_interest"]
    if not (vol["call"] and vol["put"] and oi["call"] and oi["put"]):
        return None
    return {"date": d, "pc_oi": round(oi["put"] / oi["call"] * 100, 2), "pc_vol": round(vol["put"] / vol["call"] * 100, 2)}


def foreign_oi(d: str) -> dict | None:
    """外資台指期淨未平倉，格式同 chip/sources.py 的 taifex_tx_foreign，多一個 source"""
    for r in rows("TaiwanFuturesInstitutionalInvestors", "TX", d):
        k = "{}_open_interest_balance_{}".format
        if r["institutional_investors"] == "外資" and r[k("long", "volume")] and r[k("short", "volume")]:
            return {"net_oi_lots": r[k("long", "volume")] - r[k("short", "volume")],
                    "net_oi_value": (r[k("long", "amount")] - r[k("short", "amount")]) * 1_000, "source": NAME}
    return None


def fill(name: str, days: list[str], fn) -> dict:
    """逐日補；一天失敗不影響其他天。回傳 {日期: 結果}"""
    out = {}
    for d in days:
        try:
            v = fn(d)
        except Exception as e:  # noqa: BLE001
            print(f"{name} {d}：{NAME} 也失敗：{e}")
            continue
        print(f"{name} {d}：期交所沒有，{NAME + ' 補上' if v else NAME + ' 也還沒有'}")
        if v:
            out[d] = v
    return out
