# site 分支：整理給網站直接讀的檔

這裡的檔全部是程式從 `main` 的公開資料算出來的，**不要手動改**，刪掉也能重做。原始資料和程式在 `main`（`data/`、`publish/`）。
網站直接讀 `https://raw.githubusercontent.com/maxhse/tw-stock-data/site/<檔名>`（GitHub 會暫存約 5 分鐘）。

放在獨立分支而不是 `main` 的資料夾：檔案約 300 MB，放 `main` 會讓每個流程下載變慢。

| 檔案 | 內容 | 程式 | 誰更新 |
|---|---|---|---|
| `fin/<代號>.json`、`fin/index.json` | 財報常用科目、公司清單（單位千元） | `publish/fin.py` | `fin.yml`，有新財報或更正時 |
| `fin_all/<代號>.json` | 財報全部科目 | `publish/fin.py` | 同上 |
| `rev/<代號>.json` | 月營收（單位千元） | `publish/rev.py` | `rev.yml`，有新公布時 |
| `ind/<標籤 id>.json` | 產業指數日 K（週 K、月 K 由網頁合併） | `publish/industry.py` | `site.yml`，daily 完成後；標籤存檔後 |
| `ind/summary.json`、`ind/members.json` | 各產業漲跌幅、成分股權重 | `publish/industry.py` | 同上 |
| `opt/inst.json` | 期貨、選擇權三大法人未平倉，2020 起（口數；選擇權金額單位百萬元） | `publish/options.py` | `site-chips.yml`，`finmind.yml` 完成後 |
| `opt/oi.json` | 台指選擇權每個履約價的未平倉，最近 21 個交易日 | `publish/options.py` | 同上 |
| `val/h/<代號>.json` | 個股本益比、殖利率、淨值比、當沖比率，2020 起到上個月底 | `publish/valuation.py` | `site-chips.yml`，`valuation.yml` 完成後 |
| `val/new.json` | 同上，這個月的每一天、全部個股 | `publish/valuation.py` | 同上 |
| `attention.json` | 處置股預測 | `publish/attention/build.py` | `site.yml`，daily 完成後 |
| `attention_history.csv` | 每天的處置預測紀錄，之後對答案用 | `publish/attention/build.py` | 同上 |

- 存成沒壓縮的 JSON：每天只多幾個數字，git 只會記差異；壓縮過的檔每次都等於整個重存，repo 會長得很快。
- 內容沒變就不提交；`updated`、`generated` 是內容最後一次變動的時間。
- 產業指數和處置預測是照公開規則自己算的，僅供參考。
