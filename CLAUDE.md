# tw-stock-data：公開資料抓取

**一律用繁體中文回覆。** 這個 repo 是 Max 台股觀盤平台的資料層；整體說明在私人 repo `maxhse/tw-terminal` 的 `CLAUDE.md` 和 `docs/data-pipeline.md`。

## 職責
- **只負責排程抓公開資料**（證交所、櫃買、期交所、集保）並存進 `data/`。
- **不放模型、不做計算結果、不放券商（凱基、永豐）或 TEJ 資料**。這個 repo 是公開的。
- 計算和網站都在 tw-terminal；資料更新後用 repository_dispatch 通知它。

## 排程
- `daily.yml`：由 cron-job.org 觸發（平日 14:30、15:30、17:30、18:30、21:30、22:30；2026-12-17 起）。**改之前先問 Max**，很多功能共用它。
- `short.yml`：接在 daily 完成後執行（workflow_run），抓停券、融券借券餘額、券差；21 點後會等到當天資料公布（最多 50 分鐘）。
- `backfill.yml` 每 6 小時（有 concurrency group）；`tdcc.yml` 週五 21:47、週六 09:17（台北）；`tx_hist.yml` 只能手動執行（台指期日線回補）。
- `fin.yml` 每天自動檢查（內建排程台北 02:45、04:15，實際會晚幾小時；沒跑到就由平日 14:30 的 daily 完成後補）：財報三表，觀測站整批檔有變的季度才重抓。說明在 `data/fin/README.md`。
- `us.yml`：美股指數、類股、台股相關個股收盤 → `data/us/latest.json`（網站大盤頁「美股」直接讀 raw.githubusercontent.com；水位不讀、不發通知）。cron-job.org 週二到週六台北 06:30，內建排程只當備援。
- `us.yml`：美股指數、類股 ETF、主要個股的開高低收（近 60 天）和公債殖利率 → `data/us/latest.json`（網站「美股」分頁直接讀 raw.githubusercontent.com；水位不讀、不發通知）。個股清單在 `engine/us.py` 最上面。cron-job.org 週二到週六台北 07:30，內建排程只當備援。
- `us.yml`：美股指數、類股 ETF、主要個股（16 個產業、29 個題材）的開高低收（近 60 天）和公債殖利率 → `data/us/latest.json`（網站「美股」分頁直接讀 raw.githubusercontent.com；水位不讀、不發通知）。產業、題材的個股清單在 `engine/us.py` 最上面。cron-job.org 週二到週六台北 07:30，內建排程只當備援。
- 美股收盤價一律用 `engine/us_common.py` 的 `last_closed()` 濾掉還沒收盤的那根（daily 22:30 執行時美股剛開盤）。
- GitHub 內建排程不準時，不要依賴。
- 通知事件：`tw-stock-data-updated`（水位）、`tw-stock-data-kline`（K 線、產業、選股）、`tw-stock-data-attention`（處置）、`tw-stock-data-short`（選股頁的觀察資料）。訂閱者在 repo variable `SUBSCRIBERS`，secret `NOTIFY_TOKEN`。

## 注意
- 證交所偶爾會擋 GitHub Actions（例：12/1 14:03–17:03），程式要能重試、缺資料時不要產生錯的檔。
- 新增資料檔時，確認 tw-terminal 那邊用 sparse checkout 的 workflow（例如 `industry.yml`）有把新路徑加進去。
- push 前先 `git pull --rebase`。
- 研究分支 `research/short-cover-history`（2026-12-14 建立）先保留，**待 Max 決定是否刪除**。
