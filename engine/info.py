#!/usr/bin/env python3
"""公司資訊：重大訊息、行事曆、內部人、庫藏股、可轉債、新上市櫃、裁罰與經營權（tw-terminal 網站「資訊」分頁直接讀）。欄位說明在 data/info/README.md。

來源：
  重大訊息 公開資訊觀測站「當日重大訊息」（ajax_t05st02，含全文）。D 日的頁面＝前一日 17:30 以後到 D 日 17:30，所以晚上的要看隔天那頁
  法說會   觀測站「法人說明會一覽表」（ajax_t100sb02_1），一個月、一個市場一頁
  庫藏股   觀測站「買回自己公司股份彙總統計表」（ajax_t35sc09），依董事會決議日
  可轉債   櫃買 OpenAPI bond_ISSBD5_data（還在外流通的轉換債），加上重大訊息裡標題提到可轉債的；董事會決議發行的從全文抽重點（cb_board.py）
  內部人轉讓 觀測站「內部人持股轉讓事前申報彙總表」（ajax_t56sb21），一個月、一個市場一頁，舊的月份也查得到
  其他      證交所、櫃買 OpenAPI（只有最新的，歷史靠自己累積）：董監持股餘額明細、股東會、除權除息預告、申請上市櫃、裁罰、經營權異動

用法：
  python engine/info.py update                       給 workflow 用
  python engine/info.py news                         每小時一次：只抓重大訊息（1～2 頁，不到 1 分鐘）
  python engine/info.py msg 2026-10-01 2026-12-24    回補重大訊息
  python engine/info.py conf 202601 202612           回補法說會
  python engine/info.py buyback 2021-01-01           回補庫藏股（到今天）
  python engine/info.py insider 202601 202612        回補內部人轉讓
抓不到的那一項保留舊資料、最後以錯誤結束；其他項照常更新。
"""
import html, json, os, re, subprocess, sys, time, unicodedata
from datetime import date, datetime, timedelta, timezone

import cb_board

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "info")
MOPS = "https://mopsov.twse.com.tw/mops/web/"
TWSE = "https://openapi.twse.com.tw/v1/"
TPEX = "https://www.tpex.org.tw/openapi/v1/"
CB = TPEX + "bond_ISSBD5_data"
MARKETS = {"sii": "上市", "otc": "上櫃", "rotc": "興櫃", "pub": "公開發行"}
PAUSE = 12           # 觀測站短時間多次請求會回 307 警告頁，不要再調快
HOLD_MONTHS = 13     # 董監持股留幾個月
IPO_SINCE = "2024-01-01"
CB_NEWS_DAYS = 90    # 可轉債公告看最近幾天
AUCTION = "https://www.twse.com.tw/rwd/zh/announcement/auction?date={}&response=json"
CB_WORD = re.compile(r"轉換公司債|可轉債|交換公司債")
CB_SKIP = re.compile(r"增資基準日|變更登記")     # 債券換成股票後的例行登記，重大訊息裡還看得到


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def curl(url, form=None, sec=45):
    p = subprocess.run(["curl", "-sS", "-m", str(sec), "-A", "Mozilla/5.0", *(["-d", form] if form else []), url], capture_output=True)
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


def roc(s):
    """1151230 → 2026-12-30，20261230 也可以；不是日期回空字串"""
    m = re.fullmatch(r"(\d{3,4})(\d\d)(\d\d)", (s or "").strip())
    return f"{int(m[1]) + (1911 if len(m[1]) == 3 else 0)}-{m[2]}-{m[3]}" if m else ""


def api(url, least=1, tries=5, sec=45):
    """證交所、櫃買 OpenAPI。櫃買常常回空的或轉址，少於 least 筆就再試；還是不行回 None"""
    for i in range(tries):
        try:
            d = json.loads(curl(url, sec=sec))
            if len(d) >= least:
                return d
            print(f"{url}：只有 {len(d)} 筆", flush=True)
        except ValueError:
            print(f"{url}：沒有回資料", flush=True)
        if i < tries - 1:
            time.sleep(10)
    return None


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


