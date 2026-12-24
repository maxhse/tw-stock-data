#!/usr/bin/env python3
"""配股公告監控：從重大訊息全文（data/info/txt，engine/info.py 抓的）認出兩件事，記下公告的日期和時間。

  D1 董事會：第一則寫到配股的公告      D2 基準日：第一則寫出除權基準日的公告（改過日期的，取寫出最後定案日期的那則）
  策略是 D2 的下一個交易日開盤買、除權前最後交易日收盤賣，所以一併算出這兩天。只整理公告，不算報酬。

輸入：data/info/msg、txt（全部重看一次，回補了更早的公告會自己接上）、data/dividend/stock_dividend.csv（整理好的歷史，2026-12-11 以前除權的）、
      data/dividend/stock_pending.json（重大訊息檔開始以前就公告、還沒除權的）、data/market/exdiv.csv（除權後換成交易所公布的配股率）、data/attention/holidays.csv
輸出：data/dividend/stock_live.json，說明在 data/dividend/README.md
用法：python engine/stockdiv.py
"""
import csv, json, os, re, sys
from datetime import date, datetime, timedelta, timezone

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
OUT = os.path.join(DATA, "dividend", "stock_live.json")
STOCK_WORD = r"股票股利|無償配|配股|轉增資|配發新股|(?:盈餘|公積)發行新股"
NUM = r"([\d,]*\.?\d+)"


