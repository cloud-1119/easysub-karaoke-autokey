## 1. 準備基準與檢查工具

- [x] 1.1 為「ASS export unchanged」留基準：修改前用 auto_karaoke.py 的 `build_outputs` 對一份固定小型歌詞資料（含單字假名、`[世界](せ|かい)`、`[今日](きょう)`、英文音節、未對軸行）產生 `render('ass')`，並從 easysub.html 的 `buildSubtitleFile(p, 'ass')` 取得同一份資料的 .ass，存成 `tests/fixtures/cysub/` 下的基準檔。驗證：基準檔存在且非空。
- [x] 1.2 [after: 1.1] 新增 `tests/check_cysub_ssa.py`：讀入一個 .ssa 檔，檢查開頭 `FF FE`、UTF-16 LE 可解碼、全部 CRLF、檔頭各行（「SSA file encoding and header」）、`[V4+ Styles]` 與 Encoding 128、無 `_ruby`、無 `Dialogue:`/`Comment:`（「SSA styles and events section」）、每個 `;cySUBBlockStart` 後接 WARNING 與 `;cySUBBlockEnd`、格子數字遞增（「Per-syllable timing cells」），失敗時印出違反的規則並以非零碼結束。驗證：對 `ref cysub SSA format/約束.ssa` 執行時，只回報兩類違規：存在 `Dialogue:`（參考檔含 cySub 產生的特效事件），以及第 135 行格子 `[417|が][405| ]` 不遞增（cySub 自己寫的參考檔也會出現，格子遞增只是本工具的不變式）；編碼、檔頭、樣式、區塊結構都通過。對本工具產生的 .ssa 執行時，應該沒有任何違規。

## 2. 命令列工具 auto_karaoke.py

- [x] 2.1 實作「Configurable cySub effect path」的命令列部分（design：特效路徑設定）：`DEFAULTS['cysub_fx'] = '\build-in\k-upper\k-standard.php'`，`load_settings` 讀 `設定.ini` `[輸出]` 的 `cySub特效路徑`；在 `設定.ini` 加入此項與說明（相對於 cySub 安裝資料夾，.ssa 是給 cySub 編輯用、播放請用 .ass）。驗證：刪掉 ini 該行時 `load_settings()['cysub_fx']` 為預設值，改成 `build-in\karaoke\約束\約束.php` 時讀到該值。
- [x] 2.2 [after: 1.2, 2.1] 依「SSA 改為 cySub 專用格式，不保留標準 SSA v4」與「樣式與檔頭照 cySub 範例」改寫 `build_outputs` 內 `render('ssa')`：輸出 cySub 檔頭、`[V4+ Styles]`（沿用 ASS 樣式欄位、Encoding 128、不含 `_ruby`）、`[Events]` Format 行，以及依「區塊時間換算規則」「One cySub block per timed lyric line」「Per-syllable timing cells」「文字跳脫」產生的每句三行區塊；不輸出 `Dialogue:`/`Comment:`。驗證：1.1 的資料經 `render('ssa')` 後，spec 範例「`[50| ][70|白][100|い]`」與「`[10| ][20|あ][60|い]`」對應的區塊字串完全一致。
- [x] 2.3 [after: 2.2] 依「假名文字由音節重組」實作「Ruby text notation」：單漢字 `字(かな)`、連續單漢字合併 `[字字](か|な)`、多字音節用 `align_reading` 切分，切不開保持 `[字字](かな)`。驗證：音節 白(しろ) い 世(せ) 界(かい) の 產生 `白(しろ)い[世界](せ|かい)の`；`今日`/`きょう` 在切不開時產生 `[今日](きょう)`。
- [x] 2.4 [after: 2.3] 依「UTF-16 LE 編碼在各存檔路徑落實」把主流程寫 .ssa 改為 `utf-16-le` 寫入（含 BOM）。驗證：拖一首歌跑完後，對輸出資料夾的 .ssa 執行 `python tests/check_cysub_ssa.py <檔案>` 全部通過，且新的 `render('ass')` 與 1.1 基準完全相同。

