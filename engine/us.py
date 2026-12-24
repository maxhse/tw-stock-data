"""美股分頁：指數、類股 ETF、類股成分股（data/us/groups.json）的近 60 天開高低收，加美國公債殖利率 → data/us/latest.json（水位模型不讀）。
最後順便做熱力圖（us_heatmap.py → data/us/heatmap.json）和每檔的日 K（us_k.py → data/us/k/、k_new.json）。
股價先用 Yahoo，缺的日子沿用上次存的，再缺才用 FinMind；公債用美國財政部，失敗改用 FinMind。漲跌幅由網站自己算。"""
import csv, io, json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import us_heatmap, us_k
from us_common import NY, finmind_rows, last_closed

OUT = Path(__file__).resolve().parents[1] / "data" / "us" / "latest.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
KEEP = 60   # 每檔留幾個交易日

# (Yahoo 代號, 名稱)
INDEX = [("^GSPC", "標普500"), ("^IXIC", "那斯達克"), ("^DJI", "道瓊"), ("^SOX", "費城半導體"), ("^VIX", "VIX 恐慌指數")]
ETF = [("SMH", "半導體"), ("IGV", "軟體"), ("XLC", "通訊服務"), ("XLY", "非必需消費"), ("XLP", "必需消費"),
       ("XLF", "金融"), ("XLV", "醫療"), ("XLI", "工業"), ("ITA", "國防航太"), ("XLE", "能源"), ("XLB", "原物料"),
       ("XLU", "公用事業"), ("XLRE", "房地產")]
TENORS = ["2", "5", "10", "20", "30"]
GROUPS = json.loads((OUT.parent / "groups.json").read_text())   # 類股頁的產業、題材成分股和個股中文名稱，Max 在網站上改
MEMBERS = [q for g in GROUPS["ind"] + GROUPS["theme"] for q in g["syms"]]
SYMS = list(dict.fromkeys([s for s, _ in INDEX + ETF] + MEMBERS))
LONG = {}   # Yahoo 的公司全名，沒有中文名稱時用
GOT = {}    # 這次抓到的近半年 K 棒，日 K 歷史檔直接拿來接
LAST = {}   # Yahoo 報價裡的最新成交（美東日期, 價格）。日線最後一天偶爾是空值，熱力圖拿這個補


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()


def bar(o, h, l, c, v):
    """開盤價來源不同，偶爾會超出高低一點點，把高低撐到包住開收"""
    o = o or c
    return o, max(o, h, c), min(o, l, c), c, v or 0


def yahoo(sym, start=None):
    """→ {日期: (開, 高, 低, 收, 量)}，只含已收盤的日子。沒給 start 就是近半年"""
    span = f"period1={int(datetime.fromisoformat(start).timestamp())}&period2={int(time.time())}" if start else "range=6mo"
    r = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?{span}&interval=1d"))["chart"]["result"][0]
    q, end, out = r["indicators"]["quote"][0], last_closed(), {}
    LONG[sym] = r["meta"].get("longName") or r["meta"].get("shortName") or sym
    if r["meta"].get("regularMarketPrice"):
        LAST[sym] = f"{datetime.fromtimestamp(r['meta']['regularMarketTime'], NY):%Y-%m-%d}", r["meta"]["regularMarketPrice"]
    for t, o, h, l, c, v in zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"]):
        d = f"{datetime.fromtimestamp(t, NY):%Y-%m-%d}"
        if c and h and l and d <= end:
            out[d] = bar(o, h, l, c, v)
    if not start:
        GOT[sym] = out
    return out


def one(sym):
    for i in range(3):
        try:
            return yahoo(sym)
        except Exception as e:  # noqa: BLE001
            print(f"{sym} yahoo 失敗：{e}"); time.sleep(2 * (i + 1))
    return {}


def finmind_k(sym, start):
    end = last_closed()
    return {r["date"]: bar(r["Open"], r["High"], r["Low"], r["Close"], r["Volume"])
            for r in finmind_rows("USStockPrice", sym, start) if r["Close"] and r["date"] <= end}


def fill(rows, src, days):
    """用 src 補 rows 缺的日子。股票分割後兩邊的價格基準可能不同，用最近的共同日期換算。回傳補了幾天"""
    both = sorted(set(rows) & set(src))
    n = 0
    for d in days:
        if d in rows or d not in src:
            continue
        k = 1.0
        if both:
            near = min(both, key=lambda x: abs((datetime.fromisoformat(x) - datetime.fromisoformat(d)).days))
            k = rows[near][3] / src[near][3]
            k = 1.0 if abs(k - 1) < 0.02 else k
        o, h, l, c, v = src[d]
        rows[d] = (o * k, h * k, l * k, c * k, v / k); n += 1
    return n


def old_rows(old):
    """上次存的檔 → {代號: {日期: (開, 高, 低, 收, 量)}}（沒存量，用 0 代替）"""
    out = {}
    for r in old.get("index", []) + old.get("etf", []) + old.get("stocks", []):
        out[r["s"]] = {d: (o, h, l, c, 0) for d, o, h, l, c in zip(old["days"], r["o"], r["h"], r["l"], r["c"]) if c is not None}
    return out


