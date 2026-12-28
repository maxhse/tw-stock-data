"""每日新聞：接收 Claude 雲端排程寫的新聞摘要（news-inbox 分支的 inbox/），檢查後併進 data/news/，網站「資訊 › 每日新聞」直接讀。
由 .github/workflows/news.yml 執行；格式和排程要照做的規則在 data/news/README.md。只用標準函式庫。

用法（在 repo 根目錄）：
  python engine/news.py <inbox 資料夾>             收下 *.json，處理完刪掉，並更新上一層的 recent.md
  python engine/news.py <inbox 資料夾> --offline   同上，但不去確認新聞網址打得開
  python engine/news.py --check                    檢查 data/news 全部的檔

- 逐則檢查：對的收下，錯的丟掉，原因寫在 recent.md 給下次排程看（新聞隔天就過時，不留著重送）。
- 新聞網址會實際連一次：404、410 或網域不存在就不收，擋 AI 編出來的連結。其他情況（擋機器人、逾時）照收。
- 近 7 天已經有的同一篇（網址一樣）略過。同一天可以送好幾次，新的接在後面，「今日重點」換成最新的。
這次有沒通過的就以 3 結束（workflow 會標成失敗，GitHub 寄信通知）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import socket
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

OUT = Path(__file__).resolve().parents[1] / "data" / "news"
TPE = dt.timezone(dt.timedelta(hours=8))
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CODE = re.compile(r"^[0-9]{4,6}[A-Z]?$")                      # 台股
USCODE = re.compile(r"^[A-Z][A-Z0-9]{0,5}(-[A-Z]{1,2})?$")    # 美股，寫法跟網站美股頁一樣：NVDA、BRK-B
CATS = ("美股", "國際", "總經", "產業", "匯率原物料", "台股", "今日留意")   # 畫面照這個順序排
KINDS = ("官方公告", "媒體報導", "市場傳聞")   # 消息有沒有被證實，怎麼分看 README
# 只收財經專業媒體和官方（2026-12-28 Max），要加媒體就加在這裡。綜合新聞網（民視、三立、Newtalk、聯合新聞網…）不收
SITES = (
    "money.udn.com", "ctee.com.tw", "cnyes.com", "moneydj.com", "digitimes.com", "digitimes.com.tw", "technews.tw",
    "cnn.com", "reuters.com", "bloomberg.com", "cnbc.com", "wsj.com", "ft.com", "barrons.com", "marketwatch.com",
    "economist.com", "nikkei.com", "finance.yahoo.com", "tw.stock.yahoo.com", "investing.com",
    "twse.com.tw", "tpex.org.tw", "taifex.com.tw", "businesswire.com", "prnewswire.com", "globenewswire.com",
)
OFFICIAL = re.compile(r"(^|\.)gov(\.[a-z]{2})?$|^(ir|investors?)\.")         # 政府（.gov、.gov.tw）、公司投資人關係網站
REPRINT = re.compile(r"^(Reuters|Bloomberg|CNBC|WSJ|Financial Times|日經|Economist|Investing\.com)（.+）$")   # 原站擋 AI 或要付費，別家轉載的全文可以用（Max），來源要寫明轉載網站
TEXT = {"title": (True, 80), "summary": (True, 300), "impact": (False, 150), "source": (True, 30)}   # 欄位: (必填, 字數上限)
KEYS = {*TEXT, "cat", "kind", "url", "time", "stocks"}
TIME = re.compile(r"^\d{4}-\d{2}-\d{2}( ([01]\d|2[0-3]):[0-5]\d)?$")
OLD_DAYS = 4       # 新聞最多幾天前的（週一早上要能收週五的）；「今日留意」是預告，不限
BRIEF = (200, 350)   # 今日重點合計字數：Max 要 350 字內
SEEN_DAYS = 7      # 往前幾天算重複
RECENT_DAYS = 3    # recent.md 列幾天的標題


def is_day(s) -> bool:
    try:
        return isinstance(s, str) and bool(DAY.match(s)) and bool(dt.date.fromisoformat(s))
    except ValueError:
        return False


def read(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write(p: Path, obj) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(p)


def clean(url: str) -> str:
    """拿掉 utm_ 追蹤參數（搜尋工具常會加）和 #:~:text=，才認得出同一篇；其他參數原封不動"""
    u = urlsplit(url.strip())
    q = "&".join(x for x in u.query.split("&") if not x.lower().startswith("utm_"))
    return urlunsplit((u.scheme, u.netloc, u.path, q, "" if u.fragment.startswith(":~:") else u.fragment))


def bad_url(url) -> str:
    try:
        u = urlsplit(url.strip()) if isinstance(url, str) else None
        ok = u and u.scheme == "https" and u.hostname and "." in u.hostname and not u.username
    except ValueError:
        ok = False
    if not ok or len(url) > 1000:
        return "url 必填，要是 https:// 開頭的新聞網址"
    if u.path in ("", "/") and not u.query:
        return "url 要是那篇新聞的網址，不能只放網站首頁"
    return ""


