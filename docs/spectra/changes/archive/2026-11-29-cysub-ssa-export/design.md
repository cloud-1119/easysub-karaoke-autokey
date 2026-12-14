## Context

本工具有兩個 .ssa 出口，輸出邏輯各自實作、規則相同：

- 命令列 `auto_karaoke.py`：`build_outputs` 回傳的 `render('ssa')` 產生全文，由主流程寫到輸出資料夾。
- 網頁 `easysub.html`：`buildSubtitleFile(p, 'ssa', keepComments)` 產生全文，`doDownload` 經 `saveFile` 存檔。`saveFile` 有三條路：本機引擎 `Engine.save`（POST `/api/save`，由 `easysub.pyw` 寫檔）、一般瀏覽器 `directDownload`、Claude 內 `downloads` 能力（.ssa 先包成 zip）。

原本的 .ssa 是標準 SSA v4，cySub 1.4.0 讀不進去。cySub 的格式由 `ref cysub SSA format/` 六個範例檔歸納：

```
[Script Info]
; This is a Sub Station Alpha v4 script.
; For Sub Station Alpha info and downloads,
; go to http://www.eswat.demon.co.uk/
; or email kotus@eswat.demon.co.uk
;
; Script created by cySub 1.4.0 Release Build 1203
;
Script Type: V4.00+
ScriptType: V4.00+
Collisions: Normal
PlayResX: 1920
PlayResY: 1080
Timer: 100.000
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: left,FOT-KafuPenji Std M,110,&H00FFFFFF,&H00333333,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,1,0,1,0,0,150,128

[Events]
Format: Layer, Start, End, Style, Actor, MarginL, MarginR, MarginV, Effect, Text
;cySUBBlockStart: 0,0,0:00:00.50,0:00:07.06,left,,0000,0000,0000,,build-in\karaoke\約束\約束.php,[29| ][49|白][146|い]...[478|は], 白(しろ)い[世界](せ|かい)の中(なか)では
; WARNING: DO NOT ADD YOUR OWN EVENT BEFORE ;cySUBBlockEnd OR OTHERWISE THE EVENT WILL NOT BE PARSED
Dialogue: 10,0:00:00.50,0:00:07.06,left,,0000,0000,0000,,{\pos(12,875)...}白
...（cySub 依 php 產生的特效事件）
;cySUBBlockEnd
```

`[數字|字]` 的數字是該格結束時間（從區塊開始起算，1/100 秒），由範例檔內特效 `\t` 時間反推確認；開頭 `[n| ]` 是句子出現到第一個字開始唱之間的等待。

實測（cySub 1.4.0 開啟本工具輸出）得到兩個事實：

- cySub 的 `scripts\function\upper4.php` 解析假名段時，`[群組](...)` 依群組內「字元數」推進格子索引，其他字元每字推進一格；格子數不足時出現 `PHP4DELPHI Notice: Undefined offset`。日文參考檔（`聖者の行進.ssa`、`inori owareba.ssa`）都是每字一格，依此規則計數完全吻合。
- 區塊內沒有 `Dialogue:` 時，cySub 載入後與外部播放器都看不到字幕；參考檔的字幕就是區塊內的 `Dialogue:` 行。

兩邊的歌詞解析（`parse_lyric_line` / `parseLyricLine`）已把 `[世界](せ|かい)` 拆成「世(せ)」「界(かい)」兩個音節；`[今日](きょう)` 這種沒有 `|` 的熟語維持一個音節「今日(きょう)」。逐字切分讀音的函式是 `align_reading`（Python）與 `alignReading`（網頁）。

## Goals / Non-Goals

**Goals:**

- 兩個出口輸出的 .ssa 都能被 cySub 1.4.0 開啟、看到每一句的逐字時間與假名並可編輯，不跳出 PHP Notice。
- 同一個 .ssa 放進 cySub 或外部播放器都看得到字幕。
- 特效腳本路徑可設定，預設 `\build-in\k-upper\k-standard.php`。
- 兩個出口對同一份歌詞資料輸出相同的區塊開頭行（同樣的換算與假名規則）。

**Non-Goals:**

- 不重現 cySub php 特效：區塊內的 `Dialogue:` 是本工具自己的特效（與 .ass 相同），cySub 重新套用特效時會以 php 結果取代。
- 不實作「讀不出音節時照假名數 2|1 切分」的備用規則；使用者決定先照現有程式（切不開保持整組）。
- 不支援把 cySub 格式 .ssa 匯回本工具。
- 不改 .ass 匯出。

## Decisions

### SSA 改為 cySub 專用格式，不保留標準 SSA v4

.ssa 以 cySub 區塊為主體，不再輸出標準 SSA v4 的 `[V4 Styles]`、`Marked` 欄位與區塊外的 `Comment:`/`Dialogue:`。網頁輸出面板的「保留原始卡拉OK行」勾選對 SSA 不再有作用，選 SSA 時隱藏。區塊內是否放字幕事件，改由下方「區塊內放入與 .ass 相同的字幕事件」決定。