def load(name, default=None):
    p = os.path.join(DATA, name)
    if not os.path.exists(p) and default is not None:
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def rows(name):
    with open(os.path.join(DATA, name), encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def f(s):
    s = s.replace(",", "").strip(".")
    return float(s) if s else 0.0


def roc(s):
    """115/07/23、115年7月23日 → 2026-07-23；沒有日期回空字串"""
    m = re.search(r"(?<!\d)(\d{2,4})\s*[年/.\-]\s*(\d{1,2})\s*[月/.\-]\s*(\d{1,2})", s)
    if not m:
        return ""
    y = int(m[1]) + (1911 if int(m[1]) < 1911 else 0)
    try:
        return date(y, int(m[2]), int(m[3])).isoformat()
    except ValueError:
        return ""


# ---------- 交易日 ----------
class Calendar:
    def __init__(self):
        self.off = {r["date"] for r in rows("attention/holidays.csv")}

    def open(self, d):
        return d.weekday() < 5 and d.isoformat() not in self.off

    def step(self, s, n):
        """s 之後（n>0）或之前（n<0）第 n 個交易日"""
        d, k = date.fromisoformat(s), 1 if n > 0 else -1
        while n:
            d += timedelta(days=k)
            if self.open(d):
                n -= k
        return d.isoformat()

    def ex_from_base(self, base):
        """公告只寫基準日時推算除權日：基準日前 5 天停止過戶，最後過戶日（遇假日提前）要完成 T+2 交割"""
        d = date.fromisoformat(base) - timedelta(days=5)
        while not self.open(d):
            d -= timedelta(days=1)
        return self.step(d.isoformat(), -1)


# ---------- 公告判讀 ----------
def fields(t, strict=False):
    """「1.…:…」一條一條拆開 → [(標題, 內容)]。strict＝只認接續的編號（內文又自己編 1. 2. 時用）"""
    out, parts, last = [], [], 0
    for m in re.finditer(r"(?m)^\s*(\d{1,2})\s*[.．、]\s*(?=\D)", t):
        if not strict or int(m[1]) == last + 1:
            parts.append((m.start(), m.end()))
            last = int(m[1])
    for i, (_, a) in enumerate(parts):
        p = t[a:parts[i + 1][0] if i + 1 < len(parts) else len(t)]
        k, _, v = p.replace("：", ":").partition(":")
        while k.count("（") + k.count("(") > k.count("）") + k.count(")") and ":" in v:     # 標題括號裡也有冒號
            a, _, v = v.partition(":")
            k += ":" + a
        out.append((re.sub(r"\s", "", k), v.strip()))
    return out


def per_share(t):
    """「發放股利種類及金額」裡的股票股利，換成每股幾元（面額 10 元，＝每股配股數 ×10）。看不出來回 None"""
    t = re.sub(r"\s", "", t)
    t = re.split(r"(?:變更|調整|修正)後", t)[-1]
    PATS = (
        (rf"每[壹一1]?(?:仟|千|1,?000)股(?!.{{0,6}}有償)[^\d]{{0,20}}{NUM}(?:000)?股", 0.01),
        (rf"每[壹一]?股[^\d]{{0,12}}{NUM}元之(?:股票股利|配股)", 1),
        (rf"每[壹一]?股[^\d現]{{0,12}}(?:股票股利|配股)[^\d]{{0,8}}{NUM}元", 1),
        (rf"(?:{STOCK_WORD})(?:(?!現金股利).)*?每[壹一]?股(?:(?!現金)[^\d]){{0,25}}{NUM}元", 1),
        (rf"(?:{STOCK_WORD})(?:(?!現金股利).)*?每[壹一]?股(?:(?!現金)[^\d]){{0,25}}{NUM}股", 10),
        (r"股票股利[^\d]{0,5}(\d{1,2}\.\d+)元", 1),
    )
    for p, k in PATS:
        m = re.search(p, t)
        if m:
            return round(f(m[1]) * k, 6)
    return None


def judge(title, t):
    """一則公告 → {"D1": 金額, "period": 期間} 或 {"D2": 金額或 None, "base", "ex"} 或 None"""
    s = re.sub(r"\s", "", title)
    if re.search(r"撤回|撤銷|取消|終止|不(?:予)?發放", s) and re.search(r"轉增資|配股|股票股利", s) and "現金增資" not in s:
        return {"D1": 0, "period": ""}
    if re.search(r"(?<!董事會)代(?!理|表|碼).{0,12}(公司|公告)|子公司", s):
        return None
    F = fields(t)
    get = lambda *w: next((v for k, v in F if all(x in k for x in w)), "")
    # 除權息公告的固定格式：看「除權、息類別」有沒有權，再看內容是配股還是現金增資
    kind, what = get("除權", "類別"), get("股利種類") or next((v for k, v in fields(t, True) if "股利種類" in k), "")
    if kind:
        if "權" not in kind or not get("基準日"):
            return None
        amt = per_share(what)
        if amt == 0 or not re.search(STOCK_WORD, what + s) or (re.search(r"現金增資|認購|有償", what) and amt is None):
            return None
        base = roc(get("基準日"))
        return {"D2": amt, "base": base, "ex": roc(get("交易日"))} if base else None
    # 股利分派的固定格式：三個「轉增資配股(元/股)」相加
    t = re.split(r"(?:變更|調整|修正)後(?:之)?(?:發放)?股利", t)[-1]                  # 修正公告會先列原本的
    v = re.findall(rf"轉增資配股\s*[(（]元/股[)）]\s*[:：]\s*{NUM}", t)
    if v:
        par = re.search(rf"每股面額[^\d]{{0,12}}{NUM}\s*元", t)
        k = 10 / f(par[1]) if par and f(par[1]) else 1
        p = re.search(r"股利所屬期間\s*[:：]\s*(\S+\s*至\s*\S+)", t)
        return {"D1": round(sum(map(f, v)) * k, 6), "period": re.sub(r"\s", "", p[1]) if p else ""}
    # 增資發行新股的固定格式：資金來源是盈餘或公積
    src = get("資金來源")
    x = re.sub(r"\s", "", get("無償配發"))
    if re.search(r"盈餘|公積|紅利|股利", src) and "現金增資" not in src and ("認購" not in x or "無償" in x):
        m = re.search(rf"(?:每[壹一1]?(?:仟|千|1,?000)股[^\d]{{0,20}}|^[^\d]{{0,12}}){NUM}股", x)
        if m and f(m[1]):
            z = {"D1": round(f(m[1]) / 100, 6), "period": ""}
            b = re.search(r"除權(?:息)?(?:配股)?基準日[^\d不未另]{0,12}(\d{2,4}\s*[年/]\s*\d{1,2}\s*[月/]\s*\d{1,2})", t)
            if b:
                z |= {"D2": z["D1"], "base": roc(b[1]), "ex": ""}
            return z
    return None


# ---------- 把公告接成一案一案 ----------
def build(msgs, pending, known, cal):
    """msgs：[(日期, 時間 HH:MM, 代號, 簡稱, 市場, 主旨, 判讀)] 由舊到新；known：{代號: [(董事會日, 除權日)]} 歷史檔已有的"""
    ev = [dict(e) for e in pending]
    for d, hm, code, name, mkt, title, z in msgs:
        if any((a or b) <= d <= b for a, b in known.get(code, [])):
            continue
        mine = [e for e in ev if e["code"] == code and not (e.get("ex") and e["ex"] < d) and e.get("D1", "") <= d
                and not (e.get("off") and e.get("D2") and "D2" not in z)]                   # 基準日公告後又取消的，再決議配股算新的一案
        e = next((x for x in mine if not (z.get("period") and x.get("period") and z["period"] != x["period"])), None)
        if "D1" in z and "D2" not in z and z["D1"] == 0:              # 後來的公告改成不配股
            same = z["period"] == e.get("period") if e and z["period"] and e.get("period") else re.search(r"變更|修正|更正|撤|取消|終止", title)
            if e and (same if not e.get("D2") else re.search(r"撤回|撤銷|取消|終止", title)):     # 公告過基準日的，要寫明取消才算
                e["off"] = d
            continue
        if "D2" in z and "D1" not in z:
            e = next((x for x in mine if not x.get("D2")), e)
        if e is None:
            e = {"code": code}
            ev.append(e)
        e |= {"name": name, "mkt": mkt}
        if "D1" in z:
            e.pop("off", None)
            if not e.get("D1") and not e.get("D2"):
                e |= {"D1": d, "t1": hm, "s1": title}
            if not e.get("D2"):
                e["stock"] = e["plan"] = z["D1"]
            e["period"] = e.get("period") or z["period"]
        if "D2" in z:
            e.pop("off", None)
            if e.get("D2") and e["base"] != z["base"]:
                e.setdefault("first", e["D2"])
            if not e.get("D2") or e["base"] != z["base"]:
                e |= {"D2": d, "t2": hm, "s2": title, "base": z["base"], "ex": z["ex"] or cal.ex_from_base(z["base"])}
                e.pop("guess", None)
                if not z["ex"]:                                       # 沒寫除權日，先推算：下一年度的公告才不會接到這一案
                    e["guess"] = 1
            elif z["ex"]:
                e["ex"] = z["ex"]
                e.pop("guess", None)
            a, plan = z["D2"], e.get("plan")
            if a and plan and not 0.7 < a / plan < 1.3:                # 有公司把 0.5 打成 0.05
                e["odd"], a = a, plan
            if a:
                e["stock"] = a
    return ev


def finish(ev, cal, real, today):
    old = (date.fromisoformat(today) - timedelta(days=400)).isoformat()
    for e in ev:
        if not e.get("D2") and e["D1"] < old:                         # 一年多沒下文（常是股東會改發現金、沒有另外公告）
            e.setdefault("off", (date.fromisoformat(e["D1"]) + timedelta(days=400)).isoformat())
        if e.get("D2"):
            e["buy"], e["last"] = cal.step(e["D2"], 1), cal.step(e["ex"], -1)
        r = real.get((e["code"], e.get("ex")))
        if r:
            e["stock"] = r
            e.pop("odd", None)
        e.setdefault("stock", None)
    return sorted(ev, key=lambda e: (e.get("D2") or e["D1"], e.get("t2") or e["t1"], e["code"]), reverse=True)


def main():
    days = sorted(x[:10] for x in os.listdir(os.path.join(DATA, "info", "msg")) if re.fullmatch(r"\d{4}-\d\d-\d\d\.json", x))
    msgs = []
    for d in days:
        T = load(f"info/txt/{d}.json")
        for code, name, mkt, tm, title, _, seq in load(f"info/msg/{d}.json")["items"]:
            body = T.get(f"{code}-{tm}-{seq}", ["", ""])[1]
            if mkt == "公開發行" or not re.fullmatch(r"[1-9]\d{3}", code) or not re.search(r"配股|股票股利|除權|轉增資|無償", title + body):
                continue
            z = judge(title, body)
            if z:
                msgs.append((d, f"{tm[:2]}:{tm[2:4]}", code, name, mkt, title, z))
    msgs.sort(key=lambda m: (m[0], m[1]))
    known = {}
    for r in rows("dividend/stock_dividend.csv"):
        known.setdefault(r["code"], []).append((r["board_date"] or r["record_ann_date"], r["ex_date"]))
    real = {(r["code"], r["date"]): round(float(r["stock"]) * 10, 6) for r in rows("market/exdiv.csv") if r["stock"] and float(r["stock"]) > 0 and r["date"] >= "2026-12"}
    idx = load("info/index.json")
    cal = Calendar()
    ev = finish(build(msgs, load("dividend/stock_pending.json", {"items": []})["items"], known, cal), cal, real, idx["updated"][:10])
    doc = {"checked": idx["updated"], "since": days[0], "items": ev}
    with open(OUT + ".tmp", "w", encoding="utf-8", newline="\n") as fh:
        j = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"))
        fh.write(f'{{"checked":{j(doc["checked"])},"since":{j(doc["since"])},"items":[\n' + ",\n".join(map(j, ev)) + "\n]}\n")
    os.replace(OUT + ".tmp", OUT)
    print(f"配股公告：{len(ev)} 案，已公告基準日 {sum('D2' in e for e in ev)}；重大訊息檢查到 {idx['updated']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
