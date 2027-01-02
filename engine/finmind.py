"""FinMind 免費帳號拿得到、其他程式沒有抓的資料 → finmind-data 分支。欄位沿用 FinMind 的名稱。

分兩組，**授權不同，不能混**：
  public   來源是證交所、櫃買、期交所的政府開放資料（政府資料開放授權條款第 1 版）→ 這個 repo 的 finmind-data 分支
  private  其餘。FinMind 條款不准再散布 → 私人 repo tw-terminal 的 finmind-data 分支（那邊的 finmind.yml 用同一支程式）
要把一種資料移到 PUBLIC 之前，先在 data.gov.tw 找到它的授權，寫進 docs/finmind.md。

三種存法：
  表（table）      <名稱>.csv                      每次整份重抓
  序列（series）   <名稱>/<代號>.csv 或 <名稱>/<代號>/<年>.csv    只抓最近 OVERLAP 天，同一天以新抓的為準
  每日檔（days）   <名稱>/<年>/<日期>.parquet     缺哪天補哪天，額度或時間用完就停，下次接著補

用法（OUT 是 finmind-data 分支的資料夾）：
  python engine/finmind.py OUT                    每日更新 public，剩下的時間補歷史
  python engine/finmind.py OUT --set private      更新 private
  python engine/finmind.py OUT --minutes 20       補歷史最多跑 20 分鐘
  python engine/finmind.py OUT --only txo         只跑指定的資料（逗號分隔）
環境變數 FINMIND_TOKEN：有帶每小時 600 次，沒帶 300 次（public 一天約 75 次，不用帶）。
"""
from __future__ import annotations

import argparse
import calendar
import csv
import io
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

URL = "https://api.finmindtrade.com/api/v4/data"
TODAY = datetime.now(timezone(timedelta(hours=8))).date()
OVERLAP = 12          # 每次往回重抓幾天：晚公布的、更正過的都會補到
HISTORY = "2020-01-01"  # 每日檔（資料量大的）從這天開始
# 每日檔的欄位固定，來源多給的不存（2027-01-01 晚上 FinMind 的期貨、選擇權多了 best_bid、best_ask）
TXO_COLS = ["contract_date", "strike_price", "call_put", "open", "max", "min", "close", "volume", "settlement_price", "open_interest", "trading_session"]
BOOK_COLS = ["Time", "TotalBuyOrder", "TotalBuyVolume", "TotalSellOrder", "TotalSellVolume", "TotalDealOrder", "TotalDealVolume", "TotalDealMoney"]

FUT = "TX MTX TMF TE ZEF TF ZFF XIF GTF G2F E4F BTF SHF SOF SXF M1F UDF UNF SPF F1F TJF GDF TGF BRF XEF XBF XJF XAF RHF RTF".split()
FUT_INST = "TX MTX TMF TE ZEF TF ZFF XIF GTF G2F E4F BTF SHF SOF SXF M1F UDF UNF SPF F1F TJF STF ETF".split()
FX = "USD EUR JPY GBP CNY HKD AUD CAD CHF IDR KRW MYR NZD PHP SEK SGD THB VND ZAR".split()
BONDS = {f"US{n}{u[0]}": f"United States {n}-{u}" for n, u in
         [(1, "Month"), (2, "Month"), (3, "Month"), (6, "Month"), (1, "Year"), (2, "Year"), (3, "Year"), (5, "Year"), (7, "Year"), (10, "Year"), (20, "Year"), (30, "Year")]}


def traded(r: dict) -> bool:
    """期貨、選擇權：沒有成交也沒有未平倉的合約不存（選擇權一天約六千列，大半是空的）"""
    return bool(r["volume"] or r["open_interest"])


def ohlc(rows: list[dict]) -> list[dict]:
    """5 分鐘一筆的金價 → 每天的開高低收"""
    out: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["date"]):
        d, p = r["date"][:10], r["Price"]
        o = out.setdefault(d, {"date": d, "open": p, "high": p, "low": p, "close": p})
        o["high"], o["low"], o["close"] = max(o["high"], p), min(o["low"], p), p
    return list(out.values())


