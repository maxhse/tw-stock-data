"""個股日 K：開、高、低、收、成交股數、成交金額、成交筆數（證交所＋櫃買，2014 起，含已下市）。

來源與 market.py 相同（證交所 MI_INDEX、櫃買 afterTrading/otc），但另存一份，
不改 market.py 與它產出的檔案 → 水位模型讀的資料完全不受影響。

成交量口徑（Max 2026-12-31）：官方全日量。
  上市 MI_INDEX 含一般、零股、盤後定價、鉅額；14:30 時只有一般交易，傍晚才加上其他幾種，所以存檔後要再核對（recheck）。
  上櫃 otc 官方只給一般交易（表名「不含定價」），2014 起都是這個口徑，下午第一次抓就是最後的數字。
  上市的鉅額交易另外存 block.csv，網站用來標出「量大是因為盤後鉅額」的日子。

輸出（每天一檔）：
  data/ohlcv/<年>/<日期>.json.gz
    {"date": "2026-12-01",
     "twse": {"2330": [開, 高, 低, 收, 成交股數, 成交金額(元), 成交筆數], ...},
     "tpex": {...}}
    沒有成交的欄位為 null。含普通股、特別股、ETF、DR；不含權證、牛熊證。
  data/ohlcv/ref.csv      減資、變更面額、ETF 分割的恢復買賣參考價（engine/refprice.py，daily 會一起更新）
  data/ohlcv/block.csv    上市單一證券鉅額交易：date,code,vol（股）,amt（元），2026-12 起每天更新；那天沒有鉅額就留一列空代號
  data/ohlcv/block_hist.csv  同上，更早的日子（回補 2020 起，backfill 補）
  data/ohlcv/names.json   代號 → 名稱（每日更新覆蓋；回補只補沒有的，保留下市股名稱）

用法：
  python engine/ohlcv.py daily              補最近 20 天缺的日子（含今天），並核對已存的上市成交量
  python engine/ohlcv.py recheck 2026-12-02 2026-12-30   重抓這段期間的上市日 K 和鉅額交易，和官方不同就改檔
  python engine/ohlcv.py backfill 40        由新到舊回補 2014 起缺的日子，再補 2020 起的鉅額交易，跑 40 分鐘為止
  python engine/ohlcv.py test 2014-01-02 2026-11-30   只抓、印出筆數與範例，不存檔
"""
from __future__ import annotations

import csv
import gzip
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402  共用：請求節流、封鎖偵測、數字解析、交易日曆

OUT = MK.ROOT / "data" / "ohlcv"
NAMES = OUT / "names.json"
FIRST = "2014-01-01"
BLOCK, BLOCK_HIST, BLOCK_FIRST = OUT / "block.csv", OUT / "block_hist.csv", "2020-01-01"
CODE_OK = re.compile(r"\d{4}[A-Z]?|00\d{2,4}[A-Z]?|91\d{4}")   # 普通股、特別股、ETF、DR


def norm(f) -> str:
    return "".join(str(f).replace("<br>", "").split())


def col(fields: list[str], *keys: str) -> int | None:
    """找第一個欄名包含 keys 之一的欄位（新舊格式欄名略有不同）"""
    for k in keys:
        for i, f in enumerate(fields):
            if k in f:
                return i
    return None


def rows_to_bars(fields, rows, code_k, name_k, keys) -> tuple[dict, dict]:
    fields = [norm(f) for f in fields]
    ci, ni = col(fields, *code_k), col(fields, *name_k)
    idx = [col(fields, *k) for k in keys]
    if ci is None or any(i is None for i in idx[:4]):
        raise ValueError(f"欄位對不上：{fields}")
    bars, names = {}, {}
    for r in rows:
        c = str(r[ci]).strip()
        if not CODE_OK.fullmatch(c):
            continue
        v = [MK.num(r[i]) if i is not None else None for i in idx]
        for j in (4, 5, 6):   # 股數、金額、筆數 → 整數
            v[j] = int(v[j]) if v[j] is not None else None
        bars[c] = v
        if ni is not None:
            names[c] = str(r[ni]).strip()
    return bars, names