## 3. 網頁工具 easysub.html 與本機引擎

- [x] 3.1 實作「Configurable cySub effect path」的網頁部分（design：特效路徑設定）：專案設定 `settings.cysubFx` 預設 `\build-in\k-upper\k-standard.php`，載入缺此值的舊專案時補預設；輸出面板選 SSA 時顯示可編輯的特效路徑欄、隱藏「保留原始卡拉OK行」勾選，SSA 按鈕與說明文字改為「SSA（cySub 編輯用）」並註明播放請用 .ass。驗證：在瀏覽器開啟 easysub.html，切到 SSA 看到輸入欄與預設值，修改後重新整理仍保留；載入舊專案 .json 時欄位顯示預設值。
- [x] 3.2 [after: 2.3, 3.1] 依「SSA 改為 cySub 專用格式，不保留標準 SSA v4」「樣式與檔頭照 cySub 範例」「區塊時間換算規則」「假名文字由音節重組」「文字跳脫」改寫 `buildSubtitleFile` 的 SSA 分支：用 `effectiveSyls` 取時間、`fx.lineLead`/`fx.lineTail` 換算區塊、`alignReading` 切熟語假名，`count` 回傳區塊數；ASS 分支不動。驗證：同 1.1 資料在網頁產生的區塊行與 2.3 的 Python 輸出逐行相同，網頁 .ass 與 1.1 基準相同。
- [x] 3.3 [after: 3.2] 依「UTF-16 LE 編碼在各存檔路徑落實」新增 `encodeSubtitleBytes(filename, text)`，讓 `directDownload` 與 Claude 內 zip 路徑對 .ssa 存 UTF-16 LE BOM 位元組；`easysub.pyw` 的 `/api/save` 對 .ssa 改以 `utf-16-le` 加 BOM 寫檔（.ass/.txt 維持 UTF-8 BOM）。驗證：分別經本機引擎（easysub.pyw）與一般瀏覽器下載各存一份 .ssa，兩份都通過 `python tests/check_cysub_ssa.py`。

## 4. 實際驗收

- [x] 4.1 [after: 2.4, 3.3, 5.2, 5.4] 用含熟字訓與英文的一首歌，把命令列與網頁輸出的 .ssa 分別丟進 cySub 1.4.0（`D:\桌面2\剪片\軟體\cySub140_withPHP`）與一個外部播放器：cySub 能開啟、不跳出 `Undefined offset` 等 PHP Notice、每個字元在編輯區塊各一格、時間與假名正確、套 `k-standard.php` 能產生特效；外部播放器看得到每一句字幕（「Subtitles visible without cySub effects」）。記錄 `[今日](きょう)` 這類未切分熟語與英文逐字母拆格在 cySub 的表現，若不接受則另開 change 處理。驗證：使用者手動確認並在本 change 記下結果。

## 5. 依 cySub 實測修正

