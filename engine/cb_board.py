"""董事會決議發行可轉債：從重大訊息全文（data/info/txt）抽出重點 → data/info/cb_board.json。

由 info.py 每次更新重大訊息後呼叫（每小時），每次全部重看，不連網路。欄位說明在 data/info/README.md。
自己看結果：python engine/cb_board.py
公告是公司照觀測站固定的 23 項格式填的，但寫法各家不同；認不出來的欄位留空，不猜。私募的格式不同，不收。
"""
import re

DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")} | {c: i for i, c in enumerate("〇壹貳參肆伍陸柒捌玖")} | {"○": 0, "叁": 3, "兩": 2}
TEN = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000}
ZH = "[" + "".join(DIGIT) + "".join(TEN) + "]+"
NUM = rf"(?:[\d,，]+(?:\.\d+)?|{ZH})"
NO = re.compile(rf"第({NUM})次")
CB = re.compile(r"轉換公司債|可轉債|交換公司債")
STOP = re.compile(r"不繼續|撤銷|撒銷|撤回|廢止")         # 有公司真的打成「撒銷」
PRICED = re.compile(r"訂價|定價|溢價率")
UNSET = re.compile(r"授權|待定|未定|不適用|另行|洽定|^無$")


def number(s):
    """壹拾肆、二十、1,500、3.5 → 數字；看不懂回 None"""
    s = re.sub("[,，]", "", s or "")
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    total = cur = 0
    for c in s:
        if c in DIGIT:
            cur = DIGIT[c]
        elif c in TEN:
            total, cur = total + (cur or 1) * TEN[c], 0
        else:
            return None
    return float(total + cur) if s else None


def money(s):
    """發行總額 → (金額, 幣別；新台幣是空字串)。看得懂：壹拾肆億元、1,500,000仟元、3.5億元、450,000,000元、7,000張（一張十萬元）"""
    s = re.sub(r"第[^次]{1,4}次[^：:。]*?公司債", "", re.sub(r"\s", "", s))
    cur = "美元" if re.search(r"美[金元]|USD", s) else "人民幣" if "人民幣" in s else ""
    m = re.search(rf"({NUM})億(?:({NUM})萬)?(?:({NUM}))?元?", s)
    if m:
        v = [number(x) if x else 0 for x in m.groups()]
        return (None if None in v else v[0] * 1e8 + v[1] * 1e4 + v[2]), cur
    m = re.search(rf"([\d,，]+(?:\.\d+)?)([千仟萬]?)(元|張)", s) or re.search(rf"({ZH})(萬)(元)", s)
    if not m or number(m[1]) is None:
        return None, cur
    return number(m[1]) * {"": 1, "萬": 1e4}.get(m[2], 1e3) * (1e5 if m[3] == "張" else 1), cur


def fields(t):
    """全文 → {編號: (項目名稱, 內容)}。照 1、2、3… 的順序找，最後一項裡公司自己編的號碼才不會蓋掉前面的"""
    marks, at = [], 0
    for n in range(1, 24):
        m = re.compile(rf"^[ \t\u3000]*{n}\.", re.M).search(t, at)
        if not m:
            break
        marks.append((n, m.start(), m.end()))
        at = m.end()
    out = {}
    for (n, _, b), nxt in zip(marks, [m[1] for m in marks[1:]] + [len(t)]):
        name, _, body = t[b:nxt].replace("：", ":").partition(":")
        out[n] = re.sub(r"\s", "", name), re.sub(r"\s", "", body)
    return out


def part(s, no):
    """一則公告有兩檔時，欄位會分成「第一次…:」「第二次…:」寫，取這一檔的；沒有分開寫的是共用"""
    hit = list(NO.finditer(s))
    for i, m in enumerate(hit):
        if number(m[1]) == no:
            p = s[m.start():hit[i + 1].start() if i + 1 < len(hit) else len(s)]
            return re.sub(r"[（(]?\d?[）)]?(?:發行)?(?:國內|海外|中華民國境內)?$", "", re.sub(r"^[^:]{0,30}:", "", p))
    return s


def price(s):
    """發行價是面額的幾 %"""
    n = r"(\d+(?:\.\d+)?)"
    if m := re.search(rf"{n}[%％]?[~～\-－–至到]{n}[%％]", s):
        return f"{m[1]}～{m[2]}%"
    if m := re.search(rf"{n}[%％]", s):
        return f"{m[1]}%"
    return "100%" if re.search(r"(不低於|按|依)(票面金額|票面|面額)(為限|發行|十足|$)", s) else ""


def tidy(s):
    s = re.sub(r"[（(](?:補充|更正|更新)(?:公告)?[）)]", "", s)
    return re.sub(r"^[（(]?1[）).](?!\d)", "", s).strip("。.;；、，")


def roc(s):
    m = re.search(r"(\d{3})[/年](\d{1,2})[/月](\d{1,2})", s)
    return f"{int(m[1]) + 1911}-{int(m[2]):02d}-{int(m[3]):02d}" if m else ""