### 區塊內放入與 .ass 相同的字幕事件

**Supersedes**: cysub-ssa-export / SSA 改為 cySub 專用格式，不保留標準 SSA v4

每個區塊依序為：開頭行、WARNING 行、這一句的字幕事件、`;cySUBBlockEnd`。字幕事件就是 .ass 裡屬於這一句的 `Dialogue:`（歌詞行與小字），依 (layer, 開始時間) 排序，寫成 `Dialogue: layer,開始,結束,樣式,,0000,0000,0000,,文字`。Python 由 `build_outputs` 逐句記錄事件範圍；網頁由 `generateEvents` 的 `li` 分組。

原決策「區塊內不放 Dialogue」被取代：實測區塊內沒有事件時 cySub 與外部播放器都看不到字幕。替代方案「只放純文字的 Dialogue」被否決：與網頁預覽看到的效果不同。

### 每個字元獨立一格

**Supersedes**: cysub-ssa-export / 區塊時間換算規則（每個音節一格的部分）

時間格以「字元」為單位：單字元音節一格；多字元音節（「今日」「さぁ」、英文單字等）拆成每字一格，第 k 個字（共 n 字）的結束時間 = 音節開始 + (音節結束 − 音節開始) × k / n。音節尾端的空白附在最後一個字的格子。替代方案「只拆有假名群組的音節」被否決：使用者要求每個字元在編輯區塊都獨立。

### 區塊時間換算規則

- 區塊開始 = max(0, 句開始 − 提前出現)；區塊結束 = 句結束 + 唱完後停留。提前出現 / 停留：Python 用設定的 `lead` / `tail`；網頁用 `fx.lineLead` / `fx.lineTail`（預設 750 / 300 ms）。
- 第一格固定為空白 `[n| ]`，n = round((第一個音節開始 − 區塊開始) / 10)。
- 其餘格子依「每個字元獨立一格」，n = round((該字結束 − 區塊開始) / 10)，且不小於前一格。捨入用銀行家捨入（.5 進到偶數），網頁以 `roundHalfEven` 對齊 Python 的 `round`。
- 音節之間的空檔併入下一格，不插入空白格（避免字幕多出可見空格）。
- 網頁取音節時間用 `effectiveSyls`；沒有整行時間的行不輸出。

### 假名文字由音節重組

區塊最後一段 = 各音節依序轉寫後串起來：

1. 沒有假名的音節：原文。
2. 單一漢字（可帶尾隨空白）且有假名：`字(かな)`。
3. 連續兩個以上「單一漢字且有假名」、中間無空白的音節：合併成 `[字字](か|な)`，對應範例的 `[世界](せ|かい)`。
4. 多字音節有假名（例 `今日` / `きょう`）：先用現有逐字切分（`align_reading` / `alignReading`），切得開寫 `[今日](..|..)`；切不開寫 `[今日](きょう)`。

因為每個字元都有自己的格子，`[群組]` 的字元數一定等於它佔用的格子數，符合 `upper4.php` 的計數。

### 依 upper4.php 計數規則檢查格數

`tests/check_cysub_cells.py` 模擬 `upper4.php` 的計數：`[群組](...)` 計群組字元數、`字(かな)` 計 1、其他非空白字元每字 1、空白不計，與「空白格以外的格子數」比對。只用於檢查本工具輸出；參考檔的英文空白格寫法不符合這個簡化模型，不拿來判定參考檔。

### 文字跳脫

音節文字中的 ASCII `[ ] ( ) | ,` 會干擾區塊解析，輸出前轉成全形 `［ ］ （ ） ｜ ，`。`{ }` 沿用既有轉全形處理。

### 樣式與檔頭照 cySub 範例

- 檔頭逐字照 Context 中的範例（含 cySub 註解行），只替換 PlayResX / PlayResY。
- 樣式用 `[V4+ Styles]`，沿用現有 ASS 樣式行的欄位與 `&HAABBGGRR` 顏色，僅把 Encoding 改成 `128`（範例全部是 128）。輸出使用者樣式與字幕事件用到的 `_ruby` 小字樣式（Python 為 `build_outputs` 的 `all_styles`；網頁為專案樣式加 `generateEvents` 的 `extraStyles`）。
- 區塊開頭行欄位：`0,0,開始,結束,樣式,,0000,0000,0000,,特效路徑,格子..., 假名文字`（假名前是逗號加一個空格）。

### UTF-16 LE 編碼在各存檔路徑落實

- Python 命令列：以 `utf-16-le` 寫入 `'\ufeff' + 全文`。
- `easysub.pyw` 的 `/api/save`：副檔名 .ssa 時以 `utf-16-le` 寫入並補 BOM；.ass / .txt 維持 UTF-8 BOM。網頁仍傳字串給 `Engine.save`。
- 網頁 `directDownload` 與 Claude 內 zip：.ssa 先轉成 UTF-16 LE 位元組（BOM FF FE）再存，共用 `encodeSubtitleBytes(filename, text)`。
- 「複製全文」仍複製文字，不涉及編碼。