- [x] 5.1 [after: 2.2, 3.2] 依「每個字元獨立一格」實作「Per-character timing cells」與「Ruby text matches cySub cell counting」：命令列 `build_outputs` 的 `cysub_block` 與網頁 `buildCysubFile` 把多字元音節拆成每字一格，時間依字數平均分配、尾端空白附在最後一格（補做 2.2 / 3.2 原本「每音節一格」的部分）。驗證：`python tests/check_cysub_cells.py` 對 `tests/fixtures/cysub/out.ssa` 與 Darma Grand Prix raw 專案的輸出都是 0 個不符；spec 範例 `[50| ][70|今][90|日]` 與 `[100| ][110|A][120|n][130|d ]` 成立；`node tests/web_export.js` 的區塊開頭行與 Python 逐行相同。
- [x] 5.2 [after: 5.1] 依「區塊內放入與 .ass 相同的字幕事件」實作「SSA styles and events section」與「One cySub block per timed lyric line」：每個區塊在 WARNING 與 `;cySUBBlockEnd` 之間放入這一句的 `Dialogue:`（與 .ass 相同的事件，邊界欄位 `0000`），樣式區加入 `_ruby` 樣式（補做 2.2 / 3.2 原本「不輸出 Dialogue、不含 _ruby」的部分）。驗證：`python tests/check_cysub_ssa.py` 對兩個出口的測試資料與 Darma 專案輸出都通過，且每個區塊都有 `Dialogue:`；`render('ass')` 仍與 1.1 基準完全相同。
- [x] 5.3 [after: 1.2] 更新檢查工具：`tests/check_cysub_ssa.py` 改為允許區塊內的 `Dialogue:`、禁止區塊外的 `Dialogue:`、要求至少一行 `Dialogue:` 且樣式都存在、允許 `_ruby` 樣式（補做 1.2 原本「無 _ruby、無 Dialogue」的檢查）；新增 `tests/check_cysub_cells.py` 依 `upper4.php` 計數規則比對格數。驗證：對 `ref cysub SSA format/約束.ssa` 只回報第 135 行格子不遞增；對本工具輸出全部通過。
- [x] 5.4 [after: 3.1] 依「特效路徑設定」讓「Configurable cySub effect path」的空值在兩邊都使用預設值：`load_settings` 忽略空的 `cySub特效路徑`，網頁輸出面板欄位清空時存成預設值。驗證：`設定.ini` 該行留空時 `load_settings()['cysub_fx']` 為 `\build-in\k-upper\k-standard.php`；在瀏覽器清空欄位後輸出的區塊使用預設路徑。
- [x] 5.5 [after: 5.2] 驗證「Untimed line skipped」的範例：用 `tests/web_export.js` 匯出三行、第二行 `start`/`end` 為 null 的專案。驗證：輸出剛好兩個 `;cySUBBlockStart:`，對應第一與第三行（補上 1.1 基準沒有涵蓋的未對軸行）。
- [x] 5.6 [after: 5.1, 5.2] 依「Per-character timing cells」與「Ruby text matches cySub cell counting」的修正版實作空白格：每個空白字元在格子裡各佔一格（`[n| ]`，時間同音節結束），假名段的空白也計一格；命令列 `cysub_block` 與網頁 `buildCysubFile` 都改，`tests/check_cysub_cells.py` 的計數同步。驗證：`tests/check_cysub_cells.py` 對參考檔 `約束.ssa`、`聖者の行進.ssa`、`inori owareba.ssa` 與本工具輸出的全部區塊 mismatch 為 0；`node tests/web_export.js` 與 Python 的區塊逐行相同；Darma 專案輸出（有空白的句子）mismatch 為 0。（這是 cySub 存檔時跳出 `Undefined offset` 的修正：空白未計格導致格數不足。）

## 變更紀錄（不是待辦）

- 1.2、2.2、3.2 已完成時的規則「.ssa 不含 `Dialogue:`、不含 `_ruby` 樣式、每個音節一格」已被 cySub 實測結果取代：每個字元一格由 5.1 補做，區塊內字幕事件與 `_ruby` 樣式由 5.2 補做，檢查工具由 5.3 補做。已完成項目的原文與檔案紀錄保留不變。
- 預設特效路徑依使用者指定改為 `\build-in\k-upper\k-standard.php`；設計中「網頁留空輸出空欄位」改為兩邊都用預設值，由 5.4 補做。
- 3.1、3.3、5.4、4.1 由使用者於本機手動確認（瀏覽器設定欄位、瀏覽器下載 .ssa 編碼、清空欄位後的預設路徑、cySub 與外部播放器實機）。使用者未提供逐項細節，結果以使用者確認為準。
- `tests/fixtures/cysub/web_out.ssa.txt` 是網頁匯出的文字比對檔（非 .ssa 實檔，不含 UTF-16 BOM），只用於 Python 與網頁逐行比對。
- 封存前補跑的檢查：ASS 與 1.1 基準逐字相同（命令列與網頁）、網頁與 Python 的 SSA 區塊逐行相同、未對軸行輸出兩個區塊、Darma 專案 .ssa 格式與格數檢查通過。
- review 未執行：此資料夾不是 git repo，無法取得變更範圍。使用者選擇略過 review 直接封存。
