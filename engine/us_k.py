"""美股日 K 線，2014 年起（跟台股日 K 一樣），只有日線。範圍＝指數、類股 ETF、類股成分股、標普 500 全部；在網站新加的個股會自動補歷史。
分兩個地方存，網站讀了接起來：
- data/us/k/<代號>.json：歷史。大約一個月才重寫一次，檔案庫才不會每天多好幾 MB
- data/us/k_new.json：每檔最近 5～25 天，每天更新
遇到股票分割，那一檔的歷史整檔重抓。"""
import json, statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

DIR = Path(__file__).resolve().parents[1] / "data" / "us" / "k"
START = "2014-01-01"
EPOCH = date(1970, 1, 1)
LOOSE = 5    # 最近幾天放在 k_new.json，來源事後小幅修正時不用動歷史檔
ROLL = 25    # k_new.json 累積超過幾天，就把舊的併進歷史檔


def path(sym):
    return DIR / f"{sym.replace('^', '_')}.json"   # 指數代號的 ^ 不適合放在網址


def to_day(d):
    return (date.fromisoformat(d) - EPOCH).days


def rows_of(bars):
    """[(天數, 開, 高, 低, 收, 量)…] → {日期: (開, 高, 低, 收, 量)}，量的單位是千股"""
    return {f"{EPOCH + timedelta(days=t)}": tuple(k) for t, *k in bars}


def pack(rows):
    """Yahoo 的 K 棒 → 存檔用的精度：10 元以上留 2 位小數，以下留 4 位（分割還原後的早期股價可能不到 1 元）"""
    return {d: tuple(round(x, 2 if x >= 10 else 4) for x in k[:4]) + (round(k[4] / 1000),) for d, k in rows.items() if d >= START}


def merge(old, new):
    """接上新的 K 棒，舊的只更新最近幾天。回傳 None＝接不起來（沒有舊檔、中間斷太久、分割過），要整檔重抓"""
    both = old.keys() & new.keys()
    if not both or abs(statistics.median(new[d][3] / old[d][3] for d in both) - 1) > 0.005:
        return None
    since = sorted(old)[-LOOSE:][0]
    return old | {d: k for d, k in new.items() if d >= since and (d not in old or k[4] or not old[d][4])}   # 沒有量的補值不蓋掉有量的


def main(syms, got, last, fetch):
    """got＝今天已經抓到的近半年 K 棒；last＝最近一個交易日；fetch(代號, 起始日)＝向 Yahoo 抓"""
    DIR.mkdir(parents=True, exist_ok=True)
    new_file = DIR.parent / "k_new.json"
    tails = json.loads(new_file.read_text()) if new_file.exists() else {}

    def one(sym):
        """→ (狀態, 最近幾天)"""
        tail = tails.get(sym, [])
        try:
            base = {}
            if path(sym).exists():
                r = json.loads(path(sym).read_text())
                base = rows_of(zip(*(r[f] for f in "tohlcv")))
            old = base | rows_of(tail)
            if sym not in got and max(old, default="") >= last:
                return "", tail
            new = pack(got.get(sym) or fetch(sym))
            rows = merge(old, new)
            full = rows is None
            if full:
                rows = pack(fetch(sym, START))
                rows |= {d: k for d, k in new.items() if d > max(rows, default="")}
            if not rows:
                return f"{sym}：沒有資料", tail
            days = sorted(rows)
            keep = [d for d in days if d > max(base, default="")]
            if full or len(keep) > ROLL:
                keep = days[-LOOSE:]
                hist = days[:-LOOSE]
                cols = zip(*(rows[d] for d in hist)) if hist else [[]] * 5
                path(sym).write_text(json.dumps({"t": [to_day(d) for d in hist]} | dict(zip("ohlcv", map(list, cols))), separators=(",", ":")))
            return "整檔重抓" if full else "接上", [[to_day(d), *rows[d]] for d in keep]
        except Exception as e:  # noqa: BLE001  一檔失敗不影響其他，明天會自己補上
            return f"{sym}：{e}", tail

    with ThreadPoolExecutor(6) as ex:
        res = dict(zip(syms, ex.map(one, syms)))
    out = {s: t for s, (_, t) in res.items() if t}
    new_file.write_text("{" + ",\n".join(f"{json.dumps(s)}:{json.dumps(t, separators=(',', ':'))}" for s, t in out.items()) + "}")
    st = [x for x, _ in res.values()]
    late = [s for s, t in out.items() if t[-1][0] < to_day(last)]
    print(f"日 K {len(syms)} 檔到 {last}：接上 {st.count('接上')}、整檔重抓 {st.count('整檔重抓')}、"
          f"失敗 {[x for x in st if '：' in x] or 0}；沒到最後一天 {late or '無'}")
