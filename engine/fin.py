#!/usr/bin/env python3
"""財報三表（資產負債表、綜合損益表、現金流量表）：全部公司、全部科目。

來源：公開資訊觀測站「XBRL 資訊平台－案例文件整批下載」（mops t203sb02），每季一個 zip，內含每間公司申報的完整財報。
  - 2013Q1 起；含上市、上櫃、興櫃、公開發行，**也含後來下市的公司**（查詢頁 t163sb04/05/20 只有現存公司）。
  - 2013Q1–2018Q4 是 XBRL（.xml），2019Q1 起是 iXBRL（.html），兩種格式在這裡轉成同一種表。
  - 不用證交所 OpenAPI t187ap06_L_fh：金控的損益表數字整排錯位（「淨收益」欄放的其實是呆帳費用）。

用法：
  python engine/fin.py quarter 2024Q3 [--zip 檔案]   抓一季並寫檔
  python engine/fin.py due                            列出整批檔有更新的季度（給 workflow 用）
  python engine/fin.py index                          合併各季結果：科目字典 items.csv、builds.csv、seen.csv

每家公司公布的日子不同，怎麼跟上：觀測站只要有公司新交或更正，隔天凌晨約 02:30 就重新產生那一季的整批檔。
due 只讀每個整批檔開頭的產生時間（不下載整包），和 builds.csv 記的不同才重抓；所以不用猜申報期限，遲交和事後更正也抓得到。

輸出（數字照申報內容，不做任何推算；說明見 data/fin/README.md）：
  data/fin/full/<季>.parquet   全部科目：co, stmt(BS/IS/CF), code, item, v, q
  data/fin/meta/<季>.csv.gz      每份財報的基本資料：產業別、合併或個別、期間、核閱日期、幣別
  data/fin/core/<季>.csv.gz      常用科目一間公司一列（金控、銀行、保險、證券已對到各自的科目）
  data/fin/builds.csv            各季目前用的是哪一天產生的整批檔（full 是全部科目檔用的那一份）
  data/fin/seen.csv              每家公司哪天開始看得到（new）、哪天更正過（fix），2026Q4 起完整
"""
import contextlib, csv, gzip, io, json, os, re, struct, subprocess, sys, time, zipfile
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
import pandas as pd

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "fin")
URL = ("https://mopsov.twse.com.tw/server-java/FileDownLoad?step=9&functionName=show_file2"
       "&fileName=tifrs-{q}.zip&filePath=/ifrs/{y}/")
FN = re.compile(r"tifrs-(fr\d)-(m\d)-([a-z]+)-(cr|ir|er)-(\w+?)-(\d{4}Q[1-4])\.(xml|html)$")
KIND = {"cr": 0, "ir": 1, "er": 2}          # 合併優先，沒有合併報表才用個別／個體

