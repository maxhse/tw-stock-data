#!/usr/bin/env python3
"""公司資訊：重大訊息、法說會、庫藏股、可轉債（tw-terminal 網站「資訊」分頁直接讀）。欄位說明在 data/info/README.md。

來源：
  重大訊息 公開資訊觀測站「當日重大訊息」（ajax_t05st02，含全文）。D 日的頁面＝前一日 17:30 以後到 D 日 17:30，所以晚上的要看隔天那頁
  法說會   觀測站「法人說明會一覽表」（ajax_t100sb02_1），一個月、一個市場一頁
  庫藏股   觀測站「買回自己公司股份彙總統計表」（ajax_t35sc09），依董事會決議日
  可轉債   櫃買 OpenAPI bond_ISSBD5_data（還在外流通的轉換債），加上重大訊息裡標題提到可轉債的

用法：
  python engine/info.py update                       給 workflow 用
  python engine/info.py msg 2026-10-01 2026-12-24    回補重大訊息
  python engine/info.py conf 202601 202612           回補法說會
  python engine/info.py buyback 2021-01-01           回補庫藏股（到今天）
抓不到的那一項保留舊資料、最後以錯誤結束；其他項照常更新。
"""
import html, json, os, re, subprocess, sys, time, unicodedata
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "info")
MOPS = "https://mopsov.twse.com.tw/mops/web/"
CB = "https://www.tpex.org.tw/openapi/v1/bond_ISSBD5_data"
MARKETS = {"sii": "上市", "otc": "上櫃", "rotc": "興櫃", "pub": "公開發行"}
PAUSE = 12           # 觀測站短時間多次請求會回 307 警告頁，不要再調快
CB_NEWS_DAYS = 90    # 可轉債公告看最近幾天
CB_WORD = re.compile(r"轉換公司債|可轉債|交換公司債")
CB_SKIP = re.compile(r"增資基準日|變更登記")     # 債券換成股票後的例行登記，重大訊息裡還看得到


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def curl(url, form=None):
    p = subprocess.run(["curl", "-sS", "-m", "45", "-A", "Mozilla/5.0", *(["-d", form] if form else []), url], capture_output=True)
    return p.stdout.decode("utf-8", "replace")


def mops(page, form, ok, parse, tries=6):
    """ok＝正常頁面一定有的字。回傳 parse 解析好的列；查無資料回 []；一直被擋或格式變了回 None"""
    for i in range(tries):
        t = curl(MOPS + page, form)
        time.sleep(PAUSE)
        if ok in t:
            try:
                return parse(t)
            except (ValueError, KeyError) as e:
                print(f"::error::{page} 格式看不懂：{e}")
                return None
        if "查無" in t:
            return []
        if i < tries - 1:
            time.sleep(30)
    return None


def radical(s):
    """有些公司打的是康熙部首（⾦、⼆），看起來一樣但搜尋不到，換回一般的字"""
    return re.sub(r"[\u2e80-\u2fdf]", lambda m: unicodedata.normalize("NFKC", m[0]), html.unescape(s))


def one_line(s):
    """觀測站固定字數斷行：中文直接接起來，兩邊都是英數才留空格"""
    s = re.sub(r"(?<=[!-~])\s*\n\s*(?=[!-~])", " ", radical(s).replace("\r", "").strip())
    return re.sub(r"[ \t\u3000]+", " ", s.replace("\n", ""))


def iso(roc):
    """115/12/30 → 2026-12-30；不是日期回空字串"""
    m = re.fullmatch(r"\s*(\d{2,3})/(\d{1,2})/(\d{1,2})\s*", roc)
    return f"{int(m[1]) + 1911}-{int(m[2]):02d}-{int(m[3]):02d}" if m else ""


def cells(row):
    return re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)


def text(c):
    return one_line(re.sub(r"<[^>]+>", " ", c).replace("&nbsp;", " ")).strip()


