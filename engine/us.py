"""美股分頁：指數、類股 ETF、各產業和題材主要個股的近 60 天開高低收，加美國公債殖利率 → data/us/latest.json（水位模型不讀）。
股價先用 Yahoo，缺的日子沿用上次存的，再缺才用 FinMind；公債用美國財政部，失敗改用 FinMind。漲跌幅由網站自己算。"""
import csv, io, json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from us_common import NY, finmind_rows, last_closed

OUT = Path(__file__).resolve().parents[1] / "data" / "us" / "latest.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
KEEP = 60   # 每檔留幾個交易日

# 要改清單只改這裡，網站照這個檔顯示。(Yahoo 代號, 名稱)
INDEX = [("^GSPC", "標普500"), ("^IXIC", "那斯達克"), ("^DJI", "道瓊"), ("^SOX", "費城半導體"), ("^VIX", "VIX 恐慌指數")]
ETF = [("SMH", "半導體"), ("IGV", "軟體"), ("XLC", "通訊服務"), ("XLY", "非必需消費"), ("XLP", "必需消費"),
       ("XLF", "金融"), ("XLV", "醫療"), ("XLI", "工業"), ("ITA", "國防航太"), ("XLE", "能源"), ("XLB", "原物料"),
       ("XLU", "公用事業"), ("XLRE", "房地產")]
