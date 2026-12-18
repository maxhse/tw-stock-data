"""
大盤融資維持率（斷頭燈用；只當參考，不影響水位）

  維持率 = Σ（個股融資餘額張數 × 1000 × 收盤價）÷ 融資金額
  上市：證交所 MI_MARGN（selectType=ALL）；上櫃：櫃買 margin/balance。收盤價取 data/market/day（普通股＋ETF）。

  python3 engine/margin.py daily          → 補最近 20 個交易日缺的，並彙整
  python3 engine/margin.py backfill 40    → 由新到舊回補到 2014（跑 40 分鐘為止）
  python3 engine/margin.py build          → 只彙整 → data/public/margin_ratio.csv

每日原始資料存在 data/market/margin/<年>/<日期>.json.gz（融資餘額張數 shares、當日融資買進張數 buy、融資金額 loan 元）。
buy 給 tw-terminal 估個股融資成本（前 150 大斷頭燈）。2026-12-18 補齊 2014 年起的歷史。
"""
from __future__ import annotations

import gzip
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402

MDIR = MK.MKT / "margin"
OUT = MK.PUB / "margin_ratio.csv"
ETF_SHARE_FOR_PRICES = 0.005   # ETF 融資張數占比超過 0.5% 的日子，若缺 ETF 收盤就回頭補


def mpath(ds: str) -> Path:
    return MDIR / ds[:4] / f"{ds}.json.gz"


def _lots(v):
    x = MK.num(v)
    return int(x) if x is not None else None


def twse_margin(d: date) -> dict | None:
    j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN",
                {"date": f"{d:%Y%m%d}", "selectType": "ALL", "response": "json"})
    if j.get("stat") != "OK":
        return None
    loan, shares, buy = None, {}, {}
    for t in j.get("tables") or []:
        title, fields, rows = t.get("title") or "", t.get("fields") or [], t.get("data") or []
        if "信用交易統計" in title:
            for r in rows:
                if "融資金額" in str(r[0]).replace(" ", ""):
                    loan = MK.num(r[fields.index("今日餘額")]) * 1000
        elif "融資融券彙總" in title:
            # 欄位：代號、名稱、融資 買進 賣出 現金償還 前日餘額 今日餘額 次一營業日限額、融券…（第一個「今日餘額」是融資）
            bi = fields.index("今日餘額")
            for r in rows:
                c, v = str(r[0]).strip(), _lots(r[bi])
                if v:
                    shares[c] = v
                b = _lots(r[2])                    # 融資買進（張）：估個股融資成本用
                if b:
                    buy[c] = b
    return {"loan": loan, "shares": shares, "buy": buy} if loan and shares else None


def tpex_margin(d: date) -> dict | None:
    j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/margin/balance", {"date": f"{d:%Y/%m/%d}", "response": "json"})
    t = (j.get("tables") or [{}])[0]
    rows, fields = t.get("data") or [], t.get("fields") or []
    if not rows:
        return None
    bi, ki = fields.index("資餘額"), fields.index("資買")
    shares, buy = {}, {}
    for r in rows:
        c, v, b = str(r[0]).strip(), _lots(r[bi]), _lots(r[ki])
        if v:
            shares[c] = v
        if b:
            buy[c] = b
    loan = None
    for r in t.get("summary") or []:
        if "融資金" in "".join(str(x) for x in r[:2]):
            loan = MK.num(r[bi]) * 1000
    return {"loan": loan, "shares": shares, "buy": buy} if loan and shares else None


def get(d: date) -> bool:
    ds = f"{d:%Y-%m-%d}"
    tw = twse_margin(d)
    if tw is None:
        return False
    try:
        tp = tpex_margin(d)
    except Exception as e:  # noqa: BLE001
        print(ds, "上櫃融資失敗", repr(e)[:120]); tp = None
    p = mpath(ds)
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump({"date": ds, "twse": tw, "tpex": tp}, f, ensure_ascii=False, separators=(",", ":"))
    return True


def load(p: Path) -> dict:
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def etf_share(rec) -> float:
    tot = etf = 0
    for side in ("twse", "tpex"):
        for c, v in ((rec.get(side) or {}).get("shares") or {}).items():
            tot += v; etf += v if MK.is_etf(c) else 0
    return etf / tot if tot else 0.0


def fill_etf_prices(ds: str):
    """舊的 day 檔沒有 ETF 收盤：重抓一次當天行情，只把 etf_close 補進去，其他欄位不動。"""
    day = MK.load_day(ds)
    if day is None or (day.get("twse") or {}).get("etf_close"):
        return False
    d = datetime.strptime(ds, "%Y-%m-%d").date()
    tw = MK.twse_day(d)
    try:
        tp = MK.tpex_day(d)
    except Exception:  # noqa: BLE001
        tp = None
    if tw and tw.get("etf_close"):
        day.setdefault("twse", {})["etf_close"] = tw["etf_close"]
    if tp and tp.get("etf_close"):
        day.setdefault("tpex", {})["etf_close"] = tp["etf_close"]
    MK.save_day(ds, day)
    return True


