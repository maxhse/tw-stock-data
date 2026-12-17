"""停券預告（融券最後回補日）、每日融券與借券賣出餘額、現股當沖券差。上市＋上櫃。

tw-terminal「選股 → 觀察資料」用；水位模型不讀。由 .github/workflows/short.yml 在每次 daily 之後執行。
2020 年起的歷史研究資料在 data/short_cover（固定不更新），這裡只維護最近的。

來源：
  停券預告  證交所 BFI84U（未來）＋BFI84U2（過去，迄日不能大於今天）、櫃買 margin/term（過去與未來可一起查）
  信用額度  證交所 TWT93U、櫃買 margin/sbl（約 21 點後公布；還沒公布時回傳空表，不存檔）
  當沖券差  證交所 BFIF8U、櫃買 intraday/fee（整月一張表，當天約 21:30 有）

輸出：
  data/short/events.json               [{"market","code","name","cover":最後回補日,"until":停券迄日（空白＝未定）,"reason"}]，過去 45 天＋未來
  data/short/flows/<年>/<日期>.json.gz  {"date","twse":{代號:[融券餘額,借券賣出餘額]},"tpex":{…}}，單位股
  data/short/fees/<年-月>.json.gz       {"twse":{日期:[[代號,券差股數,加權費率%,最高費率%,筆數]]},"tpex":{…}}；費率有缺 → 加權為 null

用法：python engine/short_watch.py [--wait 分鐘]
  --wait：21 點後執行時，每 5 分鐘重查一次，等當天的餘額和券差都公布，最多等這麼久
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta

from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402  共用：請求節流、封鎖偵測、日期解析
from ohlcv import CODE_OK  # noqa: E402

OUT = MK.ROOT / "data" / "short"
TW, TP = "https://www.twse.com.tw/", "https://www.tpex.org.tw/www/zh-tw/"
BACK = 25                                                          # 餘額補最近幾個交易日


def now() -> datetime:
    return datetime.now(MK.TPE)


def table(j) -> dict:
    return (j.get("tables") or [j])[0]


def dump(p, obj) -> bool:
    """內容沒變就不寫（避免每次都 commit）"""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    gz = p.suffix == ".gz"
    if p.exists():
        old = gzip.decompress(p.read_bytes()).decode("utf-8") if gz else p.read_text(encoding="utf-8")
        if old == s:
            return False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(s.encode("utf-8"), 9, mtime=0) if gz else s.encode("utf-8"))
    print("更新", p.relative_to(MK.ROOT))
    return True


# ---------------------------------------------------------------- 停券預告
def events() -> None:
    today = now().date()
    a, b = today - timedelta(days=45), today + timedelta(days=120)
    p = OUT / "events.json"
    old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    src = {
        "twse": [("rwd/zh/marginTrading/BFI84U2", {"startDate": f"{a:%Y%m%d}", "endDate": f"{today:%Y%m%d}", "response": "json"}),
                 ("rwd/zh/marginTrading/BFI84U", {"response": "json"})],
        "tpex": [("margin/term", {"startDate": f"{a:%Y/%m/%d}", "endDate": f"{b:%Y/%m/%d}", "response": "json"})],
    }
    out = []
    for m, reqs in src.items():
        try:
            got = {}
            for path, q in reqs:
                j = MK.jget(m, (TW if m == "twse" else TP) + path, q)
                t = table(j)
                if str(j.get("stat", "")).lower() != "ok" or "最後回補日" not in "".join(t.get("fields") or []):
                    raise ValueError(f"{path}：{j.get('stat')}")
                for r in t["data"]:
                    code, name, cover, until, why = (str(x).strip() for x in r[:5])
                    got[(code, MK.roc(cover), why)] = {"market": m, "code": code, "name": name, "cover": MK.roc(cover),
                                                      "until": MK.roc(until) if until else "", "reason": why}
            if not got:
                raise ValueError("空表")
            out += got.values()
        except Exception as e:  # noqa: BLE001
            print(f"停券預告 {m} 失敗，沿用舊資料：{e}")
            out += [x for x in old if x["market"] == m]
    dump(p, sorted(out, key=lambda x: (x["cover"], x["market"], x["code"], x["reason"])))


# ---------------------------------------------------------------- 融券、借券賣出餘額
def flow(m: str, d: str) -> dict:
    j = (MK.jget(m, TW + "rwd/zh/marginTrading/TWT93U", {"date": d.replace("-", ""), "response": "json"}) if m == "twse"
         else MK.jget(m, TP + "margin/sbl", {"date": d.replace("-", "/"), "response": "json"}))
    t = table(j)
    if j.get("date") != d.replace("-", "") or not t.get("data"):
        return {}
    f = t["fields"]
    if "餘額" not in f[6] or f[12] != "當日餘額" or f[5] != "現券":
        raise ValueError(f"信用額度欄位改了：{f}")
    out = {}
    for r in t["data"]:
        c = r[0].strip()
        if CODE_OK.fullmatch(c):
            out[c] = [int(MK.num(r[6]) or 0), int(MK.num(r[12]) or 0)]
    return out if len(out) >= 400 else {}


def flows(days: list[str]) -> bool:
    """回傳最新一天是否已有資料"""
    for d in days:
        p = OUT / "flows" / d[:4] / f"{d}.json.gz"
        if p.exists():
            continue
        try:
            tw = flow("twse", d)
            tp = flow("tpex", d) if tw else {}
        except Exception as e:  # noqa: BLE001
            print(f"餘額 {d} 失敗：{e}")
            continue
        if tw and tp:
            dump(p, {"date": d, "twse": tw, "tpex": tp})
        else:
            print(f"餘額 {d} 還沒公布")
    return (OUT / "flows" / days[-1][:4] / f"{days[-1]}.json.gz").exists()


# ---------------------------------------------------------------- 當沖券差
def fee(m: str, last: str) -> dict:
    """last 所在月份、到 last 為止的券差：{日期: [[代號, 股數, 加權費率, 最高費率, 筆數]]}"""
    j = (MK.jget(m, TW + "exchangeReport/BFIF8U", {"date": last.replace("-", ""), "response": "json"}) if m == "twse"
         else MK.jget(m, TP + "intraday/fee", {"date": last.replace("-", "/"), "response": "json"}))
    t = table(j)
    f = t.get("fields") or []
    if str(j.get("stat", "")).lower() != "ok" or len(f) < 5 or "股數" not in f[3] or "費率" not in f[4]:
        raise ValueError(f"券差欄位改了或查詢失敗：{j.get('stat')} {f}")
    g = defaultdict(list)
    for r in t["data"]:
        d, c = MK.roc(r[0]), str(r[1]).strip()
        if d[:7] != last[:7]:
            raise ValueError(f"月份不符：{d}")
        if CODE_OK.fullmatch(c):
            g[d, c].append((int(MK.num(r[3])), MK.num(str(r[4]).rstrip("% "))))
    out = defaultdict(list)
    for (d, c), v in sorted(g.items()):
        q = sum(x for x, _ in v)
        ok = [(x, y) for x, y in v if y is not None]
        out[d].append([c, q, round(sum(x * y for x, y in ok) / q, 4) if len(ok) == len(v) else None,
                       max((y for _, y in ok), default=None), len(v)])
    return dict(out)


def fees(days: list[str]) -> bool:
    months = {}
    for d in days:
        months[d[:7]] = d                                          # 每月最後一個交易日
    newest = True
    for i, (mo, last) in enumerate(sorted(months.items(), reverse=True)):
        p = OUT / "fees" / f"{mo}.json.gz"
        old = json.loads(gzip.decompress(p.read_bytes())) if p.exists() else {"twse": {}, "tpex": {}}
        if all(last in old[m] for m in old):
            continue                                               # 這個月已經齊了
        new = {}
        for m in ("twse", "tpex"):
            try:
                got = fee(m, last)
                if not set(old[m]) <= set(got):
                    raise ValueError("回傳的日期比已存的少")
                new[m] = got
            except Exception as e:  # noqa: BLE001
                print(f"券差 {m} {mo} 失敗，沿用舊資料：{e}")
                new[m] = old[m]
        dump(p, new)
        if i == 0:
            newest = all(last in new[m] for m in new)
    return newest


def main() -> None:
    wait = int(sys.argv[sys.argv.index("--wait") + 1]) if "--wait" in sys.argv else 0
    days = sorted(re.sub(r"\.json\.gz$", "", f.name) for f in (MK.ROOT / "data" / "ohlcv").glob("2*/*.json.gz"))[-BACK:]
    events()
    end = time.time() + wait * 60
    while True:
        done = all([flows(days), fees(days)])
        # 只有「今天是交易日、而且已經 21 點」才值得等；白天餘額本來就還沒公布
        if done or now().hour < 21 or days[-1] != f"{now():%Y-%m-%d}" or time.time() + 300 > end:
            break
        print("當天資料還沒齊，5 分鐘後再查", flush=True)
        time.sleep(300)
    print("最新一天齊全" if done else "最新一天還沒齊，下次再補")


if __name__ == "__main__":
    main()
