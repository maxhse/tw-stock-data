# 停券研究的補充公開資料

Python 標準庫即可解壓每份檔案，例如 `json.loads(lzma.decompress(path.read_bytes()))`。每份來源都保留查詢網址或來源參數。資料截至 2026 年 12 月，固定區間研究，不影響每日排程。

- capital 含上市與上櫃公司基本資料快照（2026-12-13）、2019Q3 至 2026Q3 公開資訊觀測站合併資產負債表彙總的股本（原表仟元轉元）與面額變更紀錄。季報不是逐日實收資本額，未提供股本的業別不推算。上市變更檔提供恢復買賣日與參考價。另見 capital/twse-par-details.json 與 capital/tpex-par-details.json，列示自 2019-09-09 起變更前後面額（上市 10 筆、上櫃 14 筆），並不涵蓋所有未曾變更面額的歷史公司。
- observations 取自 maxhse/data_update 的上市公告歷史，依代號、回補日、原因保留最早可見快照。時間取產出及提交時間較晚者，不等於完整原始公告日期。
- fees 為 2020 年起的 BFIF8U 與 intraday/fee 月報，依月保存全部券差借券明細，股數單位為股、費率單位為百分點。同一日同一代號可有多筆。空白費率保留 null，無交易占位列記入 no_records。券差不可當成次日必然買回股數。
- flows 為兩市場信用額度總量管制餘額表，按月封裝。日別 rows 以代號索引，順序依 columns；前六項為融券前餘、賣出、買進、現券、當日餘額、限額；後六項為借券賣出前餘、賣出、還券、調整、餘額、限額。單位股，與 margin 的張不同。末欄為融券當日餘額除以報表列示限額乘 100，上市分母為次一營業日限額，無有效分母則為 null。此計算值不代表資料商原始使用率。
- 從 repo 根目錄執行 engine/cover_capital.py 與 engine/cover_observations.py <data_update 完整本機路徑> 2026-12-14，另以 engine/cover_par.py 取得上市變更明細。再執行 engine/short_flows.py fees 與 engine/short_flows.py flows，最後執行 engine/pack_cover.py <最後完整信用報表交易日>。下載腳本會保留本機逐日快取，對外提交 public 子目錄。不要把尚未公布的空表視為零。