def quiet_window(now=None) -> bool:
    """每日更新時段（平日 13:30–22:30、每天 06:45–07:45）不回補，避免和每日更新搶證交所的請求額度。"""
    now = now or datetime.now(MK.TPE)
    hm = now.hour * 60 + now.minute
    return (now.weekday() < 5 and 13 * 60 + 30 <= hm <= 22 * 60 + 30) or (6 * 60 + 45 <= hm <= 7 * 60 + 45)


def daily(max_minutes: float = 4):
    """只補最近 10 天缺的（更舊的交給 backfill），最多跑 4 分鐘，不拖慢每日更新。"""
    t0 = time.time()
    today = datetime.now(MK.TPE).date()
    for d in MK.trading_days(f"{today - timedelta(days=10):%Y-%m-%d}"):
        if time.time() - t0 > max_minutes * 60:
            print("融資：超過時間上限，其餘下次再補"); break
        ds = f"{d:%Y-%m-%d}"
        if not mpath(ds).exists() and MK.day_path(ds).exists():
            try:
                print(ds, "融資 OK" if get(d) else "融資 無資料")
            except Exception as e:  # noqa: BLE001
                print(ds, "融資 失敗", repr(e)[:200])


def backfill(minutes: float):
    MK.GAP["twse"], MK.GAP["tpex"] = 6.0, 4.0   # 回補放慢：避免和每日更新一起被證交所擋
    t0, n, m = time.time(), 0, 0
    days = [d for d in MK.trading_days("2014-01-01")]
    for d in reversed(days):
        if time.time() - t0 > minutes * 60:
            break
        if quiet_window():
            print("每日更新時段，暫停融資回補"); break
        ds = f"{d:%Y-%m-%d}"
        if not MK.day_path(ds).exists():
            continue
        try:
            if not mpath(ds).exists():
                if get(d):
                    n += 1
            if mpath(ds).exists() and etf_share(load(mpath(ds))) > ETF_SHARE_FOR_PRICES:
                if fill_etf_prices(ds):
                    m += 1
        except MK.Blocked as e:
            print("疑似被封鎖，停止本次回補：", e)
            break
        except Exception as e:  # noqa: BLE001
            print(ds, "失敗", repr(e)[:200])
    left = sum(1 for d in days if MK.day_path(f"{d:%Y-%m-%d}").exists() and not mpath(f"{d:%Y-%m-%d}").exists())
    print(f"融資回補 {n} 天、補 ETF 收盤 {m} 天，尚缺 {left} 天，用時 {(time.time() - t0) / 60:.0f} 分鐘")


def build():
    import pandas as pd
    files = sorted(MDIR.glob("*/*.json.gz"))
    if not files:
        print("尚無融資個股資料"); return
    last_px: dict[str, float] = {}
    day_files = {p.name[:10]: p for p in sorted(MK.DAY.glob("*/*.json.gz"))}
    have = {p.name[:10] for p in files}
    rows = []
    for ds in sorted(day_files):              # 依日期走過所有行情：停牌股沿用最後收盤
        day = MK.load_day(ds) or {}
        for side in ("twse", "tpex"):
            x = day.get(side) or {}
            for k in ("close", "etf_close"):
                last_px.update({c: v for c, v in (x.get(k) or {}).items() if v})
        if ds not in have:
            continue
        rec = load(mpath(ds))
        r = {"date": ds}
        for side in ("twse", "tpex"):
            s = rec.get(side) or {}
            sh, loan = s.get("shares") or {}, s.get("loan")
            val = priced = tot = 0.0
            for c, v in sh.items():
                tot += v
                p = last_px.get(c)
                if p:
                    val += v * 1000 * p; priced += v
            r[f"{side}_loan"], r[f"{side}_value"] = loan, val if sh else None
            r[f"{side}_cover"] = priced / tot if tot else None
        rows.append(r)
    m = pd.DataFrame(rows).set_index("date")
    for side in ("twse", "tpex"):
        m[f"{side}_ratio"] = m[f"{side}_value"] / m[f"{side}_loan"] * 100
    both = m["twse_loan"].notna() & m["tpex_loan"].notna()
    m["ratio"] = (m["twse_value"] + m["tpex_value"].fillna(0)) / (m["twse_loan"] + m["tpex_loan"].fillna(0)) * 100
    m.loc[~both, "ratio"] = m.loc[~both, "twse_ratio"]
    m["loan_bn"] = (m["twse_loan"] + m["tpex_loan"].fillna(0)) / 1e8
    out = m[["ratio", "twse_ratio", "tpex_ratio", "loan_bn", "twse_cover", "tpex_cover"]].round(4)
    out.to_csv(OUT, index_label="date")
    print(f"融資維持率彙整：{len(out)} 天，{out.index[0]}～{out.index[-1]}，最新 {out['ratio'].iloc[-1]:.1f}%")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if cmd == "daily":
        daily(); build()
    elif cmd == "backfill":   # 只存原始檔；彙整檔 margin_ratio.csv 只由每日更新產生，避免兩個 workflow 同時改同一檔而衝突
        backfill(float(sys.argv[2]) if len(sys.argv) > 2 else 40)
    else:
        build()
