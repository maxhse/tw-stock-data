"""個股期貨日資料：每天每個商品的近月、次月（含小型、ETF 期貨、除權息調整後的契約），2014 起。說明在 data/ssf/README.md。

來源
  期交所網站「期貨每日交易行情下載」futDataDown（和 tx_hist.py 台指期日線同一個）：一次可抓全部商品、最長一個月。
    夜盤當天早上就有，日盤（含結算價、未平倉）當天台北約 15:40 前就有。
  備援：期交所 OpenAPI，只給最新一天，而且隔天台北約 06:40 才更新。網站抓不到時才用。

輸出
  data/ssf/<年>/<日期>.json.gz   每天一檔
  data/ssf/names.json            商品代碼 → [股票代號, 名稱]，含已下市的商品（只增不刪）

用法
  python engine/ssf.py daily                       存最新一天、重看前一個交易日，並補最近 20 個交易日缺的日子
  python engine/ssf.py range 2014-01-01 2014-12-31  指定期間重抓（逐月）
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "ssf"
NAMES = OUT / "names.json"
OPEN = "https://openapi.taifex.com.tw/v1/"
SITE = "https://www.taifex.com.tw/cht/3/futDataDown"
MIN = 150                                # 一天少於這麼多個商品就當作資料不完整，不存檔
MONTH = re.compile(r"\d{6}")            # 只要月契約，跳過價差單（202701/202702）


def fetch(url: str, form: dict | None = None, tries: int = 4) -> bytes:
    body = urllib.parse.urlencode(form).encode() if form else None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers={"User-Agent": "Mozilla/5.0"})
            return urllib.request.urlopen(req, timeout=60).read()
        except Exception:  # noqa: BLE001
            if i == tries - 1:
                raise
        time.sleep(5 * (i + 1))
    raise AssertionError


def get(url: str):
    return json.loads(fetch(url))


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


def table(rows, names: dict) -> dict:
    """rows：(日期, 商品, 月份, 日盤?, 開, 高, 低, 收, 量, 結算價, 未平倉) → {日期: {商品: 近月次月}}，只留日盤已經公布完整的日子"""
    acc: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    for d, c, m, day, o, h, l, cl, v, settle, oi in rows:
        c, m = c.strip(), m.strip()
        if not (is_ssf(c, names) and MONTH.fullmatch(m)):
            continue
        bar = ohlcv(o, h, l, cl, v)
        if day:
            acc[d][c][m]["day"] = bar + [price(settle), num(oi) or 0]
        else:
            acc[d][c][m]["night"] = bar
    out = {}
    for d in sorted(acc):
        fut = {c: v for c in acc[d] if (v := pick(acc[d][c]))}
        # 早上只有夜盤、剛收盤時可能還沒有結算價或未平倉 → 先不存，等下一次（結算日到期月沒有結算價，所以只要求過半）
        n = sum(any(k["day"][5] for k in v.values()) for v in fut.values())
        oi = sum(any(k["day"][6] for k in v.values()) for v in fut.values())
        if len(fut) >= MIN and n >= len(fut) * .5 and oi >= len(fut) * .5:
            out[d] = fut
        else:
            print(f"{d} 還沒公布完整（日盤 {len(fut)} 個商品、有結算價 {n}、有未平倉 {oi}），不存檔")
    return out


def site(a: str, b: str, names: dict) -> dict:
    """期交所網站 a～b（最長一個月）全部商品"""
    raw = fetch(SITE, {"down_type": "1", "commodity_id": "all", "queryStartDate": a.replace("-", "/"), "queryEndDate": b.replace("-", "/")})
    rows = [r for r in csv.reader(io.StringIO(raw.decode("big5", errors="replace"))) if len(r) >= 12 and r[0][:1].isdigit()]
    # 2017-05-15 前沒有夜盤，也沒有「交易時段」這欄的內容
    return table(((r[0].strip().replace("/", "-"), r[1], r[2], len(r) < 18 or "盤後" not in r[17], *r[3:7], *r[9:12]) for r in rows), names)


def openapi(names: dict) -> dict:
    return table(((datetime.strptime(r["Date"], "%Y%m%d").strftime("%Y-%m-%d"), r["Contract"], r["ContractMonth(Week)"], r["TradingSession"] == "一般",
                   r["Open"], r["High"], r["Low"], r["Last"], r["Volume"], r["SettlementPrice"], r["OpenInterest"])
                  for r in get(OPEN + "DailyMarketReportFut")), names)


def store(got: dict) -> None:
    for d, fut in got.items():
        print(d, len(fut), "個商品", "→ 已存檔" if save(d, fut) else "（已經有了，沒有變）")


def daily() -> None:
    try:
        names = update_names()
    except Exception as e:  # noqa: BLE001
        print("標的清單抓取失敗，沿用舊的：", e); names = load_names()
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    # 交易日以個股日 K 的檔名為準：從最近 20 天裡最早缺的那天開始抓；都沒缺就從前一個交易日開始（順便看有沒有更正）
    trade = sorted(p.name[:10] for y in (int(today[:4]) - 1, int(today[:4])) for p in (ROOT / "data" / "ohlcv" / str(y)).glob("*.json.gz"))
    trade = [x for x in trade if x < today][-20:]
    miss = [x for x in trade if not path(x).exists()]
    a = min(miss + trade[-1:] + [today])
    try:
        got = {}
        while a <= today:
            b = min((date.fromisoformat(a) + timedelta(days=27)).isoformat(), today)
            got.update(site(a, b, names))
            a = (date.fromisoformat(b) + timedelta(days=1)).isoformat()
        if not got:
            raise RuntimeError("期交所網站沒有完整的資料")
    except Exception as e:  # noqa: BLE001
        print("期交所網站失敗，改用 OpenAPI：", e)
        try:
            got = openapi(names)
        except Exception as e2:  # noqa: BLE001
            # 期交所整個擋掉（2027-01-01 清晨網站、OpenAPI 都回 403）。沒有缺的日子時，這次只是重看前一天有沒有更正，
            # 下次執行會再看，不算失敗；有缺的日子才以錯誤結束。
            if not miss:
                print(f"::warning::期交所網站和 OpenAPI 都抓不到（{e2}），最近 20 個交易日沒有缺，這次先跳過")
                return
            raise SystemExit(f"期交所網站和 OpenAPI 都抓不到（{e2}），還缺 {miss}")
    store(got)
    left = [x for x in miss if not path(x).exists()]
    if left:
        raise SystemExit(f"還缺 {left}")


def rng(a: str, b: str) -> None:
    names, d, end = load_names(), date.fromisoformat(a), date.fromisoformat(b)
    while d <= end:
        last = min((d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1), end)
        store(site(d.isoformat(), last.isoformat(), names))
        d = last + timedelta(days=1)
        time.sleep(2)


if __name__ == "__main__":
    {"daily": daily, "range": rng}[sys.argv[1]](*sys.argv[2:])
