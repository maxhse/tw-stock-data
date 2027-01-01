"""美股共用小工具：判斷某一天的美股收盤了沒、用 FinMind 補 Yahoo 漏掉的日子。"""
import json, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, time as clock, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def last_closed(now=None):
    """最近一個「已經收盤」的美東日期（YYYY-MM-DD，不管是不是休市日）。
    16:00 收盤，留 20 分鐘讓收盤價定下來；比這天新的 K 棒都是盤中價，不能當收盤存。"""
    now = (now or datetime.now(NY)).astimezone(NY)
    d = now.date() if now.time() >= clock(16, 20) else now.date() - timedelta(days=1)
    return f"{d:%Y-%m-%d}"


def finmind_rows(dataset, sym, start, tries=4, end=None):
    """FinMind（免金鑰）→ 原始資料列。沒註冊時偶爾會回「次數用完」，隔幾秒重試就會過。"""
    url = "https://api.finmindtrade.com/api/v4/data?" + urllib.parse.urlencode(
        {"dataset": dataset, "data_id": sym, "start_date": start, **({"end_date": end} if end else {})})
    for i in range(tries):
        try:
            return json.loads(urllib.request.urlopen(url, timeout=30).read()).get("data", [])
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            if i == tries - 1:
                raise
            print(f"finmind {sym} 重試：{e}")
            time.sleep(5 * (i + 1))


def finmind(sym, start):
    """美股日線 → {日期: 收盤}，只含已收盤的日子"""
    end = last_closed()
    return {r["date"]: float(r["Close"]) for r in finmind_rows("USStockPrice", sym, start) if r["Close"] and r["date"] <= end}
