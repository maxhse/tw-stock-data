"""美股觀察：指數、類股 ETF、台股相關個股的近 70 天收盤 → data/us/latest.json（網站大盤頁「美股」用；水位模型不讀）。
先用 Yahoo，失敗或缺最近一天改用 FinMind。只存收盤價，漲跌幅由網站自己算。"""
import json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from us_common import NY, finmind, last_closed

OUT = Path(__file__).resolve().parents[1] / "data" / "us" / "latest.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
KEEP = 70   # 每檔留幾天收盤

# (分組代號, 分組名稱, [(Yahoo 代號, 名稱), …])。改清單只要改這裡，網站照這個順序顯示。
GROUPS = [
    ("index", "指數", [("^GSPC", "標普500"), ("^IXIC", "那斯達克"), ("^DJI", "道瓊"), ("^SOX", "費半"),
                     ("^VIX", "VIX 恐慌指數"), ("^TNX", "美10年債殖利率")]),
    ("sector", "類股", [("XLK", "科技"), ("XLC", "通訊服務"), ("XLY", "非必需消費"), ("XLP", "必需消費"), ("XLF", "金融"),
                      ("XLI", "工業"), ("XLV", "醫療"), ("XLE", "能源"), ("XLB", "原物料"), ("XLU", "公用事業"), ("XLRE", "房地產"),
                      ("SMH", "半導體"), ("IGV", "軟體"), ("ITA", "國防航太")]),
    ("chip", "晶圓代工、AI 晶片", [("TSM", "台積電 ADR"), ("NVDA", "輝達"), ("AVGO", "博通"), ("AMD", "超微"), ("MRVL", "邁威爾"), ("ARM", "安謀")]),
    ("mem", "記憶體", [("MU", "美光")]),
    ("server", "伺服器、電源散熱", [("DELL", "戴爾"), ("SMCI", "美超微"), ("VRT", "維諦")]),
    ("optic", "光通訊、網通", [("LITE", "Lumentum"), ("COHR", "Coherent"), ("GLW", "康寧"), ("ANET", "Arista"), ("CRDO", "Credo")]),
    ("mega", "大型科技", [("AAPL", "蘋果"), ("MSFT", "微軟"), ("GOOGL", "Alphabet"), ("AMZN", "亞馬遜"), ("META", "Meta"), ("TSLA", "特斯拉"), ("ORCL", "甲骨文")]),
]


def yahoo(sym):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?range=6mo&interval=1d"
    r = json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read())["chart"]["result"][0]
    return {f"{datetime.fromtimestamp(t, NY):%Y-%m-%d}": c for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c}


def one(sym):
    """→ {日期: 收盤}，只含已收盤的日子。Yahoo 缺的日子用 FinMind 補。"""
    end, rows = last_closed(), {}
    for i in range(3):
        try:
            rows = {d: c for d, c in yahoo(sym).items() if d <= end}
            break
        except Exception as e:  # noqa: BLE001
            print(f"{sym} yahoo 失敗：{e}"); time.sleep(2 * (i + 1))
    return rows


def main():
    syms = [s for _, _, items in GROUPS for s, _ in items]
    with ThreadPoolExecutor(4) as ex:
        data = dict(zip(syms, ex.map(one, syms)))
    # 交易日曆＝過半檔數都有的日子＋上次存過的日子；哪一檔缺其中任何一天，就用 FinMind 補（Yahoo 偶爾整天沒有值）
    end = last_closed()
    start = f"{datetime.now(NY) - timedelta(days=120):%Y-%m-%d}"
    spx = {}
    try:
        spx = finmind("^GSPC", start)
    except Exception as e:  # noqa: BLE001
        print("finmind 交易日曆失敗：", e)
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    cnt = {}
    for rows in data.values():
        for d in rows:
            cnt[d] = cnt.get(d, 0) + 1
    days = sorted({d for d, n in cnt.items() if n > len(syms) / 2} | set(spx))
    if not days:
        print("Yahoo 和 FinMind 都抓不到，沿用既有資料"); return 1
    days = sorted(set(days) | set(old.get("days", [])))[-KEEP:]
    for s in syms:
        miss = [d for d in days if d not in data[s]]
        if miss and s != "^TNX":   # FinMind 的美股日線沒有殖利率
            try:
                fm = finmind(s, days[0])
                data[s].update({d: fm[d] for d in miss if d in fm})
                print(f"{s} FinMind 補 {len([d for d in miss if d in fm])}/{len(miss)} 天")
            except Exception as e:  # noqa: BLE001
                print(f"{s} FinMind 補缺失敗：{e}")
    # 兩個來源都補不到的日子，沿用上次存的收盤，不讓一時抓取失敗把已經有的歷史洗掉
    for g in old.get("groups", []):
        for r in g["rows"]:
            if r["s"] in data:
                for d, c in zip(old["days"], r["c"]):
                    if c is not None:
                        data[r["s"]].setdefault(d, c)
    out, lack = [], []
    for gid, name, items in GROUPS:
        rows = []
        for s, n in items:
            c = [round(data[s][d], 2) if d in data[s] else None for d in days]
            if c[-1] is None:
                lack.append(s)
            if any(x is not None for x in c):
                rows.append({"s": s, "n": n, "c": c})
        out.append({"id": gid, "name": name, "rows": rows})
    if len(lack) > len(syms) / 2:
        print(f"{days[-1]} 有 {len(lack)} 檔沒有資料，太多，沿用既有資料"); return 1
    doc = {"as_of": days[-1], "days": days, "groups": out}
    if old.get("as_of", "") > doc["as_of"]:
        print("比現有的舊，不覆蓋"); return 0
    old.pop("updated_at", None)
    if old == doc:
        print(f"沒有變化（{doc['as_of']}）"); return 0
    doc["updated_at"] = datetime.now(NY).astimezone().isoformat(timespec="seconds")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
    print(f"美股 {doc['as_of']}：{len(syms)} 檔、{len(days)} 天，最後一天缺 {lack or '無'}（收盤日上限 {end}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
