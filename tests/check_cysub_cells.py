# -*- coding: utf-8 -*-
"""依 cySub 的 upper4.php 計數規則，檢查每個區塊的假名段是否和時間格數相符。
用法：python tests/check_cysub_cells.py <檔案.ssa> ...（參考檔的英文空白寫法會有誤差，只用來檢查本工具輸出）"""
import re, sys, glob
CELL = re.compile(r'\[(\d+)\|([^\]]*)\]')
def ruby_consume(R):
    """依 upper4.php 的計數規則：[群組] 消耗群組字元數、單字 字(かな) 消耗 1、
    其他字元（漢字、假名、英數、空白）每字 1。空白也佔一格（參考檔 約束.ssa 等日文句子實測吻合）。"""
    i, n, total = 0, len(R), 0
    while i < n:
        c = R[i]
        if c in '[［':
            j = R.index(']', i)
            body = R[i+1:j]
            total += len(body)
            k = R.index(')', j) + 1 if R[j+1:j+2] == '(' else j + 1
            i = k
            continue
        if c in ' 　':
            total += 1; i += 1; continue
        if c == '(' or c == '（':
            k = R.index(')', i) + 1
            i = k; continue
        total += 1; i += 1
        if i < n and R[i] in '(（':
            i = R.index(')', i) + 1 if '(' == R[i] else R.index('）', i) + 1
    return total
def check_file(path):
    t = open(path,'rb').read().decode('utf-16' if open(path,'rb').read(2)==b'\xff\xfe' else 'utf-8')
    res = []
    for l in t.replace('\r\n','\n').split('\n'):
        if not l.startswith(';cySUBBlockStart'): continue
        cells = CELL.findall(l)
        m = re.search(r'\], (.*)$', l)
        ruby = m.group(1) if m else ''
        # 格子：第一格是空白（開頭等待），其餘為文字格
        text_cells = len(cells) - 1
        try:
            res.append((text_cells, ruby_consume(ruby)))
        except Exception as e:
            res.append((text_cells, 'ERR:' + ruby[:40]))
    return res
if __name__ == '__main__':
    for p in sys.argv[1:]:
        r = check_file(p)
        bad = [(i, a, b) for i, (a, b) in enumerate(r) if a != b]
        print(p.split('/')[-1], 'blocks', len(r), 'mismatch', len(bad), bad[:6])
