# cysub-ssa-export Specification

## Purpose

Export timed karaoke lyrics as a `.ssa` file in the format cySub 1.4.0 reads, so the user can open the result in cySub to apply effects and edit timing, and can also play the same file in an external player. Both exporters (the `auto_karaoke.py` command line tool and the `easysub.html` web tool) SHALL produce this format.

## Requirements

### Requirement: SSA file encoding and header

The exported `.ssa` file SHALL be encoded as UTF-16 little-endian with a byte order mark (`FF FE`) and SHALL use CRLF line endings, on every save path: the command line tool, the local engine save endpoint, the browser download, and the zipped download inside Claude. The file SHALL start with the cySub `[Script Info]` header reproduced from the reference files (the eight comment lines including `; Script created by cySub 1.4.0 Release Build 1203`, then `Script Type: V4.00+`, `ScriptType: V4.00+`, `Collisions: Normal`, `PlayResX`, `PlayResY`, `Timer: 100.000`, `WrapStyle: 0`), with PlayResX and PlayResY taken from the project resolution.

#### Scenario: Encoding on every save path

- **WHEN** the user exports `.ssa` from the command line tool, from the web tool through the local engine, through a plain browser download, or through the zipped download inside Claude
- **THEN** the saved `.ssa` file begins with bytes `FF FE`, decodes as UTF-16 LE, and every line ends with CRLF

#### Scenario: Header content

- **WHEN** a project with resolution 1920x1080 is exported as `.ssa`
- **THEN** the decoded file begins with `[Script Info]`, contains `Script Type: V4.00+`, `ScriptType: V4.00+`, `PlayResX: 1920`, `PlayResY: 1080`, `Timer: 100.000`, `WrapStyle: 0`, and does not contain `ScriptType: v4.00`

---
### Requirement: SSA styles and events section

The `.ssa` file SHALL contain a `[V4+ Styles]` section with the V4+ `Format:` line and one `Style:` line, using `&HAABBGGRR` colours and Encoding `128`, for every user style and for every `_ruby` style used by the subtitle events. The `[Events]` section SHALL use `Format: Layer, Start, End, Style, Actor, MarginL, MarginR, MarginV, Effect, Text`. `Dialogue:` lines SHALL appear only inside cySub blocks, every `Dialogue:` style SHALL be defined in the styles section, and the file SHALL NOT contain any `Comment:` line.

#### Scenario: Styles include ruby styles

- **WHEN** a project with styles `left` and `right` and ruby annotations on both styles is exported as `.ssa`
- **THEN** the file contains `[V4+ Styles]` and `Style:` lines for `left`, `right`, `left_ruby` and `right_ruby`, each ending in `,128`, and no `[V4 Styles]`

#### Scenario: Events only inside blocks

- **WHEN** any project is exported as `.ssa`
- **THEN** every line starting with `Dialogue:` lies between a `;cySUBBlockStart:` line and the next `;cySUBBlockEnd` line, and no line starts with `Comment:`

---
### Requirement: One cySub block per timed lyric line

For every lyric line that has a start and end time, the exporter SHALL write, in line order: `;cySUBBlockStart: 0,0,<start>,<end>,<style>,,0000,0000,0000,,<effect path>,<cells>, <ruby text>`; then `; WARNING: DO NOT ADD YOUR OWN EVENT BEFORE ;cySUBBlockEnd OR OTHERWISE THE EVENT WILL NOT BE PARSED`; then that line's subtitle events as `Dialogue: <layer>,<start>,<end>,<style>,,0000,0000,0000,,<text>`, with the same layer, times, style and text as the `.ass` export produces for that line, sorted by layer and start time; then `;cySUBBlockEnd`. Block start SHALL be max(0, line start − lead-in) and block end SHALL be line end + tail, written as `H:MM:SS.cc`. Lines without timing SHALL be skipped.

#### Scenario: Block written for a timed line

- **WHEN** a line with style `left`, start 1000 ms, end 3000 ms is exported with lead-in 500 ms, tail 300 ms and effect path `\build-in\k-upper\k-standard.php`
- **THEN** the block start line begins with `;cySUBBlockStart: 0,0,0:00:00.50,0:00:03.30,left,,0000,0000,0000,,\build-in\k-upper\k-standard.php,`, is followed by the WARNING line, then at least one `Dialogue: 0,0:00:00.50,0:00:03.30,left,,0000,0000,0000,,` line, then `;cySUBBlockEnd`

#### Scenario: Subtitles visible without cySub effects

- **WHEN** the exported `.ssa` is loaded into cySub 1.4.0 or an external player that reads SSA/ASS
- **THEN** each timed lyric line is displayed during its block time

#### Scenario: Untimed line skipped

- **WHEN** a project contains a line with no start or end time
- **THEN** no block is written for that line

##### Example: one untimed line among timed lines

- **GIVEN** a web project with three lines where the second line has `start` and `end` equal to null
- **WHEN** the project is exported as `.ssa`
- **THEN** the file contains exactly two `;cySUBBlockStart:` lines, for the first and third lines

