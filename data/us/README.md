# 美股資料

網站「美股」分頁用到的資料都在這個資料夾。只當觀察，水位模型不讀。

| 檔案 | 內容 | 誰更新 |
|---|---|---|
| `latest.json` | 指數、類股 ETF、類股成分股的近 60 天開高低收；公債 2／5／10／20／30 年殖利率 | `us.yml` 每天早上 |
| `heatmap.json` | 熱力圖：標普 500 全部成分股的產業、市值權重、近 60 天收盤 | `us.yml` 每天早上 |
| `k/<代號>.json` | 歷史日 K（2014 年起，指數代號的 `^` 換成 `_`）：指數、ETF、類股成分股、標普 500，共約 605 檔 | `us.yml`，大約一個月併一次；新加的個股、遇到分割的個股當天重抓 |
| `k_new.json` | 每檔最近 5～25 天的日 K，接在歷史檔後面 | `us.yml` 每天早上 |
| `groups.json` | 類股頁的產業、題材成分股、科技／非科技、個股中文名稱 | Max 在網站上改（存檔後自動重抓） |
| `about.json` | 每間公司的一句業務簡介（2026/12/24 寫的，587 間） | Claude 每週六早上檢查，新加的公司（類股成分股、標普 500）缺簡介或中文名稱就補上 |
| `calendar.json` | 財經行事曆日期（美東日期和時間） | 每年 12 月手動補下一年 |

- 程式：`engine/us.py`、`engine/us_heatmap.py`、`engine/us_k.py`、`engine/us_common.py`。
- 日 K 的欄位：t＝1970/1/1 起算的天數，o、h、l、c＝開高低收（股票分割已還原，配息沒有還原），v＝成交量（千股；費半、VIX 沒有量）。分兩個檔是因為每天重寫 600 個歷史檔，檔案庫一天會多好幾 MB。
- 熱力圖和 `groups.json` 沒有關係，改類股成分股不會動到熱力圖。
- `data/public/sox.csv`、`nasdaq.csv`、`us10y.csv` 也是美國的資料，但那是水位模型（v9）和 `daily.yml` 固定讀寫的檔案，所以留在原位。
- 行事曆來源：FOMC `federalreserve.gov/monetarypolicy/fomccalendars.htm`；CPI、非農、PPI `bls.gov/schedule`；GDP、PCE `bea.gov/news/schedule`；零售銷售 `census.gov/retail/release_schedule.html`；休市 `nyse.com/trade/hours-calendars`。
