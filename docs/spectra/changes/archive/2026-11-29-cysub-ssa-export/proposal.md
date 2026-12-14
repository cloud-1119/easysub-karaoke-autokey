## Why

目前匯出的 .ssa 是標準 SSA v4（UTF-8、`[V4 Styles]`、`Comment:`/`Dialogue:` 事件），丟進 cySub 1.4.0 無法讀取與修改。使用者在自動上歌詞後需要到 cySub 套特效、微調，因此 .ssa 必須改成 cySub 自己的檔案格式（參考 `ref cysub SSA format/` 內的六個範例檔）。實際在 cySub 測試後又發現兩件事：cySub 的特效腳本 `upper4.php` 要求每個字元各佔一格，否則跳出「Undefined offset」；區塊內沒有 `Dialogue:` 行時，cySub 與外部播放器都看不到字幕。

## What Changes

- **BREAKING**：.ssa 匯出改為 cySub 格式，不再是標準 SSA v4。
- 檔案編碼改為 UTF-16 LE 加 BOM、CRLF 換行；檔頭、`[V4+ Styles]`、事件欄位照 cySub 寫法。
- 每一句歌詞輸出成一個 cySub 區塊：`;cySUBBlockStart: ...`、WARNING 行、這一句的字幕事件（`Dialogue:`，內容與 .ass 相同）、`;cySUBBlockEnd`。區塊開頭行含特效腳本路徑、逐字時間 `[結束時間|字]` 與假名文字 `漢字(かな)` / `[熟語](か|な)`。
- 每個字元都是編輯區塊裡獨立的一格；多字音節（例如「今日」「さぁ」、英文單字）依字數平均分配時間。
- 樣式區包含使用者樣式與字幕事件用到的 `_ruby` 小字樣式。
- 熟語假名沿用現有的逐字切分（kdict.json 字典）；切不開時保持整組。
- 新增設定「cySub 特效路徑」，預設 `\build-in\k-upper\k-standard.php`，留空時使用預設值：`設定.ini` 的 `[輸出]` 區段，以及網頁版輸出面板的輸入欄（存進專案設定）。
- 兩個出口都改：命令列工具 `auto_karaoke.py`、網頁工具 `easysub.html`（含經由 `easysub.pyw` 本機引擎存檔、瀏覽器下載、Claude 內包 zip 下載三條存檔路徑）。
- .ass 匯出不變。

## Capabilities

### New Capabilities

- `cysub-ssa-export`: 把對好時間的卡拉OK歌詞匯出成 cySub 1.4.0 可開啟編輯、外部播放器也能顯示的 .ssa 檔（編碼、檔頭、樣式、逐句區塊、逐字元時間格、區塊內字幕事件、假名寫法、特效路徑設定）。

### Modified Capabilities

(none)

## Impact

- 受影響程式：auto_karaoke.py（`build_outputs` 內的 `render('ssa')`、輸出寫檔、`load_settings` / `DEFAULTS`）、easysub.html（`buildSubtitleFile` / `buildCysubFile`、輸出面板、`saveFile` / `directDownload`、專案預設設定）、easysub.pyw（`/api/save` 的 .ssa 編碼）、設定.ini（新增設定項與說明）。
- 新增檢查工具：tests/check_cysub_ssa.py（格式）、tests/check_cysub_cells.py（依 `upper4.php` 計數規則檢查格數）、tests/web_export.js（在 Node 執行網頁版匯出）、tests/make_cysub_baseline.py 與 tests/fixtures/cysub/（ASS 基準與測試資料）。
- 不新增外部套件。
- 已存在的 .ssa 檔不受影響；把新的 cySub 格式 .ssa 匯回本工具不在範圍內。
