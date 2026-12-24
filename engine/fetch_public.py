"""抓公開的指數日線 → data/public/：加權指數（^TWII，高低收）、費半（^SOX）、美元兌台幣（期交所參考匯率）。先試 Yahoo，失敗改用 Stooq。在 GitHub Actions 上執行。"""
import csv, io, json, sys, time, urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

from us_common import finmind, last_closed

PUB = Path(__file__).resolve().parents[1] / "data" / "public"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode()


def yahoo(sym, tz_hours):
    j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1=1388534400&period2={int(time.time())}&interval=1d"))
    r = j["chart"]["result"][0]; q = r["indicators"]["quote"][0]
    tz = timezone(timedelta(hours=tz_hours))
    return [(datetime.fromtimestamp(t, tz).strftime("%Y-%m-%d"), o, h, l, c)
            for t, o, h, l, c in zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"]) if c and h and l]


def stooq(sym):
    rows = csv.DictReader(io.StringIO(get(f"https://stooq.com/q/d/l/?s={sym}&i=d")))
    return [(r["Date"], float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])) for r in rows if r["Date"] >= "2014-01-01"]


def fetch(name, sources, cols):
    for label, fn in sources:
        try:
            rows = fn()
            assert len(rows) > 2500, f"only {len(rows)} rows"
            PUB.mkdir(parents=True, exist_ok=True)
            with open(PUB / f"{name}.csv", "w", newline="") as f:
                w = csv.writer(f); w.writerow(["date"] + cols)
                for d, o, h, l, c in rows:
                    w.writerow([d] + ([round(o or c, 2), round(h, 2), round(l, 2), round(c, 2)] if len(cols) == 4 else [round(c, 2)]))
            print(f"{name} ← {label}: {len(rows)} rows {rows[0][0]} ~ {rows[-1][0]}  last close {rows[-1][4]:.2f}")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"{name} ← {label} failed: {e}")
    return False


def us(fn):
    """美股來源共用：丟掉還沒收盤的那根。台北 22:30 那次執行時美股剛開盤，Yahoo 會給盤中價。"""
    end = last_closed()
    return [r for r in fn() if r[0] <= end]


def read_rows(name):
    path = PUB / f"{name}.csv"
    return {r[0]: r for r in csv.reader(open(path)) if r and r[0] != "date"} if path.exists() else {}


def us_topup(name, sym, old, days=30):
    """Yahoo 偶爾整天沒有值（例：2026-12-22），而 fetch() 每次都整檔重寫 → 缺的日子補回來：
    最近 days 天先用 FinMind，其餘沿用重寫前的舊檔 old。失敗不影響其餘流程。"""
    rows, fm = read_rows(name), {}
    try:
        fm = finmind(sym, f"{datetime.now() - timedelta(days=days):%Y-%m-%d}")
    except Exception as e:  # noqa: BLE001
        print(f"{name} FinMind 補缺失敗，缺的日子先沿用舊檔：{e}")
    have, end = set(rows), last_closed()
    rows.update({d: [d, round(c, 2)] for d, c in fm.items() if d not in have})
    rows.update({d: r for d, r in old.items() if d not in rows and d <= end})
    added = sorted(set(rows) - have)
    if added:
        with open(PUB / f"{name}.csv", "w", newline="") as f:
            w = csv.writer(f); w.writerow(["date", name]); w.writerows(rows[k] for k in sorted(rows))
    print(f"{name} 補 {len(added)} 天 {added[-5:]}，最新 {max(rows)}")


