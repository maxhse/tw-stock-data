"""上市櫃公司官方產業別（目前的分類）。產業指數、族群分類用。

來源：證交所 OpenAPI t187ap03_L（上市公司基本資料）、櫃買 OpenAPI mopsfin_t187ap03_O（上櫃公司基本資料）。
兩邊產業代碼相同（24＝半導體業…），對照表見 NAMES。只有公司（普通股），不含 ETF、特別股。

輸出：data/industry/official.csv（每次整份覆寫；分類若有異動看 git 歷史）
  代號,名稱,市場,產業代碼,產業

注意：這是「現在」的分類。已下市公司不在裡面；公司改產業別時，歷史也只看得到現在的類別。

用法：python engine/industry.py
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import market as MK  # noqa: E402

OUT = MK.ROOT / "data" / "industry" / "official.csv"

NAMES = {
    "01": "水泥工業", "02": "食品工業", "03": "塑膠工業", "04": "紡織纖維", "05": "電機機械",
    "06": "電器電纜", "08": "玻璃陶瓷", "09": "造紙工業", "10": "鋼鐵工業", "11": "橡膠工業",
    "12": "汽車工業", "14": "建材營造", "15": "航運業", "16": "觀光餐旅", "17": "金融保險",
    "18": "貿易百貨", "20": "其他", "21": "化學工業", "22": "生技醫療", "23": "油電燃氣",
    "24": "半導體業", "25": "電腦及週邊設備業", "26": "光電業", "27": "通信網路業",
    "28": "電子零組件業", "29": "電子通路業", "30": "資訊服務業", "31": "其他電子業",
    "32": "文化創意業", "33": "農業科技業", "34": "電子商務", "35": "綠能環保", "36": "數位雲端",
    "37": "運動休閒", "38": "居家生活", "80": "管理股票", "91": "存託憑證",
}


def main():
    rows = []
    for x in MK.jget("twse", "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"):
        rows.append([x["公司代號"].strip(), x["公司簡稱"].strip(), "上市", x["產業別"].strip()])
    for x in MK.jget("tpex", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"):
        rows.append([x["SecuritiesCompanyCode"].strip(), x["CompanyAbbreviation"].strip(), "上櫃",
                     x["SecuritiesIndustryCode"].strip()])
    if len(rows) < 1500:
        raise SystemExit(f"只抓到 {len(rows)} 家，疑似來源異常，不覆寫")
    unknown = sorted({r[3] for r in rows if r[3] not in NAMES})
    if unknown:
        print("未知產業代碼（請補 NAMES）：", unknown)
    rows = sorted(r + [NAMES.get(r[3], r[3])] for r in rows)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["代號", "名稱", "市場", "產業代碼", "產業"])
        w.writerows(rows)
    print(f"官方產業別：{len(rows)} 家 → {OUT.relative_to(MK.ROOT)}")


if __name__ == "__main__":
    main()
