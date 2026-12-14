# -*- coding: utf-8 -*-
"""
自動上歌詞卡K（含小字）草稿產生器
====================================
用法：把「歌曲音檔」和「歌詞 .txt」（或裝著它們的資料夾）拖到「2_拖曳mp3和歌詞到這裡.bat」，
或在命令列執行：
    python auto_karaoke.py 歌曲.mp3 歌詞.txt [選項]
    python auto_karaoke.py 歌曲資料夾 [選項]
結果存到「輸出\\歌名」資料夾。

流程：
  1. 人聲分離     UVR MDX-Net Voc_FT（onnxruntime）
  2. 自動標假名   Sudachi 字典；有疑問的讀音用聲音比對候選讀法
  3. 逐拍對齊     SenseVoice CTC 強制對齊，再貼齊人聲起音、依音量衰減決定句尾
  4. 輸出         .ssa / .ass（k-standard 卡拉OK + 小字）；對軸工坊專案 .json、檢查清單 .txt 放在「專案資訊」子資料夾

第一次執行會自動下載模型（約 230 MB）到 models 資料夾。
"""
import argparse
import configparser
import hashlib
import io
import json
import math
import os
import re
import sys
import tarfile
import time
import urllib.request

import warnings
import numpy as np

warnings.filterwarnings('ignore', category=DeprecationWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = '1.0'
INFO_DIR = '專案資訊'  # 專案 .json、檢查清單放在輸出資料夾裡的這個子資料夾
OUT_ROOT = os.path.join(HERE, '輸出')  # 與 easysub.pyw 相同

try:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
except Exception:
    pass


PROGRESS = None  # 由本機引擎（easysub.pyw）設定：PROGRESS(stage, frac, text)


def log(*a):
    text = ' '.join(str(x) for x in a)
    try:
        print(text, flush=True)
    except Exception:
        pass
    if PROGRESS:
        PROGRESS('log', None, text)


def progress(stage, frac, text=''):
    if PROGRESS:
        PROGRESS(stage, frac, text)


# ============================================================
# 設定
# ============================================================
DEFAULTS = {
    'lead': 0.75,  # 整句提前出現（秒）：第一個字開始唱之前多久出現
    'tail': 0.30,  # 唱完後停留（秒）
    'font': 'Noto Sans JP',
    'bold': True,
    'size': 72,
    'res': '1920x1080',
    'ruby_scale': 0.5,  # 小字大小（字級倍率）
    'ruby_height': 0.8,  # 小字高度（字級倍率，同 cySub UPPER_HEIGHT）
    'format': 'both',  # ssa / ass / both
    'primary': '#ff5c8a',  # 唱過後
    'secondary': '#ffffff',  # 唱之前
    'outline': '#2a1830',
    'outline_width': 4,
    'shadow': 2,
    'cysub_fx': '\\build-in\\k-upper\\k-standard.php',  # cySub 特效路徑（.ssa 每句區塊使用）
}


def load_settings():
    cfg = dict(DEFAULTS)
    ini = os.path.join(HERE, '設定.ini')
    if os.path.exists(ini):
        cp = configparser.ConfigParser()
        cp.read(ini, encoding='utf-8-sig')
        if cp.has_section('輸出'):
            sec = cp['輸出']
            m = {
                '整句提前出現秒': 'lead', '唱完後停留秒': 'tail', '字型': 'font', '粗體': 'bold', '字級': 'size',
                '解析度': 'res', '小字大小': 'ruby_scale', '小字高度': 'ruby_height', '輸出格式': 'format',
                '主要色': 'primary', '次要色': 'secondary', '邊框色': 'outline', '邊框寬': 'outline_width', '陰影': 'shadow',
                'cySub特效路徑': 'cysub_fx',
            }
            for k, key in m.items():
                if k in sec and sec[k].strip():
                    v = sec[k].strip()
                    d = DEFAULTS[key]
                    if isinstance(d, bool):
                        cfg[key] = v.lower() in ('1', 'true', 'yes', '是', 'on')
                    elif isinstance(d, (int, float)) and not isinstance(d, bool):
                        cfg[key] = float(v)
                    else:
                        cfg[key] = v
        cfg['readings'] = []
        if cp.has_section('讀音'):
            for k, v in cp['讀音'].items():
                if v.strip():
                    cfg['readings'].append((k.strip(), v.strip()))
    else:
        cfg['readings'] = []
    return cfg


# ============================================================
# 模型下載
# ============================================================
MODEL_DIR = os.path.join(HERE, 'models')
UVR_URL = 'https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Voc_FT.onnx'
SV_URL = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2'


def _download(url, dest, label):
    tmp = dest + '.part'
    log(f'  下載 {label} …')
    req = urllib.request.Request(url, headers={'User-Agent': 'auto-karaoke/' + VERSION})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, 'wb') as f:
        total = int(r.headers.get('Content-Length') or 0)
        got = 0
        t0 = time.time()
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            got += len(b)
            if total:
                progress('download', got / total, f'{label}：{got / 1e6:.1f} / {total / 1e6:.1f} MB')
                if not PROGRESS:
                    sys.stdout.write(f'\r    {got / 1e6:6.1f} / {total / 1e6:.1f} MB  ({got / max(1e-6, time.time() - t0) / 1e6:.1f} MB/s)')
                    sys.stdout.flush()
    print()
    os.replace(tmp, dest)


MODEL_FILES = ('UVR-MDX-NET-Voc_FT.onnx', 'sensevoice-int8.onnx', 'sensevoice-tokens.txt')


def adopt_models():
    """舊版資料夾已經下載過模型的話，直接複製過來，不必重新下載。"""
    import glob, shutil
    if all(os.path.exists(os.path.join(MODEL_DIR, f)) for f in MODEL_FILES):
        return False
    parent = os.path.dirname(HERE)
    cands = glob.glob(os.path.join(parent, '*', 'models')) + glob.glob(os.path.join(parent, '*', '*', 'models'))
    for d in cands:
        if os.path.abspath(d) == os.path.abspath(MODEL_DIR):
            continue
        if all(os.path.exists(os.path.join(d, f)) for f in MODEL_FILES):
            os.makedirs(MODEL_DIR, exist_ok=True)
            for f in MODEL_FILES:
                dst = os.path.join(MODEL_DIR, f)
                if not os.path.exists(dst):
                    shutil.copy2(os.path.join(d, f), dst + '.part')
                    os.replace(dst + '.part', dst)
            return True
    return False


def ensure_models():
    os.makedirs(MODEL_DIR, exist_ok=True)
    try:
        adopt_models()
    except Exception:
        pass
    uvr = os.path.join(MODEL_DIR, 'UVR-MDX-NET-Voc_FT.onnx')
    sv_model = os.path.join(MODEL_DIR, 'sensevoice-int8.onnx')
    sv_tok = os.path.join(MODEL_DIR, 'sensevoice-tokens.txt')
    if not os.path.exists(uvr):
        _download(UVR_URL, uvr, '人聲分離模型 UVR-MDX-NET-Voc_FT（67 MB）')
    if not (os.path.exists(sv_model) and os.path.exists(sv_tok)):
        arc = os.path.join(MODEL_DIR, 'sensevoice.tar.bz2')
        if not os.path.exists(arc):
            _download(SV_URL, arc, '對齊模型 SenseVoice（163 MB）')
        log('  解壓縮對齊模型 …')
        with tarfile.open(arc, 'r:bz2') as t:
            for m in t.getmembers():
                base = os.path.basename(m.name)
                if base == 'model.int8.onnx':
                    with t.extractfile(m) as src, open(sv_model, 'wb') as dst:
                        dst.write(src.read())
                elif base == 'tokens.txt':
                    with t.extractfile(m) as src, open(sv_tok, 'wb') as dst:
                        dst.write(src.read())
        os.remove(arc)
    return uvr, sv_model, sv_tok


def ort_session(path):
    import onnxruntime as ort
    avail = ort.get_available_providers()
    prov = [p for p in ('CUDAExecutionProvider', 'DmlExecutionProvider') if p in avail] + ['CPUExecutionProvider']
    so = ort.SessionOptions()
    so.log_severity_level = 3
    return ort.InferenceSession(path, so, providers=prov)