GROUPS = [   # 產業：熱力圖和類股頁，每檔只屬於一個產業
    ("semi", "半導體", [("NVDA", "輝達"), ("TSM", "台積電ADR"), ("AVGO", "博通"), ("AMD", "超微"), ("INTC", "英特爾"), ("MRVL", "邁威爾"),
                     ("ARM", "安謀"), ("QCOM", "高通"), ("TXN", "德儀"), ("ADI", "亞德諾"), ("ASML", "艾司摩爾"), ("AMAT", "應材"),
                     ("LRCX", "科林研發"), ("KLAC", "科磊")]),
    ("mem", "記憶體、儲存", [("MU", "美光"), ("SNDK", "SanDisk"), ("WDC", "威騰"), ("STX", "希捷")]),
    ("optic", "光通訊、網通", [("LITE", "Lumentum"), ("COHR", "Coherent"), ("GLW", "康寧"), ("ANET", "Arista"), ("CRDO", "Credo"),
                         ("CIEN", "Ciena"), ("CSCO", "思科")]),
    ("hw", "硬體、伺服器、電源", [("AAPL", "蘋果"), ("DELL", "戴爾"), ("SMCI", "美超微"), ("HPE", "慧與"), ("VRT", "維諦"), ("ETN", "伊頓")]),
    ("soft", "軟體", [("MSFT", "微軟"), ("ORCL", "甲骨文"), ("PLTR", "Palantir"), ("CRM", "Salesforce"), ("NOW", "ServiceNow"),
                    ("ADBE", "Adobe"), ("SNOW", "Snowflake"), ("CRWD", "CrowdStrike"), ("PANW", "Palo Alto")]),
    ("net", "網路、媒體", [("GOOGL", "Alphabet"), ("META", "Meta"), ("NFLX", "Netflix"), ("DIS", "迪士尼"), ("TMUS", "T-Mobile")]),
    ("disc", "非必需消費", [("AMZN", "亞馬遜"), ("TSLA", "特斯拉"), ("HD", "家得寶"), ("MCD", "麥當勞"), ("NKE", "耐吉"), ("SBUX", "星巴克"), ("BKNG", "Booking")]),
    ("stap", "必需消費", [("WMT", "沃爾瑪"), ("COST", "好市多"), ("PG", "寶僑"), ("KO", "可口可樂"), ("PEP", "百事"), ("PM", "菲利普莫里斯")]),
    ("fin", "金融", [("JPM", "摩根大通"), ("BAC", "美國銀行"), ("WFC", "富國"), ("GS", "高盛"), ("MS", "摩根士丹利"), ("V", "Visa"),
                   ("MA", "萬事達"), ("BRK-B", "波克夏")]),
    ("health", "醫療", [("LLY", "禮來"), ("UNH", "聯合健康"), ("JNJ", "嬌生"), ("ABBV", "艾伯維"), ("MRK", "默克"), ("PFE", "輝瑞"),
                      ("TMO", "賽默飛"), ("AMGN", "安進")]),
    ("ind", "工業", [("GE", "奇異航太"), ("CAT", "開拓重工"), ("GEV", "GE Vernova"), ("HON", "漢威"), ("UNP", "聯合太平洋"), ("UPS", "優比速"), ("DE", "強鹿")]),
    ("def", "國防航太", [("BA", "波音"), ("RTX", "雷神"), ("LMT", "洛馬"), ("NOC", "諾格"), ("GD", "通用動力")]),
    ("ener", "能源", [("XOM", "艾克森美孚"), ("CVX", "雪佛龍"), ("COP", "康菲"), ("SLB", "SLB"), ("OXY", "西方石油")]),
    ("mat", "原物料", [("LIN", "林德"), ("FCX", "自由港"), ("NEM", "紐蒙特"), ("SHW", "宣偉")]),
    ("util", "公用事業", [("NEE", "新紀元"), ("CEG", "Constellation"), ("VST", "Vistra"), ("SO", "南方電力"), ("DUK", "杜克能源")]),
    ("re", "房地產", [("PLD", "普洛斯"), ("AMT", "美國電塔"), ("EQIX", "Equinix"), ("WELL", "Welltower")]),
]
THEMES = [   # 題材：類股頁，同一檔可以出現在好幾個題材。名稱沿用 GROUPS，GROUPS 沒有的寫在 EXTRA
    ("aichip", "AI 晶片", "NVDA AMD AVGO MRVL ARM ALAB CBRS"),
    ("foundry", "晶圓代工", "TSM INTC UMC GFS"),
    ("hbm", "記憶體、儲存", "MU SNDK WDC STX RMBS SIMO"),
    ("equip", "半導體設備", "ASML AMAT LRCX KLAC TER ONTO"),
    ("osat", "封裝測試", "ASX AMKR TER FORM KLIC AEHR"),
    ("psemi", "功率、車用半導體", "ON STM NXPI MCHP TXN NVTS"),
    ("cpo", "光通訊、CPO", "LITE COHR AAOI FN CIEN CRDO GLW"),
    ("server", "AI 伺服器", "DELL SMCI HPE CLS FLEX JBL"),
    ("pcb", "PCB、連接器", "TTMI SANM APH TEL"),
    ("power", "電源、散熱", "VRT ETN NVT MPWR VICR MOD"),
    ("csp", "雲端大廠", "MSFT AMZN GOOGL META ORCL"),
    ("neo", "AI 算力租賃", "CRWV NBIS IREN APLD DOCN"),
    ("ai", "AI 模型、應用", "ANT PLTR SNOW APP CRM NOW"),
    ("sec", "資安", "CRWD PANW FTNT ZS NET OKTA"),
    ("grid", "電網、發電設備", "GEV BE PWR HUBB CMI"),
    ("nuke", "核能", "CEG VST CCJ BWXT OKLO SMR LEU"),
    ("solar", "太陽能", "FSLR NXT ENPH SEDG RUN"),
    ("quant", "量子電腦", "IONQ RGTI QBTS QUBT IBM"),
    ("space", "太空、低軌衛星", "SPCX RKLB ASTS PL LUNR"),
    ("drone", "無人機", "AVAV KTOS ONDS RCAT"),
    ("robot", "機器人、自動化", "TSLA ISRG ROK SYM SERV"),
    ("ev", "電動車", "TSLA RIVN LCID NIO XPEV LI"),
    ("crypto", "加密貨幣", "COIN MSTR HOOD CRCL MARA RIOT"),
    ("glp", "減肥藥", "LLY NVO VKTX AMGN"),
    ("bio", "生技", "MRNA VRTX REGN GILD TWST"),
    ("rare", "稀土、關鍵金屬", "MP USAR CRML UUUU ALB"),
    ("metal", "銅、黃金", "FCX SCCO NEM B AEM"),
    ("china", "中概股", "BABA PDD JD BIDU"),
    ("adr", "台股 ADR", "TSM UMC ASX CHT HIMX SIMO"),
]
EXTRA = {   # 只出現在題材裡的個股
    "ALAB": "Astera Labs", "CBRS": "Cerebras", "UMC": "聯電ADR", "GFS": "格羅方德", "RMBS": "Rambus", "SIMO": "慧榮",
    "TER": "泰瑞達", "ONTO": "Onto", "ASX": "日月光ADR", "AMKR": "艾克爾", "FORM": "FormFactor", "KLIC": "庫力索法", "AEHR": "Aehr",
    "ON": "安森美", "STM": "意法半導體", "NXPI": "恩智浦", "MCHP": "微芯", "NVTS": "納微", "AAOI": "應用光電", "FN": "Fabrinet",
    "CLS": "天弘", "FLEX": "偉創力", "JBL": "捷普", "TTMI": "TTM", "SANM": "新美亞", "APH": "安費諾", "TEL": "泰科電子",
    "NVT": "nVent", "MPWR": "芯源系統", "VICR": "Vicor", "MOD": "Modexus", "CRWV": "CoreWeave", "NBIS": "Nebius", "IREN": "IREN",
    "APLD": "Applied Digital", "DOCN": "DigitalOcean", "ANT": "Anthropic", "APP": "AppLovin", "FTNT": "Fortinet", "ZS": "Zscaler",
    "NET": "Cloudflare", "OKTA": "Okta", "BE": "Bloom Energy", "PWR": "Quanta Services", "HUBB": "Hubbell", "CMI": "康明斯", "CCJ": "Cameco",
    "BWXT": "BWXT", "OKLO": "Oklo", "SMR": "NuScale", "LEU": "Centrus", "FSLR": "第一太陽能", "NXT": "Nextpower", "ENPH": "Enphase",
    "SEDG": "SolarEdge", "RUN": "Sunrun", "IONQ": "IonQ", "RGTI": "Rigetti", "QBTS": "D-Wave", "QUBT": "Quantum Comp.", "IBM": "IBM",
    "SPCX": "SpaceX", "RKLB": "Rocket Lab", "ASTS": "AST SpaceMobile", "PL": "Planet Labs", "LUNR": "Intuitive M.", "AVAV": "AeroVironment",
    "KTOS": "Kratos", "ONDS": "Ondas", "RCAT": "Red Cat", "ISRG": "直覺手術", "ROK": "洛克威爾", "SYM": "Symbotic", "SERV": "Serve Robotics",
    "RIVN": "Rivian", "LCID": "Lucid", "NIO": "蔚來", "XPEV": "小鵬", "LI": "理想", "COIN": "Coinbase", "MSTR": "Strategy", "HOOD": "Robinhood",
    "CRCL": "Circle", "MARA": "MARA", "RIOT": "Riot", "NVO": "諾和諾德", "VKTX": "Viking", "MRNA": "莫德納", "VRTX": "福泰", "REGN": "再生元",
    "GILD": "吉利德", "TWST": "Twist", "MP": "MP Materials", "USAR": "USA Rare Earth", "CRML": "Critical Metals", "UUUU": "Energy Fuels",
    "ALB": "雅保", "SCCO": "南方銅業", "B": "巴里克", "AEM": "伊格爾", "BABA": "阿里巴巴", "PDD": "拼多多", "JD": "京東", "BIDU": "百度",
    "CHT": "中華電ADR", "HIMX": "奇景",
}
TECH = set("semi mem optic hw soft net "   # 類股頁左側列表分兩段：這些是科技類，其他是非科技
           "aichip foundry hbm equip osat psemi cpo server pcb power csp neo ai sec quant space drone robot adr".split())