def parse(day, r, text):
    """一則公告 → 每一檔可轉債一個 dict；不是「董事會決議發行」的格式回 []"""
    f = fields(text)
    get = lambda k: f.get(k, ("", ""))[1]
    if "名稱" not in f.get(2, ("",))[0] or f.get(4, ("",))[0] != "發行總額":
        return []
    name = get(2)
    if not CB.search(name + r[4]):
        return []
    fix = bool(re.search(r"補充|更正|變更|修正", r[4]))
    first = min(filter(None, [roc(get(1)), fix and roc(r[4])]), default="")      # 補充公告常把決議日寫 NA：留空，不拿公告日代替
    out = []
    for no in list(dict.fromkeys(number(m[1]) for m in NO.finditer(name))) or [None]:
        own = lambda k: part(get(k), no) if len(NO.findall(name)) > 1 else get(k)
        whole = len(NO.findall(name)) > 1 and "合計" in get(4)       # 兩檔只寫合計上限
        amt, cur = money(get(4).split("合計")[1] if whole else own(4))
        way = [w for w, k in (("詢價圈購", "詢[價圈]"), ("競價拍賣", "競[價拍]")) if re.search(k, own(11) or own(6))]
        px = price(own(6))
        if "底標" in own(6) and len(way) < 2 and px:
            px = "底標 " + px
        yr = re.search(rf"({NUM})年", own(7))
        uw = tidy(re.sub(r"(?:綜合)?證券股份有限公司|為?(?:主|協)辦(?:承銷商?)?:?", "", get(13)))
        use = tidy(own(10))
        kind = part(name, no) if "擔保" in part(name, no) else name + r[4]
        out.append({"code": r[0], "name": r[1], "mkt": r[2], "day": first, "area": "子公司" if re.search(r"代.*子公司", r[4]) else "海外" if re.search(r"海外|境外", name + r[4]) else "國內", "no": int(no or 0),
                    "guard": int("有擔保" in kind), "amt": amt and round(amt), "cur": cur, "sum": int(whole), "yr": yr and round(number(yr[1]) or 0, 1) or None,
                    "px": px, "way": "或".join(way), "use": "" if UNSET.search(use) else use, "uw": "" if UNSET.search(uw) else uw,
                    "fix": int(fix), "last": day, "time": r[3], "title": r[4], "seq": r[6], "stop": "", "ok": "", "prem": None, "cv": None})
    return out


def priced(text):
    """訂價公告 → (生效日, 溢價率 %, 轉換價)，沒寫的是 None 或空字串"""
    s = re.sub(r"\s", "", text)
    ok = re.search(r"(\d{3}年\d{1,2}月\d{1,2}日)[^年]{0,60}申報生效", s)
    pr = re.search(r"溢價率(?:為|:)?(\d+(?:\.\d+)?)[%％]", s)
    px = re.search(r"轉換價格為?(?:每股)?(?:新[台臺]幣)?([\d,]+(?:\.\d+)?)元", s)
    return roc(ok[1]) if ok else "", number(pr[1]) if pr else None, number(px[1]) if px else None


COLS = ["code", "name", "mkt", "day", "area", "no", "guard", "amt", "cur", "sum", "yr", "px", "way", "use", "uw", "fix", "last", "time", "title", "seq", "stop", "ok", "prem", "cv"]


def build(days, load):
    """load(檔名) 讀 data/info 的檔。同一檔有補充、更正時用最後一則的內容，決議日留最早的"""
    got = {}
    for d in sorted(days):
        txt = load(f"txt/{d}.json")
        for r in sorted(load(f"msg/{d}.json")["items"], key=lambda r: (r[3], int(r[6]))):
            t = txt.get(f"{r[0]}-{r[3]}-{r[6]}")
            for x in parse(d, r, t[1]) if t and CB.search(r[4] + t[1][:200]) else []:
                k = x["code"], x["area"], x["no"]
                if k in got and not got[k]["stop"]:             # 上次決定不發行、這次重新決議的，當成新的一檔
                    x.update({c: got[k][c] for c in ("ok", "prem", "cv")})
                    x["fix"], x["day"] = 1, min(filter(None, [x["day"], got[k]["day"]]), default="")
                got[k] = x
            if t and PRICED.search(r[4]) and CB.search(r[4]) and not re.search("海外|境外|私募|調整", r[4]):
                for n in NO.findall(r[4]):
                    if (k := (r[0], "國內", int(number(n) or 0))) in got:
                        got[k]["ok"], got[k]["prem"], got[k]["cv"] = priced(t[1])
            if STOP.search(r[4]) and CB.search(r[4]):
                for n in NO.findall(r[4]):
                    if k := next((k for k in got if k[0] == r[0] and k[2] == number(n)), None):
                        got[k]["stop"] = d
    return [[x[c] for c in COLS] for x in sorted(got.values(), key=lambda x: (x["day"] or x["last"], x["last"], x["code"], x["no"]), reverse=True)]


if __name__ == "__main__":
    import json, os
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "info")
    rows = build([f[:-5] for f in os.listdir(os.path.join(root, "msg"))], lambda n: json.load(open(os.path.join(root, n), encoding="utf-8")))
    for r in rows:
        print(*r[:18], sep=" | ")
    print(len(rows), "檔")