def read(name, default):
    p = os.path.join(ROOT, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def write(name, obj):
    """陣列一筆一行：每次更新只差幾行，repo 不會長太快"""
    p = os.path.join(ROOT, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    d = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    parts = []
    for k, v in obj.items():
        if isinstance(v, list) and v:
            parts.append(f"{d(k)}:[\n" + ",\n".join(map(d, v)) + "\n]")
        else:
            parts.append(f"{d(k)}:{d(v)}")
    with open(p + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write("{\n" + ",\n".join(parts) + "\n}\n")
    os.replace(p + ".tmp", p)


# ---------- 重大訊息 ----------
def parse_msg(t):
    """→ [(日期, [代號,簡稱,市場,時分秒,主旨,條款,序號], [事實發生日, 全文])]"""
    out = []
    for f in re.findall(r"<form action='/mops/web/ajax_t05st02'.*?</form>", t, re.S):
        h = dict(re.findall(r"name='h\d+(\d)' value='(.*?)'>(?=\s*<input)", f, re.S))
        m = re.search(r'TYPEK\.value="(\w+)"', f)
        if not {"0", "1", "2", "3", "4", "5", "6", "7", "8"} <= set(h) or not m or not re.fullmatch(r"\d{8}", h["2"]):
            raise ValueError(f"重大訊息格式不符：{f[:200]}")
        ymd = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:]}" if re.fullmatch(r"\d{8}", s) else ""
        out.append((ymd(h["2"]), [h["1"].strip(), radical(h["0"]).strip(), MARKETS[m[1]], h["3"].strip().zfill(6),
                                  one_line(h["4"]), h["6"].strip(), h["5"].strip()],
                    [ymd(h["7"]), radical(h["8"]).replace("\r", "").strip()]))
    return out


def msg_day(d):
    """抓 d 日那一頁，依發言日併進各日的檔。回傳新增幾則，抓不到回 None"""
    t = mops("ajax_t05st02", f"step=1&step00=0&firstin=1&off=1&TYPEK=all&year={d.year - 1911}&month={d.month:02d}&day={d.day:02d}", "ajax_t05st02' method", parse_msg)
    if t is None:
        return None
    by = {}
    for day, row, body in t:
        by.setdefault(day, []).append((row, body))
    n = 0
    for day, rows in by.items():
        A = {f"{r[0]}-{r[3]}-{r[6]}": r for r in read(f"msg/{day}.json", {"items": []})["items"]}
        T = read(f"txt/{day}.json", {})
        for r, b in rows:
            k = f"{r[0]}-{r[3]}-{r[6]}"
            n += k not in A
            A[k], T[k] = r, b
        write(f"msg/{day}.json", {"items": sorted(A.values(), key=lambda r: (r[3], r[0], r[6]), reverse=True)})
        write(f"txt/{day}.json", {k: T[k] for k in sorted(T)})
    return n


def msg_days():
    p = os.path.join(ROOT, "msg")
    return sorted((f[:-5] for f in os.listdir(p) if re.fullmatch(r"\d{4}-\d\d-\d\d\.json", f)), reverse=True) if os.path.isdir(p) else []


def msg_range(a, b):
    """新的先抓，中斷了也有最近的"""
    bad, d = [], b
    while d >= a:
        n = msg_day(d)
        print(f"重大訊息 {d}：{'抓不到' if n is None else f'新增 {n}'}", flush=True)
        if n is None:
            bad.append(f"重大訊息 {d}")
        d -= timedelta(days=1)
    return bad


# ---------- 法說會 ----------
def parse_conf(t, mk):
    out = []
    for r in re.findall(r"<tr[^>]*data-type='body'[^>]*>(.*?)</tr>", t, re.S):
        c = cells(r)
        if len(c) == 11 and mk == "rotc":       # 興櫃的表沒有影音那一欄
            c.insert(9, "")
        if len(c) != 12:
            raise ValueError(f"法說會欄數 {len(c)}")
        days = [iso(x) for x in re.findall(r"\d{2,3}/\d{1,2}/\d{1,2}", c[2])]
        if not days:
            raise ValueError(f"法說會日期 {c[2]}")
        pdf = lambda x: (re.search(r'fileName\.value="([^"/]+)"', x) or [0, ""])[1]
        link = lambda x: next((u for u in map(html.unescape, re.findall(r"href='(https?://[^']+)'", x))), "")
        out.append([text(c[0]), text(c[1]), MARKETS[mk], days[0], days[-1] if days[-1] != days[0] else "", text(c[3]), text(c[4]),
                    text(c[5]), pdf(c[6]), pdf(c[7]), link(c[8]), link(c[9]), text(c[10])])
    return out


def conf(months):
    """整個月、整個市場換掉（公司會改期、會後補簡報）；抓不到的不動。month 一定要兩位數，寫 1 會回「查無資料」"""
    doc, bad = read("conf.json", {"items": []}), []
    old = doc["items"]
    for ym in months:
        for mk in ("sii", "otc", "rotc"):
            new = mops("ajax_t100sb02_1", f"encodeURIComponent=1&step=1&firstin=1&off=1&TYPEK={mk}&year={int(ym[:4]) - 1911}&month={ym[4:]}&co_id=", "data-type='body'", lambda t: parse_conf(t, mk))
            if new is None:
                bad.append(f"法說會 {ym} {MARKETS[mk]}")
                continue
            keep = [r for r in old if not (r[2] == MARKETS[mk] and r[3][:7] == f"{ym[:4]}-{ym[4:]}")]
            if not new and len(old) - len(keep) > 5:
                bad.append(f"法說會 {ym} {MARKETS[mk]}（原本有資料，這次是空的，不改）")
                continue
            old = keep + new
            print(f"法說會 {ym} {MARKETS[mk]}：{len(new)}", flush=True)
    uniq = {json.dumps(r, ensure_ascii=False): r for r in old}
    write("conf.json", {"updated": doc.get("updated", "") if bad else now().strftime("%Y-%m-%d %H:%M"), "items": sorted(uniq.values(), key=lambda r: (r[3], r[5], r[0]), reverse=True)})
    return bad


# ---------- 庫藏股 ----------
def parse_buyback(t, mk):
    num = lambda s: float(s.replace(",", "")) if s else None
    out = []
    for r in re.findall(r"<tr class= '(?:even|odd)'[^>]*>(.*?)</tr>", t, re.S):
        c = [text(x) for x in cells(r)]
        if len(c) != 20 or not iso(c[3]):
            raise ValueError(f"庫藏股欄數 {len(c)}")
        out.append([c[1], c[2], MARKETS[mk], iso(c[3]), c[4], num(c[6]), num(c[7]), num(c[8]), iso(c[9]), iso(c[10]), c[11],
                    num(c[13]), num(c[15]), num(c[16]), num(c[17]), num(c[18]), c[19]])
    return out


def buyback(start):
    doc, bad, today = read("buyback.json", {"items": []}), [], now().date()
    old = doc["items"]
    for mk in ("sii", "otc"):
        a, b = (f"{d.year - 1911}{d:%m%d}" for d in (start, today))
        new = mops("ajax_t35sc09", f"encodeURIComponent=1&step=1&firstin=1&off=1&TYPEK={mk}&d1={a}&d2={b}&RD=1", "買回自己公司股份彙總統計表", lambda t: parse_buyback(t, mk))
        if new is None:
            bad.append(f"庫藏股 {MARKETS[mk]}")
            continue
        keep = [r for r in old if not (r[2] == MARKETS[mk] and r[3] >= start.isoformat())]
        if not new and len(old) - len(keep) > 5:
            bad.append(f"庫藏股 {MARKETS[mk]}（原本有資料，這次是空的，不改）")
            continue
        old = keep + new
        print(f"庫藏股 {MARKETS[mk]}：{len(new)}", flush=True)
    write("buyback.json", {"updated": doc.get("updated", "") if bad else now().strftime("%Y-%m-%d %H:%M"), "items": sorted(old, key=lambda r: (r[3], r[0]), reverse=True)})
    return bad


# ---------- 可轉債 ----------
def cb():
    ymd = lambda s: f"{s[:4]}-{s[4:6]}-{s[6:]}" if re.fullmatch(r"\d{8}", s or "") else ""
    old, bad, items = read("cb.json", {"items": []}), [], None
    for i in range(6):
        try:
            d = json.loads(curl(CB))
            if len(d) < 200:
                raise ValueError(f"只有 {len(d)} 檔")
            f = lambda s: float(s) if s and float(s) else None
            items = [[r["IssuerCode"].strip(), r["IssuerName"].strip(), r["BondCode"].strip(), r["ShortName"].strip(),
                      ymd(r["IssueDate"]), ymd(r["ListingDate"]), ymd(r["MaturityDate"]), f(r["IssueAmount"]), float(r["OutstandingAmount"] or 0),
                      f(r["Conversion/ExchangePriceAtIssuance"]), ymd(r["Conversion/ExchangePeriodStartDate"]), ymd(r["Conversion/ExchangePeriodEndDate"]),
                      ymd(r["PutOptionDate"]), f(r["PutOptionPrice"]), r["GuaranteeDescription"].strip() if r["Guaranteed"] != "2" else "",
                      re.sub(r"^\w{4}(?=[^\w]|[\u4e00-\u9fff])", "", r["Underwriter"].strip())]
                     for r in d if r["OfferingMethod"] == "7" and r["Currency"] == "1"]       # 7＝公開發行；私募（8）沒有掛牌，不放
            items.sort(key=lambda r: (r[4], r[2]), reverse=True)
            break
        except (ValueError, KeyError) as e:
            print(f"可轉債：{e!r}", flush=True)
            time.sleep(20)
    if items is None:
        bad.append("可轉債")
        items = old["items"]
    since = (now().date() - timedelta(days=CB_NEWS_DAYS)).isoformat()
    news = [[day, *r] for day in msg_days() if day >= since for r in read(f"msg/{day}.json", {})["items"] if CB_WORD.search(r[4]) and not CB_SKIP.search(r[4])]
    write("cb.json", {"updated": old.get("updated", "") if bad else now().strftime("%Y-%m-%d %H:%M"), "items": items, "news": news})
    print(f"可轉債：{len(items)} 檔，公告 {len(news)} 則", flush=True)
    return bad


def finish(bad, stamp=True):
    days = msg_days()
    old = read("index.json", {})
    write("index.json", {"updated": now().strftime("%Y-%m-%d %H:%M") if stamp else old.get("updated", ""), "days": days})
    for b in bad:
        print(f"::error::{b} 抓不到，保留舊資料")
    sys.exit(1 if bad else 0)


def main():
    what, a = sys.argv[1], sys.argv[2:]
    today = now().date()
    if what == "msg":
        finish(msg_range(date.fromisoformat(a[0]), date.fromisoformat(a[1]) + timedelta(days=1)), False)   # 最後一天 17:30 以後的在隔天那頁
    if what == "conf":
        ms, y = [], a[0]
        while y <= a[1]:
            ms.append(y)
            y = f"{int(y[:4]) + int(y[4:]) // 12}{int(y[4:]) % 12 + 1:02d}"
        finish(conf(ms), False)
    if what == "buyback":
        finish(buyback(date.fromisoformat(a[0])), False)
    if what != "update":
        raise SystemExit(__doc__)
    # 從上次更新的那天看到明天；停了幾天也會自己補（最多 14 天）
    last = read("index.json", {}).get("updated", "")[:10] or today.isoformat()
    since = max(min(date.fromisoformat(last), today) - timedelta(days=1), today - timedelta(days=14))
    bad = msg_range(since, today + timedelta(days=1))
    msg_ok = not bad
    m = lambda n: f"{(today.year * 12 + today.month - 1 + n) // 12}{(today.month - 1 + n) % 12 + 1:02d}"
    if now().hour >= 21 or now().hour < 9 or "--all" in a:                     # 上月會後補簡報、更遠的月份，一天看一兩次就夠
        bad += conf([m(-1), m(0), m(1), m(2)]) + buyback(today - timedelta(days=200))
    else:
        bad += conf([m(0), m(1)])
    bad += cb()
    finish(bad, msg_ok)


if __name__ == "__main__":
    main()
