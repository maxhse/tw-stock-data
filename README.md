# tw-stock-data（公開）

Max 的台股公開資料庫：只放從證交所、櫃買中心、期交所、集保等公開來源抓的資料與抓取程式。
**不放模型、策略，也不放券商（凱基、永豐）資料**；那些在私人 repo `tw-terminal`。

GitHub Actions 在公開 repo 不計分鐘，所以抓資料的排程都放在這裡。

## 內容（2026-12-01 由 market-regime 搬來，程式未改動）

| 資料夾 | 內容 | 程式 | 排程 |
| --- | --- | --- | --- |
| `data/market/day/<年>/<日期>.json.gz` | 個股收盤、漲跌家數、漲跌停、報酬指數（2014 起，每天一檔、只增不改） | `engine/market.py` | daily / backfill |
| `data/market/margin/` | 個股融資餘額（大盤融資維持率用） | `engine/margin.py` | daily / backfill |
| `data/market/*.csv` | 櫃買指數、成交金額、除權息、P/C ratio、籌碼歷史、台指期 | `engine/market.py`、`engine/chip_hist.py`、`engine/tx_hist.py` | daily / backfill |
| `data/ohlcv/<年>/<日期>.json.gz` | 個股日 K：開、高、低、收、成交股數、成交金額、筆數（2014 起、含已下市；`names.json` 代號→名稱）。成交量：上市＝官方全日量（含零股、盤後定價、鉅額；下午先是一般交易，17 點後核對成全日量），上櫃＝一般交易（官方表格就是這樣）。K 線用，水位模型不讀 | `engine/ohlcv.py` | daily / backfill |
| `data/ohlcv/block.csv`、`block_hist.csv` | 上市單一證券鉅額交易，每天每檔合計（股、元）：用來標出盤後鉅額造成的假爆量。前者每天更新，後者回補 2020 起 | `engine/ohlcv.py` | daily / backfill |
| `data/ohlcv/ref.csv` | 減資、變更面額、ETF 分割的恢復買賣參考價（2014 起）：那天的漲跌幅要用它算，不能用前一天收盤 | `engine/refprice.py` | daily（15 點前那次） |
| `data/insti/<年>/<日期>.json.gz` | 個股三大法人買賣超股數：外資（含外資自營商）、投信、自營商、合計。上市 2014 起、上櫃 2014-12-01 起（櫃買查詢更早無資料）。K 線副圖用，水位模型不讀。證交所晚上會更正，所以 21 點後重抓當天、隔天 14:30 再核對前 2 個交易日 | `engine/insti.py` | daily / backfill |
| `data/mcap/<年>/<日期>.json.gz` | 個股發行股數、外資及陸資持股數、市值（＝發行股數×當日收盤，無成交用最近收盤；單位股、股、元）。上市來源證交所 MI_QFIIS、上櫃來源櫃買僑外資持股表（不含上櫃 ETF）。2014 起。產業指數加權、外資持股比率用 | `engine/mcap.py` | daily / backfill |
| `data/market/tpex_ohlc.csv` | 櫃買指數日 K（開、高、低、收、成交金額元）。櫃買 indexInfo/inx、afterTrading/tradingIndex，2014 起（加權指數日 K 在 `data/public/twii.csv`） | `engine/index_ohlc.py` | daily |
| `data/market/exdiv.csv` | 除權息明細：每股現金股利、無償配股、現增（認購股數、價格），與「不含息參考價」ref_px（只調整股數變動、不扣現金股利，算法同加權指數）。上市 TWT49U＋TWT49UDetail、上櫃 exDailyQ。2014 起 | `engine/exdiv.py` | daily / backfill |
| `data/industry/official.csv` | 上市櫃公司官方產業別（目前分類；代號、名稱、市場、產業代碼、產業）。來源證交所／櫃買 OpenAPI 公司基本資料 | `engine/industry.py` | daily |
| `data/attention/` | 注意股公告（款次、原文）、處置股公告（起訖、天數、第幾次），2014 起；休市日曆；每日個股當沖量、本益比、淨值比、融資融券餘額與限額（2026-08 起）。處置股預測用，水位模型不讀 | `engine/attention.py` | daily |
| `data/valuation/<年>/<日期>.json.gz` | 個股本益比、殖利率、股價淨值比、當沖股數與買賣金額，上市＋上櫃，2020 起。來源證交所 BWIBBU_d、TWTB4U、櫃買 peQryDate、intraday/stat。回測用，水位模型不讀 | `engine/valuation.py` | valuation（接在 daily 後） |
| `data/industry/tags.json` | 自訂產業標籤（產業鏈、題材）和成分股的正本，Max 在網站「產業」頁編輯，存檔後自動重算指數 | 網站 | 手動編輯 |
| `data/rev/` | 月營收：上市、上櫃、興櫃、公開發行全部公司，2013-01 起，每月一檔；`seen.csv` 記公布與更正時間（2026-12 起）。單位千元。說明在 `data/rev/README.md` | `engine/rev.py` | rev（接在 daily 後，另加清晨一次） |
| `data/short/` | 停券預告（融券最後回補日）、每日融券與借券賣出餘額（股）、現股當沖券差，上市＋上櫃，2026-11 起。水位模型不讀 | `engine/short_watch.py` | short（接在 daily 後） |
| `data/market/tdcc/` | 集保股權分散（每週；2026-11-20 起全部股票、含 600 和 800 張以上，更早只有市值前 500 大） | `engine/tdcc.py` | tdcc |
| `data/public/` | 加權日線、匯率、費半、彙整後的市場表、融資維持率 | `engine/fetch_public.py`、`engine/market.py`、`engine/margin.py` | daily |
| `data/daily/` | 三大法人、融資、外資期貨（籌碼儀錶板） | `chip/update.py` | daily |
| `data/ssf/` | 個股期貨近月、次月日資料，2014 起（說明在 `data/ssf/README.md`） | `engine/ssf.py` | ssf |
| [`finmind-data` 分支](https://github.com/maxhse/tw-stock-data/tree/finmind-data) | 期貨 2014 起、選擇權 2020 起的每日行情，期權三大法人 2010 起，每 5 秒委託成交 2020 起，報酬指數，大盤融資融券（說明在 `docs/finmind.md`） | `engine/finmind.py` | finmind（接在 21:30、22:30 的 daily 後） |
| `docs/chip/data/` | 法人籌碼 `dashboard.json`、大戶 `tdcc.json`、大戶大增名單 `tdcc_up.json`（網站直接讀） | `chip/build.py`、`engine/tdcc_build.py`、`engine/tdcc_up.py` | daily / tdcc |
| `data/status.json` | 各資料來源最後成功時間 | `chip/update.py` | daily |

資料夾名稱沿用 market-regime 的 `engine/`、`chip/`，讓程式碼原封不動搬過來。

## 整理給網站讀的檔（`site` 分支）
產業指數、處置股預測（`site.yml`），期權籌碼、個股本益比和當沖比率（`site-chips.yml`）。程式在 `publish/`；各檔說明在 [`site` 分支的 README](https://github.com/maxhse/tw-stock-data/tree/site)。

## 期交所抓不到時的備援
程式 `engine/taifex_backup.py`。台指期日線、P/C ratio、外資台指期未平倉、個股期貨，期交所抓不到或漏掉某一天時，改用 FinMind（整理自期交所）補同一天的數字；期交所恢復後自動重抓，用官方數字蓋掉。

- 目前哪幾天是補的：`data/public/backup.json`（台指期、P/C）、`data/ssf/backup.json`（個股期）、`data/daily/<日期>.json` 的 `taifex_tx.source`（外資未平倉）。沒有列出來的都是官方數字。
- 資料還沒公布完整（沒有結算價或未平倉）時不會存。
- 個股期要一個商品問一次，FinMind 免金鑰有次數上限，可能分幾次才補齊；成交量大的先補。
- 備援只補上面這幾種。FinMind 的資料只有政府開放資料能放公開 repo，哪些可以、依據哪個授權，看 `docs/finmind.md`。

## 資料授權
期交所資料依「政府資料開放授權條款－第1版」使用，提供機關是金融監督管理委員會證券期貨局、臺灣期貨交易所：
[期貨每日交易行情](https://data.gov.tw/dataset/11319)、[選擇權每日交易行情](https://data.gov.tw/dataset/11320)、[臺指選擇權 Put/Call 比](https://data.gov.tw/dataset/11322)、[期貨市場三大法人－區分各期貨契約](https://data.gov.tw/dataset/11596)、[每日外幣參考匯率](https://data.gov.tw/dataset/11339)（2014～2027 年）。
此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。政府資料開放授權條款：https://data.gov.tw/license
備援由 [FinMind](https://finmindtrade.com/) 提供整理後的同一份資料。

## 讀取方式
公開 repo，任何程式都能直接讀，例如：
`https://raw.githubusercontent.com/maxhse/tw-stock-data/main/data/public/market.csv`

## 新資料通知
- daily 提交後，若 `data/public`、`data/daily`、`data/market` 有變，對 repo variable `SUBSCRIBERS` 發 repository_dispatch `tw-stock-data-updated`（secret `NOTIFY_TOKEN`）。訂閱者自己決定收到後做什麼。

## 排程
- 2026-12-01 起接手 market-regime 的資料排程（market-regime 的排程已停用）。
- 切換後：daily（平日 14:32–18:32 每 15 分鐘＋21:10）、backfill（每 6 小時）、tdcc（週五晚、週六早）。
- stale（`engine/stale.py`，2026-12-31）：每天檢查 33 種資料的最後日期（只抓到一部分也算沒到），有一種沒到最近的交易日就亮紅燈，GitHub 會寄信。平日接在 22:30 那輪更新後面，早上再用內建排程查一次。颱風等臨時休市會自動問證交所。要確認收得到信：手動執行並勾「故意亮紅燈」。新增每日更新的資料時，`DAILY` 要跟著加。