# 序列：名稱 → dataset、代號（檔名→data_id）、起點、排序欄位；year＝一年一檔；tw＝台股交易日每天都該有
SERIES = {
    "fut_daily": dict(ds="TaiwanFuturesDaily", ids=FUT, start="2014-01-01", key=["trading_session", "contract_date"], year=True, keep=traded, tw=True),
    "fut_inst": dict(ds="TaiwanFuturesInstitutionalInvestors", ids=FUT_INST, start="2010-01-01", key=["institutional_investors"], tw=True),
    "opt_inst": dict(ds="TaiwanOptionInstitutionalInvestors", ids=["TXO", "TEO", "TFO"], start="2010-01-01", key=["call_put", "institutional_investors"], tw=True),
    "fut_dealer": dict(ds="TaiwanFuturesDealerTradingVolumeDaily", ids=["TX", "MTX", "TMF", "TE", "TF"], start="2021-04-01", key=["is_after_hour", "dealer_code"], year=True, tw=True),
    "opt_dealer": dict(ds="TaiwanOptionDealerTradingVolumeDaily", ids=["TXO"], start="2021-04-01", key=["is_after_hour", "dealer_code"], year=True, tw=True),
    "total_return": dict(ds="TaiwanStockTotalReturnIndex", ids=["TAIEX", "TPEx"], start="2003-01-01", key=[], tw=True),
    "margin_total": dict(ds={"TWSE": "TaiwanStockTotalMarginPurchaseShortSale", "TPEx": "TaiwanStockTotalMarginPurchaseShortSaleTPEx"}, start="2001-01-01", key=["name"], tw=True),
    "inst_total": dict(ds={"TWSE": "TaiwanStockTotalInstitutionalInvestors", "TPEx": "TaiwanStockTotalInstitutionalInvestorsTPEx"}, start="2004-01-01", key=["name"], tw=True),
    "fx": dict(ds="TaiwanExchangeRate", ids=FX, start="2006-01-01", key=[]),
    "bond_us": dict(ds="GovernmentBondsYield", ids=BONDS, start="1990-01-01", key=[]),
    "rate": dict(ds="InterestRate", ids="FED BOE RBA PBOC BOC ECB RBNZ RBI CBR BCB BOJ SNB".split(), start="1982-01-01", key=[], rare=True),
    "oil": dict(ds="CrudeOilPrices", ids=["WTI", "Brent"], start="2000-01-01", key=[]),
    "gold": dict(ds={"XAU": "GoldPrice"}, start="2010-01-01", key=[], chunk=True, convert=ohlc),
    "gold_tpex": dict(ds="TaiwanGoldSpotPrice", ids=["AU9901"], start="2015-01-01", key=[]),
}
TABLES = {
    "stock_info": ("TaiwanStockInfo", ["stock_id", "industry_category", "type"]),
    "industry_history": ("TaiwanStockIndustryCategoryHistory", ["stock_id", "start_date", "seq"]),
    "delisting": ("TaiwanStockDelisting", ["date", "stock_id"]),
    "split": ("TaiwanStockSplitPrice", ["date", "stock_id"]),
    "par_change": ("TaiwanStockParValueChange", ["date", "stock_id"]),
    "active_etf": ("TaiwanStockActiveETFInfo", ["stock_id"]),
    "broker_branch": ("TaiwanSecuritiesTraderInfo", ["securities_trader_id"]),
    "futopt_code": ("TaiwanFutOptDailyInfo", ["type", "code"]),
}


PUBLIC = {"fut_daily", "fut_inst", "opt_inst", "txo", "orderbook", "total_return", "margin_total"}
SETS = {"public": PUBLIC, "private": {*SERIES, *TABLES} - PUBLIC}


class Quota(Exception):
    """這一小時的次數用完"""


class Api:
    def __init__(self, token: str = ""):
        self.s, self.n, self.stop, self.lock = requests.Session(), 0, False, threading.Lock()
        if token:
            self.s.headers["Authorization"] = f"Bearer {token}"

    def get(self, ds: str, **p) -> list[dict]:
        err = ""
        for i in range(4):
            if self.stop:
                raise Quota
            with self.lock:
                self.n += 1
            try:
                r = self.s.get(URL, params={"dataset": ds, **p}, timeout=90)
                j = r.json()
            except (requests.RequestException, ValueError) as e:
                err = type(e).__name__
            else:
                st = j.get("status", r.status_code)
                if st == 200 and isinstance(j.get("data"), list):
                    return j["data"]
                if st == 402 and i >= 1:     # 偶爾會誤報一次，第二次還是就真的用完
                    self.stop = True
                    raise Quota
                err = f"{st} {str(j.get('msg', ''))[:80]}"
                if st in (400, 401, 403):    # 參數錯、等級不夠、金鑰錯：重試沒有用
                    break
            time.sleep(4 * (i + 1))
        raise RuntimeError(err)


