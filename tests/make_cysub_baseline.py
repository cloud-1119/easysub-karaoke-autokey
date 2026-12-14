# -*- coding: utf-8 -*-
"""產生 cySub SSA 變更前的 ASS 基準檔（tasks 1.1）。

用固定的歌詞資料跑 auto_karaoke.build_outputs，輸出 render('ass')，
之後改完程式，ASS 輸出必須與基準檔完全相同（spec: ASS export unchanged）。
執行一次即可；之後比對用 check_ass_unchanged.py。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import auto_karaoke as ak  # noqa: E402

FIX = os.path.join(HERE, 'fixtures', 'cysub')
os.makedirs(FIX, exist_ok=True)

# 固定的測試歌詞：含單字假名、熟語假名（可切分 / 切不開）、英文音節、拗音與標點
SAMPLE = [
    ('left', 1000, '白(しろ)い[世界](せ|かい)の中(なか)では'),
    ('right', 4000, 'Can you hear me'),
    ('left', 7000, '[今日](きょう)は[時間](じ|かん)が止(と)まってゆくような気(き)がした'),
    ('right', 11000, 'いつも見せないような表情が'),
]


def build_lines():
    lines = []
    t = 0
    for style, start, text in SAMPLE:
        syls_raw = ak.parse_lyric_line(text)
        syls = []
        cur = start
        for sy in syls_raw:
            dur = 300 + 40 * len(sy['t'])
            syls.append({'t': sy['t'], 'r': sy['r'], 's': cur, 'e': cur + dur})
            cur += dur
        lines.append({'style': style, 'start': start, 'end': cur, 'syls': syls})
        t = cur
    return lines


def main():
    cfg = ak.load_settings()
    resx, resy = (int(v) for v in cfg['res'].lower().split('x'))
    lines = build_lines()
    meas = ak.Measurer(cfg['font'], bool(cfg['bold']))
    render, _proj = ak.build_outputs('baseline', lines, cfg, resx, resy, meas)
    ass_text = render('ass')
    with open(os.path.join(FIX, 'lines.json'), 'w', encoding='utf-8') as f:
        json.dump({'resx': resx, 'resy': resy, 'lines': lines}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(FIX, 'baseline_ass.ass'), 'w', encoding='utf-8', newline='') as f:
        f.write(ass_text)
    print('寫入基準檔:', os.path.join(FIX, 'baseline_ass.ass'), len(ass_text), 'chars')


if __name__ == '__main__':
    main()