def twse_topup():
    """用證交所官方的當月、上月日線補上 Yahoo 還沒更新的交易日。失敗不影響其餘流程。"""
    path = PUB / "twii.csv"
    rows = {r[0]: r for r in csv.reader(open(path)) if r and r[0] != "date"}
    yahoo_days = set(rows)   # 呼叫前 fetch() 剛用 Yahoo 重寫過 twii.csv
    # Yahoo 會漏掉部分交易日（補班的週六、2019-09-09、2021-04-06…），而 twii.csv 是交易日曆，
    # 漏掉的日子所有資料都不會抓。這些日子用證交所官方值存在 twii_extra.csv，每次都併回來。
    extra_path = PUB / "twii_extra.csv"
    extra = {r[0]: r for r in csv.reader(open(extra_path)) if r and r[0] != "date"} if extra_path.exists() else {}
    for k, r in extra.items():
        rows.setdefault(k, r)
    now = datetime.now(timezone(timedelta(hours=8)))
    old = f"{now - timedelta(days=7):%Y-%m-%d}"
    added = n_extra = 0
    for m in (now.replace(day=1) - timedelta(days=1), now):
        try:
            j = json.loads(get(f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={m:%Y%m}01&response=json"))
            for d, o, h, l, c in j.get("data", []):
                y, mo, da = d.strip().split("/")
                key = f"{int(y) + 1911}-{mo}-{da}"
                added += key not in rows
                rows[key] = [key] + [round(float(x.replace(",", "")), 2) for x in (o, h, l, c)]
                if key <= old and key not in extra and key not in yahoo_days:   # Yahoo 一週後仍沒有 → 永久記下
                    extra[key] = rows[key]; n_extra += 1
        except Exception as e:  # noqa: BLE001
            print(f"twse {m:%Y-%m} failed: {e}")
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["date", "open", "high", "low", "close"]); w.writerows(rows[k] for k in sorted(rows))
    if n_extra:
        with open(extra_path, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["date", "open", "high", "low", "close"]); w.writerows(extra[k] for k in sorted(extra))
    print(f"twii ← twse 官方補 {added} 天（含 twii_extra {len(extra)} 天，本次新記 {n_extra} 天），最新 {max(rows)}")


def taifex_fx():
    """期交所每日外幣參考匯率（美元／新台幣），2014 起。第一次全抓，之後只補最近 40 天。"""
    sys.path.insert(0, str(PUB.parents[1] / "chip"))
    from common import post_bytes, session  # 與期貨資料相同的連線方式（含重試）
    ses = session()
    path = PUB / "fx.csv"
    rows = {}
    if path.exists():
        rows = {r[0]: r[1] for r in csv.reader(open(path)) if r and r[0] != "date"}
    start = (datetime.strptime(max(rows), "%Y-%m-%d") - timedelta(days=40)) if len(rows) > 2500 else datetime(2014, 1, 1)
    end = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    a, n = start, 0
    while a <= end:
        b = min(a + timedelta(days=30), end)
        raw = post_bytes(ses, "https://www.taifex.com.tw/cht/3/dailyFXRateDown",
                         {"queryStartDate": f"{a:%Y/%m/%d}", "queryEndDate": f"{b:%Y/%m/%d}"})
        for r in csv.reader(io.StringIO(raw.decode("big5", errors="replace"))):
            if len(r) > 1 and r[0][:2] in ("19", "20") and "/" in r[0]:
                try:
                    v = float(r[1])
                except ValueError:
                    continue
                rows[datetime.strptime(r[0].strip(), "%Y/%m/%d").strftime("%Y-%m-%d")] = v; n += 1
        a = b + timedelta(days=1)
        time.sleep(1.5)
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["date", "usdtwd"]); w.writerows([k, rows[k]] for k in sorted(rows))
    print(f"fx ← 期交所：本次 {n} 筆，共 {len(rows)} 筆，最新 {max(rows)} {rows[max(rows)]}")


ok1 = fetch("twii", [("yahoo", lambda: yahoo("%5ETWII", 8)), ("stooq", lambda: stooq("^twse"))], ["open", "high", "low", "close"])
old_sox, old_ndq = read_rows("sox"), read_rows("nasdaq")   # fetch() 會整檔重寫，先記下舊的
ok2 = fetch("sox", [("yahoo", lambda: us(lambda: yahoo("%5ESOX", -5))), ("stooq", lambda: us(lambda: stooq("^sox")))], ["sox"])
fetch("nasdaq", [("yahoo", lambda: us(lambda: yahoo("%5EIXIC", -5))), ("stooq", lambda: us(lambda: stooq("^ndq")))], ["nasdaq"])
us_topup("sox", "^SOX", old_sox)
us_topup("nasdaq", "^IXIC", old_ndq)


def fred(series):
    rows = csv.DictReader(io.StringIO(get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}")))
    out = []
    for r in rows:
        d = r.get("observation_date") or r.get("DATE"); v = r.get(series)
        if d and d >= "2014-01-01" and v not in (None, "", "."):
            x = float(v); out.append((d, x, x, x, x))
    return out


fetch("us10y", [("fred", lambda: fred("DGS10")), ("yahoo", lambda: us(lambda: yahoo("%5ETNX", -5)))], ["us10y"])
try:
    taifex_fx()
except Exception as e:  # noqa: BLE001
    print("匯率抓取失敗，沿用既有資料：", e)
if ok1:
    twse_topup()
sys.exit(0 if ok1 else 1)