def bonds(old):
    """美國財政部每日殖利率（美東 18:00 左右公布）→ {days, rows:[{t, y}]}"""
    got = {t: {} for t in TENORS}
    y = datetime.now(NY).year
    try:
        for yr in (y - 1, y):
            url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                   f"{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&page&_format=csv")
            for r in csv.DictReader(io.StringIO(get(url).decode())):
                d = f"{datetime.strptime(r['Date'], '%m/%d/%Y'):%Y-%m-%d}"
                for t in TENORS:
                    if r.get(f"{t} Yr"):
                        got[t][d] = float(r[f"{t} Yr"])
    except Exception as e:  # noqa: BLE001
        print("財政部殖利率失敗，改用 FinMind：", e)
        start = f"{datetime.now(NY) - timedelta(days=120):%Y-%m-%d}"
        for t in TENORS:
            try:
                got[t].update({r["date"]: float(r["value"]) for r in finmind_rows("GovernmentBondsYield", f"United States {t}-Year", start)})
            except Exception as e2:  # noqa: BLE001
                print(f"{t} 年期 FinMind 失敗：{e2}")
    for r in old.get("rows", []):
        for d, v in zip(old["days"], r["y"]):
            if v is not None:
                got[r["t"]].setdefault(d, v)
    days = sorted(set().union(*got.values()))[-KEEP:]
    return {"days": days, "rows": [{"t": t, "y": [got[t].get(d) for d in days]} for t in TENORS]}


def main():
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    with ThreadPoolExecutor(4) as ex:
        data = dict(zip(SYMS, ex.map(one, SYMS)))
    start = f"{datetime.now(NY) - timedelta(days=120):%Y-%m-%d}"
    spx = {}
    try:
        spx = finmind_k("^GSPC", start)   # Yahoo 偶爾整天沒有值，用另一個來源的日期對交易日曆
    except Exception as e:  # noqa: BLE001
        print("finmind 交易日曆失敗：", e)
    cnt = {}
    for rows in data.values():
        for d in rows:
            cnt[d] = cnt.get(d, 0) + 1
    days = sorted({d for d, n in cnt.items() if n > len(SYMS) / 2} | set(spx))
    if not days:
        print("Yahoo 和 FinMind 都抓不到，沿用既有資料"); return 1
    days = sorted(set(days) | set(old.get("days", [])))[-KEEP:]
    # 缺的日子：先沿用上次存的，再缺才問 FinMind（免得每天為同一個缺口重抓）
    prev, filled = old_rows(old), 0
    for s in SYMS:
        fill(data[s], prev.get(s, {}), days)
        if any(d not in data[s] for d in days):
            try:
                filled += fill(data[s], finmind_k(s, days[0]), days)
            except Exception as e:  # noqa: BLE001
                print(f"{s} FinMind 補缺失敗：{e}")
    lack = [s for s in SYMS if days[-1] not in data[s]]
    print(f"FinMind 補 {filled} 格；最後一天缺 {lack or '無'}")
    if len(lack) > len(SYMS) / 2:
        print(f"{days[-1]} 缺太多，沿用既有資料"); return 1

    def pack(items):
        out = []
        for s, n in items:
            k = [data[s].get(d) for d in days]
            if any(k):
                out.append({"s": s, "n": n} | {f: [None if x is None else round(x[i], 2) for x in k] for i, f in enumerate("ohlc")})
        return out

    old_n = {r["s"]: r["n"] for r in old.get("stocks", [])}
    names = GROUPS["names"]
    doc = {"as_of": days[-1], "days": days, "index": pack(INDEX), "etf": pack(ETF),
           "stocks": pack([(s, names.get(s) or LONG.get(s) or old_n.get(s, s)) for s in dict.fromkeys(MEMBERS)]),
           "bonds": bonds(old.get("bonds", {}))}
    none = [s for s in dict.fromkeys(MEMBERS) if not data[s]]
    doc["none"] = none   # 網站用來提示「查無這個代號」
    if none:
        print("查無資料的代號：", none)
    if old.get("as_of", "") > doc["as_of"]:
        print("比現有的舊，不覆蓋"); return 0
    old.pop("updated_at", None)
    if old == doc:
        print(f"沒有變化（{doc['as_of']}）"); return 0
    doc["updated_at"] = datetime.now(NY).isoformat(timespec="seconds")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
    print(f"美股 {doc['as_of']}：{len(SYMS)} 檔、{len(days)} 天；公債到 {doc['bonds']['days'][-1] if doc['bonds']['days'] else '無'}")
    return 0


if __name__ == "__main__":
    rc = main()
    try:
        us_heatmap.main(yahoo, LAST)
    except Exception as e:  # noqa: BLE001  熱力圖失敗不影響其他資料，網站繼續用上一份
        print("熱力圖失敗，沿用上一份：", e)
    try:
        heat = json.loads(us_heatmap.OUT.read_text())
        us_k.main(list(dict.fromkeys(SYMS + [r["s"] for r in heat["rows"]])), GOT, json.loads(OUT.read_text())["as_of"], yahoo)
    except Exception as e:  # noqa: BLE001
        print("日 K 歷史失敗，明天再補：", e)
    sys.exit(rc)
