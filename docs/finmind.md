# finmind-data 分支：期貨、選擇權籌碼與行情等（FinMind 整理）

- 程式 `engine/finmind.py`、排程 `finmind.yml`，都在 `main`。資料放 **`finmind-data` 分支（不要刪、不要併進 `main`）**：約 140 MB，放 `main` 會拖慢其他排程。
- 每個交易日 21:30 的 daily 完成後更新，22:30 那次再補一次。每次往回重抓 12 天，漏跑或來源更正都會自動補。
- 欄位沿用 FinMind 的名稱。CSV 依日期由舊到新。欄位是固定的：來源多給新欄位時不存（2027-01-01 起期貨、選擇權多了收盤買賣價 `best_bid`、`best_ask`），少了欄位就算失敗。
- **只放政府開放資料**。FinMind 條款不准再散布它的原始資料，所以其餘的（期貨商成交量、匯率、美債、利率、油金、分點和下市清單等）放私人 repo tw-terminal 的同名分支，同一支程式用 `--set private` 更新。

## 讀法
`https://raw.githubusercontent.com/maxhse/tw-stock-data/finmind-data/fut_inst/TX.csv`，或 `git fetch --depth 1 origin finmind-data && git worktree add _fm FETCH_HEAD`。

## 內容
| 檔案 | 內容 | 起點 | 注意 |
|---|---|---|---|
| `fut_inst/<商品>.csv` | 期貨三大法人：外資、投信、自營商的多空成交和未平倉（口、千元）。22 種指數期貨，加上股票期貨（STF）、ETF 期貨（ETF）合計 | TX 2010-11 | 水位用的外資台指期未平倉照舊讀 `main` 的 `data/daily/` |
| `opt_inst/<商品>.csv` | 選擇權三大法人，買權、賣權分開：台指（TXO）、電子（TEO）、金融（TFO） | 2010-11 | |
| `fut_daily/<商品>/<年>.csv` | 指數、商品、匯率期貨日行情，每個到期月、日盤（position）和夜盤（after_market）分開 | 2014 | 沒成交也沒未平倉的合約不存；沒成交時價格是 0 |
| `txo/<年>/<日期>.parquet` | 臺指選擇權每個履約價的日行情，含週選 | 2020 | 同上 |
| `orderbook/<年>/<日期>.parquet` | 上市每 5 秒累計的委買、委賣、成交（筆數、張數、金額） | 2020 | 都是當天累計，要看變化先相減 |
| `total_return/TPEx.csv`、`TAIEX.csv` | 櫃買、加權報酬指數（含息） | 櫃買 2006、加權 2003 | |
| `margin_total/TWSE.csv`、`TPEx.csv` | 大盤融資、融券的買進、賣出、償還、餘額 | 2001、2003 | |

`no_data.csv`：每日檔裡來源真的沒有的日子，試過 3 次就不再試。

## 授權
都依「政府資料開放授權條款－第1版」使用，提供機關是金融監督管理委員會證券期貨局（期交所、證交所、櫃買中心），由 [FinMind](https://finmindtrade.com/) 整理：

| 檔案 | 資料集 |
|---|---|
| `fut_daily` | [期貨每日交易行情](https://data.gov.tw/dataset/11319) |
| `txo` | [選擇權每日交易行情](https://data.gov.tw/dataset/11320) |
| `fut_inst` | [期貨市場三大法人－區分各期貨契約](https://data.gov.tw/dataset/11596) |
| `opt_inst` | [期貨市場三大法人－選擇權買賣權分計](https://data.gov.tw/dataset/11600) |
| `orderbook` | [每5秒委託成交統計](https://data.gov.tw/dataset/11671) |
| `total_return` | [發行量加權股價報酬指數](https://data.gov.tw/dataset/11871)、[櫃買指數與報酬指數之收市指數](https://data.gov.tw/dataset/20219) |
| `margin_total` | [融資融券餘額](https://data.gov.tw/dataset/11680)、[上櫃股票融資融券餘額](https://data.gov.tw/dataset/11387) |

此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。政府資料開放授權條款：https://data.gov.tw/license