### 特效路徑設定

- `設定.ini` `[輸出]` 的 `cySub特效路徑 = \build-in\k-upper\k-standard.php`（說明：相對於 cySub 安裝資料夾），對應 `DEFAULTS['cysub_fx']`。實測 cySub 用這個值找得到 `k-standard.php`（Notice 訊息顯示它已載入 `upper4.php`）。
- 網頁：專案 `settings.cysubFx`，預設同上；舊專案經 `migrateProject` 補預設。輸出面板選 SSA 時顯示輸入欄。
- 值留空時兩邊都改用預設值（命令列：`load_settings` 忽略空值；網頁：輸入欄留空存成預設值）。原本「網頁留空照樣輸出空欄位」的做法被取代，理由是兩邊行為要一致。

## Implementation Contract

**可觀察行為**

- 匯出 .ssa 後，檔案前兩個位元組是 `FF FE`，行尾為 CRLF，解碼後依序含：Context 列出的檔頭、`[V4+ Styles]` 與樣式行（含 `_ruby`）、`[Events]` 與 `Format: Layer, Start, End, Style, Actor, MarginL, MarginR, MarginV, Effect, Text`、每句一個區塊，檔案以 `;cySUBBlockEnd` 加 CRLF 結尾。
- `Dialogue:` 只出現在區塊內，每個區塊至少一行，使用的樣式都在樣式區；檔案中沒有 `Comment:`。
- 每個區塊的假名段依 `upper4.php` 計數，剛好用完空白格以外的格子。
- 例：一句 style=left、句開始 1000 ms、句結束 3000 ms、提前 500 ms、停留 300 ms，特效路徑為預設值，
  音節 白(しろ) 1000–1200、い 1200–1500 → 開頭行 `;cySUBBlockStart: 0,0,0:00:00.50,0:00:03.30,left,,0000,0000,0000,,\build-in\k-upper\k-standard.php,[50| ][70|白][100|い], 白(しろ)い`。
- 例：音節「今日」(きょう) 1000–1400 ms、區塊開始 500 ms → 格子 `[70|今][90|日]`，假名段 `[今日](きょう)`。
- Python 與網頁對同一份歌詞資料、同樣的提前 / 停留 / 特效路徑設定，產生的區塊開頭行相同。

**介面**

- Python：`build_outputs(...)` 的 `render('ssa')` 回傳 cySub 全文（含 BOM 字元）；設定鍵 `cysub_fx`（ini 名 `cySub特效路徑`）。
- 網頁：`buildSubtitleFile(p, 'ssa')` 轉呼叫 `buildCysubFile(p)`，回傳 `{ text, count, errors }`，`count` 為區塊數、`errors` 為 `generateEvents` 的樣板錯誤；專案設定 `settings.cysubFx`。
- `/api/save`：.ssa 以 UTF-16 LE BOM 寫檔。

**驗收**

- `python tests/check_cysub_ssa.py <檔案>` 與 `python tests/check_cysub_cells.py <檔案>` 對兩個出口的輸出都通過。
- `node tests/web_export.js <lines.json> ssa` 的區塊開頭行與 Python 輸出逐行相同。
- 使用者把 .ssa 丟進 cySub 1.4.0 與外部播放器，都看得到字幕、cySub 不跳 Notice。

**範圍**

- 範圍內：兩個 .ssa 出口、三條網頁存檔路徑的編碼、特效路徑設定、輸出面板 SSA 相關文字、檢查工具。
- 範圍外：.ass 輸出、匯入 cySub 檔、cySub php 特效的重現、2|1 備用切分規則。

## Risks / Trade-offs

- [英文單字也逐字母拆格，cySub 對英文的處理未驗證] → 驗收時用含英文的歌測試；不正常時改成只拆漢字與假名。
- [`[今日](きょう)` 這類未切分熟語 cySub 是否正確顯示假名未驗證] → 驗收時用含熟字訓的歌測試；若不接受，另開 change 實作 2|1 備用規則。
- [區塊內的 Dialogue 在 cySub 重新套特效時被取代] → 這是預期行為；本工具的特效只用於直接播放與載入時預覽。
- [音節內 ASCII 逗號等轉全形會改變英文歌詞外觀] → 只影響 .ssa，可在 cySub 內再修。
- [兩個出口各自實作，可能出現差異] → 驗收比對兩邊區塊開頭行。

## Migration Plan

直接替換 .ssa 輸出；舊專案 `.json` 載入時補 `settings.cysubFx` 預設值，`設定.ini` 缺此項或留空時用預設。之前已輸出的 .ssa 需要重新匯出才會有字幕事件與每字一格。回復方式：回退此 change 的程式修改。

## Open Questions

- 熟語切不開時 cySub 是否需要 `|` 切分（目前照現有程式保持整組）。
- 英文逐字母拆格在 cySub 是否正常。
