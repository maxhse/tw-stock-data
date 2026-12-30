"""個股期貨日資料：每天每個商品的近月、次月（含小型、ETF 期貨、除權息調整後的契約），2014 起。說明在 data/ssf/README.md。

來源
  每天更新：期交所 OpenAPI「期貨每日交易行情」。只給最新一個交易日，隔天台北約 06:40 才換成新的一天。
  回補、補漏：FinMind TaiwanFuturesDaily（免費；沒有金鑰每小時約 300 次，一個商品一次）。

輸出
  data/ssf/<年>/<日期>.json.gz   每天一檔
  data/ssf/names.json            商品代碼 → [股票代號, 名稱]，含已下市的商品（只增不刪）

用法
  python engine/ssf.py daily                 存最新一天，並補最近 20 個交易日缺的日子
  python engine/ssf.py backfill <暫存資料夾>  逐商品抓 2014 起全部歷史（分好幾小時，可中斷續跑），抓完後整理成每天一檔
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "ssf"
NAMES = OUT / "names.json"
OPEN = "https://openapi.taifex.com.tw/v1/"
FINMIND = "https://api.finmindtrade.com/api/v4/data"
FIRST = "2014-01-01"
MIN = 200                                # 一天少於這麼多個商品就當作資料不完整，不存檔
MONTH = re.compile(r"\d{6}")            # 只要月契約，跳過價差單（202701/202702）


def get(url: str, tries: int = 4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=120).read())
        except urllib.error.HTTPError as e:
            if e.code == 402 or i == tries - 1:
                raise
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
        time.sleep(5 * (i + 1))


def num(x):
    try:
        v = float(str(x).replace(",", ""))
    except ValueError:
        return None
    return int(v) if v.is_integer() else v


def price(x):
    """價格 0 或「-」＝沒有成交（或沒有結算價）→ null"""
    return num(x) or None


def ohlcv(o, h, l, c, v) -> list:
    """全天只成交在一個價位時，期交所的最高、最低價是「-」（開盤＝收盤），補成那個價位"""
    o, h, l, c = price(o), price(h), price(l), price(c)
    if o is not None and o == c and h is None and l is None:
        h = l = o
    return [o, h, l, c, num(v) or 0]


def path(d: str) -> Path:
    return OUT / d[:4] / f"{d}.json.gz"


def load_names() -> dict:
    return json.loads(NAMES.read_text(encoding="utf-8")) if NAMES.exists() else {}


def pick(months: dict) -> dict | None:
    """{月份: {"day": [...], "night": [...]}} → 近月、次月＝那天日盤有掛牌的最近兩個月份（結算日當天，到期的那個月仍算近月）"""
    ms = sorted(m for m, v in months.items() if "day" in v)[:2]
    if not ms:
        return None
    return {k: {"month": m, "day": months[m]["day"], **({"night": months[m]["night"]} if "night" in months[m] else {})}
            for k, m in zip(("near", "next"), ms)}


def save(d: str, fut: dict) -> bool:
    """內容有變才寫檔；同一天已經有比較多商品的檔就不覆蓋（避免拿到不完整的資料）"""
    p = path(d)
    new = {"date": d, "fut": {k: fut[k] for k in sorted(fut)}}
    if p.exists():
        old = json.loads(gzip.decompress(p.read_bytes()))
        if old == new or len(old["fut"]) > len(fut):
            return False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(json.dumps(new, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0))
    return True


def update_names() -> dict:
    names = load_names()
    for r in get(OPEN + "SSFLists"):
        n = r["StockName"].strip()
        names[r["Contract"].strip()] = [r["StockCode"].strip(), n]
    OUT.mkdir(parents=True, exist_ok=True)
    NAMES.write_text(json.dumps(names, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return names


def is_ssf(code: str, names: dict) -> bool:
    """個股期＝官方標的清單裡的商品，加上它們除權息調整後的契約（第三碼是數字，例 CD1）"""
    return len(code) == 3 and (code in names or (code[2].isdigit() and code[:2] + "F" in names))


def latest(names: dict) -> tuple[str, dict]:
    rows = get(OPEN + "DailyMarketReportFut")
    days = {r["Date"] for r in rows}
    if len(days) != 1:
        raise RuntimeError(f"期交所回應有 {len(days)} 個日期，不存檔")
    d = datetime.strptime(days.pop(), "%Y%m%d").strftime("%Y-%m-%d")
    acc: dict = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        c, m = r["Contract"].strip(), r["ContractMonth(Week)"].strip()
        if not (is_ssf(c, names) and MONTH.fullmatch(m)):
            continue
        bar = ohlcv(r["Open"], r["High"], r["Low"], r["Last"], r["Volume"])
        if r["TradingSession"] == "一般":
            acc[c][m]["day"] = bar + [price(r["SettlementPrice"]), num(r["OpenInterest"]) or 0]
        else:
            acc[c][m]["night"] = bar
    fut = {c: v for c in acc if (v := pick(acc[c]))}
    if len(fut) < MIN:
        raise RuntimeError(f"只有 {len(fut)} 個商品，資料不完整，不存檔")
    return d, fut


def finmind(code: str, a: str, b: str, wait_until: float) -> dict:
    """一個商品 a～b 的資料 → {日期: 近月次月}。額度用完就等，等到 wait_until 為止。"""
    q = urllib.parse.urlencode({"dataset": "TaiwanFuturesDaily", "data_id": code, "start_date": a, "end_date": b})
    while True:
        try:
            r = get(f"{FINMIND}?{q}")
            if r.get("status") != 200:
                raise RuntimeError(f"FinMind：{r.get('msg')}")
            break
        except urllib.error.HTTPError as e:
            if e.code != 402 or time.time() + 60 > wait_until:
                raise
            time.sleep(60)
    acc: dict = defaultdict(lambda: defaultdict(dict))
    for x in r["data"]:
        if not MONTH.fullmatch(x["contract_date"]):
            continue
        bar = ohlcv(x["open"], x["max"], x["min"], x["close"], x["volume"])
        if x["trading_session"] == "position":
            acc[x["date"]][x["contract_date"]]["day"] = bar + [price(x["settlement_price"]), num(x["open_interest"]) or 0]
        else:
            acc[x["date"]][x["contract_date"]]["night"] = bar
    return {d: v for d in acc if (v := pick(acc[d]))}


def fill(days: list[str], names: dict, limit_min: int = 100) -> None:
    """用 FinMind 補缺的日子。全部商品都抓到才存檔，不留下只有一半的檔。"""
    end = time.time() + limit_min * 60
    codes = set(names)
    for p in sorted(OUT.glob("*/*.json.gz"))[-30:]:      # 調整契約不在清單裡，從附近的日子找
        codes |= set(json.loads(gzip.decompress(p.read_bytes()))["fut"])
    acc: dict = defaultdict(dict)
    for c in sorted(codes):
        for d, v in finmind(c, days[0], days[-1], end).items():
            acc[d][c] = v
    for d in days:
        if len(acc.get(d, {})) >= MIN:
            save(d, acc[d]); print("補", d, len(acc[d]), "個商品")
        else:
            print("FinMind 還沒有", d)


def daily() -> None:
    names = update_names()
    d, fut = latest(names)
    print(d, len(fut), "個商品", "→ 已存檔" if save(d, fut) else "（已經有了，沒有變）")
    # 交易日以個股日 K 的檔名為準；期交所只給最新一天，中間漏掉的用 FinMind 補
    trade = sorted(p.name[:10] for y in (int(d[:4]) - 1, int(d[:4])) for p in (ROOT / "data" / "ohlcv" / str(y)).glob("*.json.gz"))
    miss = [x for x in trade if x < d][-20:]
    miss = [x for x in miss if not path(x).exists()]
    if miss:
        print("缺", miss, "→ 用 FinMind 補")
        fill(miss, names)


def backfill(tmp: str) -> None:
    cache = Path(tmp); cache.mkdir(parents=True, exist_ok=True)
    end = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=1)).strftime("%Y-%m-%d")
    names = load_names()
    adj = [r["code"] for r in get(f"{FINMIND}?dataset=TaiwanFutOptDailyInfo")["data"] if r["type"] == "TaiwanFuturesDaily"]
    codes = sorted(set(names) | {c for c in adj if is_ssf(c, names)})
    for c in codes:
        f = cache / f"{c}.json"
        if not f.exists():
            f.write_text(json.dumps(finmind(c, FIRST, end, time.time() + 6 * 3600)))
    days: dict = defaultdict(dict)
    for c in codes:
        for d, v in json.loads((cache / f"{c}.json").read_text()).items():
            days[d][c] = v
    n = sum(save(d, days[d]) for d in sorted(days))
    print(f"{len(codes)} 個商品、{len(days)} 天，寫了 {n} 個檔")


if __name__ == "__main__":
    {"daily": daily, "backfill": backfill}[sys.argv[1]](*sys.argv[2:])
