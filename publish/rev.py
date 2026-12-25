"""月營收：整理成「每家公司一個檔」，給網站「財報」頁的「月營收」分頁用。

正本在 data/rev/，欄位和注意事項看那邊的 README.md。這裡只換格式，月增、年增由網頁算。
和財報分開跑：公布期間一天會更新好幾次，不用重跑整份財報。只用標準函式庫，跑起來快。

輸出（site 分支；單位「千元」；陣列都和 m 對齊，null＝沒有）：
  rev/<代號>.json  {"code","m":[年月],"rev":[當月],"prev":[公司申報的上月],"ly":[公司申報的去年同月],
                    "ytd":[今年累計],"ytd_ly":[去年累計],
                    "was":{年月:第一次公布的數字，只有更正過的},"note":{年月:備註},"seen":{年月:哪個時間看得到}}

用法：python publish/rev.py <repo 路徑> <輸出資料夾>
"""
import argparse
import csv
import gzip
from pathlib import Path

from common import save

COLS = [("rev", "rev"), ("prev", "rev_prev"), ("ly", "rev_ly"), ("ytd", "ytd"), ("ytd_ly", "ytd_ly")]
NO_NOTE = {"", ".", "-", "無", "無。", "不適用", "NA", "N/A"}


def num(s):
    return int(float(s)) if s else None


def load(root):
    out = {}
    for p in sorted((root / "month").glob("*.csv.gz")):
        ym = p.name[:6]
        with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                o = out.get(r["co"])
                if o is None:
                    o = out[r["co"]] = {"code": r["co"], "m": [], **{k: [] for k, _ in COLS}, "was": {}, "note": {}, "seen": {}}
                o["m"].append(ym)
                for k, c in COLS:
                    o[k].append(num(r[c]))
                if r["rev0"] and num(r["rev0"]) != o["rev"][-1]:
                    o["was"][ym] = num(r["rev0"])
                if r["note"].strip() not in NO_NOTE:
                    o["note"][ym] = r["note"].strip()
    with open(root / "seen.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["what"] == "new" and r["co"] in out:
                out[r["co"]]["seen"][r["ym"]] = r["time"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("out")
    a = ap.parse_args()

    data = load(Path(a.root) / "data" / "rev")
    if len(data) < 2000:
        raise SystemExit(f"只讀到 {len(data)} 家公司，資料不對，不更新")
    last = max(o["m"][-1] for o in data.values())
    print(f"{len(data)} 家公司，最新 {last}（{sum(o['m'][-1] == last for o in data.values())} 家已公布）", flush=True)

    n = sum(save(Path(a.out) / "rev" / f"{co}.json", {k: v for k, v in o.items() if v or k not in ("was", "note", "seen")})
            for co, o in data.items())
    print(f"完成：{n} 個檔有變")


if __name__ == "__main__":
    main()