# ---------------------------------------------------------------- 檔案
def read(p: Path) -> list[dict]:
    return list(csv.DictReader(io.StringIO(p.read_text(encoding="utf-8")))) if p.exists() else []


def write(p: Path, rows: list[dict]) -> bool:
    """內容有變才寫"""
    b = io.StringIO()
    w = csv.DictWriter(b, list(rows[0]), lineterminator="\n")     # 欄位不一致會報錯，不會默默丟掉
    w.writeheader()
    w.writerows(rows)
    if p.exists() and p.read_text(encoding="utf-8") == b.getvalue():
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(b.getvalue(), encoding="utf-8")
    return True


def text(rows: list[dict]) -> list[dict]:
    return [{k: "" if v is None else str(v) for k, v in r.items()} for r in rows]


def same_columns(rows: list[dict], cols: list[str], name: str) -> list[dict]:
    """欄位固定成 cols：來源多給的不存（新舊資料的欄位才會一致），少了就報錯"""
    if lost := [c for c in cols if c not in rows[0]]:
        raise RuntimeError(f"{name} 少了欄位：{lost}")
    if extra := [c for c in rows[0] if c not in (*cols, "date", "option_id")]:
        print(f"  {name}：來源多了欄位 {extra}，不存")
    return [{c: r[c] for c in cols} for r in rows]


def merge(old: list[dict], new: list[dict], key: list[str], name: str) -> list[dict]:
    """重抓範圍內同一天以新的為準；新的沒有的日子保留舊的"""
    if old and new:
        old = same_columns(old, list(new[0]), f"{name} 舊檔")
    got = {r["date"] for r in new}
    gone = {r["date"] for r in old if r["date"] >= min(got)} - got if got else set()
    if gone:
        print(f"  {name}：這次沒有回 {sorted(gone)[:5]}，保留原本的")
    return sorted([r for r in old if r["date"] not in got] + new, key=lambda r: [r["date"], *(r[k] for k in key)])


# ---------------------------------------------------------------- 三種資料
def series(api: Api, out: Path, name: str, c: dict, code: str) -> str:
    """更新一個代號，回傳最後日期"""
    multi = isinstance(c["ds"], dict)
    ds = c["ds"][code] if multi else c["ds"]
    ids = c.get("ids")
    did = {} if multi else {"data_id": ids[code] if isinstance(ids, dict) else code}
    base = out / name / code if c.get("year") else None
    files = sorted(base.glob("????.csv")) if base else [out / name / f"{code}.csv"]
    last = max((r["date"] for r in (read(files[-1]) if files else [])), default="")
    a = date.fromisoformat(last) - timedelta(days=OVERLAP) if last else date.fromisoformat(c["start"])
    spans = [(a, None)]
    if c.get("chunk"):
        spans = [(max(a, date(y, 1, 1)), date(y, 12, 31)) for y in range(a.year, TODAY.year + 1)]
    new: list[dict] = []
    for s, e in spans:
        got = api.get(ds, **did, start_date=f"{s}", **({"end_date": f"{e}"} if e else {}))
        new += c["convert"](got) if "convert" in c else got
    top = max((r["date"] for r in new), default=last)       # 冷門商品可能整個月沒成交，停更要看過濾前的日期
    new = text([r for r in new if r["date"] >= f"{a}" and c.get("keep", bool)(r)])
    if not new:
        if not last:        # 清單上的代號都確認過有資料，第一次就空白＝來源有問題
            raise RuntimeError("沒有資料")
        return top
    if first := next((h for f in files if (h := read(f))), None):      # 欄位以最早的年度檔為準，跨年開新檔時也一樣
        new = same_columns(new, list(first[0]), f"{name}/{code}")
    groups: dict[Path, list[dict]] = {}
    for r in new:
        groups.setdefault(base / f"{r['date'][:4]}.csv" if base else files[0], []).append(r)
    for p, rows in groups.items():
        write(p, merge(read(p), rows, c["key"], f"{name}/{code}"))
    return max(last, top)


