"""美股熱力圖：標普 500 全部成分股 → data/us/heatmap.json。做法跟 Finviz、TradingView、富途一樣：依產業分區、格子大小＝市值、顏色＝漲跌。
- 成分股、GICS 產業：github.com/datasets/s-and-p-500-companies（整理自維基百科，隨成分股調整更新）
- 市值大小：SPY 每日持股權重（State Street 官方檔）；標普 500 是市值加權，權重就是流通市值的比例
- 收盤：Yahoo。跟類股頁的成分股清單（groups.json）完全分開。"""
import csv, io, json, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from us_common import last_closed

OUT = Path(__file__).resolve().parents[1] / "data" / "us" / "heatmap.json"
LIST = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
SPY = "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx"
KEEP = 60

SECTOR = {"Information Technology": "資訊科技", "Communication Services": "通訊服務", "Consumer Discretionary": "非必需消費",
          "Consumer Staples": "必需消費", "Financials": "金融", "Health Care": "醫療保健", "Industrials": "工業", "Energy": "能源",
          "Materials": "原物料", "Utilities": "公用事業", "Real Estate": "房地產"}
# 產業裡再分小類：GICS 子產業名稱含有關鍵字就歸到那一類，由上往下比對，都沒中就是「其他」
SUB = {
    "資訊科技": [("半導體設備", "Semiconductor Materials"), ("半導體", "Semiconductors"), ("軟體", "Software"), ("硬體、儲存", "Technology Hardware"),
              ("網通設備", "Communications Equipment"), ("電子零組件", "Electronic|Technology Distributors"), ("IT 服務", "IT Consulting|Internet Services")],
    "通訊服務": [("網路平台", "Interactive Media"), ("電信", "Telecommunication"), ("媒體娛樂", "")],
    "非必需消費": [("電商百貨", "Broadline"), ("汽車", "Automobile|Automotive Parts"), ("餐飲", "Restaurants"), ("旅遊休閒", "Hotels|Casinos|Leisure"),
               ("零售", "Retail|Distributors"), ("服飾家居", "")],
    "必需消費": [("量販超市", "Retail|Food Distributors"), ("飲料", "Beverages|Distillers|Brewers"), ("菸草", "Tobacco"), ("日用品", "Household|Personal"), ("食品", "")],
    "金融": [("銀行", "Banks$"), ("支付", "Transaction"), ("保險", "Insurance|Reinsurance"), ("資產管理", "Asset Management"), ("券商投行", "Investment Banking"),
           ("交易所、數據", "Exchanges"), ("綜合控股", "Multi-Sector"), ("消費金融", "")],
    "醫療保健": [("製藥", "Pharmaceuticals"), ("生技", "Biotechnology"), ("醫材", "Equipment|Supplies"), ("生命科學", "Life Sciences"), ("醫療服務", "")],
    "工業": [("航太國防", "Aerospace"), ("機械", "Machinery"), ("電氣設備", "Electrical"), ("運輸", "Transportation|Airlines|Air Freight"),
           ("建材工程", "Building|Construction"), ("綜合工業", "Conglomerates"), ("商業服務", "")],
    "能源": [("綜合石油", "Integrated"), ("探勘生產", "Exploration"), ("油服、管線、煉油", "")],
    "原物料": [("化學", "Chemicals|Gases"), ("金屬礦業", "Copper|Gold|Steel|Silver|Aluminum|Metals"), ("包裝建材", "")],
}


def get(url):
    ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
    return urllib.request.urlopen(urllib.request.Request(url, headers=ua), timeout=60).read()


def sub_of(sector, sub):
    for name, keys in SUB.get(sector, []):
        if any(sub.endswith(k[:-1]) if k.endswith("$") else k in sub for k in keys.split("|")):
            return name
    return ""


def weights():
    """SPY 持股 → {代號: 權重 %}"""
    import openpyxl
    rows = list(openpyxl.load_workbook(io.BytesIO(get(SPY)), read_only=True).active.iter_rows(values_only=True))
    h = next(i for i, r in enumerate(rows) if r and "Ticker" in r and "Weight" in r)
    t, w = rows[h].index("Ticker"), rows[h].index("Weight")
    return {str(r[t]).strip(): float(r[w]) for r in rows[h + 1:] if len(r) > w and r[t] and r[w]}


def main(yahoo, last):
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    end = last_closed()
    if old.get("as_of") == end and all(r["c"][-1] for r in old["rows"]):
        print("熱力圖已經是最新"); return
    prev = {r["s"]: r for r in old.get("rows", [])}
    meta = {r["Symbol"].replace(".", "-"): r for r in csv.DictReader(io.StringIO(get(LIST).decode()))}
    try:
        wt = {k.replace(".", "-"): v for k, v in weights().items()}
    except Exception as e:  # noqa: BLE001
        print("SPY 權重抓不到，沿用上次的：", e)
        wt = {s: r["w"] for s, r in prev.items()}
    if len(wt) < 400:
        raise RuntimeError(f"權重只有 {len(wt)} 檔")

    def close(s):
        for _ in range(2):
            try:
                c = {d: v[3] for d, v in yahoo(s).items()}
                d, p = last.get(s, ("", 0))
                return c if d in c or not d or d > end else c | {d: p}
            except Exception as e:  # noqa: BLE001
                err = e
        print(f"熱力圖 {s} 失敗：{err}")
        return {}

    syms = [s for s in meta if s in wt]
    with ThreadPoolExecutor(6) as ex:
        px = dict(zip(syms, ex.map(close, syms)))
    cnt = {}
    for r in px.values():
        for d in r:
            cnt[d] = cnt.get(d, 0) + 1
    days = sorted(d for d, n in cnt.items() if n > len(syms) / 2)[-KEEP:]
    if len(days) < 30:
        raise RuntimeError("Yahoo 大多抓不到")
    if days[-1] < old.get("as_of", ""):
        raise RuntimeError(f"只抓到 {days[-1]}，比現有的舊")
    old_px = {s: dict(zip(old["days"], r["c"])) for s, r in prev.items()}
    out = []
    for s in syms:
        c = [px[s].get(d) or old_px.get(s, {}).get(d) for d in days]
        sec = SECTOR.get(meta[s]["GICS Sector"], meta[s]["GICS Sector"])
        out.append({"s": s, "n": meta[s]["Security"], "g": sec, "i": sub_of(sec, meta[s]["GICS Sub-Industry"]), "w": round(wt[s], 4),
                    "c": [None if x is None else round(x, 2) for x in c]})
    out.sort(key=lambda r: -r["w"])
    OUT.write_text(json.dumps({"as_of": days[-1], "days": days, "rows": out}, ensure_ascii=False, separators=(",", ":")))
    print(f"熱力圖 {days[-1]}：{len(out)} 檔；SPY 沒有權重 {sorted(set(meta) - set(wt))}；SPY 有但清單沒有 {sorted(set(wt) - set(meta))[:20]}；"
          f"最後一天缺 {[r['s'] for r in out if r['c'][-1] is None] or '無'}")
