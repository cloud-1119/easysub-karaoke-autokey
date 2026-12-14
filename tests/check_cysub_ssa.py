# -*- coding: utf-8 -*-
"""檢查 .ssa 是否符合 cySub 1.4.0 可讀的格式（tasks 1.2）。

用法：python tests/check_cysub_ssa.py <檔案.ssa> [更多檔案 ...]
有違反時印出每一項並以非零碼結束。只用標準函式庫。
"""
import re
import sys

HEADER_MUST = [
    '[Script Info]',
    'Script Type: V4.00+',
    'ScriptType: V4.00+',
    'Collisions: Normal',
    'PlayResX: ',
    'PlayResY: ',
    'Timer: 100.000',
    'WrapStyle: 0',
    '[V4+ Styles]',
    '[Events]',
]
EVENT_FORMAT = 'Format: Layer, Start, End, Style, Actor, MarginL, MarginR, MarginV, Effect, Text'
WARNING = '; WARNING: DO NOT ADD YOUR OWN EVENT BEFORE ;cySUBBlockEnd OR OTHERWISE THE EVENT WILL NOT BE PARSED'
CELL = re.compile(r'\[(\d+)\|([^\]]*)\]')


def check(path):
    problems = []
    with open(path, 'rb') as f:
        raw = f.read()
    if raw[:2] != b'\xff\xfe':
        problems.append('編碼：開頭不是 UTF-16 LE 的 BOM（FF FE）')
        return problems
    try:
        text = raw.decode('utf-16')
    except UnicodeDecodeError as e:
        problems.append(f'編碼：無法以 UTF-16 解碼（{e}）')
        return problems
    if text.count('\n') != text.count('\r\n'):
        problems.append('換行：有行不是 CRLF')
    lines = text.replace('\r\n', '\n').split('\n')

    for need in HEADER_MUST:
        if not any(l.startswith(need) for l in lines):
            problems.append(f'檔頭：缺少 "{need}"')
    if not any(l.startswith('; Script created by cySub') for l in lines):
        problems.append('檔頭：缺少 cySub 註解行 "; Script created by cySub ..."')
    if 'ScriptType: v4.00' in lines:
        problems.append('檔頭：仍是標準 SSA 的 ScriptType: v4.00')
    if '[V4 Styles]' in lines:
        problems.append('樣式：仍是 [V4 Styles]，應為 [V4+ Styles]')

    style_lines = [l for l in lines if l.startswith('Style: ')]
    if not style_lines:
        problems.append('樣式：沒有任何 Style: 行')
    for l in style_lines:
        if not l.endswith(',128'):
            problems.append(f'樣式：Encoding 不是 128 -> {l[:40]}')
    style_names = {l[len('Style: '):].split(',')[0] for l in style_lines}

    if EVENT_FORMAT not in lines:
        problems.append('事件：Format 行不是 cySub 的欄位順序')
    # Dialogue 只能出現在區塊內（WARNING 與 ;cySUBBlockEnd 之間），且使用的樣式必須存在
    inside = False
    dialogue_count = 0
    for l in lines:
        if l.startswith(';cySUBBlockStart:'):
            inside = True
        elif l == ';cySUBBlockEnd':
            inside = False
        elif l.startswith('Dialogue:'):
            dialogue_count += 1
            if not inside:
                problems.append('事件：區塊外有 Dialogue: 行')
                break
            st = l.split(',', 4)[3]
            if st not in style_names:
                problems.append(f'事件：Dialogue 使用了不存在的樣式 {st}')
                break
    if any(l.startswith(';cySUBBlockStart:') for l in lines) and dialogue_count == 0:
        problems.append('事件：沒有任何 Dialogue: 行（外部播放器與 cySub 載入時會看不到字幕）')
    for l in lines:
        if l.startswith('Comment:'):
            problems.append('事件：含 Comment: 行（cySub 格式不應有原始卡拉OK註解）')
            break

    for i, l in enumerate(lines):
        if not l.startswith(';cySUBBlockStart:'):
            continue
        # 結構：start → WARNING →（cySub 可能在這裡放 Dialogue）→ ;cySUBBlockEnd
        if i + 1 >= len(lines) or lines[i + 1] != WARNING:
            problems.append(f'區塊：第 {i + 1} 行後缺少 WARNING 行')
            continue
        end = next((j for j in range(i + 2, len(lines)) if lines[j].startswith(';cySUBBlockStart:')), len(lines))
        if ';cySUBBlockEnd' not in lines[i + 2:end]:
            problems.append(f'區塊：第 {i + 1} 行的區塊沒有 ;cySUBBlockEnd 結束行')
            continue
        cells = CELL.findall(l)
        if not cells:
            problems.append(f'區塊：第 {i + 1} 行沒有任何時間格 [n|字]')
            continue
        nums = [int(n) for n, _ in cells]
        if any(b < a for a, b in zip(nums, nums[1:])):
            problems.append(f'區塊：第 {i + 1} 行時間格數字沒有遞增 -> {nums}')
        if cells[0][1].strip() != '':
            problems.append(f'區塊：第 {i + 1} 行開頭沒有空白格')

    return problems


def main(argv):
    if not argv:
        print('用法：python tests/check_cysub_ssa.py <檔案.ssa> ...')
        return 2
    bad = 0
    for p in argv:
        probs = check(p)
        status = '通過' if not probs else f'{len(probs)} 項違反'
        print(f'{p}: {status}')
        for x in probs:
            print('  - ' + x)
        bad += bool(probs)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