def cb_auction():
    """可轉債競價拍賣（證交所公告，上市、上櫃都在這裡）：投標期間、開標結果、實際承銷價"""
    n = lambda s: float(s.replace(",", "") or 0) or None
    doc, bad, d = read("cb_auction.json", {"items": []}), [], None
    got = {r[0]: r for r in doc["items"]}
    for i in range(3):
        try:
            d = json.loads(curl(AUCTION.format(now().year)))      # 依開標日的年份，舊的留在檔案裡
            break
        except ValueError:
            time.sleep(20)
    try:
        c = {name: i for i, name in enumerate(d.get("fields", []))}
        day = lambda r, k: r[c[k]].strip().replace("/", "-")
        for r in d.get("data") or []:                             # 年初還沒有資料時沒有 data
            if CB_WORD.search(r[c["發行性質"]]):
                v = lambda k: n(r[c[k]])
                code = r[c["證券代號"]].strip()
                got[code] = [code, r[c["證券名稱"]].strip(), day(r, "投標開始日"), day(r, "投標結束日"), day(r, "開標日期"), v("競拍數量(張)"), v("最低投標價格(元)"),
                             v("最低得標價格(元)"), v("最高得標價格(元)"), v("得標加權平均價格(元)"), v("實際承銷價格(元)"), day(r, "撥券日期(上市、上櫃日期)"), int(bool(r[c["取消競價拍賣(流標或取消)"]].strip()))]
    except (AttributeError, ValueError, KeyError, IndexError) as e:
        bad.append(f"可轉債競拍（{e!r}）")
    write("cb_auction.json", {"updated": doc.get("updated", "") if bad else now().strftime("%Y-%m-%d %H:%M"), "items": sorted(got.values(), key=lambda r: (r[4], r[0]), reverse=True)})
    print(f"可轉債競拍：{len(got)}", flush=True)
    return bad


# ---------- 內部人轉讓 ----------
def parse_insider(t, mk):
    if "筆數過多" in t:
        raise ValueError("筆數過多")
    num = lambda s: int(s.replace(",", "") or 0)
    out = []
    for r in re.findall(r"<tr class='(?:even|odd)'[^>]*>(.*?)</tr>", t, re.S):
        c = [text(x) for x in cells(r)]
        if len(c) != 18 or not iso(c[1]):
            raise ValueError(f"內部人轉讓欄數 {len(c)}")
        span = [iso(x) for x in re.findall(r"\d{2,3}/\d{1,2}/\d{1,2}", c[16])] or [""]
        out.append([c[2], c[3], MARKETS[mk], iso(c[1]), c[4], c[5], c[6], num(c[12]) + num(c[13]), num(c[10]) + num(c[11]), num(c[14]) + num(c[15]),
                    c[9], span[0], span[-1], int(c[17] == "是"), c[0]])
    return out


def insider(months):
    """整個月、整個市場換掉（之後會補上「沒轉完」的註記）。新的月份先抓，抓完一個月就存

    月初（1～7 日）這個月可能還沒有人申報，觀測站那頁不是正常表格、也不寫「查無」（2027-01-01 清晨就這樣失敗）。
    這種情形只試 2 次；同一次執行裡同市場別的月份抓得到（證明觀測站沒擋、格式沒變），就當作還沒有申報、不算失敗。
    """
    doc, bad, early, ok = read("insider.json", {"items": []}), [], [], set()
    old, today = doc["items"], now().date()
    this = f"{today:%Y%m}"
    for ym in sorted(months, reverse=True):
        for mk in ("sii", "otc"):
            y, m = int(ym[:4]), ym[4:]
            first_days = ym == this and today.day <= 7
            new = mops("ajax_t56sb21", f"encodeURIComponent=1&run=&step=1&TYPEK={mk}&year={y - 1911}&smonth={m}&emonth={m}&sstep=1&firstin=true", "預定轉讓",
                       lambda t: parse_insider(t, mk), tries=2 if first_days else 6)
            keep = [r for r in old if not (r[2] == MARKETS[mk] and r[3][:7] == f"{y}-{m}")]
            if new is None and first_days and len(old) == len(keep):
                early.append((ym, mk))           # 先記著，看同市場別的月份抓不抓得到再決定
                continue
            if new is None or (not new and len(old) - len(keep) > 5):
                bad.append(f"內部人轉讓 {ym} {MARKETS[mk]}")
                continue
            ok.add(mk)
            old = keep + new
            print(f"內部人轉讓 {ym} {MARKETS[mk]}：{len(new)}", flush=True)
        write("insider.json", {"updated": doc.get("updated", "") if bad else now().strftime("%Y-%m-%d %H:%M"), "items": sorted(old, key=lambda r: (r[3], r[0]), reverse=True)})
    for ym, mk in early:
        if mk in ok:
            print(f"內部人轉讓 {ym} {MARKETS[mk]}：月初還沒有申報，先跳過", flush=True)
        else:
            bad.append(f"內部人轉讓 {ym} {MARKETS[mk]}")
    return bad