def twse(d: date):
    j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX",
                {"response": "json", "type": "ALLBUT0999", "date": f"{d:%Y%m%d}"})
    if j.get("stat") != "OK":
        return None, {}
    for t in j.get("tables") or []:
        if "每日收盤行情" in (t.get("title") or ""):
            return rows_to_bars(t.get("fields") or [], t.get("data") or [], ("證券代號",), ("證券名稱",),
                                [("開盤價",), ("最高價",), ("最低價",), ("收盤價",),
                                 ("成交股數",), ("成交金額",), ("成交筆數",)])
    return None, {}


def tpex(d: date):
    j = MK.jget("tpex", "https://www.tpex.org.tw/www/zh-tw/afterTrading/otc",
                {"date": f"{d:%Y/%m/%d}", "type": "EW", "response": "json"})
    t = (j.get("tables") or [{}])[0]
    if not t.get("data"):
        return None, {}
    return rows_to_bars(t["fields"], t["data"], ("代號",), ("名稱",),
                        [("開盤",), ("最高",), ("最低",), ("收盤",),
                         ("成交股數",), ("成交金額",), ("成交筆數",)])


def path(ds: str) -> Path:
    return OUT / ds[:4] / f"{ds}.json.gz"


def fetch_day(d: date):
    tw, n1 = twse(d)
    if tw is None:          # 證交所查無資料：休市或尚未公布
        return None, {}
    try:
        tp, n2 = tpex(d)
    except MK.Blocked:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"  {d} 櫃買失敗：{e!r:.120}")
        tp, n2 = None, {}
    if tp is None:          # 櫃買尚未公布：整天先不存，下次再抓（避免存成半天的檔）
        return None, {}
    return {"date": f"{d:%Y-%m-%d}", "twse": tw, "tpex": tp}, {**n2, **n1}