def is_code(c, name) -> bool:
    return isinstance(c, str) and bool(CODE.match(c) or USCODE.match(c)) and isinstance(name, str) and bool(name.strip())


def pro(url: str, source) -> bool:
    host = urlsplit(url.strip()).hostname or ""
    return any(host == s or host.endswith("." + s) for s in SITES) or bool(OFFICIAL.search(host)) or isinstance(source, str) and bool(REPRINT.match(source))


def check(r, date: str, now: dt.datetime) -> list[str]:
    if not isinstance(r, dict):
        return ["不是物件"]
    e = [f"不認得的欄位：{k}" for k in r if k not in KEYS]
    if r.get("cat") not in CATS:
        e.append(f"cat 只能是 {'、'.join(CATS)}")
    if r.get("kind") not in KINDS:
        e.append(f"kind 只能是 {'、'.join(KINDS)}")
    elif r["kind"] == "市場傳聞" and isinstance(r.get("title"), str) and not re.search("[傳據]", r["title"]):
        e.append("市場傳聞的 title 要寫「傳」或「據報導」，不能寫得像已經證實")
    for k, (must, n) in TEXT.items():
        v = r.get(k)
        if v is None and not must:
            continue
        if not isinstance(v, str) or not v.strip() or len(v) > n:
            e.append(f"{k} {'必填，' if must else ''}要是 1 到 {n} 字的文字")
    if m := bad_url(r.get("url")):
        e.append(m)
    elif not pro(r["url"], r.get("source")):
        e.append(f"{urlsplit(r['url'].strip()).hostname} 不在財經專業媒體名單（engine/news.py 的 SITES），換一篇")
    t = r.get("time")
    if t is None:
        if r.get("cat") != "今日留意":
            e.append("time（新聞的發布時間）必填，找不到發布時間的新聞不要用")
    elif not (isinstance(t, str) and TIME.match(t) and is_day(t[:10])):
        e.append('time（新聞的發布時間，台北）格式："2026-12-28 15:54"，只知道日期就寫 "2026-12-28"')
    elif t[:10] > date or t > (now + dt.timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M"):   # 只有日期的，字串一定比當天的時分小
        e.append(f"time {t} 還沒到，要換算成台北時間")
    elif r.get("cat") != "今日留意" and t[:10] < (dt.date.fromisoformat(date) - dt.timedelta(days=OLD_DAYS)).isoformat():
        e.append(f"舊聞：{t} 發布，超過 {OLD_DAYS} 天")
    st = r.get("stocks", [])
    if not isinstance(st, list) or len(st) > 12 or any(not isinstance(s, dict) or not is_code(s.get("code"), s.get("name")) for s in st):
        e.append('stocks 格式：[{"code": "2330", "name": "台積電"}]，最多 12 檔，code 要加引號，美股放美股代號')
    return e


def check_brief(b, total: int) -> str:
    """送來的 brief：每條附上內容出自 items 的第幾則（從 1 起算）"""
    if not isinstance(b, list) or not 3 <= len(b) <= 7 or any(
        not isinstance(x, dict) or set(x) != {"text", "from"} or not isinstance(x["text"], str) or not x["text"].strip()
        or not isinstance(x["from"], list) or not x["from"] or any(type(i) is not int or not 1 <= i <= total for i in x["from"]) for x in b
    ):
        return 'brief（今日重點）必填，3 到 7 條，格式：{"text": "重點", "from": [1, 3]}，from 是內容出自 items 的第幾則（從 1 起算）'
    n = sum(len(x["text"]) for x in b)
    return "" if BRIEF[0] <= n <= BRIEF[1] else f"brief（今日重點）合計 {n} 字，要在 {BRIEF[0]} 到 {BRIEF[1]} 字"


def dead(url: str) -> str:
    """網址確定不存在才回原因；連得到但被擋、逾時都算存在"""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; link-check)", "Accept": "text/html,*/*"})
    try:
        urllib.request.urlopen(req, timeout=10).close()
    except urllib.error.HTTPError as x:
        return f"網址打不開（{x.code}）：{url}" if x.code in (404, 410) else ""
    except urllib.error.URLError as x:
        return f"網域不存在：{url}" if isinstance(x.reason, socket.gaierror) and x.reason.errno == socket.EAI_NONAME else ""
    except Exception:   # 憑證、連線中斷、奇怪的回應：不能證明網址是假的
        return ""
    return ""


def days() -> dict[str, dict]:
    return {p.stem: read(p) for p in sorted(OUT.glob("*.json")) if DAY.match(p.stem)}


def take(p: Path, old: dict[str, dict], now: dt.datetime, offline: bool) -> tuple[int, int, list[str]]:
    """收一個新檔，直接寫進網站的資料夾。回傳（新增、略過、沒通過的原因）"""
    today = now.date().isoformat()
    try:
        x = read(p)
        json.dumps(x, ensure_ascii=False, allow_nan=False).encode()   # NaN、壞掉的字元之後會寫不出去，在這裡就擋
    except (OSError, ValueError, RecursionError) as err:
        return 0, 0, [f"讀不到或不是 JSON：{err}"]
    if not isinstance(x, dict) or not isinstance(x.get("items"), list):
        return 0, 0, ['最外層要是 {"date": "YYYY-MM-DD", "brief": [ … ], "items": [ … ]}']
    date = x.get("date", today)
    if not is_day(date) or not (now.date() - dt.timedelta(days=SEEN_DAYS)).isoformat() <= date <= today:
        return 0, 0, [f"date 要是 YYYY-MM-DD，只能是最近 {SEEN_DAYS} 天，不能是未來"]

    bad, good, skip = [], [], 0
    since = (dt.date.fromisoformat(date) - dt.timedelta(days=SEEN_DAYS)).isoformat()
    seen = {i["url"] for d, v in old.items() if d >= since for i in v["items"]}
    mine, out = set(), set()   # out＝被剔除的是第幾則
    for n, r in enumerate(x["items"], 1):
        if e := check(r, date, now):
            out.add(n)
            bad.append(f"第 {n} 則 {r.get('title', '') if isinstance(r, dict) else ''}：{'；'.join(e)}")
            continue
        r = {**r, "url": clean(r["url"])}
        if r["url"] in seen or (r["url"], r["title"]) in mine:   # 同一篇可以拆成兩則（大盤、個股），標題不同就好
            skip += 1
            continue
        mine.add((r["url"], r["title"]))
        good.append((n, r))
    if good and not offline:
        with ThreadPoolExecutor(8) as ex:
            res = list(ex.map(lambda g: dead(g[1]["url"]), good))
        bad += [f"第 {n} 則 {r['title']}：{m}" for (n, r), m in zip(good, res) if m]
        out |= {n for (n, _), m in zip(good, res) if m}
        good = [g for g, m in zip(good, res) if not m]

    brief = x.get("brief")
    if m := check_brief(brief, len(x["items"])):
        bad.append(m)
        brief = None
    else:   # 用到被剔除新聞的那幾條不能上網站；全部都用到就保留原本的重點
        cut = [b for b in brief if out & set(b["from"])]
        bad += [f"brief 拿掉一條（用到沒通過的第 {'、'.join(str(i) for i in sorted(out & set(b['from'])))} 則）：{b['text']}" for b in cut]
        brief = [b["text"] for b in brief if b not in cut] or None
    cur = old.get(date, {"items": []})
    if not good and (brief is None or not cur["items"]):
        return 0, skip, bad   # 沒有新聞就不要只留一段重點
    new = {"date": date, "updated": now.strftime("%Y-%m-%dT%H:%M")}
    if brief := brief or cur.get("brief"):
        new["brief"] = brief
    new["items"] = cur["items"] + [r for _, r in good]
    old[date] = new
    OUT.mkdir(parents=True, exist_ok=True)
    write(OUT / f"{date}.json", new)
    write(OUT / "index.json", {"updated": new["updated"], "days": sorted(old, reverse=True)})
    return len(good), skip, bad


def recent(old: dict[str, dict], now: dt.datetime, result: str, bad: list[str]) -> str:
    """給下次排程看的：上次結果、最近幾天寫過的標題"""
    out = [f"# 上次收件（{now:%Y-%m-%d %H:%M}）", result, *(f"- {b}" for b in bad), "", "# 最近寫過的新聞（沒有新進展就不要再寫）"]
    for d in sorted(old, reverse=True)[:RECENT_DAYS]:
        out += [f"## {d}", *(f"- {i['title']}" for i in old[d]["items"])]
    return "\n".join(out) + "\n"


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("box", nargs="?", type=Path)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    old = days()

    if a.check:
        bad = [f"{d} 第 {n} 則：{m}" for d, x in old.items() for n, r in enumerate(x["items"], 1) for m in check(r, d, dt.datetime.now(TPE))]
        bad += [f"{d}：brief 要是文字陣列" for d, x in old.items() if "brief" in x and not (x["brief"] and all(isinstance(s, str) and s for s in x["brief"]))]
        print("\n".join(bad) or f"{len(old)} 天都沒問題")
        return bool(bad)
    if not a.box:
        ap.error("要給 inbox 資料夾，或用 --check")

    files = sorted(a.box.glob("*.json"))
    if not files:
        return 0
    now = dt.datetime.now(TPE)
    n_new = n_skip = 0
    bad = []
    for p in files:
        n, k, b = take(p, old, now, a.offline)
        n_new, n_skip = n_new + n, n_skip + k
        bad += [f"{p.name} {m}" for m in b]
        p.unlink()
    result = f"新增 {n_new} 則、略過 {n_skip} 則（最近已經有）、沒通過 {len(bad)} 個"
    (a.box.parent / "recent.md").write_text(recent(old, now, result, bad), encoding="utf-8", newline="\n")
    print(result)
    for b in bad:
        print(f"沒通過 {b}", file=sys.stderr)
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