def table(api: Api, out: Path, name: str) -> None:
    ds, key = TABLES[name]
    rows = text(api.get(ds))
    p = out / f"{name}.csv"
    if name == "industry_history":      # 還有效的，結束日寫成最新一天，每天都會變；改成空白
        top = max(r["end_date"] for r in rows)
        rows = [r | {"end_date": "" if r["end_date"] == top else r["end_date"]} for r in rows]
    if name == "active_etf":            # date 是查詢日，不是資料內容
        rows = [{k: v for k, v in r.items() if k != "date"} for r in rows]
    n = len(read(p))
    if len(rows) < n * 0.9:
        raise RuntimeError(f"只回 {len(rows)} 列，原本 {n} 列，不覆蓋")
    write(p, sorted(rows, key=lambda r: [r[k] for k in key] + list(r.values())))


def save_day(p: Path, rows: list[dict]) -> bool:
    import pyarrow as pa
    import pyarrow.parquet as pq
    t = pa.Table.from_pylist(rows)
    if p.exists() and pq.read_table(p).equals(t):
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    # 累計數字用差分編碼，5 秒資料一天從 100 KB 降到 45 KB
    enc = {f.name: "DELTA_BINARY_PACKED" if pa.types.is_integer(f.type) else "DELTA_BYTE_ARRAY" for f in t.schema if not pa.types.is_floating(f.type)}
    pq.write_table(t, p, compression="zstd", compression_level=19, use_dictionary=False, column_encoding=enc)
    return True


def txo(api: Api, out: Path, a: date, b: date) -> int:
    """臺指選擇權每個履約價的日盤、夜盤行情，一次抓一段"""
    days: dict[str, list[dict]] = {}
    for r in api.get("TaiwanOptionDaily", data_id="TXO", start_date=f"{a}", end_date=f"{b}"):
        if traded(r):
            days.setdefault(r["date"], []).append(r)
    for d, rows in days.items():
        rows = same_columns(rows, TXO_COLS, f"txo {d}")
        rows.sort(key=lambda r: (r["trading_session"], r["contract_date"], r["call_put"], r["strike_price"]))
        save_day(out / "txo" / d[:4] / f"{d}.parquet", rows)
    return len(days)


def orderbook(api: Api, out: Path, d: str) -> bool:
    """上市每 5 秒的委託、成交累計。收盤那一筆還沒到就不存"""
    rows = sorted((r for r in api.get("TaiwanStockStatisticsOfOrderBookAndTrade", start_date=d) if r["date"] == d), key=lambda r: r["Time"])
    if len(rows) < 3000 or rows[-1]["Time"] < "13:30:00":
        print(f"  orderbook {d}：只有 {len(rows)} 筆，不存")
        return False
    rows = same_columns(rows, BOOK_COLS, f"orderbook {d}")
    save_day(out / "orderbook" / d[:4] / f"{d}.parquet", rows)
    return True


def have(out: Path, name: str) -> set[str]:
    return {p.stem for p in (out / name).glob("????/*.parquet")}


