#!/usr/bin/env python3
"""月營收：全部公司（上市、上櫃、興櫃、公開發行），每月一檔。

來源：公開資訊觀測站「採用 IFRSs 後之月營業收入資訊」的 CSV（t21sc03_<民國年>_<月>.csv），上市、上櫃、興櫃、公開發行各一份，
  單位千元、含備註。公司一公布（或更正），觀測站當天就會重新產生，所以申報期間（每月 1～10 日）一天多看幾次就跟得上。
  觀測站的檔只有**現在還在的公司**；2013-01～2026-11 已下市的公司是從證交所、櫃買每月彙總檔補的（見 data/rev/README.md）。

用法：
  python engine/rev.py update          最近 3 個月（給 workflow 用）
  python engine/rev.py update --old    再加上輪流看的舊月份（28 天輪完一遍，抓事後更正）
  python engine/rev.py month 202611    指定月份（可多個）

寫檔規則：只新增、更新，不刪除（公司下市後觀測站就沒有了，要留著）。
  data/rev/month/<年月>.csv.gz   一間公司一列
  data/rev/seen.csv              每家公司哪個時間看得到（new）、哪個時間更正（fix，附更正前後數字），2026-12 起完整
"""
import csv, gzip, io, os, subprocess, sys, time
from datetime import datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "rev")
URL = "https://mopsov.twse.com.tw/server-java/FileDownLoad"
MARKETS = {"sii": "上市", "otc": "上櫃", "rotc": "興櫃", "pub": "公開發行"}
COLS = ["co", "name", "market", "ind", "rev", "rev_prev", "rev_ly", "ytd", "ytd_ly", "rev0", "note"]
SRC = {"rev": "營業收入-當月營收", "rev_prev": "營業收入-上月營收", "rev_ly": "營業收入-去年當月營收",
       "ytd": "累計營業收入-當月累計營收", "ytd_ly": "累計營業收入-去年累計營收"}
RECENT = 3          # 每次都看的月份數
ROLL = 28           # 更早的月份分幾天輪完
PAUSE = 10           # 觀測站短時間多次請求會回 307 警告頁，不要再調快


def now():
    return datetime.now(timezone(timedelta(hours=8)))


def shift(ym, n):
    i = int(ym[:4]) * 12 + int(ym[4:]) - 1 + n
    return f"{i // 12}{i % 12 + 1:02d}"


def parse(b, ym):
    """觀測站 CSV → 列。不是這個月的資料、格式不對就丟例外；還沒有公司公布時是空的"""
    rd = csv.DictReader(io.StringIO(b.decode("utf-8-sig")))
    if not rd.fieldnames or not {"資料年月", "公司代號", *SRC.values()} <= set(rd.fieldnames):
        raise ValueError("欄位不符")
    want, out = f"{int(ym[:4]) - 1911}/{int(ym[4:])}", []
    for r in rd:
        if r["資料年月"].strip() != want:
            raise ValueError(f"資料年月是 {r['資料年月']}，不是 {want}")
        note = " ".join((r["備註"] or "").split())
        out.append({"co": r["公司代號"].strip(), "name": r["公司名稱"].strip(), "ind": r["產業別"].strip(),
                    **{k: str(int(r[c])) if r[c].strip() else "" for k, c in SRC.items()},
                    "note": "" if note in ("-", "無") else note})
    return out


def fetch(ym, mk, tries=8):
    name = f"t21sc03_{int(ym[:4]) - 1911}_{int(ym[4:])}.csv"
    for i in range(tries):
        p = subprocess.run(["curl", "-sS", "-m", "60", "-A", "Mozilla/5.0", "-d",
                            f"step=9&functionName=show_file2&filePath=/t21/{mk}/&fileName={name}", URL], capture_output=True)
        if "出表日期".encode() in p.stdout[:60]:
            try:
                return parse(p.stdout, ym)
            except (ValueError, UnicodeDecodeError) as e:
                print(f"::error::{ym} {MARKETS[mk]} 內容看不懂：{e}")
                return None
        if "檔案不存在" in p.stdout.decode("utf-8", "ignore"):
            return []
        if i < tries - 1:
            time.sleep(30)
    return None


