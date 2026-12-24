"""美股日 K 線：每檔一個檔 data/us/k/<代號>.json，2014 年起（跟台股日 K 一樣）。只有日線。
範圍＝指數、類股 ETF、類股成分股、標普 500 全部；在網站新加的個股會自動補歷史。
平常只接上最近幾天，舊的 K 棒不動（git 只存差異，檔案庫才不會一直變大）；遇到股票分割，整檔重抓。"""
import json, statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

DIR = Path(__file__).resolve().parents[1] / "data" / "us" / "k"
START = "2014-01-01"
EPOCH = date(1970, 1, 1)


def path(sym):
    return DIR / f"{sym.replace('^', '_')}.json"   # 指數代號的 ^ 不適合放在網址


def load(sym):
    """→ {日期: (開, 高, 低, 收, 量)}，量的單位是千股"""
    if not path(sym).exists():
        return {}
    r = json.loads(path(sym).read_text())
    return {f"{EPOCH + timedelta(days=t)}": tuple(k) for t, *k in zip(*(r[f] for f in "tohlcv"))}


def pack(rows):
    """Yahoo 的 K 棒 → 存檔用的精度：10 元以上留 2 位小數，以下留 4 位（分割還原後的早期股價可能不到 1 元）"""
    return {d: tuple(round(x, 2 if x >= 10 else 4) for x in k[:4]) + (round(k[4] / 1000),) for d, k in rows.items() if d >= START}


def merge(old, new):
    """接上新的 K 棒。回傳 None＝接不起來（沒有舊檔、中間斷太久、分割過），要整檔重抓"""
    both = old.keys() & new.keys()
    if not both or abs(statistics.median(new[d][3] / old[d][3] for d in both) - 1) > 0.005:
        return None
    recent = sorted(old)[-5:]
    # 舊的不動，只更新最近 5 天（來源事後會小幅修正）和原本沒有成交量的日子
    return old | {d: k for d, k in new.items() if d not in old or (k[4] and (d in recent or not old[d][4]))}


def main(syms, got, last, fetch):
    """got＝今天已經抓到的近半年 K 棒；last＝最近一個交易日；fetch(代號, 起始日)＝向 Yahoo 抓"""
    DIR.mkdir(parents=True, exist_ok=True)

    def one(sym):
        try:
            old = load(sym)
            if sym not in got and max(old, default="") >= last:
                return None
            new = pack(got.get(sym) or fetch(sym))
            rows = merge(old, new)
            full = rows is None
            if full:
                rows = pack(fetch(sym, START)) | {d: k for d, k in new.items() if d == last}
            if not rows or rows == old:
                return None
            days = sorted(rows)
            cols = zip(*(rows[d] for d in days))
            doc = {"t": [(date.fromisoformat(d) - EPOCH).days for d in days]} | dict(zip("ohlcv", map(list, cols)))
            path(sym).write_text(json.dumps(doc, separators=(",", ":")))
            return "full" if full else "add"
        except Exception as e:  # noqa: BLE001  一檔失敗不影響其他，明天會自己補上
            return f"{sym}：{e}"

    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(one, syms))
    err = [r for r in res if r not in (None, "full", "add")]
    late = [s for s in syms if max(load(s), default="") < last]
    print(f"日 K {len(syms)} 檔到 {last}：接上 {res.count('add')}、整檔重抓 {res.count('full')}、失敗 {err or 0}；沒到最後一天 {late or '無'}")
