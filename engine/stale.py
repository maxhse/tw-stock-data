"""每天檢查資料有沒有停更：看每種資料的最後日期，不看流程是不是綠燈。
有任何一種沒到最近的交易日就結束碼 1，流程亮紅燈，GitHub 寄信。只印日期，不印內容。

  python engine/stale.py                      依現在時間判斷
  python engine/stale.py --at 2026-12-30T22:45  假裝現在是這個時間（測試用）
"""
import argparse
import csv
import gzip
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

TPE = timezone(timedelta(hours=8))
DATA = Path("data")
READY = 22          # 當天幾點起全部都該有：最後一種（融資、市值、借券）平常 21:45 前後到齊，每天最後一次更新是 22:30
WAIT = 180          # 秒
LATER = ("網站的產業指數", "網站的處置預測", "網站的期權籌碼", "網站的本益比、當沖", "個股期貨", "期貨三大法人")   # 由 site、site-chips、ssf、finmind 流程接在 daily 後面另外做，可能比 short 晚好（平常一分鐘）
REF = "HEAD"        # 看哪一版的資料；等待時會重抓最新的
SITE = "https://raw.githubusercontent.com/maxhse/tw-stock-data/site/"
FM = SITE.replace("/site/", "/finmind-data/")


def rows(f):
    with open(DATA / f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def last(f, ok=lambda r: all(v != "" for v in r.values())):
    """最後一天。預設每一欄都要有值：來源只抓到一部分時，那一列會有空格（例：報酬指數沒抓到）"""
    return max((r["date"][:10] for r in rows(f) if ok(r)), default="沒有")


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, check=True).stdout


def both(j):
    """上市、上櫃都要有"""
    return [n for k, n in (("twse", "上市"), ("tpex", "上櫃")) if not j.get(k)]


def newest(folder, lack=both):
    """資料夾裡最新而且完整的一天。每天的檔只抓到一部分也會先存，所以不能只看檔名；lack 回傳還缺哪些部分。
    只下載最新的一兩個檔（整個資料夾有一百多 MB）"""
    names = [n for n in git("ls-tree", "-r", "--name-only", REF, f"data/{folder}/").decode().split() if re.fullmatch(r"20\d\d-\d\d-\d\d\.json(\.gz)?", n.rsplit("/", 1)[-1])]
    note = ""
    for n in sorted(names, reverse=True)[:5]:
        b = git("show", f"{REF}:{n}")
        miss = lack(json.loads(gzip.decompress(b) if n.endswith(".gz") else b))
        d = n.rsplit("/", 1)[-1][:10]
        if not miss:
            return d + note
        note = note or f"（{d[5:]} 缺{'、'.join(miss)}）"
    return "沒有" + note


CHIP = {"flows": "個股買賣超", "taifex_tx": "期貨未平倉", "twse_insti": "上市法人", "tpex_insti": "上櫃法人", "twse_margin": "上市融資", "tpex_margin": "上櫃融資"}
ATT = {"twse_dt": "上市當沖", "twse_pe": "上市本益比", "twse_mg": "上市融資券", "tpex_dt": "上櫃當沖", "tpex_pe": "上櫃本益比", "tpex_mg": "上櫃融資券"}   # 同 engine/attention.py PARTS


def fee(m):
    """當沖券差：一個月一個檔，裡面分市場、分日期；失敗時會留舊的"""
    n = max(git("ls-tree", "--name-only", REF, "data/short/fees/").decode().split())
    return max(json.loads(gzip.decompress(git("show", f"{REF}:{n}")))[m], default="沒有")