---
### Requirement: Per-character timing cells

The cells part SHALL begin with a blank cell `[n| ]` where n is the time from block start to the first syllable start, followed by one cell `[n|<character>]` per character of the line in order, whitespace included (see the whitespace rule below). A single-character syllable SHALL produce one cell ending at the syllable end. A syllable of k characters SHALL produce k cells, the i-th (1-based) ending at syllable start + (syllable end − syllable start) × i / k. Each whitespace character SHALL be a separate blank cell `[n| ]` (cySub counts whitespace as a character; reference files such as `約束.ssa` match this count), with n equal to the syllable end time. All n values SHALL be integers in centiseconds, rounded half to even from milliseconds, and SHALL NOT decrease from one cell to the next. This non-decreasing rule is an invariant of this exporter, not a cySub reading requirement: reference files written by cySub itself can contain decreasing values, so the rule applies to files this exporter produces. A gap between syllables SHALL NOT produce an extra cell. ASCII `[`, `]`, `(`, `)`, `|`, `,` in text SHALL be written as full-width `［`, `］`, `（`, `）`, `｜`, `，`.

#### Scenario: Cells from syllable times

- **WHEN** block start is 500 ms and the syllables are 白 (1000–1200 ms) and い (1200–1500 ms)
- **THEN** the cells are `[50| ][70|白][100|い]`

##### Example: gap absorbed into the next cell

- **GIVEN** block start 0 ms, syllables あ (100–200 ms) and い (400–600 ms)
- **WHEN** the line is exported
- **THEN** the cells are `[10| ][20|あ][60|い]` with no blank cell between あ and い

#### Scenario: Multi-character syllable split into per-character cells

- **WHEN** block start is 500 ms and a syllable `今日` with ruby `きょう` lasts 1000–1400 ms
- **THEN** the cells are `[50| ][70|今][90|日]`

##### Example: English word with trailing space

- **GIVEN** block start 0 ms and a syllable `And ` lasting 1000–1300 ms
- **WHEN** the line is exported
- **THEN** the cells are `[100| ][110|A][120|n][130|d][130| ]`

---
### Requirement: Ruby text matches cySub cell counting

For every block, the ruby text SHALL consume exactly the cells after the blank cell when counted the way cySub's `upper4.php` counts them: a `[group](...)` consumes one cell per character in the group, a character followed by `(reading)` consumes one cell, every other character, including whitespace, consumes one cell.

#### Scenario: Compound with ruby does not overflow

- **WHEN** a line `[今日](きょう)は` is exported with syllables `今日` (ruby `きょう`) and `は`
- **THEN** the block has three cells after the blank cell (`今`, `日`, `は`) and the ruby text `[今日](きょう)は` consumes exactly three cells, so cySub shows no `Undefined offset` notice

---
### Requirement: Ruby text notation

The text after the cells, separated by a comma and one space, SHALL be the line text rebuilt from its syllables: a syllable without ruby SHALL be written as its text; a single-kanji syllable with ruby SHALL be written `字(かな)`; two or more consecutive single-kanji syllables each with ruby and no whitespace between them SHALL be merged as `[字字](か|な)`; a multi-character syllable with ruby SHALL be split per kanji with the existing dictionary alignment (`align_reading` / `alignReading`) and written `[字字](か|な)` when alignment succeeds, otherwise written `[字字](かな)` unchanged.

#### Scenario: Single kanji and merged compound

- **WHEN** a line has syllables 白(しろ), い, 世(せ), 界(かい), の
- **THEN** the ruby text is `白(しろ)い[世界](せ|かい)の`

#### Scenario: Compound that alignment cannot split

- **WHEN** a line has one syllable `今日` with ruby `きょう` and dictionary alignment fails
- **THEN** the ruby text is `[今日](きょう)`

---
### Requirement: Configurable cySub effect path

The effect script path written in every block SHALL come from a setting whose default value is `\build-in\k-upper\k-standard.php`. The command line tool SHALL read it from `cySub特效路徑` in the `[輸出]` section of `設定.ini`. The web tool SHALL store it as project setting `settings.cysubFx`, fill the default into projects that lack it, and let the user edit it in the export panel when the SSA format is selected. An empty value SHALL be treated as the default in both tools.

#### Scenario: Default path

- **WHEN** `設定.ini` has no `cySub特效路徑` entry or an empty one, or a web project has no `settings.cysubFx`, or the user clears the export panel field
- **THEN** every exported block uses `\build-in\k-upper\k-standard.php`

#### Scenario: Custom path

- **WHEN** the user sets the effect path to `build-in\karaoke\約束\約束.php`
- **THEN** every exported block uses `build-in\karaoke\約束\約束.php` as its effect path

---
### Requirement: ASS export unchanged

Exporting `.ass` SHALL produce the same content as before this change.

#### Scenario: ASS output stays the same

- **WHEN** the same project is exported as `.ass` before and after this change
- **THEN** the two `.ass` texts are identical