def path(ym):
    return os.path.join(ROOT, "month", f"{ym}.csv.gz")


def load(ym):
    if not os.path.exists(path(ym)):
        return {}
    with gzip.open(path(ym), "rt", encoding="utf-8", newline="") as f:
        return {r["co"]: r for r in csv.DictReader(f)}


def save(ym, D):
    """mtime 固定，內容沒變時檔案就不變，不會產生多餘的 commit"""
    os.makedirs(os.path.join(ROOT, "month"), exist_ok=True)
    with open(path(ym), "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as g:
        with io.TextIOWrapper(g, encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, COLS, lineterminator="\n")
            w.writeheader()
            w.writerows(D[c] for c in sorted(D))


def merge(D, rows, mk, recent=True):
    """把一個市場的檔併進該月資料，回傳紀錄 [(公司, new/fix, 舊值, 新值)]。
    market＝第一次看到時的市場別，之後不改。舊月份才補進來的公司（recent=False）：
    現在是上市、上櫃的，當時多半還不是，market 留空；第一次公布的數字和時間也不知道，不記"""
    log = []
    for r in rows:
        o = D.get(r["co"])
        if o is None:
            D[r["co"]] = {**r, "market": MARKETS[mk] if recent or mk in ("rotc", "pub") else "", "rev0": r["rev"] if recent else ""}
            if recent:
                log.append((r["co"], "new", "", r["rev"]))
            continue
        if o["rev"] != r["rev"]:
            log.append((r["co"], "fix", o["rev"], r["rev"]))
        if any(o[k] != r[k] for k in (*SRC, "note")):      # 只有公司改名時不動，免得舊月份每個檔都變
            o.update(r)
    return log


def run(months):
    log, fail = [], []
    recent = shift(now().strftime("%Y%m"), -RECENT)
    for ym in months:
        D, part = load(ym), []
        n0 = len(D)
        for mk, zh in MARKETS.items():
            rows = fetch(ym, mk)
            time.sleep(PAUSE)
            if rows is None:
                fail.append(f"{ym} {zh}")
                continue
            T = {c: dict(r) for c, r in D.items()}
            x = merge(T, rows, mk, ym >= recent)
            fixed = sum(e[1] == "fix" for e in x)
            if fixed > max(30, len(rows) * 0.1):            # 一次改這麼多不正常（單位或欄位變了），不寫
                print(f"::error::{ym} {zh} 有 {fixed}／{len(rows)} 間數字不同，視為來源異常，不寫檔")
                fail.append(f"{ym} {zh}")
                continue
            D = T
            t = now().strftime("%Y-%m-%d %H:%M")
            part += [(ym, co, t, *e) for co, *e in x]
        if D:
            save(ym, D)
        log += part
        print(f"{ym}：{n0} → {len(D)} 間，更正 {sum(e[3] == 'fix' for e in part)} 間", flush=True)
    p = os.path.join(ROOT, "seen.csv")
    head = not os.path.exists(p)
    if log or head:
        with open(p, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            if head:
                w.writerow(["ym", "co", "time", "what", "old", "new"])
            w.writerows(log)
    if fail:
        print(f"::warning::沒抓到：{'、'.join(fail)}，下次排程再試")
    return 1 if len(fail) > len(months) * len(MARKETS) / 2 else 0


def due(old=False, day=None):
    day = day or now()
    last = shift(day.strftime("%Y%m"), -1)                  # 這個月公布的是上個月的營收
    out = [shift(last, -i) for i in range(RECENT)]
    if old:
        ms, ym = [], "201301"
        while ym < out[-1]:
            ms.append(ym)
            ym = shift(ym, 1)
        out += [m for i, m in enumerate(ms) if i % ROLL == day.toordinal() % ROLL]
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["update"]:
        sys.exit(run(due("--old" in a)))
    if a[:1] == ["month"] and a[1:]:
        sys.exit(run(a[1:]))
    sys.exit(__doc__)