# ---------- 董監持股和質押 ----------
def scale(ps):
    """選任後配股、減資會讓每個人的持股一起變成同樣倍數。至少兩人倍數相同、而且比沒變的人多，就當成是這種情形，回傳倍數"""
    rs = [round(p[3] / p[2], 3) for p in ps if p[2] >= 1000 and p[3]]
    same = [r for r in rs if abs(r - 1) > 0.004]
    k = max(same, key=same.count, default=1)
    return k if same.count(k) >= max(2, len(rs) - len(same) + 1) else 1


def hold():
    """每月一次。董監＝董事、獨立董事、監察人「本人」；法人派的代表人自己的持股不算，同一個法人佔好幾席只算一次（和觀測站的彙總表同樣算法）"""
    doc, who, bad = read("hold.json", {"items": []}), {}, []
    old = {r[0]: r for r in doc["items"]}
    out = dict(old)
    for mk, u, base in (("上市", TWSE, "opendata/t187ap{}_L"), ("上櫃", TPEX, "mopsfin_t187ap{}_O")):
        d, co = api(u + base.format("11"), 5000, sec=90), api(u + base.format("03"), 500)
        if d is None or co is None:
            bad.append(f"董監持股 {mk}")
            continue
        issued = {(r.get("公司代號") or r.get("SecuritiesCompanyCode")).strip(): int(r.get("已發行普通股數或TDR原股發行股數") or r.get("IssueShares") or 0) for r in co}
        ym = max(r["資料年月"] for r in d)
        ym = f"{int(ym[:3]) + 1911}-{ym[3:]}"
        by = {}
        for r in d:
            title = r["職稱"].strip()
            if not title.endswith("本人") or not re.search("董事|監察人|大股東", title):
                continue
            code, name = r["公司代號"].strip(), radical(r["姓名"]).strip()
            c = by.setdefault(code, (r["公司名稱"].strip(), {}))[1]
            first = int((r.get("選任時持股 ") or r.get("選任時持股") or "0").strip() or 0)
            p = c.setdefault(name, [title[:-2], name, 0, int(r["目前持股"] or 0), int(r["設質股數"] or 0)])
            p[2] = max(p[2], first)      # 同一個法人的第二席起，選任時持股常常填 0
            if p[0] == "大股東":
                p[0] = title[:-2]        # 同時是董事的大股東算董事
        for code, (name, ps) in by.items():
            seat = [p for p in ps.values() if p[0] != "大股東"]
            big = [p for p in ps.values() if p[0] == "大股東"]
            s = lambda rows, i: sum(p[i] for p in rows)
            n = issued.get(code, 0)      # 選任時持股比現在的總股數還多：公司填錯，或減資太多沒辦法比，不放
            hist = {m: v for m, v in (old.get(code) or [0] * 7 + [[]])[7]}
            hist[ym] = [s(seat, 3), s(seat, 4)]
            out[code] = [code, name, mk, n, None if s(seat, 2) > n else round(s(seat, 2) * scale(seat)), s(big, 3), s(big, 4), sorted(hist.items(), reverse=True)[:HOLD_MONTHS]]
            who[code] = sorted((p for p in ps.values() if p[2] or p[3]), key=lambda p: -p[3])
        for code in [c for c, r in out.items() if r[2] == mk and c not in by]:
            del out[code]                # 下市或轉市場
        print(f"董監持股 {mk} {ym}：{len(by)} 家", flush=True)
    write("hold.json", {"updated": doc.get("updated", "") if bad else now().strftime("%Y-%m-%d %H:%M"), "items": [out[c] for c in sorted(out)]})
    if not bad:
        write("hold_who.json", {c: who[c] for c in sorted(who)})
    return bad


# ---------- 股東會、除權息、新上市櫃、裁罰、經營權（都是 OpenAPI，一次一整份） ----------
def merge(name, key, parts, bad, day, n=2):
    """把各市場新抓到的併進 name 檔的 key。parts＝[(市場, 新的列或 None)]，列的第 n 欄是市場。
    來源只給最近一段，所以新資料裡最早那天之後的整段換掉（改期、取消會跟著變），更早的留著"""
    rows = read(name, {}).get(key, [])
    for mk, new in parts:
        if new is None:
            bad.append(f"{name} {mk}")
        elif new:
            first = min(r[day] for r in new)
            rows = [r for r in rows if r[n] != mk or r[day] < first] + new
    return sorted(rows, key=lambda r: (r[day], r[0]), reverse=True)


def stamp(name, bad):
    return read(name, {}).get("updated", "") if bad else now().strftime("%Y-%m-%d %H:%M")