# ---------------------------------------------------------------- 常用科目：各產業別的會計代號
#  ci 一般、bd 證券期貨、basi 銀行、fh 金控、ins 保險、mim 異業。元組＝依序找第一個有值的。
#  金融業沒有「營業成本、毛利、流動資產」，那些欄位留空，不硬湊。
MIN = 1000        # 申報期已過的季度少於這個份數＝整批檔不完整
SEASON = 130      # 季末後幾天內算申報期（年報期限是季末後 90 天，多留一個多月給遲交的）
FULL_DAYS = 7     # full 一份約 2 MB，申報期間隔這麼多天才更新一次，免得 repo 長太快；core、meta 每次都更新
SECS = ("ci", "bd", "basi", "fh", "ins", "mim")
CORE = [  # 欄名, 報表, 中文, ci, bd, basi, fh, ins, mim
    ("assets", "BS", "資產總計", "1XXX", "906001", "10000", "19999", "1XXXX", "1XXX"),
    ("liabilities", "BS", "負債總計", "2XXX", "906003", "20000", "29999", "2XXXX", "2XXX"),
    ("equity", "BS", "權益總計", "3XXX", "906004", "30000", "39999", "3XXXX", "3XXX"),
    ("equity_parent", "BS", "歸屬於母公司業主之權益", "31XX", "300000", "31000", "31000", "", "31XX"),
    ("capital", "BS", "股本", "3100", "301000", "31100", "31100", "31000", "3100"),
    ("cash", "BS", "現金及約當現金", "1100", "111100", "11000", "11000", "11000", "1100"),
    ("cur_assets", "BS", "流動資產", "11XX", "110000", "", "", "", "11XX"),
    ("cur_liab", "BS", "流動負債", "21XX", "210000", "", "", "", "21XX"),
    ("receivable", "BS", "應收帳款淨額（金融業為應收款項）", "1170", "114130", "13000", "13000", "12000", "1202"),
    ("inventory", "BS", "存貨", "130X", "", "", "", "", "1270"),
    ("ppe", "BS", "不動產、廠房及設備", "1600", "125000", "18500", "18500", "16000", "1500"),
    ("st_debt", "BS", "短期借款", "2100", "211100", "", "", "", "2110"),
    ("lt_debt_cur", "BS", "一年內到期長期負債", "2320", "215200", "", "", "", "2330"),
    ("bonds", "BS", "應付公司債（銀行為金融債、金控為應付債券）", "2530", "221100", "24000", "24000", "", ""),
    ("lt_loans", "BS", "長期借款", "2540", "", "", "", "", "2550"),
    ("loans", "BS", "貼現及放款", "", "", "13500", "13500", "", ""),
    ("deposits", "BS", "存款及匯款", "", "", "23500", "23500", "", ""),
    ("revenue", "IS", "營業收入（證券為收益合計；銀行、金控為淨收益；保險 2026 起為保險收入）", "4000", "400000", "4XXXX", "4XXXX", "41000 41101", "4XXX"),
    ("cost", "IS", "營業成本（證券、異業為支出合計）", "5000", "500000", "", "", "51000", "5XXX"),
    ("gross", "IS", "營業毛利", "5900", "", "", "", "", ""),
    ("rnd", "IS", "研究發展費用", "6300", "", "", "", "", "5233"),
    ("opex", "IS", "營業費用", "6000", "", "58400", "58500", "58000", "5230"),
    ("op_income", "IS", "營業利益", "6900", "5XXXXX", "", "", "61000", ""),
    ("nonop", "IS", "營業外收支", "7000", "600000", "", "", "59000", ""),
    ("net_interest", "IS", "利息淨收益", "", "", "49010", "49600", "", ""),
    ("non_interest", "IS", "利息以外淨收益", "", "", "49020", "49700", "", ""),
    ("provision", "IS", "呆帳費用、承諾及保證責任準備提存", "", "", "58200", "58100", "", ""),
    ("ins_reserve", "IS", "保險負債準備淨變動（2026 起為保險其他營業成本）", "", "", "", "58300 58200", "", ""),
    ("pretax", "IS", "繼續營業單位稅前淨利", "7900", "902001", "61001", "61000", "62000", "6100"),
    ("tax", "IS", "所得稅費用（正數＝費用）", "7950", "701000", "61003", "61003", "63000", "6200"),
    ("ni_cont", "IS", "繼續營業單位本期淨利", "8000", "902002", "61000", "61005", "64000", "6300"),
    ("ni", "IS", "本期淨利", "8200", "902005", "64000", "69000", "66000", "6500"),
    ("ni_parent", "IS", "淨利歸屬於母公司業主", "8610", "913100", "67101", "69901", "86100", "6810"),
    ("oci", "IS", "其他綜合損益", "8300", "805000", "65000", "69500", "83000", "6600"),
    ("tci", "IS", "本期綜合損益總額", "8500", "902006", "66000", "69700", "85000", "6700"),
    ("eps", "IS", "基本每股盈餘（元）", "9750", "975000", "67500", "70000", "97500", "7000"),
    ("eps_diluted", "IS", "稀釋每股盈餘（元）", "9850", "985000", "67700", "71000", "98500", "7100"),
    ("cfo", "CF", "營業活動淨現金流", *["AAAA"] * 6),
    ("cfi", "CF", "投資活動淨現金流", *["BBBB"] * 6),
    ("cff", "CF", "籌資活動淨現金流", *["CCCC"] * 6),
    ("depreciation", "CF", "折舊費用", *["A20100"] * 6),
    ("amortization", "CF", "攤銷費用", *["A20200"] * 6),
    ("capex", "CF", "取得不動產、廠房及設備（負數＝流出）", *["B02700"] * 6),
    ("dividends", "CF", "發放現金股利（負數＝流出）", *["C04500"] * 6),
    ("cash_change", "CF", "本期現金增減數", *["EEEE"] * 6),
    ("cash_end", "CF", "期末現金及約當現金", *["E00200"] * 6),
]
MARKET = {"Listed company": "上市", "Over-the-counter": "上櫃", "Public company": "公開發行", "Non-public company": "非公開發行"}