def save(rec: dict):
    p = path(rec["date"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def update_names(new: dict, overwrite: bool):
    cur = json.loads(NAMES.read_text(encoding="utf-8")) if NAMES.exists() else {}
    for c, n in new.items():
        if overwrite or c not in cur:
            cur[c] = n
    NAMES.parent.mkdir(parents=True, exist_ok=True)
    NAMES.write_text(json.dumps(dict(sorted(cur.items())), ensure_ascii=False, indent=0), encoding="utf-8")


def recheck(d: date) -> int:
    """重抓已存的一天的上市日 K，和官方現值不同就改檔；回傳改了幾檔股票"""
    ds = f"{d:%Y-%m-%d}"
    with gzip.open(path(ds), "rt", encoding="utf-8") as f:
        rec = json.load(f)
    old, (new, _) = rec["twse"], twse(d)
    if new is None:                               # 查無資料時保留原檔
        return 0
    total = lambda b: sum(v[4] or 0 for v in b.values())  # noqa: E731
    if len(new) < len(old) * 0.8 or total(new) < total(old) * 0.98:   # 全日量只會比下午多；變少代表官方回應不完整
        print(ds, f"官方回應不完整（{len(new)} 檔、量 {total(new):,}；原本 {len(old)} 檔、量 {total(old):,}），不更正")
        return 0
    n = sum(old.get(c) != new.get(c) for c in old.keys() | new.keys())
    if n:
        print(f"  {ds} 上市總成交股數 {total(old):,} → {total(new):,}")
        save(rec | {"twse": new})
    return n


def recheck_days(now: datetime, days: list[date]) -> list[date]:
    """這次要核對哪幾天：鉅額交易到 17:00 才結束，所以 17 點後的每一次都核對今天；15 點前核對前兩個交易日（前一晚沒跑成功時補）"""
    if now.hour >= 17:
        return [d for d in days if d == now.date()]
    if now.hour < 15:
        return [d for d in days if d < now.date()][-2:]
    return []


def fetch_block(d: date) -> dict[str, list[int]] | None:
    """上市單一證券鉅額交易：{代號: [股數, 金額]}；同一檔好幾筆就加總。官方沒正常回應 → None"""
    j = MK.jget("twse", "https://www.twse.com.tw/rwd/zh/block/BFIAUU",
                {"response": "json", "date": f"{d:%Y%m%d}", "selectType": "S"})
    if "沒有符合" in str(j.get("stat")):            # 那天沒有鉅額交易（當天太早查也是這句，之後核對時會再抓）
        return {}
    if j.get("stat") != "OK":
        return None
    out: dict[str, list[int]] = {}
    f = [norm(x) for x in j.get("fields") or []]
    ci, vi, ai = col(f, "證券代號"), col(f, "成交股數"), col(f, "成交金額")
    if j.get("data") and None in (ci, vi, ai):
        raise ValueError(f"鉅額交易欄位對不上：{f}")
    for r in j.get("data") or []:
        c, v, a = str(r[ci]).strip(), MK.num(r[vi]), MK.num(r[ai])
        if CODE_OK.fullmatch(c) and v:
            x = out.setdefault(c, [0, 0])
            x[0] += int(v)
            x[1] += int(a or 0)
    return out


def load_block(p: Path) -> dict[str, dict[str, list[int]]]:
    out: dict[str, dict[str, list[int]]] = {}
    if p.exists():
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                b = out.setdefault(r["date"], {})
                if r["code"]:
                    b[r["code"]] = [int(r["vol"]), int(r["amt"])]
    return out


def save_block(p: Path, days: dict[str, dict[str, list[int]]]):
    lines = ["date,code,vol,amt"]
    for ds in sorted(days):
        lines += [f"{ds},{c},{v},{a}" for c, (v, a) in sorted(days[ds].items())] or [f"{ds},,0,0"]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def is_full(d: date) -> bool:
    """存檔的上市成交量是不是全日量：含零股後幾乎每檔都不是 1,000 股的倍數；下午只有一般交易時，全部都是整張"""
    with gzip.open(path(f"{d:%Y-%m-%d}"), "rt", encoding="utf-8") as f:
        v = [x[4] for x in json.load(f)["twse"].values() if x[4]]
    return sum(x % 1000 != 0 for x in v) > len(v) / 2


def update_day(d: date, blocks: dict):
    """核對一天的上市成交量，並更新那天的鉅額交易。block.csv 有那天＝全日量也核對過了，所以還不是全日量時先不寫，之後會再查"""
    print(d, f"上市日 K 核對：更正 {recheck(d)} 檔")
    if not is_full(d):
        print(d, "官方還沒有全日量，下次再核對")
        return
    b = fetch_block(d)
    if b is not None:
        blocks[f"{d:%Y-%m-%d}"] = b
        save_block(BLOCK, blocks)


def daily():
    """補最近 20 天缺的日子（含今天）：證交所當天沒回應時，下一次排程會自動補上"""
    now = datetime.now(MK.TPE)
    today = now.date()
    days = MK.trading_days(f"{today - timedelta(days=20):%Y-%m-%d}")
    for d in days:
        ds = f"{d:%Y-%m-%d}"
        if path(ds).exists():
            continue
        try:
            rec, names = fetch_day(d)
        except Exception as e:  # noqa: BLE001
            print(ds, "失敗", repr(e)[:200])
            continue
        if rec is None:
            print(ds, "尚未公布（或休市）")
            continue
        save(rec)
        update_names(names, overwrite=True)
        print(f"{ds} 日 K：上市 {len(rec['twse'])} 檔、上櫃 {len(rec['tpex'])} 檔")
    blocks = load_block(BLOCK)
    todo = set(recheck_days(now, days))
    todo |= {d for d in days if d < today and f"{d:%Y-%m-%d}" not in blocks}     # 排程停了幾天：之前的日子也要核對
    for d in sorted(todo):
        if not path(f"{d:%Y-%m-%d}").exists():
            continue
        try:
            update_day(d, blocks)
        except Exception as e:  # noqa: BLE001
            print(d, "成交量核對失敗，下次再核對", repr(e)[:200])
            break                                 # 多半是被證交所擋，不要再查
    if now.hour < 15:      # 參考價在恢復買賣前就公告，一天查一次就夠
        try:
            import refprice
            refprice.daily()
        except Exception as e:  # noqa: BLE001
            print("恢復買賣參考價失敗，明天會再查", repr(e)[:200])


def backfill(minutes: float):
    t0 = time.time()
    today = datetime.now(MK.TPE).date()
    days = [d for d in MK.trading_days(FIRST) if d < today]
    todo = [d for d in reversed(days) if not path(f"{d:%Y-%m-%d}").exists()]
    print(f"日 K 回補：交易日 {len(days)} 天，尚缺 {len(todo)} 天")
    names, n = {}, 0
    try:
        for d in todo:
            if time.time() - t0 > minutes * 60:
                break
            rec, nm = fetch_day(d)
            if rec is None:
                print(f"  {d} 查無資料（休市？）")
                continue
            save(rec)
            for c, v in nm.items():
                names.setdefault(c, v)   # 由新到舊：保留較新的名稱
            n += 1
            if n % 50 == 0:
                print(f"  已補 {n} 天，最舊到 {d}")
    except MK.Blocked as e:
        print("疑似被封鎖：", e)
    finally:
        if names:
            update_names(names, overwrite=False)
    left = len(todo) - n
    print(f"本次補 {n} 天，尚缺 {left} 天")
    if not left:
        backfill_block(days, minutes - (time.time() - t0) / 60)


def backfill_block(days: list[date], minutes: float):
    """由新到舊補 2020 起的鉅額交易；最近 25 天由 daily 負責（寫不同的檔，兩邊同時提交才不會衝突）"""
    t0, hist, have = time.time(), load_block(BLOCK_HIST), load_block(BLOCK)
    recent = days[-1] - timedelta(days=25) if days else None
    todo = [d for d in reversed(days) if BLOCK_FIRST <= f"{d:%Y-%m-%d}" and d < recent
            and f"{d:%Y-%m-%d}" not in hist and f"{d:%Y-%m-%d}" not in have]
    n = 0
    try:
        for d in todo:
            if time.time() - t0 > minutes * 60:
                break
            b = fetch_block(d)
            if b is None:
                print(f"  {d} 鉅額交易查無資料")
                continue
            hist[f"{d:%Y-%m-%d}"] = b
            n += 1
    except Exception as e:  # noqa: BLE001
        print("鉅額交易回補中斷，下次接續：", repr(e)[:200])
    if n:
        save_block(BLOCK_HIST, hist)
    print(f"鉅額交易：本次補 {n} 天，還有 {len(todo) - n} 天")


def test(dates: list[str]):
    for ds in dates:
        d = datetime.strptime(ds, "%Y-%m-%d").date()
        rec, names = fetch_day(d)
        if rec is None:
            print(ds, "無資料")
            continue
        for ex in ("twse", "tpex"):
            b = rec[ex]
            sample = {c: b[c] for c in list(b)[:2]}
            print(ds, ex, len(b), "檔", sample, "2330" in b and b["2330"])
        print(ds, "名稱", len(names), list(names.items())[:3])


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daily"
    if cmd == "daily":
        daily()
    elif cmd == "recheck":
        blk = load_block(BLOCK)
        for day in MK.trading_days(sys.argv[2]):
            if f"{day:%Y-%m-%d}" <= sys.argv[-1] and path(f"{day:%Y-%m-%d}").exists():
                update_day(day, blk)
    elif cmd == "backfill":
        backfill(float(sys.argv[2]) if len(sys.argv) > 2 else 40)
    elif cmd == "test":
        test(sys.argv[2:])