def meet():
    def rows(mk, d):
        return d and [[r["公司代號"].strip(), r["公司名稱"].strip(), mk, roc(r["開會日期"]), r["股東常(臨時)會"].strip(), one_line(r["開會地點"]), int(r["是否改選董監"].strip() == "是")] for r in d if roc(r["開會日期"])]
    bad = []
    items = merge("meet.json", "items", [("上市", rows("上市", api(TWSE + "opendata/t187ap41_L"))), ("上櫃", rows("上櫃", api(TPEX + "t187ap41_O")))], bad, 3)
    write("meet.json", {"updated": stamp("meet.json", bad), "items": items})
    print(f"股東會：{len(items)}", flush=True)
    return bad


def exright():
    """現金股利元；配股率、認購率是每一股配幾股；還沒公布的是 null"""
    def f(s):
        try:
            return float(s) or None
        except ValueError:
            return None
    def rows(mk, d, day, code, name, kind, stock, sub, px, cash):
        return d and [[r[code].strip(), r[name].strip(), mk, roc(r[day]), r[kind].replace("除", "").strip(), f(r[cash]), f(r[stock]), f(r[sub]), f(r[px])] for r in d if roc(r[day])]
    bad = []
    items = merge("exright.json", "items", [
        ("上市", rows("上市", api(TWSE + "exchangeReport/TWT48U_ALL"), "Date", "Code", "Name", "Exdividend", "StockDividendRatio", "SubscriptionRatio", "SubscriptionPricePerShare", "CashDividend")),
        ("上櫃", rows("上櫃", api(TPEX + "tpex_exright_prepost"), "ExRrightsExDividendDate", "SecuritiesCompanyCode", "CompanyName", "ExRrightsExDividend", "StockDividendRatio", "SubscriptionRatioToNewSharesIssued", "SubscriptionPricePerShare", "CashDividend")),
    ], bad, 3)
    write("exright.json", {"updated": stamp("exright.json", bad), "items": items})
    print(f"除權息：{len(items)}", flush=True)
    return bad


def ipo():
    """申請日、審議會、董事會通過、契約（上市＝主管機關備查，上櫃＝核准櫃檯買賣）、掛牌日"""
    px = lambda s: float(s) if re.fullmatch(r"[\d.]+", s or "") and float(s) else None
    row = lambda code, name, mk, cap, uw, price, note, *days: [code.strip(), name.strip(), mk, *map(roc, days), cap, uw.strip(), px(price), note.strip()]
    bad, got = [], {}
    local, foreign, listed = (api(TWSE + "company/" + x, 50) for x in ("applylistingLocal", "applylistingForeign", "newlisting"))
    otc = api(TPEX + "tpex_esb_applicant_companies", 10)
    if local is None or foreign is None or listed is None:
        bad.append("申請上市")
    else:
        k = ["Code", "Company", "ApplicationDate", "Chairman", "AmountofCapital ", "CommitteeDate", "ApprovedDate", "AgreementDate", "ListingDate", "ApprovedListingDate"]
        for r in listed:                 # 已掛牌的；創新板只有這裡有
            got[r["Code"], roc(r["ApplicationDate"])] = row(r["Code"], r["Company"], "上市", int(r["AmountofCapital "] or 0) * 1000, r["Underwriter"], r["UnderwritingPrice"], r["Note"], r["ApplicationDate"], r["CommitteeDate"], r["ApprovedDate"], r["AgreementDate"], r["ApprovedListingDate"])
        for r in local:                  # 這份的欄位名稱整排往前錯一格（Code 其實是序號）；修好了就照原名讀
            v = [r[x] for x in k]
            v = v[1:] if roc(v[3]) else v[:8] + v[9:]
            if not roc(v[2]):
                bad.append("申請上市（本國公司欄位變了）")
                break
            got[v[0], roc(v[2])] = row(v[0], v[1], "上市", int(v[4] or 0) * 1000, r["Underwriter"], r["UnderwritingPrice"], r["Note"], v[2], v[5], v[6], v[7], v[8])
        for r in foreign:
            got[r["Code"], roc(r["ApplicationDate"])] = row(r["Code"], r["Company"], "上市", int(r["AmountofCapital "] or 0) * 1000, r["Underwriter"], r["UnderwritingPrice"], r["Note"], r["ApplicationDate"], r["CommitteeDate"], r["ApprovedDate"], r["AgreementDate"], r["ListingDate"])
    twse = None if bad else [r for r in got.values() if r[3] >= IPO_SINCE]
    tpex = otc and [row(r["SecuritiesCompanyCode"], r["CompanyName"], "上櫃", int(r["CapitalWhileApplying"] or 0), r["LeadUnderwriter"], r["OfferingPrice"], r["Note"], r["Date"], r["TPExListingScreeningCommitteeDate"], r["TPExSanctionedDate"], r["TPExApprovedTradingDate"], r["ListingDate"]) for r in otc]
    bad = []
    items = merge("ipo.json", "items", [("上市", twse), ("上櫃", tpex)], bad, 3)
    write("ipo.json", {"updated": stamp("ipo.json", bad), "items": items})
    print(f"申請上市櫃：{len(items)}", flush=True)
    return bad