def fetch(q, out, tries=12):
    """下載一季的整批檔。觀測站短時間多次請求會回 307 警告頁，等一下再試。"""
    for i in range(tries):
        subprocess.run(["curl", "-sS", "-m", "1500", "-Y", "2000", "-y", "60", "-A", "Mozilla/5.0", "-o", out,
                        URL.format(q=q, y=q[:4])], check=False)
        try:
            with zipfile.ZipFile(out) as z:
                if z.namelist():
                    return True
        except (zipfile.BadZipFile, FileNotFoundError):
            pass
        w = 20 if i < 4 else 90
        print(f"{q} 第 {i + 1} 次沒拿到 zip（{os.path.getsize(out) if os.path.exists(out) else 0} bytes），等 {w} 秒", flush=True)
        time.sleep(w)
    return False


# ---------------------------------------------------------------- 哪些季度有更新
def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def season_end(q):
    """季末日"""
    return date(int(q[:4]), *((3, 31), (6, 30), (9, 30), (12, 31))[int(q[5]) - 1])


def dos(t, d):
    """zip 檔頭的時間格式 → 2026-12-24 02:31"""
    return f"{(d >> 9) + 1980}-{d >> 5 & 15:02d}-{d & 31:02d} {t >> 11:02d}:{t >> 5 & 63:02d}"