def backfill(api: Api, out: Path, todo: set[str], until: float) -> list[str]:
    """每日檔的歷史由新到舊補。交易日以三大法人期貨的日期為準。回傳最近缺的（最新一天可能還沒公布，不算）"""
    days = [d for d in sorted({r["date"] for r in read(out / "fut_inst" / "TX.csv")}, reverse=True) if d >= HISTORY]
    if not days:
        raise RuntimeError("沒有交易日曆（fut_inst/TX.csv）")
    tried = out / "no_data.csv"        # 來源真的沒有的日子，試過 3 次就不再試
    miss = {(r["name"], r["day"]): int(r["tries"]) for r in read(tried)}

    def note(name: str, d: str) -> None:
        if d < f"{TODAY - timedelta(days=OVERLAP)}":
            miss[name, d] = miss.get((name, d), 0) + 1

    try:
        if "orderbook" in todo:        # 先做：它的每日更新就在這裡（由新到舊），不能被 txo 補歷史用完時間
            old = {d for d in have(out, "orderbook") if d < f"{TODAY - timedelta(days=OVERLAP)}"}       # 最近幾天一律重抓，來源更正才會跟上
            gap = sorted({d for d in days if miss.get(("orderbook", d), 0) < 3} - old, reverse=True)

            def one(d: str) -> None:
                if time.time() < until and not orderbook(api, out, d):
                    note("orderbook", d)

            with ThreadPoolExecutor(4) as ex:
                list(ex.map(one, gap))
        if "txo" in todo:
            gap = {d for d in days if miss.get(("txo", d), 0) < 3} - have(out, "txo")
            for ym in sorted({d[:7] for d in gap}, reverse=True):
                if time.time() > until:
                    break
                y, m = int(ym[:4]), int(ym[5:])
                txo(api, out, date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]))
                for d in {d for d in gap if d[:7] == ym} - have(out, "txo"):
                    note("txo", d)
    finally:
        if miss:
            write(tried, [{"name": n, "day": d, "tries": str(t)} for (n, d), t in sorted(miss.items())])
        for name in sorted(todo & {"txo", "orderbook"}):
            left = {d for d in days if miss.get((name, d), 0) < 3} - have(out, name)
            print(f"{name}：{HISTORY} 起 {len(days)} 個交易日，還缺 {len(left)} 天")
    return [f"{name} 缺 {'、'.join(sorted(lost))}" for name in sorted(todo & {"txo", "orderbook"}) if (lost := set(days[1:10]) - have(out, name))]


def stale(last: dict[tuple[str, str], str]) -> list[str]:
    """抓取成功但資料停在很久以前，也算錯"""
    bad, tw = [], [d for (n, _), d in last.items() if SERIES[n].get("tw") and d]
    top = min(max(tw), f"{TODAY}") if tw else ""
    for (n, code), d in sorted(last.items()):
        c = SERIES[n]
        if c.get("rare") or not d:
            continue
        ref, tol = (top, 5) if c.get("tw") else (f"{TODAY}", 15)     # 國外資料：原油常晚一週，春節前後再多留幾天
        if date.fromisoformat(d) < date.fromisoformat(ref) - timedelta(days=tol):
            bad.append(f"{n}/{code} 停在 {d}")
    if top and date.fromisoformat(top) < TODAY - timedelta(days=14):
        bad.append(f"台股資料全部停在 {top}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--minutes", type=float, default=3, help="補歷史最多跑幾分鐘")
    ap.add_argument("--set", choices=SETS, default="public")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    names = set(a.only.split(",")) if a.only else SETS[a.set]
    if unknown := names - SETS[a.set]:
        ap.error(f"{a.set} 沒有這種資料：{unknown}")
    token = os.environ.get("FINMIND_TOKEN", "").strip()
    api, bad, last = Api(token), [], {}
    print("有帶金鑰" if token else "沒有帶金鑰（每小時 300 次）")

    jobs = [(n, code) for n, c in SERIES.items() if n in names for code in (c["ds"] if isinstance(c["ds"], dict) else c["ids"])]
    jobs += [(n, "") for n in TABLES if n in names]
    if "txo" in names:
        jobs.append(("txo", ""))

    def run(job: tuple[str, str]) -> None:
        n, code = job
        try:
            if n == "txo":
                got = [d for d in have(a.out, "txo") if d <= f"{TODAY}"]
                start = min(TODAY, date.fromisoformat(max(got))) if got else TODAY      # 停跑很久也接得上
                txo(api, a.out, start - timedelta(days=OVERLAP), TODAY + timedelta(days=OVERLAP))    # 
            elif n in TABLES:
                table(api, a.out, n)
            else:
                last[job] = series(api, a.out, n, SERIES[n], code)
        except Quota:
            bad.append(f"{n}/{code} 次數用完")
        except Exception as e:  # noqa: BLE001  一個失敗不影響其他
            bad.append(f"{n}/{code} {type(e).__name__} {e}"[:200])

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(run, jobs))
    print(f"每日更新 {len(jobs)} 項，失敗 {len(bad)} 項，用了 {api.n} 次")
    bad += stale(last)
    if not api.stop and names & {"txo", "orderbook"}:
        try:
            bad += backfill(api, a.out, names, time.time() + a.minutes * 60)
        except Quota:
            print("補歷史：這一小時的次數用完，下次接著補")
        except Exception as e:  # noqa: BLE001
            bad.append(f"補歷史 {type(e).__name__} {e}"[:200])
    print(f"共用 {api.n} 次")
    for b in bad:
        print("✗", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