def alert():
    """金管會裁罰、經營權異動。來源只留最近一兩年，這裡只增不刪"""
    def add(key, parts):
        rows = {json.dumps(r[:5], ensure_ascii=False): r for r in old.get(key, [])}
        for mk, d, f in parts:
            if d is None:
                bad.append(f"{key} {mk}")
            rows.update({json.dumps(r[:5], ensure_ascii=False): r for r in map(f, d or []) if r[0] and r[3]})
        return sorted(rows.values(), key=lambda r: (r[3], r[0]), reverse=True)
    old, bad = read("alert.json", {}), []
    t = lambda s: radical(s).replace("\r", "").strip()
    fine = lambda mk, c, n: lambda r: [r[c].strip(), r[n].strip(), mk, roc(r["發函日期"]), t(r["裁處情形"]), t(r["違規事由"]), t(r["違反法規"])]
    ctrl = lambda mk, c, n: lambda r: [r[c].strip(), r[n].strip(), mk, roc(r["經營權異動日期"]), t(r["經營權異動說明"])]
    L, O = "opendata/t187ap{}_L", "mopsfin_t187ap{}_O"
    f = add("fine", [("上市", api(TWSE + L.format(22)), fine("上市", "股票代號", "公司名稱")), ("上櫃", api(TPEX + O.format(22)), fine("上櫃", "SecuritiesCompanyCode", "CompanyName"))])
    c = add("ctrl", [("上市", api(TWSE + L.format(24)), ctrl("上市", "公司代號", "公司名稱")), ("上櫃", api(TPEX + O.format(24)), ctrl("上櫃", "SecuritiesCompanyCode", "CompanyName"))])
    write("alert.json", {"updated": stamp("alert.json", bad), "fine": f, "ctrl": c})
    print(f"裁罰 {len(f)}、經營權異動 {len(c)}", flush=True)
    return bad


def finish(bad, stamp=True):
    days = msg_days()
    try:                                 # 整理失敗不影響重大訊息本身
        write("cb_board.json", {"updated": now().strftime("%Y-%m-%d %H:%M") if stamp else read("cb_board.json", {}).get("updated", ""), "items": cb_board.build(days, lambda n: read(n, {}))})
    except Exception as e:
        bad = bad + [f"董事會決議發行可轉債（{e!r}）"]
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
    if what in ("conf", "insider"):
        ms, y = [], a[0]
        while y <= a[1]:
            ms.append(y)
            y = f"{int(y[:4]) + int(y[4:]) // 12}{int(y[4:]) % 12 + 1:02d}"
        finish((conf if what == "conf" else insider)(ms), False)
    if what == "buyback":
        finish(buyback(date.fromisoformat(a[0])), False)
    if what not in ("update", "news"):
        raise SystemExit(__doc__)
    # 從上次更新的那天看到明天；停了幾天也會自己補（最多 14 天）
    last = read("index.json", {}).get("updated", "")[:10] or today.isoformat()
    if what == "news":                   # 17:30 以後的在隔天那頁，17 點前不用看
        since = max(min(date.fromisoformat(last), today), today - timedelta(days=14))
        bad = msg_range(since, today + timedelta(days=now().hour >= 17))
        finish(bad, not bad)
    since = max(min(date.fromisoformat(last), today) - timedelta(days=1), today - timedelta(days=14))
    bad = msg_range(since, today + timedelta(days=1))
    msg_ok = not bad
    m = lambda n: f"{(today.year * 12 + today.month - 1 + n) // 12}{(today.month - 1 + n) % 12 + 1:02d}"
    if now().hour >= 21 or now().hour < 9 or "--all" in a:                     # 上月會後補簡報、更遠的月份，一天看一兩次就夠
        bad += conf([m(-1), m(0), m(1), m(2)]) + buyback(today - timedelta(days=200)) + insider([m(-1), m(0)]) + hold()
    else:
        bad += conf([m(0), m(1)]) + insider([m(-1), m(0)] if today.day <= 7 else [m(0)])   # 月初順便抓上個月，才分得出「還沒有申報」和「被擋」
    bad += meet() + exright() + ipo() + alert() + cb() + cb_auction()
    finish(bad, msg_ok)


if __name__ == "__main__":
    main()