def peek(q, tries=4):
    """整批檔的產生時間：只讀開頭幾十個 bytes 就斷線。回傳 ""＝還沒有這一季；None＝沒問到（被限流）"""
    for i in range(tries):
        p = subprocess.Popen(["curl", "-sS", "-m", "60", "-A", "Mozilla/5.0", URL.format(q=q, y=q[:4])],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        b = p.stdout.read(900)
        p.kill()
        p.wait()
        if b[:4] == b"PK\x03\x04":
            return dos(*struct.unpack("<HH", b[10:14]))
        if "檔案不存在" in b.decode("utf-8", "ignore"):
            return ""
        if i < tries - 1:
            time.sleep(15)
    return None


def builds():
    p = os.path.join(ROOT, "builds.csv")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        return {r["q"]: r for r in csv.DictReader(f)}


def full_old(b, day):
    """full 該更新了嗎：沒有，或距離上次用的整批檔已經滿 FULL_DAYS 天"""
    return not b or not b["full"] or (day - date.fromisoformat(b["full"][:10])).days >= FULL_DAYS


def due(day=None, look=peek, pause=8):
    """要重抓的季度。最近 6 季每天看；更早的季度（偶爾有人更正舊財報）分 7 天輪流看一遍"""
    day = day or today()
    qs = [f"{y}Q{i}" for y in range(2013, day.year + 1) for i in (1, 2, 3, 4)]
    qs = [q for q in qs if season_end(q) < day]
    B, out, fail = builds(), [], []
    ask = [q for i, q in enumerate(qs) if q not in B or i >= len(qs) - 6 or i % 7 == day.toordinal() % 7]
    for q in ask:
        t = look(q)
        time.sleep(pause)
        b = B.get(q)
        if t is None:
            fail.append(q)
        elif t and (not b or t != b["built"] or (b["full"] != b["built"] and full_old(b, day))):
            out.append(q)
    print(f"看了 {len(ask)} 季，要抓：{out or '無'}，沒問到：{fail or '無'}", file=sys.stderr)
    if len(fail) > len(ask) / 2:
        sys.exit("::error::觀測站大多沒回應，下一次排程再試")
    return out


# ---------------------------------------------------------------- 解析
_TAX = None


def tax():
    """2013–2018 的科目字典（官方分類標準整理成 taxonomy.csv）：(版本, 產業, 元素) → [(報表, 代號)]"""
    global _TAX
    if _TAX is None:
        _TAX = {}
        with open(os.path.join(ROOT, "taxonomy.csv"), encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for v in r["vers"].split():
                    _TAX.setdefault((v, r["sec"], r["item"]), []).append((r["stmt"], r["code"]))
    return _TAX


def day(s):
    return date(int(s[:4]), int(s[-4:-2]), int(s[-2:])) if "-" not in s else date.fromisoformat(s)


def periods(ctx, facts):
    """決定本期：期末日、年初至今、單季。facts＝[(元素, context)]，ctx＝{id: (起, 迄)}，時點的起是 None"""
    a = [ctx[c][1] for e, c in facts if e.endswith(("_Assets", "_EquityAndLiabilities")) and c in ctx and ctx[c][0] is None]
    if not a:
        return None
    end = max(a)
    d = {ctx[c] for e, c in facts if c in ctx and ctx[c][0] and ctx[c][1] == end
         and e.endswith(("_ProfitLoss", "_ComprehensiveIncome", "_ProfitLossBeforeTax"))}
    d = sorted((x for x in d if (end - x[0]).days < 372), key=lambda x: x[0])
    ytd = d[0] if d else None
    qtr = next((x for x in d if 80 <= (end - x[0]).days <= 100), None)
    return end, ytd, qtr


def pick(vals, per):
    """同一科目各期間的值 → (本期或年初至今, 單季)"""
    end, ytd, qtr = per
    v = vals.get((None, end))
    if v is None and ytd:
        v = vals.get(ytd)
    return v, (vals.get(qtr) if qtr else None)


def parse_xml(b):
    """只看元素的本地名和前綴：2013 年約有一百多份檔案的命名空間寫法不合規定，照命名空間比對會整份讀不到"""
    from lxml import etree
    t = etree.fromstring(b, etree.XMLParser(huge_tree=True, recover=True))
    ln = lambda e: etree.QName(e).localname if isinstance(e.tag, str) else ""        # noqa: E731
    ctx, facts, notes, units = {}, {}, {}, {}
    ver = sec = ""
    order = []
    for e in t:
        k = ln(e)
        if not k:
            continue
        if k == "context":
            x = {ln(i): (i.text or "").strip() for i in e.iter()}
            if "scenario" in x or "segment" in x:
                continue
            ctx[e.get("id")] = (None, day(x["instant"])) if "instant" in x else (day(x["startDate"]), day(x["endDate"]))
            continue
        if k == "schemaRef":
            m = re.search(r"tifrs-([a-z]+)-(?:\w+-)?(\d{4}-\d\d-\d\d)", e.get("{http://www.w3.org/1999/xlink}href") or "")
            if m:
                sec, ver = m.group(1), m.group(2).replace("-", "")
            continue
        c = e.get("contextRef")
        if not c or not (e.text or "").strip():
            continue
        if e.get("unitRef"):
            el = f"{e.prefix}_{k}"
            order.append((el, c))
            facts.setdefault(el, {}).setdefault(c, []).append(e.text.strip())
            units[e.get("unitRef")] = units.get(e.get("unitRef"), 0) + 1
        else:
            notes.setdefault(k, e.text.strip())
    per = periods(ctx, order)
    if not per:
        return None, [], notes, units, 0
    T, rows, unk = tax(), [], 0
    for el, d in facts.items():
        hit = T.get((ver, sec, el))
        if not hit:
            unk += el.startswith(("tifrs-bsci", "tifrs-SCF"))
            continue
        for st, code in hit:
            # 稅前淨利、現金這類科目會在兩張表各報一次，偶爾有公司兩處數字不同：
            # 檔案依報表順序排列，資產負債表、損益表取先出現的，現金流量表取後出現的
            vals = {}
            for c, xs in d.items():
                if c in ctx:
                    try:
                        vals[ctx[c]] = float(xs[-1 if st == "CF" else 0].replace(",", ""))
                    except ValueError:
                        pass
            v, q = pick(vals, per)
            if v is not None or q is not None:
                rows.append((st, code, el, v, q if st == "IS" else None))
    return per, rows, notes, units, unk


# 少數公司的檔案標籤是全小寫（startdate、nonfraction、contextref），所以一律不分大小寫
RX_CTX = re.compile(r'(?si)<(?:xbrli:)?context\s+id="([^"]+)".*?</(?:xbrli:)?context>')
RX_TR = re.compile(r"(?si)<tr.*?</tr>")
RX_TD = re.compile(r"(?si)<td[^>]*>(.*?)</td>")
RX_NF = re.compile(r"(?si)<ix:nonFraction\s([^>]*)>(.*?)</ix:nonFraction>")
RX_AT = re.compile(r'(\w+)="([^"]*)"')
RX_NN = re.compile(r'(?si)<ix:nonNumeric\s[^>]*?name="[^":]+:(\w+)"[^>]*>(.*?)</ix:nonNumeric>')
STM = (("資產負債表", "BS"), ("綜合損益表", "IS"), ("現金流量表", "CF"))


def parse_html(b):
    s = b.decode("utf-8", "replace")
    ctx = {}
    for m in RX_CTX.finditer(s):
        x = m.group(0)
        if re.search("(?i)explicitmember|typedmember", x):
            continue
        i = re.search(r"(?i)instant>\s*([\d-]+)", x)
        ctx[m.group(1)] = (None, day(i.group(1))) if i else \
            (day(re.search(r"(?i)startdate>\s*([\d-]+)", x).group(1)), day(re.search(r"(?i)enddate>\s*([\d-]+)", x).group(1)))
    notes, units = {}, {}
    for m in RX_NN.finditer(s):
        if len(m.group(2)) < 400:
            notes.setdefault(m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip())
    raw, order, seen = [], [], set()
    for t in re.findall(r"(?si)<table.*?</table>", s):
        h = re.sub(r"<[^>]+>", "", t[:600])
        st = next((v for k, v in STM if k in h), None)
        if not st or st in seen:
            continue
        seen.add(st)
        for tr in RX_TR.findall(t):
            nf = RX_NF.findall(tr)
            if not nf:
                continue
            td = RX_TD.findall(tr)
            code = re.sub(r"<[^>]+>", "", td[0]).strip()
            zh = re.search(r'(?si)class="zh">(.*?)</span>', td[1])
            en = re.search(r'(?si)class="en">(.*?)</span>', td[1])
            vals, el = {}, None
            for at, x in nf:
                a = {k.lower(): v for k, v in RX_AT.findall(at)}
                el = a["name"].replace(":", "_", 1)
                x = re.sub(r"<[^>]+>|[,\s]", "", x)
                if a["contextref"] not in ctx or not x or x == "-":
                    continue
                n = float(x) * 10 ** int(a.get("scale") or 0)
                n = -n if a.get("sign") == "-" else n
                vals[ctx[a["contextref"]]] = round(n, 4)
                units[a["unitref"]] = units.get(a["unitref"], 0) + 1
                order.append((el, a["contextref"]))
            raw.append((st, code, el, vals, ("".join(re.split(r"[\r\n]\s*", zh.group(1))) if zh else ""), (" ".join(en.group(1).split()) if en else "")))
    per = periods(ctx, order)
    if not per:
        return None, [], notes, units, 0
    rows = []
    for st, code, el, vals, zh, en in raw:
        v, q = pick(vals, per)
        if v is not None or q is not None:
            rows.append((st, code, el, v, q if st == "IS" else None, zh.strip("\u3000 "), en))
    return per, rows, notes, units, 0


def market(s):
    return "興櫃" if s.lower().startswith("emerging") else MARKET.get(s, s)


def one(a):
    path, name = a
    m = FN.search(name)
    with zipfile.ZipFile(path) as z:
        b = z.read(name)
    try:
        per, rows, notes, units, unk = (parse_xml if m.group(7) == "xml" else parse_html)(b)
    except Exception as e:                                     # noqa: BLE001 壞檔要列出來，不能默默少一間
        return name, None, [], repr(e)[:200]
    if not per or not rows:
        return name, None, [], "沒有三表"
    end, ytd, qtr = per
    cur = {u: n for u, n in units.items() if u not in ("Shares", "Pure", "EarningsPerShare")}
    rd = next((notes[k] for k in ("ReviewAuditDate", "AuditDate", "ReviewDate") if k in notes), "")
    return name, dict(co=m.group(5), sec=m.group(3), kind=m.group(4), fr=m.group(1), m=m.group(2),
                      start=ytd and ytd[0], end=end, cur=max(cur, key=cur.get) if cur else "", audit=rd,
                      market=market(notes.get("Market", "")), name=notes.get("CompanyChineseName", ""), n=len(rows), unk=unk), rows, ""


# ---------------------------------------------------------------- 寫檔
def core_row(m, rows):
    """一份財報 → 常用科目一列。損益另有 _q（申報的單季數；第四季只申報全年，_q 留空）"""
    d = {(r[0], r[1]): (r[3], r[4]) for r in rows}
    j = 3 + SECS.index(m["sec"])
    o = {}
    for c in CORE:
        v = q = None
        for code in c[j].split():
            if (c[1], code) in d:
                v, q = d[(c[1], code)]
                break
        o[c[0]] = v
        if c[1] == "IS":
            o[c[0] + "_q"] = q
    # 2017 以前金融業的所得稅是「所得稅（費用）利益」，正負號和現在相反：用 稅前－稅＝稅後 判斷，統一成正數＝費用
    for k in ("", "_q"):
        a, t, n = o["pretax" + k], o["tax" + k], o["ni_cont" + k]
        if None not in (a, t, n) and abs(a + t - n) < abs(a - t - n):
            o["tax" + k] = -t
    return o


@contextlib.contextmanager
def gz(path):
    """寫 gzip 文字檔；mtime 固定，內容沒變時檔案就不變，不會產生多餘的 commit"""
    with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as g:
        with io.TextIOWrapper(g, encoding="utf-8", newline="") as f:
            yield f


def num(x):
    if x is None or x != x:
        return ""
    return str(int(x)) if x == int(x) else repr(x)


def load(d, q):
    p = os.path.join(ROOT, d, f"{q}.csv.gz")
    if not os.path.exists(p):
        return []
    with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def changes(old, new):
    """[(公司, new 或 fix)]：新公布的公司、常用科目數字有改的公司"""
    old = {r["co"]: r for r in old}
    out = []
    for r in new:
        o = old.get(r["co"])
        if not o:
            out.append((r["co"], "new"))
        elif any(o[k] != v for k, v in r.items() if k in o and k != "audit"):
            out.append((r["co"], "fix"))
    return out


def quarter(q, path=None):
    import pyarrow as pa
    import pyarrow.parquet as pq
    if path is None:
        path = f"/tmp/fin-{q}.zip"
        if not fetch(q, path):
            print(f"{q} 抓不到整批檔")
            return 1
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        built = "%d-%02d-%02d %02d:%02d" % min(z.infolist(), key=lambda i: i.header_offset).date_time[:5]
    todo = [n for n in names if FN.search(n)]
    odd = [n for n in names if not FN.search(n)]
    with ProcessPoolExecutor() as ex:
        res = list(ex.map(one, [(path, n) for n in todo], chunksize=16))
    bad = [(r[0], r[3]) for r in res if r[3]]
    ok = sorted((r for r in res if not r[3]), key=lambda r: (r[1]["co"], KIND[r[1]["kind"]], r[1]["fr"]))
    now = today()
    if len(ok) < MIN and (now - season_end(q)).days > SEASON:
        print(f"::error::{q} 只有 {len(ok)} 份，視為整批檔不完整，不寫檔")
        return 1
    # 原本有資料、這次卻沒有或讀不到的公司：少數就沿用舊資料，一次少很多＝整批檔或程式有問題，整季不寫
    b, was = builds().get(q), {d: load(d, q) for d in ("meta", "core")}
    had = {r["co"] for r in was["core"]}
    lost = had - {r[1]["co"] for r in ok}
    if len(lost) > max(20, len(had) * 0.02):
        print(f"::error::{q} 原本有資料的公司少了 {len(lost)} 間，不覆寫：{' '.join(sorted(lost)[:20])}")
        for x in bad[:20]:
            print("  失敗", *x)
        return 1
    if lost:
        print(f"::warning::{q} 有 {len(lost)} 間這次沒讀到，沿用舊資料：{' '.join(sorted(lost))}")
    for d in ("full", "meta", "core", "_upd"):
        os.makedirs(os.path.join(ROOT, d), exist_ok=True)
    seen, meta, core, full, items = set(), [], [], [], {}
    for name, m, rows, _ in ok:
        m["main"] = int(m["co"] not in seen)              # 同一間公司有合併又有個別時，合併那份 main=1
        seen.add(m["co"])
        meta.append(m)
        for r in rows:
            full.append((m["co"], m["kind"], r[0], r[1], r[2].split("_", 1)[1], r[3], r[4]))
            if len(r) > 5:
                items.setdefault((m["sec"], r[0], r[1], r[2].split("_", 1)[1]), (r[5], r[6]))
        if m["main"]:
            core.append({"co": m["co"], "sec": m["sec"], "kind": m["kind"], "end": m["end"], "audit": m["audit"], **core_row(m, rows)})
    core = [{k: (str(v) if isinstance(v, (str, date)) else num(v)) for k, v in r.items()} for r in core]
    log = changes(was["core"], core) if was["core"] or (now - season_end(q)).days <= SEASON else []
    core = sorted(core + [r for r in was["core"] if r["co"] in lost], key=lambda r: r["co"])
    meta = sorted(meta + [r for r in was["meta"] if r["co"] in lost], key=lambda r: r["co"])
    t = pd.DataFrame(full, columns=["co", "kind", "stmt", "code", "item", "v", "q"])
    fp = os.path.join(ROOT, "full", f"{q}.parquet")
    write_full = full_old(b, date.fromisoformat(built[:10])) or not os.path.exists(fp)
    if write_full and lost and os.path.exists(fp):
        o = pd.read_parquet(fp)
        t = pd.concat([o[o["co"].isin(lost)].astype({c: str for c in ("co", "kind", "stmt", "code", "item")}), t], ignore_index=True)
        t = t.sort_values("co", kind="stable", ignore_index=True)
    for c in ("co", "kind", "stmt", "code", "item"):
        t[c] = t[c].astype("category")
    if write_full:
        pq.write_table(pa.Table.from_pandas(t, preserve_index=False), fp, compression="zstd", compression_level=19)
    mc = ["co", "name", "market", "sec", "kind", "main", "start", "end", "audit", "cur", "fr", "m", "n", "unk"]
    with gz(os.path.join(ROOT, "meta", f"{q}.csv.gz")) as f:
        w = csv.DictWriter(f, mc); w.writeheader(); w.writerows(meta)
    with gz(os.path.join(ROOT, "core", f"{q}.csv.gz")) as f:
        w = csv.DictWriter(f, list(core[0])); w.writeheader(); w.writerows(core)
    with open(os.path.join(ROOT, "_upd", f"{q}.json"), "w") as f:
        json.dump({"built": built, "full": built if write_full else b["full"], "log": log}, f)
    if items:                                             # iXBRL 自帶中文科目名稱，先存起來給 index 用
        os.makedirs(os.path.join(ROOT, "_labels"), exist_ok=True)
        with open(os.path.join(ROOT, "_labels", f"{q}.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(["sec", "stmt", "code", "item", "zh", "en"]); w.writerows((*k, *v) for k, v in items.items())
    print(f"{q}：{len(names)} 份，成功 {len(ok)}（{len(core)} 間公司、{len(t)} 筆科目），失敗 {len(bad)}，檔名不符 {len(odd)}；"
          f"整批檔 {built}，新公布 {sum(k == 'new' for _, k in log)} 間、更正 {sum(k == 'fix' for _, k in log)} 間，full {'已更新' if write_full else '這次不更新'}")
    if bad:
        print(f"::warning::{q} 有 {len(bad)} 份讀取失敗，這些公司沒有資料；修好程式後要指定這一季重抓")
    for x in bad[:20]:
        print("  失敗", *x)
    for x in odd[:5]:
        print("  檔名不符", x)
    return 0


# 官方分類標準沒給中文名的科目（多為直接法現金流量，很少公司使用），照代號說明補上
ZH = {
    "ReceiptsFromSalesOfGoodsAndRenderingOfServices": "銷售商品及提供勞務之收現",
    "ReceiptsFromRoyaltiesFeesCommissionsAndOtherRevenue": "權利金、規費、佣金及其他收入之收現",
    "ReceiptsFromContractsHeldForDealingOrTradingPurpose": "持有供交易合約之收現",
    "ReceiptsFromRentsAndSubsequentSalesOfSuchAssets": "出租及後續出售該等資產之收現",
    "OtherCashReceiptsFromOperatingActivities": "其他營業活動之收現",
    "PaymentsToSuppliersForGoodsAndServices": "支付供應商商品及勞務",
    "PaymentsFromContractsHeldForDealingOrTradingPurpose": "持有供交易合約之付現",
    "PaymentsToAndOnBehalfOfEmployees": "支付員工及代員工支付之現金",
    "OtherCashPaymentsFromOperatingActivities": "其他營業活動之付現",
    "Cash": "現金", "BankOverdraftsClassifiedAsCashEquivalents": "銀行透支",
    "ShorttermRestructuringProvision": "重組之短期負債準備",
    "LongtermRestructuringProvision": "重組之長期負債準備",
    "ShorttermProvisionForDecommissioningRestorationAndRehabilitationCosts": "除役、復原及修復成本之短期負債準備",
    "LongtermOnerousContractsProvision": "虧損性合約之長期負債準備",
}


def merge():
    """各季的 _upd/<季>.json → builds.csv、seen.csv（各季平行跑，不能各自改同一個檔）"""
    import glob
    B, add = builds(), []
    for p in sorted(glob.glob(os.path.join(ROOT, "_upd", "*.json"))):
        q = os.path.basename(p)[:6]
        with open(p) as f:
            u = json.load(f)
        B[q] = dict(q=q, built=u["built"], full=u["full"])
        add += [(q, co, u["built"][:10], what) for co, what in u["log"]]
    with open(os.path.join(ROOT, "builds.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["q", "built", "full"], lineterminator="\n"); w.writeheader(); w.writerows(B[q] for q in sorted(B))
    p = os.path.join(ROOT, "seen.csv")
    new = not os.path.exists(p)
    with open(p, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        if new:
            w.writerow(["q", "co", "date", "what"])
        w.writerows(add)
    print(f"seen.csv 加 {len(add)} 筆")


def index():
    """科目字典 items.csv：官方分類標準（2013–2018）＋各季 iXBRL 自帶的名稱（2019 起），缺中文名的用同科目補"""
    import glob
    I = {}
    p = os.path.join(ROOT, "items.csv")
    src = [p] if os.path.exists(p) else [os.path.join(ROOT, "taxonomy.csv")]
    for path in src + sorted(glob.glob(os.path.join(ROOT, "_labels", "*.csv"))):
        with open(path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                k = (r["sec"], r["stmt"], r["code"], r["item"].split("_", 1)[1] if path.endswith("taxonomy.csv") else r["item"])
                old = I.get(k, ("", ""))
                I[k] = (old[0] or r["zh"], old[1] or r["en"])      # 已有的名稱不動，免得重抓舊季度時名稱來回變
    same = {}
    for (sec, st, code, item), (zh, en) in I.items():
        if zh:
            same.setdefault((st, item), zh)
            same[(sec, st, code)] = zh
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sec", "stmt", "code", "item", "zh", "en"])
        no = 0
        for k in sorted(I):
            zh = I[k][0] or same.get((k[1], k[3])) or same.get(k[:3]) or ZH.get(k[3], "")
            no += not zh
            w.writerow([*k, zh, I[k][1]])
    print(f"科目字典 {len(I)} 項，缺中文名 {no} 項")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["due"]:
        print(*due())
        sys.exit()
    if a[:1] == ["index"]:
        merge()
        sys.exit(index())
    if a[:1] == ["quarter"]:
        sys.exit(quarter(a[1], a[3] if a[2:3] == ["--zip"] else None))
    print(__doc__)