def site(path):
    for i in range(3):
        try:
            with urllib.request.urlopen(SITE + path, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            err = e
            time.sleep(5 * (i + 1))
    raise err


def fm_inst():
    """finmind-data 分支：臺股期貨三大法人的最後一天，三種法人都要有"""
    with urllib.request.urlopen(FM + "fut_inst/TX.csv", timeout=30) as r:
        days = Counter(x["date"] for x in csv.DictReader(r.read().decode().splitlines()))
    return max((d for d, n in days.items() if n == 3), default="沒有")


# 每個交易日都會有新一天的資料。tw-terminal 的 verify skill（3-1）檢查同一批
DAILY = [
    ("加權指數", lambda: last("public/twii.csv")),
    ("水位用的市場資料", lambda: last("public/market.csv")),
    ("櫃買指數", lambda: last("market/tpex_index.csv")),
    ("櫃買指數日 K", lambda: last("market/tpex_ohlc.csv")),
    ("台積電收盤", lambda: last("public/tsmc.csv")),
    ("美元匯率", lambda: last("public/fx.csv")),
    ("大盤成交金額", lambda: last("market/turnover.csv")),
    ("P/C ratio", lambda: last("market/pcratio.csv")),
    ("台指期", lambda: last("market/tx_raw.csv", lambda r: r["session"] == "day")),
    ("融資維持率", lambda: last("public/margin_ratio.csv")),
    ("法人期權籌碼", lambda: newest("daily", lambda j: [n for k, n in CHIP.items() if not j.get(k)])),
    ("漲跌家數", lambda: newest("market/day", lambda j: [n for k, n in (("twse", "上市"), ("tpex", "上櫃")) if (j.get(k) or {}).get("up") is None])),
    ("個股日 K", lambda: newest("ohlcv")),
    ("個股法人", lambda: newest("insti")),
    ("個股市值", lambda: newest("mcap")),
    ("個股融資", lambda: newest("market/margin")),
    ("注意股計算資料", lambda: newest("attention/day", lambda j: [n for k, n in ATT.items() if k not in j["has"]])),
    *((f"{n}注意股公告", lambda m=m: last(max((DATA / "attention/notice").glob("*.csv")).relative_to(DATA), lambda r: r["market"] == m))   # 2020 起兩個市場每個交易日都有公告
      for m, n in (("twse", "上市"), ("tpex", "上櫃"))),
    ("個股本益比、當沖", lambda: newest("valuation", lambda j: [n for k, n in ATT.items() if k[5:] != "mg" and k not in j["has"]])),
    ("融券借券餘額", lambda: newest("short/flows")),
    *((f"{n}當沖券差", lambda m=m: fee(m)) for m, n in (("twse", "上市"), ("tpex", "上櫃"))),
    ("個股期貨", lambda: newest("ssf", lambda j: [] if j.get("fut") else ["報價"])),
    ("期貨三大法人", fm_inst),
    ("網站的產業指數", lambda: next(x for x in site("ind/summary.json")["items"] if x["id"] == "IB01")["last"]),
    ("網站的處置預測", lambda: site("attention.json")["asof"]),
    ("網站的期權籌碼", lambda: min(site("opt/inst.json")["days"][-1], site("opt/oi.json")["days"][-1]["d"])),
    ("網站的本益比、當沖", lambda: str(date(1970, 1, 1) + timedelta(days=site("val/new.json")["t"][-1]))),
]


def off():
    # 休市日表有些列是「開始交易日」「最後交易日」的說明，那天有開盤
    return {r["date"] for r in rows("attention/holidays.csv") if "開始交易" not in r["name"] and "最後交易" not in r["name"]} | set((DATA / "market/closed.txt").read_text().split())


def trading_day(d, shut):
    while d.weekday() > 4 or d.isoformat() in shut:
        d -= timedelta(days=1)
    return d


def no_trade(d):
    """颱風等臨時休市不在休市日表，直接問證交所那天有沒有交易。證交所偶爾會擋，隔一下再問；三次都問不到就當成有交易（寧可多報）"""
    url = f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d:%Y%m%d}&type=MS&response=json"
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                j = json.load(r)
            return j.get("date") == f"{d:%Y%m%d}" and "沒有符合條件的資料" in j.get("stat", "")
        except Exception as e:
            print(f"證交所問不到 {d} 有沒有交易（{type(e).__name__}）")
            time.sleep(15 * (i + 1))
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
    # 有任何一種沒到就問：Yahoo 在颱風休市日也可能給一列加權指數，不能因為它有當天就不問
    while any(real(g) and g < want.isoformat() for _, g in got) and closed(want):
        print(f"{want} 證交所沒有交易（臨時休市），改看前一個交易日")
        shut.add(want.isoformat())
        want = trading_day(want - timedelta(days=1), shut)
    w = want.isoformat()
    out = [(name, g, w, not real(g) or g < w) for name, g in got]

    # 美股：美國假日最多差一天。美股分頁早上 07:30 更新到前一天；費半、那斯達克、美債等下午的 daily 才抓，早上查的時候要再往前一天
    yday = now.date() - timedelta(days=1)
    for name, to, fn in (
        *((n, yday if now.hour >= READY else yday - timedelta(days=1), lambda f=f: last(f"public/{f}.csv")) for n, f in (("費半", "sox"), ("那斯達克", "nasdaq"), ("美債十年", "us10y"))),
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


def backups():
    """目前有哪幾天是用備援補的（engine/taifex_backup.py）：不算停更，但要看得到期交所還沒恢復"""
    def show(f):
        try:
            return json.loads(git("show", f"{REF}:{f}"))
        except subprocess.CalledProcessError:      # 沒用過備援就沒有這個檔
            return {}
    got = {**show("data/public/backup.json"), **show("data/ssf/backup.json")}
    got["taifex_tx"] = [n[-15:-5] for n in git("ls-tree", "--name-only", REF, "data/daily/").decode().split()[-20:] if (show(n).get("taifex_tx") or {}).get("source")]
    names = {"pcratio": "P/C ratio", "tx_raw": "台指期", "ssf": "個股期貨", "taifex_tx": "外資期貨未平倉"}
    return [f"{names.get(k, k)} {d[0]}～{d[-1]}（{len(d)} 天）" for k, d in got.items() if d]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--at", help="假裝現在是這個台北時間")
    now = datetime.fromisoformat(ap.parse_args().at).replace(tzinfo=TPE) if "--at" in sys.argv else datetime.now(TPE)
    # 接在 short 後面的每一次都會叫起來，只有當天最後一輪（22:30 的 daily 之後）才檢查。
    # 看 short 什麼時候開始，不看現在幾點：21:30 那輪的 short 最多會等 50 分鐘，可能 22 點多才結束
    if at := os.environ.get("SHORT_AT"):
        t = datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(TPE)
        if 6 <= t.hour < READY:
            print(f"這是 {t:%H:%M} 那一輪，不是當天最後一輪，不檢查")
            return 0
    want, out = check(now)
    global REF
    for _ in range(8):                              # 只有 LATER 這幾種沒到時，等一下重抓再看
        if not (bad := [x for x in out if x[3]]) or not all(x[0] in LATER for x in bad) or not os.environ.get("SHORT_AT"):
            break
        print(f"{'、'.join(x[0] for x in bad)}還沒到，3 分鐘後再看", flush=True)
        time.sleep(WAIT)
        git("fetch", "-q", "--depth=1", "origin", "main")
        REF = "FETCH_HEAD"
        want, out = check(now)
    bad = [x for x in out if x[3]]
    head = f"{len(bad)} 種資料停更：{'、'.join(x[0] for x in bad)}" if bad else f"{len(out)} 種資料都到最新（{want}）"
    lines = [f"## {head}", "", f"檢查時間 {now:%Y-%m-%d %H:%M}", "", "| 資料 | 最後日期 | 應該有 | |", "|---|---|---|---|"]
    lines += [f"| {n} | {g} | {w} | {'❌' if b else ''} |" for n, g, w, b in sorted(out, key=lambda x: not x[3])]
    try:
        if b := backups():
            lines += ["", f"期交所沒給、目前用 FinMind 補的（恢復後會自動換回官方數字）：{'、'.join(b)}"]
    except Exception as e:                          # 只是附註，失敗不影響檢查結果
        print(f"查不到備援紀錄（{type(e).__name__}）")
    print("\n".join(lines))
    if p := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(p).write_text("\n".join(lines) + "\n", encoding="utf-8")
    for n, g, w, _ in bad:
        print(f"::error title={n}停更::最後是 {g}，應該有 {w}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
