"""每天檢查資料有沒有停更：看每種資料的最後日期，不看流程是不是綠燈。
有任何一種沒到最近的交易日就結束碼 1，流程亮紅燈，GitHub 寄信。只印日期，不印內容。

  python engine/stale.py                      依現在時間判斷
  python engine/stale.py --at 2026-12-30T22:45  假裝現在是這個時間（測試用）
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
import urllib.request
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

TPE = timezone(timedelta(hours=8))
DATA = Path("data")
READY = 22          # 當天幾點起全部都該有：最後一種（融資、市值、借券）平常 21:45 前後到齊，每天最後一次更新是 22:30
SITE = "https://raw.githubusercontent.com/maxhse/tw-stock-data/site/"


def rows(f):
    with open(DATA / f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def last(f, ok=lambda r: True):
    return max((r["date"][:10] for r in rows(f) if ok(r)), default="沒有")


def newest(folder):
    """資料夾裡最新的一天。只列檔名，不下載內容（資料夾有一百多 MB）"""
    out = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD", f"data/{folder}/"], capture_output=True, text=True, check=True).stdout
    names = [n.rsplit("/", 1)[-1][:10] for n in out.split()]
    return max((n for n in names if n[:2] == "20" and n[4:5] == "-" and n[7:8] == "-"), default="沒有")


def site(path):
    for i in range(3):
        try:
            with urllib.request.urlopen(SITE + path, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            err = e
            time.sleep(5 * (i + 1))
    raise err


# 每個交易日都會有新一天的資料。tw-terminal 的 verify skill（3-1）檢查同一批
DAILY = [
    ("加權指數", lambda: last("public/twii.csv", lambda r: r["close"])),
    ("水位用的市場資料", lambda: last("public/market.csv", lambda r: r["tpex_close"])),
    ("櫃買指數", lambda: last("market/tpex_index.csv")),
    ("櫃買指數日 K", lambda: last("market/tpex_ohlc.csv")),
    ("大盤成交金額", lambda: last("market/turnover.csv")),
    ("P/C ratio", lambda: last("market/pcratio.csv")),
    ("台指期", lambda: last("market/tx_raw.csv", lambda r: r["session"] == "day")),
    ("融資維持率", lambda: last("public/margin_ratio.csv")),
    ("法人期權籌碼", lambda: newest("daily")),
    ("個股日 K", lambda: newest("ohlcv")),
    ("個股法人", lambda: newest("insti")),
    ("個股市值", lambda: newest("mcap")),
    ("個股融資", lambda: newest("market/margin")),
    ("注意股計算資料", lambda: newest("attention/day")),
    ("注意股公告", lambda: last(max((DATA / "attention/notice").glob("*.csv")).relative_to(DATA))),
    ("融券借券餘額", lambda: newest("short/flows")),
    ("個股期貨", lambda: newest("ssf")),
    ("網站的產業指數", lambda: next(x for x in site("ind/summary.json")["items"] if x["id"] == "IB01")["last"]),
    ("網站的處置預測", lambda: site("attention.json")["asof"]),
]


def off():
    return {r["date"] for r in rows("attention/holidays.csv")} | set((DATA / "market/closed.txt").read_text().split())


def trading_day(d, shut):
    while d.weekday() > 4 or d.isoformat() in shut:
        d -= timedelta(days=1)
    return d


def no_trade(d):
    """颱風等臨時休市不在休市日表，直接問證交所那天有沒有交易。問不到就當成有交易（寧可多報）"""
    url = f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d:%Y%m%d}&type=MS&response=json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            j = json.load(r)
        return j.get("date") == f"{d:%Y%m%d}" and "沒有符合條件的資料" in j.get("stat", "")
    except Exception as e:
        print(f"證交所問不到 {d} 有沒有交易（{type(e).__name__}），當成有交易")
        return False


def check(now, closed=no_trade):
    """回傳 (應該到哪一天, [(名稱, 最後日期, 應該有, 有沒有問題)])"""
    def read(fn):
        try:
            return fn()
        except Exception as e:                      # 一種讀不到不能讓其他的都沒檢查到
            return f"讀不到（{type(e).__name__}）"

    shut = off()
    want = trading_day(now.date() if now.hour >= READY else now.date() - timedelta(days=1), shut)
    got = [(name, read(fn)) for name, fn in DAILY]
    real = lambda g: g[:2] == "20"
    while any(real(g) and g < want.isoformat() for _, g in got) and not any(g >= want.isoformat() for _, g in got if real(g)) and closed(want):
        print(f"{want} 證交所沒有交易（臨時休市），改看前一個交易日")
        shut.add(want.isoformat())
        want = trading_day(want - timedelta(days=1), shut)
    w = want.isoformat()
    out = [(name, g, w, not real(g) or g < w) for name, g in got]

    # 美股：美國假日最多差一天。美股分頁早上 07:30 更新到前一天；費半等下午的 daily 才抓，早上查的時候要再往前一天
    yday = now.date() - timedelta(days=1)
    for name, to, fn in (
        ("費半", yday if now.hour >= READY else yday - timedelta(days=1), lambda: last("public/sox.csv")),
        ("美股分頁", yday, lambda: json.loads((DATA / "us/latest.json").read_text(encoding="utf-8"))["as_of"][:10]),
    ):
        g = read(fn)
        miss = sum((date.fromisoformat(g) + timedelta(days=i)).weekday() < 5 for i in range(1, max(0, (to - date.fromisoformat(g)).days) + 1)) if real(g) else 99
        out.append((name, g, "前一個美股交易日", miss > 1))

    # 集保一週一次（週六公布週五的）：超過 5 個交易日沒有新的就是漏了
    days = [r["date"] for r in rows("public/twii.csv") if r["close"]]
    g = read(lambda: max(p.stem for p in (DATA / "market/tdcc").glob("*.csv")))
    g = f"{g[:4]}-{g[4:6]}-{g[6:]}" if g.isdigit() else g
    out.append(("集保大戶持股", g, "最近一週", not real(g) or len(days) - bisect_right(days, g) > 5))

    g = read(lambda: json.loads((DATA / "info/index.json").read_text(encoding="utf-8"))["updated"][:16])
    out.append(("重大訊息", g, "8 小時內", not real(g) or datetime.fromisoformat(g) < now.replace(tzinfo=None) - timedelta(hours=8)))
    return w, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--at", help="假裝現在是這個台北時間")
    now = datetime.fromisoformat(ap.parse_args().at).replace(tzinfo=TPE) if "--at" in sys.argv else datetime.now(TPE)
    # 接在 short 後面的每一次都會叫起來，只有當天最後一輪（22 點後，跨過半夜也算）才檢查
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_run" and 6 <= now.hour < READY:
        print(f"現在 {now:%H:%M}，資料還沒到齊，這次不檢查")
        return 0
    want, out = check(now)
    bad = [x for x in out if x[3]]
    head = f"{len(bad)} 種資料停更：{'、'.join(x[0] for x in bad)}" if bad else f"{len(out)} 種資料都到最新（{want}）"
    lines = [f"## {head}", "", f"檢查時間 {now:%Y-%m-%d %H:%M}", "", "| 資料 | 最後日期 | 應該有 | |", "|---|---|---|---|"]
    lines += [f"| {n} | {g} | {w} | {'❌' if b else ''} |" for n, g, w, b in sorted(out, key=lambda x: not x[3])]
    print("\n".join(lines))
    if p := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(p).write_text("\n".join(lines) + "\n", encoding="utf-8")
    for n, g, w, _ in bad:
        print(f"::error title={n}停更::最後是 {g}，應該有 {w}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