TENORS = ["2", "5", "10", "20", "30"]
SYMS = list(dict.fromkeys(s for _, items in [("", INDEX), ("", ETF)] + [(g, it) for g, _, it in GROUPS] for s, _ in items) | dict.fromkeys(EXTRA))


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()


def bar(o, h, l, c, v):
    """開盤價來源不同，偶爾會超出高低一點點，把高低撐到包住開收"""
    o = o or c
    return o, max(o, h, c), min(o, l, c), c, v or 0


def yahoo(sym):
    """→ {日期: (開, 高, 低, 收, 量)}，只含已收盤的日子"""
    r = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?range=6mo&interval=1d"))["chart"]["result"][0]
    q, end, out = r["indicators"]["quote"][0], last_closed(), {}
    for t, o, h, l, c, v in zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"]):
        d = f"{datetime.fromtimestamp(t, NY):%Y-%m-%d}"
        if c and h and l and d <= end:
            out[d] = bar(o, h, l, c, v)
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
    """上次存的檔 → {代號: {日期: (開, 高, 低, 收, 量)}}（只存了均量，量用 0 代替）"""
    out = {}
    for r in old.get("index", []) + old.get("etf", []) + old.get("extra", []) + [r for g in old.get("groups", []) for r in g["rows"]]:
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
    if "etf" not in old:   # 舊格式（只有收盤）不沿用
        old = {}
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

    old_v = {r["s"]: r["v"] for g in old.get("groups", []) for r in g["rows"]}

    def pack(items, vol=False):
        out = []
        for s, n in items:
            k = [data[s].get(d) for d in days]
            if not any(k):
                continue
            r = {"s": s, "n": n} | {f: [None if x is None else round(x[i], 2) for x in k] for i, f in enumerate("ohlc")}
            if vol:   # 近 20 天平均成交額（百萬美元），熱力圖的格子大小
                amt = [x[3] * x[4] / 1e6 for x in k[-20:] if x and x[4]]
                r["v"] = round(sum(amt) / len(amt)) if amt else old_v.get(s, 0)
            out.append(r)
        return out

    doc = {"as_of": days[-1], "days": days, "index": pack(INDEX), "etf": pack(ETF),
           "groups": [{"id": g, "name": n, "tech": g in TECH, "rows": pack(items, True)} for g, n, items in GROUPS],
           "extra": pack(EXTRA.items()), "themes": [{"id": g, "name": n, "tech": g in TECH, "syms": syms.split()} for g, n, syms in THEMES],
           "bonds": bonds(old.get("bonds", {}))}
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
    sys.exit(main())
