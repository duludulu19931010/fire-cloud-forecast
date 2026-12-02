# fire-cloud-forecast

每小時自動更新「未來 24 小時」的 **日落火燒雲 / 日出朝燒 / 雲海 / 琉璃光** 機率與時間點(91 個景點),
並以「事件有沒有真的發生」自動回測、自我校正。全部純標準庫,零依賴。網頁:`https://<user>.github.io/<repo>/`

## 運作方式
```
每小時 :17(備援 :47,資料不到 40 分鐘新就略過)
 取資料  Open-Meteo(三模式 + 空品 + 集合預報)、Meteoblue(選填)、氣象署測站(選填)、Himawari-9 衛星(nowcast)
 評分    光路幾何 → 0-100 分 → 校準後機率(冠軍模型由 walk-forward 自動挑選)
 真值    剛結束的事件:人工回報 > 測站(雲海/琉璃光)> 衛星紅光雲偵測(火燒雲)
 學習    偏差/來源權重/nowcast 權重/偵測器閾值/告警門檻/漂移監控 → REPORT.md
 發布    把 data/ 做成單一 orphan commit 強制推上 data 分支 → 請求 Pages 建置
```
main:程式、設定、測試、`labels.csv`。data:`index.html` `next24h.json` `meta.json` `status.json` `charts/` `history/` `truth/` `obs/` `model/` `REPORT.md`。

## 設定(一次)
1. Settings → Actions → General → Workflow permissions:**Read and write**。
2. Settings → Pages → Source:**Deploy from a branch**,Branch **data**、**/ (root)**。
3. Secrets(皆選填):`CWA_API_KEY`(雲海/琉璃光的測站觀測與真值)、`METEOBLUE_API_KEY`、`OPEN_METEO_API_KEY`(僅商用/被限流時)。
4. Actions → `hourly-forecast` → Run workflow,看 log 與網頁頁尾的「資料來源狀態」。

## 景點清單
唯一來源是 `config/spots.csv`(欄位同 Excel:天氣景觀、區域、區域排名、攝影地點、緯度、經度)。同一地點出現在多個類別會自動合併(相距 <0.5 km);
海拔由 Open-Meteo 的 90 m DEM 自動取得;雲海/琉璃光站點自動配低地參考點與燈火先驗。新增/修改地點:改 CSV 即可(`sites.json` 的 `site_overrides` 可逐站覆寫 `elev`/`light`/`base`)。

## 日常操作
- **回報有沒有燒**:Issues →「觀測回報」,地點填名稱或別名(找不到會回覆相近名稱)。寫入 `labels.csv`,這是機率校準最重要的資料。
- **冷啟動回補**:Actions → `tools` → task=`backfill`。有時間預算(預設 40 分鐘),用完會乾淨結束,再跑一次會接著做;不會卡住每小時更新。
- **驗證衛星**:Actions → `tools` → task=`sat-probe`(填 UTC 時間),下載 artifact 的 `probe.png`。

## 已知限制
**已處理/緩解**:Meteoblue 429(節流 + Retry-After + 連續被擋就停手,逐輪補齊);Open-Meteo 額度(快取 4h、每日預算 8,500、遠處取樣點用 0.5° 格、集合預報限 2 個事件);
每小時更新(雙班次 + `--skip-if-fresh`、各 workflow 獨立 concurrency、時間預算、網頁過期警示);儲存庫膨脹(orphan 發布、只畫前 12 張圖、輸出瘦身、舊月份檔自動清除);
來源是否正常(`status.json` + 頁尾);測站配對不到(門檻隨海拔縮放,覆蓋率寫進 status);衛星雲頂高度改用事件當時的溫度。
**無法根治(請知悉)**:全球模式約 25 km,分不出同一區哪個機位會燒;衛星紅光雲是代理指標,閾值是先驗,靠人工回報校準;
雲海/琉璃光沒有測站配對的站點沒有自動真值(沒有 DEM 就無法可靠地用衛星分辨冷山坡與低雲,所以刻意不做);集合預報只對火燒雲;
Meteoblue 免費版只有 3 小時解析度;GitHub 排程可能延遲(頁面會顯示資料有多舊);Open-Meteo 免費版限非商用;人工回報累積前,機率是物理先驗。

## 開發
`PYTHONPATH=src python -m unittest discover -s tests -v`(52 項,不連網)。
