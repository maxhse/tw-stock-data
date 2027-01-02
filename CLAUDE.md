# tw-stock-data：公開資料抓取

**一律用繁體中文回覆。** 這個 repo 是 Max 台股觀盤平台的資料層；整體說明在私人 repo `maxhse/tw-terminal` 的 `CLAUDE.md` 和 `docs/data-pipeline.md`。

## 職責
- **只負責排程抓公開資料**（證交所、櫃買、期交所、集保）並存進 `data/`。
- **不放模型、選股策略，不放券商（凱基、永豐）或 TEJ 資料**。這個 repo 是公開的。
- 2026-12-25 起（Max）：產業指數、處置股預測的「整理給網站讀」也在這裡做（公開 repo 的 Actions 不計分鐘數）。程式在 `publish/`，結果放 **`site` 分支**，不放 `main`；各檔說明在那個分支的 README.md。
- 其他計算（水位、選股、財報頁的檔）和網站都在 tw-terminal；資料更新後用 repository_dispatch 通知它。

## 排程
- `daily.yml`：由 cron-job.org 觸發（平日 14:30、15:30、17:30、18:30、21:30、22:30；2026-12-17 起）。**改之前先問 Max**，很多功能共用它。
- `short.yml`：接在 daily 完成後執行（workflow_run），抓停券、融券借券餘額、券差；21 點後會等到當天資料公布（最多 50 分鐘）。
- `backfill.yml` 每 6 小時（有 concurrency group）；`tdcc.yml` 週五 21:47、週六 09:17（台北）；`tx_hist.yml` 只能手動執行（台指期日線回補）。
- `fin.yml` 每天自動檢查（內建排程台北 02:45、04:15，實際會晚幾小時；沒跑到就由平日 14:30 的 daily 完成後補）：財報三表，觀測站整批檔有變的季度才重抓。說明在 `data/fin/README.md`。
- `rev.yml` 月營收：每次 daily 完成後看一次（每月 16 日以後一天只看 14:30 那次），清晨再看一次並輪流檢查舊月份。說明在 `data/rev/README.md`。
- `stockdiv.yml` 配股公告監控：每次 `info.yml`（重大訊息）跑完就整理一次 → `data/dividend/stock_live.json`，不連觀測站、不發通知，網站直接讀。說明在 `data/dividend/README.md`。
- `us.yml`：美股分頁的所有資料 → `data/us/`（各檔說明在 `data/us/README.md`；網站直接讀 raw.githubusercontent.com，水位不讀、不發通知）。cron-job.org 週二到週六台北 07:30，內建排程只當備援；Max 在網站改類股成分股（`data/us/groups.json`）時也會觸發。
- `info.yml` 公司資訊（重大訊息、法說會、股東會、除權息、內部人轉讓、董監持股質押、庫藏股、可轉債、新上市櫃、裁罰、經營權異動）→ `data/info/`（說明在那裡的 README.md）：每次 daily 完成後，加上內建排程台北 08:10、10:10、12:10、22:10（會晚）；重大訊息另外每小時 5 分更新一次，由 tw-terminal 的 Worker 發 `info-news` 觸發；網站「資訊」分頁直接讀，不發通知。
- 美股收盤價一律用 `engine/us_common.py` 的 `last_closed()` 濾掉還沒收盤的那根（daily 22:30 執行時美股剛開盤）。
- `news.yml` 每日新聞：Claude 雲端排程（每天台北 06:43）把摘要寫到 **`news-inbox` 分支（不要刪、不要併進 `main`）**，檢查後放 `data/news/`，網站「資訊 › 每日新聞」直接讀，不發通知。規則和格式在 `data/news/README.md`。`news-candidates.yml` 每天 06:05 由 tw-terminal 的 Worker 觸發，先抓五家媒體的標題當線索。
- `ssf.yml` 個股期貨近月、次月日資料 → `data/ssf/`（說明在那裡的 README.md）：每次 daily 完成後從期交所網站抓，15:30 那次就有當天資料（和台指期日線同一個下載頁）；`us.yml` 之後再看一次有沒有更正。漏掉的日子自動補，網站失敗時用 OpenAPI，再不行用 FinMind。不發通知。
- `finmind.yml` 期貨、選擇權三大法人與日行情、每 5 秒委託成交等 → **`finmind-data` 分支（不要刪、不要併進 `main`）**，說明在 `docs/finmind.md`：21:30、22:30 的 daily 完成後更新。只能放政府開放資料，其餘 FinMind 資料在 tw-terminal（同一支程式 `--set private`，改 `engine/finmind.py` 要兩邊都想到）。不發通知，水位、選股不讀。
- `valuation.yml` 個股本益比、殖利率、淨值比、當沖量與金額 → `data/valuation/`（2020 起，格式在 `engine/valuation.py` 開頭）：每次 daily 完成後補當天公布的部分；手動執行＝補歷史。不發通知，水位、選股不讀。
- `site.yml` 產業指數、處置股預測：每次 daily 完成後；Max 在網站存產業標籤（`data/industry/tags.json`，正本就在這裡）或按「重新計算」時也會跑產業指數。
- `site-chips.yml` 期權籌碼（`publish/options.py` → `site` 分支 `opt/`）、個股本益比和當沖比率（`publish/valuation.py` → `val/`），給網站籌碼頁、財報頁讀：接在 `finmind`、`valuation` 後面，不發通知。
- GitHub 內建排程不準時，不要依賴。
- 通知事件：`tw-stock-data-updated`（水位）、`tw-stock-data-kline`（K 線、選股）、`tw-stock-data-short`（選股頁的觀察資料）、`tw-stock-data-fin`（財報、月營收；月營收附 `what: rev`）。通知會附內容：`kline` 附 `what`（ohlcv／insti／margin／tx）、`short` 附 `what`（events／credit／late）。`daily.yml` 還會發 `tw-stock-data-attention`，2026-12-25 起已經沒有人收。訂閱者在 repo variable `SUBSCRIBERS`，secret `NOTIFY_TOKEN`。

## 注意
- 證交所偶爾會擋 GitHub Actions（例：12/1 14:03–17:03），程式要能重試、缺資料時不要產生錯的檔。
- 期交所抓不到或漏一天時，台指期、P/C、外資未平倉、個股期用 FinMind 補（`engine/taifex_backup.py`，README「期交所抓不到時的備援」），恢復後自動換回官方數字。**券商 API 的資料不能拿來補**（永豐期貨 API 同意書禁止散布）；FinMind 也只有政府開放資料的部分可以放。
- **存了檔不代表數字已經定案**：14:30 時櫃買每日彙總還沒公布，證交所法人晚上會更正。新增來源時要想清楚什麼時候重抓（2026-11-20～12-30 上櫃漲跌家數整段漏掉，就是存檔後不再補）。現在 `market.py` 會補缺的上櫃欄位、`insti.py` 會核對更正。`data/ohlcv` 的上市成交量用官方全日量（Max 2026-12-31）：14:30 先存一般交易的量，17 點後每次和隔天再核對（`ohlcv.py` 的 `recheck`）。
- 新增資料檔時，確認用 sparse checkout 的 workflow（這裡的 `site.yml`、tw-terminal 的 `kline-daily.yml`、`screen.yml`）有把新路徑加進去。
- push 前先 `git pull --rebase`。
- 研究分支 `research/short-cover-history`（2026-12-14 建立）先保留，**待 Max 決定是否刪除**。