# ============================================================
# 音訊讀取
# ============================================================
def load_audio(path, sr):
    """回傳 [channels, samples] float32"""
    import soundfile as sf
    from scipy.signal import resample_poly
    try:
        y, s0 = sf.read(path, dtype='float32', always_2d=True)
        y = y.T
    except Exception:
        import shutil
        import subprocess
        ff = shutil.which('ffmpeg')
        if not ff:
            try:
                import imageio_ffmpeg
                ff = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                ff = None
        if not ff:
            raise RuntimeError('讀不到這個音檔格式。請改用 mp3 / wav / flac，或安裝 ffmpeg。')
        raw = subprocess.run([ff, '-v', 'error', '-i', path, '-f', 'f32le', '-ac', '2', '-ar', str(sr), '-'], capture_output=True, check=True).stdout
        y = np.frombuffer(raw, np.float32).reshape(-1, 2).T.copy()
        s0 = sr
    if y.shape[0] == 1:
        y = np.vstack([y, y])
    y = y[:2]
    if s0 != sr:
        g = math.gcd(int(s0), int(sr))
        y = resample_poly(y, sr // g, int(s0) // g, axis=1).astype(np.float32)
    return y


# ============================================================
# 1. 人聲分離（UVR MDX-Net，對應 UVR 的 demix）
# ============================================================
def separate_vocals(mix, model_path):
    N_FFT, HOP, DIM_F, DIM_T, COMP = 7680, 1024, 3072, 256, 1.021
    TRIM = N_FFT // 2
    CHUNK = HOP * (DIM_T - 1)
    GEN = CHUNK - 2 * TRIM
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)

    def stft(x):
        xp = np.pad(x, (N_FFT // 2, N_FFT // 2), mode='reflect')
        n = 1 + (len(xp) - N_FFT) // HOP
        idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
        return np.fft.rfft(xp[idx] * win[None, :], axis=1).T

    env_cache = {}

    def istft(S, length):
        fr = np.fft.irfft(S.T, n=N_FFT, axis=1) * win[None, :]
        n = fr.shape[0]
        out = np.zeros(N_FFT + HOP * (n - 1), np.float64)
        for i in range(n):
            out[i * HOP:i * HOP + N_FFT] += fr[i]
        if n not in env_cache:
            env = np.zeros_like(out)
            for i in range(n):
                env[i * HOP:i * HOP + N_FFT] += win ** 2
            env_cache[n] = np.maximum(env, 1e-8)
        out /= env_cache[n]
        return out[N_FFT // 2:N_FFT // 2 + length]

    sess = ort_session(model_path)
    iname = sess.get_inputs()[0].name
    n = mix.shape[1]
    pad = GEN - n % GEN
    mp = np.concatenate([np.zeros((2, TRIM), np.float32), mix, np.zeros((2, pad), np.float32), np.zeros((2, TRIM), np.float32)], 1)
    outs = []
    t0 = time.time()
    i = 0
    total = n + pad
    while i < total:
        w = mp[:, i:i + CHUNK]
        spec = []
        for c in range(2):
            S = stft(w[c])[:DIM_F]
            spec += [S.real, S.imag]
        spek = np.stack(spec)[None].astype(np.float32)
        pred = (-sess.run(None, {iname: -spek})[0] * 0.5 + sess.run(None, {iname: spek})[0] * 0.5)[0]
        wav = []
        for c in range(2):
            S = np.zeros((N_FFT // 2 + 1, DIM_T), np.complex64)
            S[:DIM_F] = pred[2 * c] + 1j * pred[2 * c + 1]
            wav.append(istft(S, CHUNK))
        outs.append(np.stack(wav)[:, TRIM:-TRIM])
        i += GEN
        el = time.time() - t0
        progress('separate', min(1, i / total), f'人聲分離：約剩 {max(0, el / (i / total) - el):.0f} 秒')
        if not PROGRESS:
            sys.stdout.write(f'\r  人聲分離 {min(100, i / total * 100):5.1f}%   已用 {el:4.0f} 秒，約剩 {el / (i / total) - el:4.0f} 秒')
            sys.stdout.flush()
    print()
    return (np.concatenate(outs, 1)[:, :n] * COMP).astype(np.float32)


# ============================================================
# 2. 特徵（Kaldi fbank）與 SenseVoice CTC 機率
# ============================================================
def fbank_numpy(wave16k):
    """與 kaldi-native-fbank 相同設定（hamming、snip_edges=False、80 mel、dither 0）的 numpy 版本"""
    x = wave16k.astype(np.float64) * 32768.0
    fl, fs_, nfft = 400, 160, 512
    n = len(x)
    nfr = (n + fs_ // 2) // fs_
    starts = np.arange(nfr) * fs_ + fs_ // 2 - fl // 2
    idx = starts[:, None] + np.arange(fl)[None, :]
    idx = np.where(idx < 0, -idx - 1, idx)
    idx = np.where(idx >= n, 2 * n - 1 - idx, idx)
    fr = x[idx]
    fr = fr - fr.mean(1, keepdims=True)
    fr = np.concatenate([fr[:, :1] - 0.97 * fr[:, :1], fr[:, 1:] - 0.97 * fr[:, :-1]], 1)
    win = 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(fl) / (fl - 1))
    fr = fr * win
    spec = np.abs(np.fft.rfft(fr, n=nfft, axis=1)) ** 2
    # mel 濾波器（Kaldi 版本）
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)
    nb = 80
    lo, hi = mel(20.0), mel(8000.0)
    delta = (hi - lo) / (nb + 1)
    fft_mel = mel(np.arange(nfft // 2) * 16000.0 / nfft)
    W = np.zeros((nb, nfft // 2 + 1))
    for b in range(nb):
        l, c, r = lo + b * delta, lo + (b + 1) * delta, lo + (b + 2) * delta
        up = (fft_mel - l) / (c - l)
        down = (r - fft_mel) / (r - c)
        w = np.where((fft_mel > l) & (fft_mel < r), np.where(fft_mel <= c, up, down), 0.0)
        W[b, :nfft // 2] = w
    e = spec @ W.T
    return np.log(np.maximum(e, np.finfo(np.float32).eps)).astype(np.float32)


def compute_fbank(wave16k):
    try:
        import kaldi_native_fbank as knf
        opts = knf.FbankOptions()
        opts.frame_opts.dither = 0
        opts.frame_opts.snip_edges = False
        opts.frame_opts.window_type = 'hamming'
        opts.frame_opts.samp_freq = 16000
        opts.mel_opts.num_bins = 80
        fb = knf.OnlineFbank(opts)
        fb.accept_waveform(16000, (wave16k * 32768).tolist())
        fb.input_finished()
        return np.stack([fb.get_frame(i) for i in range(fb.num_frames_ready)]).astype(np.float32)
    except ImportError:
        return fbank_numpy(wave16k)


def ctc_logprobs(voc16, model_path, keep_ids):
    """整首歌的 log-prob（每格 60ms），只保留需要的字元欄位以節省記憶體"""
    sess = ort_session(model_path)
    meta = sess.get_modelmeta().custom_metadata_map
    neg_mean = np.array([float(x) for x in meta['neg_mean'].split(',')], np.float32)
    inv_std = np.array([float(x) for x in meta['inv_stddev'].split(',')], np.float32)
    lang_ja = int(meta.get('lang_ja', 11))
    no_itn = int(meta.get('without_itn', 15))
    feats = compute_fbank(voc16)
    T = (feats.shape[0] - 7) // 6 + 1
    lfr = np.stack([feats[t * 6:t * 6 + 7].reshape(-1) for t in range(T)])
    lfr = (lfr + neg_mean) * inv_std
    WIN, HOPW = 334, 267
    keep = np.array(keep_ids)
    acc = np.zeros((T, len(keep)), np.float32)
    wsum = np.zeros(T, np.float32)
    s = 0
    while s < T:
        e = min(T, s + WIN)
        out = sess.run(['logits'], {'x': lfr[s:e][None], 'x_length': np.array([e - s], np.int32),
                                    'language': np.array([lang_ja], np.int32), 'text_norm': np.array([no_itn], np.int32)})[0][0]
        lg = out[4:]
        lse = np.logaddexp.reduce(lg, axis=1, keepdims=True)
        lp = (lg[:, keep] - lse).astype(np.float32)
        n = min(len(lp), e - s)
        w = np.minimum(np.arange(1, n + 1), np.arange(n, 0, -1)).astype(np.float32)
        w = np.minimum(w / 40.0, 1.0)
        acc[s:s + n] += lp[:n] * w[:, None]
        wsum[s:s + n] += w
        progress('analyze', e / T, '分析人聲')
        if not PROGRESS:
            sys.stdout.write(f'\r  分析人聲 {e / T * 100:5.1f}%')
            sys.stdout.flush()
        if e == T:
            break
        s += HOPW
    print()
    return acc / np.maximum(wsum, 1e-6)[:, None]


# ============================================================
# 3. 歌詞解析（與對軸工坊 02_lyrics.js 相同規則）
# ============================================================
SMALL_KANA = 'ぁぃぅぇぉゃゅょゎゕゖァィゥェォャュョヮヵヶㇰㇱㇲㇳㇴㇵㇶㇷㇸㇹㇺㇻㇼㇽㇾㇿ'
PUNCT = '、。，．・：；？！!?,.…‥「」『』（）()〔〕［］｛｝〈〉《》【】〜～゛゜"\'”“’‘・♪☆★♡♥'
OPENERS = '「『（(〔［｛〈《【"“‘'
KANJI_CLASS = '\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff々〆ヶ〇'
reKanji = re.compile('[' + KANJI_CLASS + ']')
reKanaOnly = re.compile(r'^[\u3040-\u30ffー・\s|]+$')
reWord = re.compile(r"[A-Za-z0-9\u00C0-\u024F'’\-]")
reSpace = re.compile(r'[ \t\u3000]')


def parse_lyric_line(src, merge_small=True, merge_punct=True):
    s = src.replace('\r', '').strip()
    syls = []
    st = {'force': False}

    def push(t, r=''):
        syls.append({'t': t, 'r': r})
        st['force'] = False

    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch in '|｜':
            st['force'] = True
            i += 1
            continue
        if ch in '[［':
            close = s.find(']' if ch == '[' else '］', i + 1)
            if close > i:
                body = s[i + 1:close]
                j = close + 1
                ruby = ''
                if j < n and s[j] in '(（':
                    rc = s.find(')' if s[j] == '(' else '）', j + 1)
                    if rc > j:
                        ruby = s[j + 1:rc]
                        j = rc + 1
                parts = re.split('[|｜]', ruby)
                chars = list(body)
                if len(parts) > 1 and len(parts) == len(chars):
                    for c, p in zip(chars, parts):
                        push(c, p)
                elif 1 < len(parts) < len(chars):
                    for k, p in enumerate(parts):
                        push(''.join(chars[k:]) if k == len(parts) - 1 else chars[k], p)
                else:
                    push(body, re.sub('[|｜]', '', ruby))
                i = j
                continue
        if ch in '(（' and syls and not st['force']:
            rc = s.find(')' if ch == '(' else '）', i + 1)
            if rc > i:
                inner = s[i + 1:rc]
                prev = syls[-1]
                if reKanaOnly.match(inner) and reKanji.search(prev['t']) and not prev['r'] and not re.search(r'\s$', prev['t']):
                    prev['r'] = re.sub(r'[|｜\s]', '', inner)
                    i = rc + 1
                    continue
        if reSpace.match(ch):
            if syls:
                syls[-1]['t'] += ' ' if ch == '\t' else ch
            else:
                push(ch)
            i += 1
            continue
        if reWord.match(ch):
            j = i
            while j < n and reWord.match(s[j]):
                j += 1
            while j < n and s[j] in ',.!?;:':
                j += 1
            push(s[i:j])
            i = j
            continue
        if not st['force'] and syls and not re.search(r'\s$', syls[-1]['t']):
            if merge_small and ch in SMALL_KANA:
                syls[-1]['t'] += ch
                i += 1
                continue
            if merge_punct and ch in PUNCT and ch not in '「『（(〔［｛〈《【':
                syls[-1]['t'] += ch
                i += 1
                continue
        if merge_punct and ch in OPENERS and i + 1 < n:
            j = i
            pre = ''
            while j < n and s[j] in OPENERS:
                pre += s[j]
                j += 1
            if j < n and not reSpace.match(s[j]):
                if reWord.match(s[j]):
                    k = j
                    while k < n and reWord.match(s[k]):
                        k += 1
                    push(pre + s[j:k])
                    i = k
                elif s[j] in '[［':
                    i = j
                    push(pre)
                    st['force'] = True
                else:
                    push(pre + s[j])
                    i = j + 1
                continue
        push(ch)
        i += 1
    return [x for x in syls if x['t']]



# ============================================================
# 歌詞檔讀取：.txt / Word .docx（內建注音）/ 網頁 .html / .srt / .lrc / .ass
#   Word 注音的逐字切分整合自「日文歌詞注音整理工具」
# ============================================================
_KDICT = None


def kdict():
    global _KDICT
    if _KDICT is None:
        p = os.path.join(HERE, 'kdict.json')
        _KDICT = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}
    return _KDICT


_VOICE = {'か': 'が', 'き': 'ぎ', 'く': 'ぐ', 'け': 'げ', 'こ': 'ご', 'さ': 'ざ', 'し': 'じ', 'す': 'ず', 'せ': 'ぜ', 'そ': 'ぞ', 'た': 'だ',
          'ち': 'ぢ', 'つ': 'づ', 'て': 'で', 'と': 'ど', 'は': 'ばぱ', 'ひ': 'びぴ', 'ふ': 'ぶぷ', 'へ': 'べぺ', 'ほ': 'ぼぽ'}


def _k2h(s):
    return ''.join(chr(ord(c) - 0x60) if 'ァ' <= c <= 'ヶ' else c for c in s)


def align_reading(base, reading):
    hira = _k2h(reading)
    chars = list(base)
    n = len(chars)
    D = kdict()
    memo = {}

    def rec(i, j):
        if (i, j) in memo:
            return memo[(i, j)]
        res = None
        if i == n:
            res = [] if j == len(hira) else None
        else:
            kc = chars[i]
            if '぀' <= kc <= 'ヿ':
                cands = [_k2h(kc)]
            elif kc == '々' and i > 0:
                cands = list(D.get(chars[i - 1], []))
            else:
                cands = list(D.get(kc, []))
            allv = set()
            for c in cands:
                allv.add(c)
                if c and c[0] in _VOICE:
                    for v in _VOICE[c[0]]:
                        allv.add(v + c[1:])
                if c and c[-1] in 'つちくき':
                    allv.add(c[:-1] + 'っ')
            for c in sorted(allv, key=len, reverse=True):
                if c and hira.startswith(c, j):
                    rest = rec(i + 1, j + len(c))
                    if rest is not None:
                        res = [len(c)] + rest
                        break
            if res is None and i == n - 1 and len(hira) - j > 0:
                res = [len(hira) - j]
        memo[(i, j)] = res
        return res

    lens = rec(0, 0)
    if not lens or len(lens) != n:
        return None
    out, p = [], 0
    for L in lens:
        out.append(reading[p:p + L])
        p += L
    return out


def ruby_notation(base, reading):
    base, reading = base.strip(), re.sub(r'\s+', '', reading)
    if not base:
        return ''
    if not reading or not reKanji.search(base):
        return base
    if len(base) == 1:
        return f'{base}({reading})'
    segs = align_reading(base, reading)
    return f'[{base}]({"|".join(segs)})' if segs else f'[{base}]({reading})'


def docx_lyrics(path):
    import zipfile
    import xml.etree.ElementTree as ET
    W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    root = ET.fromstring(zipfile.ZipFile(path).read('word/document.xml'))

    def text_under(el, wrapper):
        s = ''
        for w in el.iter(W + wrapper):
            for t in w.iter(W + 't'):
                s += t.text or ''
        return s

    out = []
    for p in root.iter(W + 'p'):
        toks = []

        def rec(el):
            for ch in el:
                tag = ch.tag.replace(W, '')
                if tag in ('pPr', 'rPr', 'sectPr', 'rubyPr'):
                    continue
                if tag == 'ruby':
                    toks.append(('r', text_under(ch, 'rubyBase'), text_under(ch, 'rt')))
                elif tag in ('br', 'cr'):
                    toks.append(('br',))
                elif tag == 't':
                    toks.append(('t', ch.text or ''))
                elif tag == 'tab':
                    toks.append(('t', ' '))
                else:
                    rec(ch)
        rec(p)
        plain = ''.join(t[1] if t[0] in ('r', 't') else '' for t in toks)
        st = re.sub(r'[\s ]', '', plain)
        if not st or st.isdigit():
            continue
        has_ruby = any(t[0] == 'r' for t in toks)
        if not has_ruby and not re.search(r'[぀-ヿ]', plain) and re.search(r'[一-鿿]', plain):
            continue  # 中文翻譯行
        line = ''
        for t in toks:
            if t[0] == 'br':
                if line.strip():
                    out.append(line)
                line = ''
            elif t[0] == 't':
                line += t[1]
            else:
                line += ruby_notation(t[1], t[2])
        if line.strip():
            out.append(line)
    return [re.sub(r'[ \t ]+', ' ', l).strip() for l in out]


def html_lyrics(text):
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.out, self.skip, self.ruby, self.rt = [''], 0, None, False

        def handle_starttag(self, tag, a):
            if tag in ('script', 'style', 'noscript', 'head', 'nav', 'footer', 'rp'):
                self.skip += 1
            elif tag == 'ruby':
                self.ruby = ['', '']
            elif tag == 'rt':
                self.rt = True
            elif tag == 'br':
                self.out.append('')

        def handle_endtag(self, tag):
            if tag in ('script', 'style', 'noscript', 'head', 'nav', 'footer', 'rp'):
                self.skip = max(0, self.skip - 1)
            elif tag == 'rt':
                self.rt = False
            elif tag == 'ruby' and self.ruby is not None:
                self.out[-1] += ruby_notation(*self.ruby)
                self.ruby = None
            elif tag in ('p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'dd', 'dt'):
                self.out.append('')

        def handle_data(self, d):
            if self.skip:
                return
            if self.ruby is not None:
                self.ruby[1 if self.rt else 0] += d
            else:
                self.out[-1] += d.replace('\n', ' ')

    p = P()
    p.feed(text)
    return [re.sub(r'[ \t ]+', ' ', l).strip() for l in p.out if l.strip()]


def read_text_any(path):
    raw = open(path, 'rb').read()
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16')
    for enc in ('utf-8-sig', 'cp932', 'cp950', 'gb18030'):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode('utf-8', 'replace')


def read_lyrics(path):
    ext = path.lower().rsplit('.', 1)[-1]
    if ext == 'docx':
        return docx_lyrics(path)
    text = read_text_any(path)
    if ext in ('html', 'htm'):
        return html_lyrics(text)
    lines = text.replace('\r', '').split('\n')
    if ext in ('srt', 'vtt'):
        lines = [re.sub(r'<[^>]+>|\{[^}]*\}', '', l) for l in lines if l.strip() and not l.strip().isdigit() and '-->' not in l and not l.startswith('WEBVTT')]
    elif ext in ('ass', 'ssa'):
        evs = [l.split(',', 9)[-1] for l in lines if l.startswith('Dialogue:') or (l.startswith('Comment:') and 'karaoke' in l)]
        lines = [re.sub(r'\{[^}]*\}', '', l).replace('\\N', ' ') for l in evs]
    elif ext == 'lrc':
        lines = [re.sub(r'\[[^\]]*\]|<[^>]*>', '', l) for l in lines]
    return [l.strip() for l in lines if l.strip()]

# ============================================================
# 4. 自動標假名
# ============================================================
class Furigana:
    def __init__(self, overrides):
        from sudachipy import dictionary, tokenizer
        try:
            self.tk = dictionary.Dictionary().create()
        except Exception:
            self.tk = dictionary.Dictionary().tokenizer()
        self.MA = tokenizer.Tokenizer.SplitMode.A
        self.MC = tokenizer.Tokenizer.SplitMode.C
        try:
            import pykakasi
            self.kks = pykakasi.kakasi()
        except Exception:
            self.kks = None
        import jaconv
        self.hira = jaconv.kata2hira
        self.overrides = sorted(overrides, key=lambda x: -len(x[0]))

    def split_ruby(self, surface, reading):
        reading = self.hira(reading)
        parts = re.findall('[' + KANJI_CLASS + ']+|[^' + KANJI_CLASS + ']+', surface)
        pat = ''.join('(.+?)' if reKanji.match(p) else '(' + re.escape(self.hira(p)) + ')' for p in parts)
        m = re.fullmatch(pat, reading)
        if not m:
            return [(surface, reading)] if reKanji.search(surface) else [(surface, '')]
        return [(p, g if reKanji.match(p) else '') for p, g in zip(parts, m.groups())]

    @staticmethod
    def fmt(segs):
        out = ''
        for p, g in segs:
            if not g:
                out += p
            elif len(p) == 1:
                out += f'{p}({g})'
            else:
                out += f'[{p}]({g})'
        return out

    def _annotate_plain(self, text, cands):
        out = ''
        for t in self.tk.tokenize(text, self.MA):
            s, r = t.surface(), t.reading_form()
            if not reKanji.search(s):
                out += s
                continue
            alts = [self.hira(r)]
            if self.kks:
                k = ''.join(x['hira'] for x in self.kks.convert(s))
                if k and k != s and k not in alts:
                    alts.append(k)
            out += self.fmt(self.split_ruby(s, r))
            if len(alts) > 1:
                cands.append({'word': s, 'readings': alts})
        for t in self.tk.tokenize(text, self.MC):
            s = t.surface()
            if reKanji.search(s) and len(s) > 1:
                ra = self.hira(''.join(x.reading_form() for x in self.tk.tokenize(s, self.MA)))
                rc = self.hira(t.reading_form())
                if ra != rc:
                    cands.append({'word': s, 'readings': [ra, rc]})
        return out

    def annotate(self, line):
        """回傳 (標記文字, 候選讀音清單)。已經自己標好假名的行不動。"""
        if re.search(r'[\[［]|[(（][\u3040-\u30ffー|｜]+[)）]', line):
            return line, []
        cands = []
        # 使用者指定的讀音優先
        pieces = [(line, None)]
        for word, rd in self.overrides:
            nxt = []
            for txt, fixed in pieces:
                if fixed is not None or word not in txt:
                    nxt.append((txt, fixed))
                    continue
                parts = txt.split(word)
                for k, p in enumerate(parts):
                    if p:
                        nxt.append((p, None))
                    if k < len(parts) - 1:
                        nxt.append((word, rd))
            pieces = nxt
        out = ''
        for txt, fixed in pieces:
            out += self.fmt(self.split_ruby(txt, fixed)) if fixed else self._annotate_plain(txt, cands)
        return out, cands


# ============================================================
# 5. CTC 強制對齊
# ============================================================
def ctc_align(lpw, seq):
    """CTC Viterbi，blank 在第 0 欄。回傳每個 token 的 [起格, 迄格] 與分數"""
    L = len(seq)
    S = 2 * L + 1
    Tn = lpw.shape[0]
    lab = np.zeros(S, np.int64)
    lab[1::2] = seq
    NEG = -1e30
    dp = np.full(S, NEG)
    dp[0] = lpw[0, 0]
    if S > 1:
        dp[1] = lpw[0, lab[1]]
    bp = np.zeros((Tn, S), np.int8)
    allow2 = np.zeros(S, bool)
    if L > 1:
        allow2[3::2] = lab[3::2] != lab[1:-2:2]
    ar = np.arange(S)
    for t in range(1, Tn):
        c1 = np.concatenate([[NEG], dp[:-1]])
        c2 = np.concatenate([[NEG, NEG], dp[:-2]])
        c2 = np.where(allow2, c2, NEG)
        stk = np.stack([dp, c1, c2])
        arg = stk.argmax(0)
        dp = stk[arg, ar] + lpw[t, lab]
        bp[t] = arg
    end = S - 1 if S == 1 or dp[S - 1] >= dp[S - 2] else S - 2
    score = float(dp[end])
    span = np.full((L, 2), -1)
    s = end
    for t in range(Tn - 1, -1, -1):
        if s % 2 == 1:
            j = s // 2
            if span[j, 1] < 0:
                span[j, 1] = t
            span[j, 0] = t
        s -= int(bp[t, s])
    return span, score


# ============================================================
# 6. 字型量測（決定小字位置）
# ============================================================
def font_dirs():
    d = []
    if os.name == 'nt':
        d += [os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'),
              os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'Windows', 'Fonts')]
    elif sys.platform == 'darwin':
        d += ['/System/Library/Fonts', '/Library/Fonts', os.path.expanduser('~/Library/Fonts')]
    else:
        d += ['/usr/share/fonts', '/usr/local/share/fonts', os.path.expanduser('~/.fonts'), os.path.expanduser('~/.local/share/fonts')]
    d.append(os.path.join(HERE, 'fonts'))
    return [x for x in d if x and os.path.isdir(x)]


def find_font(family, bold):
    """在系統字型中找 family 名稱相符的檔案，回傳 (路徑, ttc 索引, 是否可變字型)"""
    try:
        from fontTools.ttLib import TTFont, TTCollection
    except ImportError:
        return None
    want = family.lower().replace(' ', '')
    alias = {'notosansjp': ['notosansjp', 'notosanscjkjp']}.get(want, [want])
    best = None
    for root in font_dirs():
        for dp, _, files in os.walk(root):
            for fn in files:
                if not fn.lower().endswith(('.ttf', '.otf', '.ttc', '.otc')):
                    continue
                path = os.path.join(dp, fn)
                try:
                    fonts = TTCollection(path, lazy=True).fonts if fn.lower().endswith(('.ttc', '.otc')) else [TTFont(path, lazy=True)]
                except Exception:
                    continue
                for idx, f in enumerate(fonts):
                    try:
                        names = f['name']
                        fam = {(n.toUnicode() or '').lower().replace(' ', '') for n in names.names if n.nameID in (1, 16)}
                        sub = ' '.join((n.toUnicode() or '') for n in names.names if n.nameID in (2, 17)).lower()
                        var = 'fvar' in f
                    except Exception:
                        continue
                    if not fam & set(alias):
                        continue
                    score = (3 if alias[0] in fam else 2) + (2 if (('bold' in sub) == bold) else 0) + (1 if var else 0)
                    if not best or score > best[0]:
                        best = (score, path, idx, var)
    return best[1:] if best else None


class Measurer:
    """量字寬。以 OS/2 winAscent+winDescent 換算字級（與 VSFilter 相同）"""

    def __init__(self, family, bold):
        self.ok = False
        self.family = family
        hit = find_font(family, bold)
        if hit:
            path, idx, var = hit
            try:
                from fontTools.ttLib import TTFont
                from PIL import ImageFont
                tf = TTFont(path, fontNumber=idx, lazy=True)
                os2, head = tf['OS/2'], tf['head']
                self.em_per_fs = head.unitsPerEm / float(os2.usWinAscent + os2.usWinDescent)
                self.font = ImageFont.truetype(path, size=1000, index=idx)
                if var:
                    try:
                        self.font.set_variation_by_name('Bold' if bold else 'Regular')
                    except Exception:
                        pass
                self.path = path
                self.ok = True
            except Exception:
                self.ok = False
        if not self.ok:
            self.em_per_fs = 0.69  # Noto Sans JP 的比例

    def width(self, text, fs):
        em = fs * self.em_per_fs
        if self.ok:
            return self.font.getlength(text) * em / 1000.0
        w = 0.0
        for ch in text:
            w += 0.5 if ord(ch) < 0x2E80 or ch in ' ' else 1.0
        return w * em


# ============================================================
# 7. 輸出 ASS / SSA / 專案
# ============================================================
def hex_to_rgb(h):
    h = h.lstrip('#')
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def bgr(h):
    r, g, b = hex_to_rgb(h)
    return f'{b:02X}{g:02X}{r:02X}'


def ass_color(h, a=0):
    return f'&H{a:02X}{bgr(h)}'


def ass_time(ms):
    ms = max(0, int(round(ms / 10.0)) * 10)
    return f'{ms // 3600000}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000 // 10:02d}'


def fmt_num(v):
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, int):
        return str(v)
    r = round(v, 2)
    return str(int(r)) if float(r).is_integer() else f'{r}'.rstrip('0').rstrip('.')


def esc(t):
    return t.replace('{', '｛').replace('}', '｝')


def make_styles(cfg, resx, resy):
    k = resy / 1080.0
    base = dict(font=cfg['font'], size=round(cfg['size'] * k), primary=cfg['primary'], primaryA=0, secondary=cfg['secondary'], secondaryA=0,
                outline=cfg['outline'], outlineA=0, back='#000000', backA=128, bold=bool(cfg['bold']), italic=False, scaleX=100, scaleY=100,
                spacing=0, angle=0, borderStyle=1, outlineW=round(cfg['outline_width'] * k * 2) / 2, shadow=round(cfg['shadow'] * k * 2) / 2,
                marginL=round(120 * k), marginR=round(120 * k))
    left = dict(base, name='left', align=1, marginV=round(196 * k))
    right = dict(base, name='right', align=3, marginV=round(64 * k))
    return [left, right]


def ruby_style(st, rfs):
    sc = rfs / st['size']
    d = dict(st)
    d.update(name=st['name'] + '_ruby', size=rfs, align=5,
             outlineW=max(0, round(st['outlineW'] * max(sc, 0.5) * 10) / 10), shadow=max(0, round(st['shadow'] * max(sc, 0.5) * 10) / 10))
    return d


def style_line_ass(st):
    return (f"Style: {st['name']},{st['font']},{fmt_num(st['size'])},{ass_color(st['primary'], st['primaryA'])},{ass_color(st['secondary'], st['secondaryA'])},"
            f"{ass_color(st['outline'], st['outlineA'])},{ass_color(st['back'], st['backA'])},{-1 if st['bold'] else 0},0,0,0,100,100,0,0,1,"
            f"{fmt_num(st['outlineW'])},{fmt_num(st['shadow'])},{st['align']},{st['marginL']},{st['marginR']},{st['marginV']},1")


AN_TO_SSA = {1: 1, 2: 2, 3: 3, 4: 9, 5: 10, 6: 11, 7: 5, 8: 6, 9: 7}


def style_line_ssa(st):
    col = lambda h: str(int(bgr(h), 16))
    return (f"Style: {st['name']},{st['font']},{fmt_num(st['size'])},{col(st['primary'])},{col(st['secondary'])},{col(st['outline'])},{col(st['back'])},"
            f"{-1 if st['bold'] else 0},0,1,{fmt_num(st['outlineW'])},{fmt_num(st['shadow'])},{AN_TO_SSA[st['align']]},"
            f"{st['marginL']},{st['marginR']},{st['marginV']},0,1")


CYSUB_ESC = str.maketrans({'[': '［', ']': '］', '(': '（', ')': '）', '|': '｜', ',': '，'})
CYSUB_WARNING = '; WARNING: DO NOT ADD YOUR OWN EVENT BEFORE ;cySUBBlockEnd OR OTHERWISE THE EVENT WILL NOT BE PARSED'


def cysub_esc(t):
    """cySub 區塊內會被當成語法的 ASCII 符號轉成全形（design: 文字跳脫）"""
    return esc(t).translate(CYSUB_ESC)


def cysub_style_line(st):
    """cySub 樣式欄位與 ASS 相同，Encoding 固定為 128（參考檔皆為 128）"""
    return style_line_ass(st)[:-1] + '128'


def _is_single_kanji(t):
    core = t.rstrip(' 　')
    return len(core) == 1 and bool(reKanji.search(core))


def cysub_ruby_text(syls):
    """區塊最後一段的假名文字：單字 字(かな)、連續單字合併 [字字](か|な)、熟語依字典切分"""
    out = []
    i, n = 0, len(syls)
    while i < n:
        sy = syls[i]
        core = sy['t'].rstrip(' 　')
        trail = sy['t'][len(core):]
        if sy['r'] and _is_single_kanji(sy['t']):
            grp = [sy]
            j = i
            while (not syls[j]['t'].endswith((' ', '　')) and j + 1 < n
                   and _is_single_kanji(syls[j + 1]['t']) and syls[j + 1]['r']):
                j += 1
                grp.append(syls[j])
            if len(grp) == 1:
                out.append(cysub_esc(core) + '(' + cysub_esc(sy['r']) + ')')
            else:
                bases = ''.join(cysub_esc(g['t'].rstrip(' 　')) for g in grp)
                out.append('[' + bases + '](' + '|'.join(cysub_esc(g['r']) for g in grp) + ')')
            last = grp[-1]['t']
            out.append(cysub_esc(last[len(last.rstrip(' 　')):]))
            i = j + 1
            continue
        if sy['r'] and len(core) > 1 and reKanji.search(core):
            segs = align_reading(core, sy['r'])
            if segs:
                piece = '[' + cysub_esc(core) + '](' + '|'.join(cysub_esc(s) for s in segs) + ')'
            else:
                piece = '[' + cysub_esc(core) + '](' + cysub_esc(sy['r']) + ')'
            out.append(piece + cysub_esc(trail))
        else:
            out.append(cysub_esc(sy['t']))
        i += 1
    return ''.join(out)


def layout_line(syls, st, resx, resy, meas, ruby_scale, ruby_height):
    """與對軸工坊 layoutLine 相同的排版"""
    fs = st['size']
    widths = [meas.width(s['t'], fs) for s in syls]
    core_w = [meas.width(s['t'].rstrip(' \u3000'), fs) for s in syls]
    total = sum(widths)
    lh = fs
    col = (st['align'] - 1) % 3
    row = (st['align'] - 1) // 3
    if col == 0:
        x0 = st['marginL']
    elif col == 2:
        x0 = resx - st['marginR'] - total
    else:
        x0 = st['marginL'] + (resx - st['marginL'] - st['marginR'] - total) / 2
    top = resy - st['marginV'] - lh if row == 0 else st['marginV'] if row == 2 else (resy - lh) / 2
    cy = top + lh / 2
    out = []
    x = x0
    for i in range(len(syls)):
        out.append({'x': x + core_w[i] / 2, 'y': cy, 'ry': cy - fs * ruby_height})
        x += widths[i]
    return out, max(8, round(fs * ruby_scale))


def build_outputs(title, lines, cfg, resx, resy, meas):
    styles = make_styles(cfg, resx, resy)
    sty = {s['name']: s for s in styles}
    lead, tail = int(round(cfg['lead'] * 1000)), int(round(cfg['tail'] * 1000))
    ruby_styles = {}
    comments, events = [], []
    per_line = []  # 每一句自己的字幕事件（.ssa 放進該句的 cySub 區塊）
    for ln in lines:
        ev0 = len(events)
        st = sty[ln['style']]
        syls = ln['syls']
        # 原始卡拉OK（註解，可匯回對軸工坊 / Aegisub）
        txt, prev = '', ln['start']
        for sy in syls:
            gap = round((sy['s'] - prev) / 10)
            if gap > 0:
                txt += f'{{\\k{gap}}}'
            txt += f"{{\\k{max(0, round((sy['e'] - sy['s']) / 10))}}}{esc(sy['t'])}{'|' + sy['r'] if sy['r'] else ''}"
            prev = sy['e']
        comments.append((ln['start'], ln['end'], ln['style'], txt))
        ev_s = max(0, ln['start'] - lead)
        ev_e = ln['end'] + tail
        # 歌詞（整行一個事件）
        text = '{\\fad(300,300)}'
        prev_cs = 0
        cs = []
        for sy in syls:
            a = round((sy['s'] - ev_s) / 10)
            b = max(a, round((sy['e'] - ev_s) / 10))
            cs.append((a, b))
            if a - prev_cs > 0:
                text += f'{{\\k{a - prev_cs}}}'
            text += f'{{\\kf{b - a}}}{esc(sy["t"])}'
            prev_cs = max(prev_cs, b)
        events.append((0, ev_s, ev_e, st['name'], text))
        # 小字
        geo, rfs = layout_line(syls, st, resx, resy, meas, cfg['ruby_scale'], cfg['ruby_height'])
        rname = st['name'] + '_ruby'
        for k, sy in enumerate(syls):
            if not sy['r']:
                continue
            if rname not in ruby_styles:
                ruby_styles[rname] = ruby_style(st, rfs)
            a, b = cs[k]
            x = round(geo[k]['x'] * 10) / 10
            y = round(geo[k]['ry'] * 10) / 10
            events.append((0, ev_s, ev_e, rname, f'{{\\an5\\pos({fmt_num(x)},{fmt_num(y)})}}{{\\fad(300,300)\\k{a}\\kf{b - a}}}{esc(sy["r"])}'))
        per_line.append(events[ev0:])
    all_styles = styles + list(ruby_styles.values())

    def cysub_block(ln, evs):
        """每句一個 cySub 區塊：start / WARNING / 這句的字幕事件 / end。
        字幕事件和 .ass 相同，讓外部播放器與 cySub 載入時就看得到字幕；
        cySub 重新套用特效時會以 php 產生的事件取代。"""
        bs = max(0, ln['start'] - lead)
        be = ln['end'] + tail
        syls = ln['syls']
        cells = []
        prev = max(0, round((syls[0]['s'] - bs) / 10))
        cells.append(f'[{prev}| ]')
        for sy in syls:
            core = sy['t'].rstrip(' 　')
            trail = sy['t'][len(core):]
            # 每個字元都是編輯區塊裡獨立的一格；多字音節的時間依字數平均分配
            k = len(core)
            if k > 1:
                for idx, ch in enumerate(core):
                    end_ms = sy['s'] + (sy['e'] - sy['s']) * (idx + 1) / k
                    n = max(prev, round((end_ms - bs) / 10))
                    cells.append(f'[{n}|{cysub_esc(ch)}]')
                    prev = n
            elif k == 1:
                n = max(prev, round((sy['e'] - bs) / 10))
                cells.append(f'[{n}|{cysub_esc(core)}]')
                prev = n
            # 空白也是獨立一格（cySub 逐字元計數，空白佔一格），時間與音節結束相同
            for _ in trail:
                n = max(prev, round((sy['e'] - bs) / 10))
                cells.append(f'[{n}| ]')
                prev = n
        head = f"{ln['style']},,0000,0000,0000,,{cfg['cysub_fx']},"
        start_line = f";cySUBBlockStart: 0,0,{ass_time(bs)},{ass_time(be)},{head}{''.join(cells)}, {cysub_ruby_text(syls)}"
        dialogues = [f'Dialogue: {layer},{ass_time(s)},{ass_time(e)},{stn},,0000,0000,0000,,{t}'
                     for layer, s, e, stn, t in sorted(evs, key=lambda x: (x[0], x[1]))]
        return [start_line, CYSUB_WARNING] + dialogues + [';cySUBBlockEnd']

    def render_cysub():
        """cySub 1.4.0 格式（參考 ref cysub SSA format/；編碼由存檔處理）"""
        o = ['[Script Info]',
             '; This is a Sub Station Alpha v4 script.',
             '; For Sub Station Alpha info and downloads,',
             '; go to http://www.eswat.demon.co.uk/',
             '; or email kotus@eswat.demon.co.uk',
             ';',
             '; Script created by cySub 1.4.0 Release Build 1203',
             ';',
             'Script Type: V4.00+', 'ScriptType: V4.00+', 'Collisions: Normal',
             f'PlayResX: {resx}', f'PlayResY: {resy}', 'Timer: 100.000', 'WrapStyle: 0', '',
             '[V4+ Styles]',
             'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding']
        o += [cysub_style_line(s) for s in all_styles]  # 含 _ruby 小字樣式，區塊內的字幕事件會用到
        o += ['', '[Events]', 'Format: Layer, Start, End, Style, Actor, MarginL, MarginR, MarginV, Effect, Text']
        for ln, evs in zip(lines, per_line):
            o += cysub_block(ln, evs)
        o.append('')
        return '\ufeff' + '\r\n'.join(o)

    def render(fmt):
        if fmt == 'ssa':
            return render_cysub()
        o = ['[Script Info]', '; 由「自動上歌詞卡K」產生，可用「卡拉OK對軸工坊」開啟修正', f'Title: {title}',
             'ScriptType: v4.00+', 'WrapStyle: 2', f'PlayResX: {resx}', f'PlayResY: {resy}',
             'ScaledBorderAndShadow: yes', 'Collisions: Normal', '']
        o += ['[V4+ Styles]', 'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding']
        o += [style_line_ass(s) for s in all_styles]
        o += ['', '[Events]', 'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
        for s, e, stn, t in comments:
            o.append(f'Comment: 0,{ass_time(s)},{ass_time(e)},{stn},,0,0,0,karaoke,{t}')
        for layer, s, e, stn, t in sorted(events, key=lambda x: (x[0], x[1])):
            o.append(f'Dialogue: {layer},{ass_time(s)},{ass_time(e)},{stn},,0,0,0,fx,{t}')
        o.append('')
        return '\ufeff' + '\r\n'.join(o)

    # 對軸工坊專案
    def layer(name, scope, tpl, head=''):
        return {'id': hashlib.md5((name + scope).encode()).hexdigest()[:8], 'name': name, 'on': True, 'scope': scope, 'layer': 0, 'span': 'line',
                'leadIn': None, 'leadOut': None, 'loop': 1, 'append': True, 'skipBlank': True, 'style': '', 'head': head, 'tpl': tpl}
    proj = {
        'v': 1, 'demo': False, 'info': {'title': title, 'playResX': resx, 'playResY': resy},
        'styles': [{k: v for k, v in s.items()} for s in styles],
        'lines': [{'id': f'l{i}', 'style': ln['style'], 'start': ln['start'], 'end': ln['end'],
                   'syls': [{'t': s['t'], 'r': s['r'], 's': s['s'], 'e': s['e']} for s in ln['syls']]} for i, ln in enumerate(lines)],
        'lyricsSrc': None, 'split': {'mergeSmall': True, 'mergePunct': True}, 'assign': 'alternate',
        'fx': {'preset': 'standard', 'lineLead': lead, 'lineTail': tail, 'rubyScale': cfg['ruby_scale'], 'rubyHeight': cfg['ruby_height'],
               'blockScale': 1, 'partA': '',
               'layers': [layer('歌詞', 'line', '{\\kf$k}', '{\\fad(300,300)}'), layer('假名', 'ruby', '{\\fad(300,300)\\k$kpre\\kf$k}')]},
        'settings': {'mode': 'tap', 'latency': 0, 'rate': 1, 'follow': True, 'keepComments': True, 'format': 'ssa'},
    }
    return render, proj


# ============================================================
# 主流程
# ============================================================
def main():
    cfg = load_settings()
    ap = argparse.ArgumentParser(description='mp3 + 歌詞 .txt -> 卡拉OK字幕草稿（含小字）')
    ap.add_argument('files', nargs='+', help='音檔與歌詞檔（.txt / .docx / .html / .srt / .lrc / .ass，順序不拘），或裝著它們的資料夾')
    ap.add_argument('--lead', type=float, default=cfg['lead'], help='整句提前出現秒數（預設 %(default)s）')
    ap.add_argument('--tail', type=float, default=cfg['tail'], help='唱完後停留秒數（預設 %(default)s）')
    ap.add_argument('--font', default=cfg['font'])
    ap.add_argument('--size', type=float, default=cfg['size'])
    ap.add_argument('--res', default=cfg['res'], help='解析度，例如 1920x1080')
    ap.add_argument('--ruby-scale', type=float, default=cfg['ruby_scale'])
    ap.add_argument('--ruby-height', type=float, default=cfg['ruby_height'])
    ap.add_argument('--format', default=cfg['format'], choices=['ssa', 'ass', 'both'])
    ap.add_argument('--reading', action='append', default=[], metavar='漢字=よみ', help='指定讀音，可重複，例如 --reading 額=ひたい')
    ap.add_argument('--out', default=None, help='輸出資料夾（預設為「輸出\\歌名」；音檔已在輸出資料夾裡時存回原資料夾）')
    ap.add_argument('--keep-vocals', action='store_true', help='另外輸出分離出來的人聲 wav')
    a = ap.parse_args()
    cfg.update(lead=a.lead, tail=a.tail, font=a.font, size=a.size, ruby_scale=a.ruby_scale, ruby_height=a.ruby_height, format=a.format)
    for r in a.reading:
        if '=' in r:
            k, v = r.split('=', 1)
            cfg['readings'].append((k.strip(), v.strip()))
    m = re.match(r'(\d+)\s*[x×*]\s*(\d+)', str(a.res))
    resx, resy = (int(m.group(1)), int(m.group(2))) if m else (1920, 1080)

    files, from_dir = [], False
    for f in a.files:
        if os.path.isdir(f):
            files += folder_files(f)
            from_dir = True
        else:
            files.append(f)
    audio = [f for f in files if f.lower().endswith(AUDIO_EXT)]
    texts = [f for f in files if f.lower().endswith(LYRICS_EXT)]
    if from_dir and len(texts) > 1:
        texts = pick_lyrics(texts)
    if len(audio) != 1 or len(texts) != 1:
        log('請同時提供一個音檔和一個歌詞檔（.txt / .docx / .html / .srt / .lrc / .ass），或拖曳一個裝著它們的資料夾。')
        if len(audio) > 1:
            log('  找到不只一個音檔：' + '、'.join(os.path.basename(x) for x in audio))
        if len(texts) > 1:
            log('  找到不只一個歌詞檔：' + '、'.join(os.path.basename(x) for x in texts))
        if not audio:
            log('  沒有找到音檔')
        if not texts:
            log('  沒有找到歌詞檔')
        sys.exit(1)
    audio, lyr = os.path.abspath(audio[0]), os.path.abspath(texts[0])
    run(audio, lyr, None, cfg, resx, resy, a.out or default_out_dir(audio), a.keep_vocals)


AUDIO_EXT = ('.mp3', '.wav', '.flac', '.m4a', '.ogg', '.aac', '.opus', '.mp4', '.mkv', '.webm', '.mov', '.avi', '.wmv', '.flv')
LYRICS_EXT = ('.txt', '.lrc', '.docx', '.html', '.htm', '.srt', '.vtt', '.ass', '.ssa')


def folder_files(folder):
    """拖曳資料夾：取資料夾與裡面「專案資訊」子資料夾的檔案，略過之前自動上歌詞產生的檔案"""
    out = []
    for d in (folder, os.path.join(folder, INFO_DIR)):
        if not os.path.isdir(d):
            continue
        for n in sorted(os.listdir(d)):
            p = os.path.join(d, n)
            if not os.path.isfile(p) or n.startswith('~$'):
                continue
            if n.endswith(('_檢查清單.txt', '_專案.json', '_人聲.wav')):
                continue
            out.append(p)
    # 與音檔同名的 .ass / .ssa 是之前輸出的字幕，不當成歌詞
    stems = {os.path.splitext(os.path.basename(p))[0] for p in out if p.lower().endswith(AUDIO_EXT)}
    return [p for p in out if not (p.lower().endswith(('.ass', '.ssa')) and os.path.splitext(os.path.basename(p))[0] in stems)]


def pick_lyrics(texts):
    """資料夾裡有好幾個歌詞檔時，依格式優先：Word（含注音）> txt > 網頁 > lrc > srt / vtt > ass / ssa"""
    order = ['.docx', '.txt', '.html', '.htm', '.lrc', '.srt', '.vtt', '.ass', '.ssa']
    best = min(order.index(os.path.splitext(t)[1].lower()) for t in texts)
    return [t for t in texts if order.index(os.path.splitext(t)[1].lower()) == best]


def default_out_dir(audio):
    """預設輸出到「輸出\\歌名」；音檔本來就在輸出資料夾裡時，直接存回它所在的資料夾"""
    folder = os.path.dirname(os.path.abspath(audio))
    if os.path.normcase(folder).startswith(os.path.normcase(OUT_ROOT) + os.sep):
        return folder
    return os.path.join(OUT_ROOT, os.path.splitext(os.path.basename(audio))[0])


def run(audio, lyr=None, src_lines=None, cfg=None, resx=1920, resy=1080, out_dir=None, keep_vocals=False):
    """完整流程。回傳輸出檔路徑、專案、字幕文字。可由命令列或本機引擎呼叫。"""
    if cfg is None:
        cfg = load_settings()
    audio = os.path.abspath(audio)
    stem = os.path.splitext(os.path.basename(audio))[0]
    out_dir = os.path.abspath(out_dir) if out_dir else os.path.dirname(audio)
    os.makedirs(out_dir, exist_ok=True)
    T0 = time.time()
    log(f'自動上歌詞卡K v{VERSION}')
    log(f'  音檔：{audio}\n  歌詞：{lyr or "（由介面傳入）"}')
    log(f'  整句提前出現 {cfg["lead"]:.2f} 秒、字型 {cfg["font"]} {int(cfg["size"])}、解析度 {resx}×{resy}')

    # ---- 歌詞 ----
    if src_lines is None:
        src_lines = read_lyrics(lyr)
    log(f'  歌詞 {len(src_lines)} 行')

    log('[1/4] 準備模型')
    uvr_path, sv_path, tok_path = ensure_models()

    # ---- 人聲分離（有快取） ----
    cache = os.path.join(HERE, 'cache')
    os.makedirs(cache, exist_ok=True)
    h = hashlib.md5()
    with open(audio, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    key = h.hexdigest()[:16]
    voc_cache = os.path.join(cache, key + '_vocals16k.npy')
    log('[2/4] 人聲分離')
    if os.path.exists(voc_cache):
        voc16 = np.load(voc_cache)
        log('  使用之前分離好的人聲（快取）')
    else:
        mix = load_audio(audio, 44100)
        voc = separate_vocals(mix, uvr_path)
        if keep_vocals:
            import soundfile as sf
            sf.write(os.path.join(out_dir, stem + '_人聲.wav'), voc.T, 44100)
        from scipy.signal import resample_poly
        voc16 = resample_poly(voc.mean(0), 160, 441).astype(np.float32)
        np.save(voc_cache, voc16)

    # ---- 標假名 ----
    log('[3/4] 標假名與對齊')
    fg = Furigana(cfg['readings'])
    furi = []
    for i, l in enumerate(src_lines):
        ann, cands = fg.annotate(l)
        furi.append({'ann': ann, 'cands': cands})

    toks = [l.rstrip('\n').rsplit(' ', 1)[0] for l in open(tok_path, encoding='utf-8')]
    tid = {}
    for i, t in enumerate(toks):
        tid.setdefault(t, i)
    # 需要的欄位：blank + 歌詞與候選讀音中出現的字元 + 全部假名
    chars = set()
    for l in src_lines:
        chars.update(l)
    for f in furi:
        chars.update(f['ann'])
        for c in f['cands']:
            for r in c['readings']:
                chars.update(r)
    chars.update(chr(c) for c in range(0x3041, 0x3097))
    chars.update(chr(c) for c in range(0x30A1, 0x30FB))
    chars.update('ー')
    keep = [0]
    col_of = {}
    for ch in sorted(chars):
        for cand in (ch, '▁' + ch, ch.lower(), '▁' + ch.lower()):
            if cand in tid:
                if tid[cand] not in col_of:
                    col_of[tid[cand]] = len(keep)
                    keep.append(tid[cand])
                break

    def tok_col(ch):
        for cand in (ch, '▁' + ch, ch.lower(), '▁' + ch.lower()):
            if cand in tid and tid[cand] in col_of:
                return col_of[tid[cand]]
        return None

    lp_cache = os.path.join(cache, key + '_lp_' + hashlib.md5(''.join(map(str, keep)).encode()).hexdigest()[:8] + '.npy')
    if os.path.exists(lp_cache):
        lp = np.load(lp_cache)
    else:
        lp = ctc_logprobs(voc16, sv_path, keep)
        np.save(lp_cache, lp)
    T = lp.shape[0]
    FR = 60.0

    def units(sy):
        src = sy['r'] if sy['r'] else sy['t']
        out = []
        for ch in src:
            if ch.isspace() or ch in '!?！？、。,.「」『』()（）…♪☆★♡♥':
                continue
            k = tok_col(ch)
            if k is None:
                import jaconv
                k = tok_col(jaconv.kata2hira(ch))
            if k is not None:
                out.append(k)
        return out

    def parse_all():
        return [parse_lyric_line(f['ann']) for f in furi]

    def build_seq(plines):
        seq, owner = [], []
        for li, syls in enumerate(plines):
            for si, sy in enumerate(syls):
                for k in units(sy):
                    seq.append(k)
                    owner.append((li, si))
        return np.array(seq, np.int64), owner

    plines = parse_all()
    seq, owner = build_seq(plines)
    if not len(seq):
        raise RuntimeError('歌詞裡沒有可以對齊的文字。')
    span, score = ctc_align(lp, seq)

    def line_window(li):
        idx = [j for j, o in enumerate(owner) if o[0] == li]
        if not idx:
            return None
        return max(0, span[idx[0], 0] - 15), min(T, span[idx[-1], 1] + 15)

    # ---- 讀音候選：用聲音比較 ----
    changed, unsure = [], []
    for li, f in enumerate(furi):
        if not f['cands']:
            continue
        w = line_window(li)
        if not w:
            continue
        a_, b_ = w
        base = f['ann']
        base_seq = [k for sy in parse_lyric_line(base) for k in units(sy)]
        _, base_sc = ctc_align(lp[a_:b_], np.array(base_seq))
        for c in f['cands']:
            cur = c['readings'][0]
            cur_seg = fg.fmt(fg.split_ruby(c['word'], cur))
            if cur_seg not in base:
                continue
            for alt in c['readings'][1:]:
                alt_seg = fg.fmt(fg.split_ruby(c['word'], alt))
                test = base.replace(cur_seg, alt_seg, 1)
                sq = [k for sy in parse_lyric_line(test) for k in units(sy)]
                if not sq:
                    continue
                _, sc = ctc_align(lp[a_:b_], np.array(sq))
                d = sc - base_sc
                if d > 3.0:
                    changed.append((li + 1, c['word'], cur, alt))
                    base, base_sc, cur_seg, cur = test, sc, alt_seg, alt
                elif d > -2.0:
                    unsure.append((li + 1, c['word'], cur, alt))
        f['ann'] = base
    if changed:
        plines = parse_all()
        seq, owner = build_seq(plines)
        span, score = ctc_align(lp, seq)

    # ---- 起音 / 音量（10ms） ----
    y = voc16
    hop, win = 160, 640
    nfr = max(1, 1 + (len(y) - win) // hop)
    fr = np.lib.stride_tricks.as_strided(y, shape=(nfr, win), strides=(y.strides[0] * hop, y.strides[0]))
    mag = np.abs(np.fft.rfft(fr * np.hanning(win).astype(np.float32), axis=1))
    logm = np.log1p(mag[:, 3:200] * 10)
    flux = np.concatenate([[0], np.maximum(0, np.diff(logm, axis=0)).sum(1)])
    flux = np.convolve(flux, np.ones(3) / 3, mode='same')
    rms = np.sqrt((fr.astype(np.float64) ** 2).mean(1))
    rms_s = np.convolve(rms, np.ones(5) / 5, mode='same')
    noise = np.percentile(rms_s, 20)
    tok_start = span[:, 0] * FR
    onset_at = lambda ms: flux[np.clip((np.asarray(ms) / 10).astype(int), 0, len(flux) - 1)]
    best_off = max(range(-120, 121, 10), key=lambda o: onset_at(tok_start + o).sum())
    conf = np.array([float(np.exp(lp[span[j, 0]:span[j, 1] + 1, seq[j]].mean())) for j in range(len(seq))])

    result = []
    for li, syls in enumerate(plines):
        syl_tok = {}
        for j, o in enumerate(owner):
            if o[0] == li:
                syl_tok.setdefault(o[1], []).append(j)
        out = []
        for si, sy in enumerate(syls):
            js = syl_tok.get(si, [])
            if js:
                st = tok_start[js[0]] + best_off
                a0, b0 = int(max(0, st - 70) / 10), int((st + 50) / 10)
                seg = flux[a0:b0]
                if len(seg) and seg.max() > np.median(flux[max(0, a0 - 50):b0 + 50]) * 1.6:
                    st = (a0 + int(seg.argmax())) * 10
                c = float(np.mean(conf[js]))
            else:
                st, c = None, None
            out.append({'t': sy['t'], 'r': sy['r'], 's': st, 'c': c})
        result.append(out)
    # 沒有可對齊文字的行：放在前後行之間
    for li, syls in enumerate(result):
        if all(s['s'] is None for s in syls):
            prev_end = max([s['s'] for s in result[li - 1] if s['s'] is not None] or [0]) + 800 if li > 0 else 0
            nxt = next((s['s'] for r in result[li + 1:] for s in r if s['s'] is not None), prev_end + 3000)
            step = max(100, (nxt - prev_end - 200) / max(1, len(syls)))
            for k, s in enumerate(syls):
                s['s'] = prev_end + k * step
        for k, s in enumerate(syls):
            if s['s'] is None:
                s['s'] = syls[k - 1]['s'] + 10 if k > 0 else next((x['s'] for x in syls if x['s'] is not None), 0)
        for k in range(1, len(syls)):
            if syls[k]['s'] <= syls[k - 1]['s'] + 30:
                syls[k]['s'] = syls[k - 1]['s'] + 30

    def decay_end(st, limit):
        i0, i1 = int((st + 120) / 10), int(min(limit, st + 4000) / 10)
        if i1 <= i0:
            return limit
        peak = rms_s[int(st / 10):i1].max()
        thr = max(noise * 1.8, peak * 0.14)
        run = 0
        for i in range(i0, min(i1, len(rms_s))):
            run = run + 1 if rms_s[i] < thr else 0
            if run >= 15:
                return (i - 14) * 10
        return min(limit, i1 * 10)

    song_end = len(y) / 16.0
    for li, syls in enumerate(result):
        nxt_line = result[li + 1][0]['s'] if li + 1 < len(result) else song_end
        for k, s in enumerate(syls):
            nxt = syls[k + 1]['s'] if k + 1 < len(syls) else nxt_line - 40
            if k == len(syls) - 1:
                s['e'] = max(s['s'] + 150, decay_end(s['s'], nxt))
            elif s['t'].endswith((' ', '\u3000')) and nxt - s['s'] > 500:
                e = decay_end(s['s'], nxt - 20)
                s['e'] = e if e < nxt - 200 else nxt
            else:
                s['e'] = nxt
            s['e'] = int(min(s['e'], nxt if k + 1 < len(syls) else nxt_line - 20))
            s['s'] = int(s['s'])
            s['e'] = max(s['e'], s['s'] + 10)

    lines = []
    for li, syls in enumerate(result):
        lines.append({'style': 'left' if li % 2 == 0 else 'right', 'start': syls[0]['s'], 'end': syls[-1]['e'], 'syls': syls})

    # ---- 輸出 ----
    log('[4/4] 輸出字幕')
    meas = Measurer(cfg['font'], bool(cfg['bold']))
    render, proj = build_outputs(stem, lines, cfg, resx, resy, meas)
    written = []
    if cfg['format'] in ('ssa', 'both'):
        p = os.path.join(out_dir, stem + '.ssa')
        # cySub 讀取的 .ssa 為 UTF-16 LE（文字開頭的 BOM 字元會成為 FF FE）
        open(p, 'wb').write(render('ssa').encode('utf-16-le'))
        written.append(p)
    if cfg['format'] in ('ass', 'both'):
        p = os.path.join(out_dir, stem + '.ass')
        open(p, 'w', encoding='utf-8', newline='').write(render('ass'))
        written.append(p)
    info_dir = os.path.join(out_dir, INFO_DIR)
    os.makedirs(info_dir, exist_ok=True)
    pj = os.path.join(info_dir, stem + '_專案.json')
    json.dump(proj, open(pj, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    written.append(pj)

    # ---- 檢查清單 ----
    line_conf = [(li + 1, float(np.mean([s['c'] for s in syls if s['c'] is not None] or [0]))) for li, syls in enumerate(result)]
    worst = sorted(line_conf, key=lambda x: x[1])[:max(3, len(line_conf) // 5)]
    rp = os.path.join(info_dir, stem + '_檢查清單.txt')
    with open(rp, 'w', encoding='utf-8-sig') as f:
        f.write(f'自動上歌詞卡K 檢查清單：{stem}\n')
        f.write(f'整句提前出現 {cfg["lead"]:.2f} 秒／唱完後停留 {cfg["tail"]:.2f} 秒／字型 {cfg["font"]} {int(cfg["size"])}／{resx}×{resy}\n\n')
        f.write('■ 建議優先檢查的行（對齊信心最低）\n')
        for ln, c in sorted(worst):
            s = result[ln - 1]
            f.write(f'  第 {ln:>3} 行  {ass_time(s[0]["s"])} – {ass_time(s[-1]["e"])}  信心 {c:.2f}\n')
        f.write('\n■ 讀音\n')
        if cfg['readings']:
            f.write('  依設定指定：' + '、'.join(f'{k}→{v}' for k, v in cfg['readings']) + '\n')
        for ln, w, cur, alt in changed:
            f.write(f'  第 {ln} 行「{w}」聲音比對後改讀 {alt}（字典為 {cur}）\n')
        seen = set()
        for ln, w, cur, alt in unsure:
            if (w, cur, alt) in seen:
                continue
            seen.add((w, cur, alt))
            f.write(f'  第 {ln} 行「{w}」用了 {cur}，聲音分不出是否為 {alt}，請確認\n')
        if not changed and not unsure:
            f.write('  沒有發現需要特別確認的讀音（當て字仍請人工看過）\n')
        f.write('\n■ 小字位置\n')
        if meas.ok:
            f.write(f'  依字型檔量測：{meas.path}\n')
        else:
            f.write(f'  找不到字型「{cfg["font"]}」，小字位置為估計值。請安裝字型後重跑，或用對軸工坊開啟專案 .json 重新輸出。\n')
        f.write('\n■ 怎麼修正\n  用 easysub 開啟 ' + os.path.basename(pj) + ' 並開啟音檔：在事件列表直接改開始時間、或拖曳時間軸上的邊界，改完再輸出。\n')
        f.write('  讀音錯了：在「設定.ini」的 [讀音] 加上「漢字 = よみ」後重跑（第二次會沿用快取，幾秒就完成）。\n')
    written.append(rp)

    log('')
    log(f'完成，用時 {time.time() - T0:.0f} 秒。輸出：')
    for p in written:
        log('  ' + p)
    if not meas.ok:
        log(f'  ※ 找不到字型「{cfg["font"]}」，小字位置為估計值（詳見檢查清單）')
    return {'written': written, 'project': proj, 'stem': stem, 'out_dir': out_dir,
            'report': open(rp, encoding='utf-8-sig').read(), 'ass': render('ass'), 'ssa': render('ssa'),
            'seconds': round(time.time() - T0)}

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        log('\n已中止。')
    except Exception as e:
        import traceback
        traceback.print_exc()
        log('\n發生錯誤：' + str(e))
        sys.exit(1)
