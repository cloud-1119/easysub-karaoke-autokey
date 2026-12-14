# -*- coding: utf-8 -*-
"""
easysub · 本機引擎
雙擊這個檔案（用 pythonw 執行，不會出現黑色命令視窗）：
  1. 在本機開一個只有自己電腦連得到的小伺服器（127.0.0.1）
  2. 用預設瀏覽器打開「easysub」
  3. 介面上的「自動上歌詞」透過它執行：安裝套件、下載模型、人聲分離與自動對軸
這個檔案只用 Python 內建模組，套件沒裝好也能啟動，再從介面按「安裝」即可。
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
APP_ID = 'subtitle-tool-engine'
VERSION = '2.0'
HTML = os.path.join(HERE, 'easysub.html')
OUT_ROOT = os.path.join(HERE, '輸出')
UPLOADS = os.path.join(HERE, 'cache', 'uploads')
LOG_FILE = os.path.join(HERE, 'easysub.log')
PORTS = list(range(8765, 8776))
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
PACKAGES = [('numpy', 'numpy'), ('scipy', 'scipy'), ('soundfile', 'soundfile'), ('onnxruntime', 'onnxruntime'), ('sudachipy', 'sudachipy'),
            ('sudachidict_core', 'sudachidict_core'), ('pykakasi', 'pykakasi'), ('jaconv', 'jaconv'), ('PIL', 'pillow'), ('fontTools', 'fonttools'),
            ('imageio_ffmpeg', 'imageio-ffmpeg')]

# pythonw 沒有主控台：把輸出導到記錄檔
if sys.stdout is None or (os.name == 'nt' and os.path.basename(sys.executable).lower().startswith('pythonw')):
    try:
        f = open(LOG_FILE, 'a', encoding='utf-8', buffering=1)
        sys.stdout = sys.stderr = f
    except Exception:
        pass


def python_exe():
    """pip 要用 python.exe 執行（pythonw 也可以，但 python.exe 錯誤訊息比較完整）"""
    d = os.path.dirname(sys.executable)
    for n in ('python.exe', 'python3', 'python'):
        p = os.path.join(d, n)
        if os.path.exists(p):
            return p
    return sys.executable


# ============================================================
# 工作（同時只跑一個）
# ============================================================
class Job:
    def __init__(self, kind):
        self.id = str(int(time.time() * 1000))
        self.kind = kind
        self.state = 'running'
        self.stage = ''
        self.frac = 0.0
        self.text = ''
        self.log = []
        self.result = None
        self.error = None
        self.started = time.time()

    def add(self, line):
        line = str(line).rstrip()
        if line:
            self.log.append(line)
            del self.log[:-400]

    def dump(self, full=False):
        return {'id': self.id, 'kind': self.kind, 'state': self.state, 'stage': self.stage, 'frac': self.frac, 'text': self.text,
                'log': self.log[-400:] if full else self.log[-60:], 'error': self.error, 'result': self.result,
                'elapsed': round(time.time() - self.started)}


JOB = None
JOB_LOCK = threading.Lock()
LAST_SEEN = time.time()


def start_job(kind, fn):
    global JOB
    with JOB_LOCK:
        if JOB and JOB.state == 'running':
            raise RuntimeError('還有工作在進行中，請等它完成')
        JOB = Job(kind)
        job = JOB

    def wrap():
        try:
            job.result = fn(job)
            job.state = 'done'
            job.frac = 1.0
        except Exception as e:
            job.state = 'error'
            job.error = str(e)
            job.add(traceback.format_exc())
            print(traceback.format_exc(), flush=True)

    threading.Thread(target=wrap, daemon=True).start()
    return job


def stage_weight(stage):
    # 自動上歌詞各階段在總進度中的比例
    return {'download': (0.0, 0.1), 'separate': (0.1, 0.75), 'analyze': (0.75, 0.92), 'align': (0.92, 0.97), 'write': (0.97, 1.0)}.get(stage)


def load_engine():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import importlib
    import auto_karaoke as ak
    importlib.reload(ak)
    return ak


def job_install(job):
    job.stage = 'install'
    job.text = '安裝 Python 套件…'
    cmd = [python_exe(), '-m', 'pip', 'install', '--disable-pip-version-check', '-r', os.path.join(HERE, 'requirements.txt')]
    job.add('> ' + ' '.join(cmd))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=HERE, creationflags=NO_WINDOW,
                         text=True, encoding='utf-8', errors='replace')
    n = 0
    for line in p.stdout:
        job.add(line)
        if line.startswith(('Collecting', 'Downloading', 'Installing', 'Requirement already')):
            n += 1
            job.frac = min(0.95, n / 30)
            job.text = line.strip()[:120]
    p.wait()
    if p.returncode != 0:
        raise RuntimeError('pip 安裝失敗（代碼 %s），詳細內容見下方紀錄' % p.returncode)
    job.text = '安裝完成'
    return {'ok': True}


def job_models(job):
    ak = load_engine()

    def cb(stage, frac, text):
        if stage == 'log':
            job.add(text)
            return
        job.stage = stage
        if frac is not None:
            job.frac = frac
        if text:
            job.text = text

    ak.PROGRESS = cb
    try:
        ak.ensure_models()
    finally:
        ak.PROGRESS = None
    job.text = '模型已就緒'
    return {'ok': True}


def job_auto(job, req):
    ak = load_engine()

    def cb(stage, frac, text):
        if stage == 'log':
            job.add(text)
            if text.startswith('[3/4]'):
                job.stage, job.text = 'align', '標假名與對齊'
                job.frac = 0.75 if job.frac < 0.75 else job.frac
            if text.startswith('[4/4]'):
                job.stage, job.text, job.frac = 'write', '輸出字幕', 0.97
            return
        w = stage_weight(stage)
        job.stage = stage
        if w and frac is not None:
            job.frac = w[0] + (w[1] - w[0]) * frac
        if text:
            job.text = text

    cfg = ak.load_settings()
    st = req.get('settings') or {}
    for k in ('lead', 'tail', 'size', 'ruby_scale', 'ruby_height'):
        if st.get(k) is not None:
            cfg[k] = float(st[k])
    for k in ('font', 'format'):
        if st.get(k):
            cfg[k] = str(st[k])
    cfg['readings'] = list(cfg.get('readings', [])) + [(a, b) for a, b in (req.get('readings') or []) if a and b]
    m = re.match(r'(\d+)\s*[x×*]\s*(\d+)', str(st.get('res') or '1920x1080'))
    resx, resy = (int(m.group(1)), int(m.group(2))) if m else (1920, 1080)
    audio = req['audio']
    stem = os.path.splitext(os.path.basename(audio))[0]
    out_dir = os.path.join(OUT_ROOT, stem)
    lines = [l.strip() for l in (req.get('lyrics') or []) if l and l.strip()]
    ak.PROGRESS = cb
    try:
        r = ak.run(audio, None, lines, cfg, resx, resy, out_dir, bool(req.get('keepVocals')))
    finally:
        ak.PROGRESS = None
    job.text = f'完成，用時 {r["seconds"]} 秒'
    return {'project': r['project'], 'report': r['report'], 'outDir': r['out_dir'], 'files': r['written'], 'stem': r['stem']}


# ============================================================
# 狀態
# ============================================================
def status():
    import importlib.util
    pk = {}
    for mod, pipname in PACKAGES:
        try:
            pk[pipname] = importlib.util.find_spec(mod) is not None
        except Exception:
            pk[pipname] = False
    md = os.path.join(HERE, 'models')
    models = {
        'uvr': os.path.exists(os.path.join(md, 'UVR-MDX-NET-Voc_FT.onnx')),
        'sensevoice': os.path.exists(os.path.join(md, 'sensevoice-int8.onnx')) and os.path.exists(os.path.join(md, 'sensevoice-tokens.txt')),
    }
    gpu = []
    if pk.get('onnxruntime'):
        try:
            import onnxruntime
            gpu = [p for p in onnxruntime.get_available_providers() if p in ('CUDAExecutionProvider', 'DmlExecutionProvider')]
        except Exception:
            pass
    return {'app': APP_ID, 'version': VERSION, 'python': sys.version.split()[0], 'executable': sys.executable, 'packages': pk,
            'packagesOk': all(pk.values()), 'models': models, 'modelsOk': all(models.values()), 'gpu': gpu, 'folder': HERE,
            'outRoot': OUT_ROOT, 'job': JOB.dump() if JOB else None}


def create_shortcut():
    if os.name != 'nt':
        raise RuntimeError('只支援 Windows')
    pyw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    if not os.path.exists(pyw):
        pyw = sys.executable
    script = os.path.abspath(__file__)
    ps = (
        "$d=[Environment]::GetFolderPath('Desktop');"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'easysub.lnk'));"
        f"$s.TargetPath='{pyw}';$s.Arguments='\"{script}\"';$s.WorkingDirectory='{HERE}';"
        "$s.IconLocation=$env:SystemRoot+'\\System32\\imageres.dll,170';$s.Description='easysub';$s.Save()"
    )
    subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', ps], creationflags=NO_WINDOW, check=True,
                   capture_output=True)
    return True


def ffmpeg_exe():
    import shutil
    ff = shutil.which('ffmpeg')
    if ff:
        return ff
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        raise RuntimeError('找不到 ffmpeg，請先在「自動上歌詞」面板按「安裝套件」')


def transcode(src):
    """瀏覽器不能播的影片（.avi 等）轉成 mp4（H.264 + MP3 44.1 kHz），回傳轉好的檔案路徑"""
    dest = os.path.splitext(src)[0] + '.mp4'
    if os.path.abspath(dest) == os.path.abspath(src):
        dest = os.path.splitext(src)[0] + '_轉檔.mp4'
    ff = ffmpeg_exe()
    info = subprocess.run([ff, '-hide_banner', '-i', src], capture_output=True, creationflags=NO_WINDOW, text=True, encoding='utf-8',
                          errors='replace').stderr
    # 原本就是瀏覽器能播的 H.264（yuv420p）：畫面直接沿用，不重新壓縮
    if re.search(r'Video: h264\b[^\n]*yuv420p', info):
        vcodec = ['-c:v', 'copy']
    else:
        vcodec = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p']
    # 音訊用 MP3 44.1 kHz 立體聲：與一般 mp3 音檔相同，播放相容性最好
    cmd = [ff, '-y', '-v', 'error', '-i', src, '-map', '0:v:0?', '-map', '0:a:0?', *vcodec,
           '-c:a', 'libmp3lame', '-b:a', '320k', '-ar', '44100', '-ac', '2', '-movflags', '+faststart', dest]
    p = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, text=True, encoding='utf-8', errors='replace')
    if p.returncode != 0 or not os.path.exists(dest):
        raise RuntimeError('轉檔失敗：' + (p.stderr.strip().splitlines() or ['未知錯誤'])[-1])
    return dest


def safe_name(name):
    name = os.path.basename(str(name or 'file'))
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', name).strip() or 'file'
    return name[:160]


# ============================================================
# HTTP
# ============================================================
class Handler(BaseHTTPRequestHandler):
    server_version = 'SubtitleTool/' + VERSION

    def log_message(self, fmt, *a):
        pass

    def _origin_ok(self):
        host = (self.headers.get('Host') or '').split(':')[0]
        if host not in ('127.0.0.1', 'localhost'):
            return False
        org = self.headers.get('Origin')
        if org and not re.match(r'^http://(127\.0\.0\.1|localhost):\d+$', org):
            return False
        return True

    def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n).decode('utf-8') or '{}') if n else {}

    def do_GET(self):
        global LAST_SEEN
        LAST_SEEN = time.time()
        if not self._origin_ok():
            return self._send(403, {'error': 'forbidden'})
        path = urllib.parse.urlparse(self.path).path
        if path in ('/', '/index.html'):
            if not os.path.exists(HTML):
                return self._send(404, '找不到 easysub.html', 'text/plain; charset=utf-8')
            return self._send(200, open(HTML, 'rb').read(), 'text/html; charset=utf-8')
        if path == '/api/ping':
            return self._send(200, {'app': APP_ID, 'version': VERSION})
        if path == '/api/status':
            return self._send(200, status())
        if path == '/api/job':
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return self._send(200, JOB.dump(full='full' in q) if JOB else {'state': 'none'})
        if path.startswith('/out/'):
            # 讀取輸出資料夾裡的檔案（讓介面可以直接開啟結果）
            rel = urllib.parse.unquote(path[5:])
            full = os.path.abspath(os.path.join(OUT_ROOT, rel))
            if not full.startswith(os.path.abspath(OUT_ROOT)) or not os.path.isfile(full):
                return self._send(404, {'error': 'not found'})
            return self._send(200, open(full, 'rb').read(), 'application/octet-stream')
        if path.startswith('/media/'):
            # 轉檔後的影片（cache/uploads）
            full = os.path.abspath(os.path.join(UPLOADS, safe_name(urllib.parse.unquote(path[7:]))))
            if not os.path.isfile(full):
                return self._send(404, {'error': 'not found'})
            return self._send(200, open(full, 'rb').read(), 'video/mp4')
        return self._send(404, {'error': 'not found'})

    def do_POST(self):
        global LAST_SEEN
        LAST_SEEN = time.time()
        if not self._origin_ok():
            return self._send(403, {'error': 'forbidden'})
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == '/api/upload':
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                name = safe_name(q.get('name', ['audio'])[0])
                os.makedirs(UPLOADS, exist_ok=True)
                dest = os.path.join(UPLOADS, name)
                n = int(self.headers.get('Content-Length') or 0)
                with open(dest, 'wb') as f:
                    left = n
                    while left > 0:
                        b = self.rfile.read(min(left, 1 << 20))
                        if not b:
                            break
                        f.write(b)
                        left -= len(b)
                return self._send(200, {'path': dest})
            if path == '/api/transcode':
                req = self._json()
                src = os.path.abspath(req.get('path') or '')
                if not src.startswith(os.path.abspath(UPLOADS)) or not os.path.isfile(src):
                    return self._send(400, {'error': '找不到上傳的影片'})
                dest = transcode(src)
                return self._send(200, {'path': dest, 'url': '/media/' + urllib.parse.quote(os.path.basename(dest))})
            if path == '/api/install':
                start_job('install', job_install)
                return self._send(200, {'ok': True})
            if path == '/api/models':
                start_job('models', job_models)
                return self._send(200, {'ok': True})
            if path == '/api/auto':
                req = self._json()
                if not req.get('audio') or not os.path.exists(req['audio']):
                    return self._send(400, {'error': '找不到上傳的音檔'})
                if not req.get('lyrics'):
                    return self._send(400, {'error': '沒有歌詞'})
                start_job('auto', lambda job: job_auto(job, req))
                return self._send(200, {'ok': True})
            if path == '/api/save':
                req = self._json()
                folder = os.path.join(OUT_ROOT, safe_name(req.get('folder') or '手動輸出'))
                if req.get('sub'):
                    folder = os.path.join(folder, safe_name(req['sub']))
                os.makedirs(folder, exist_ok=True)
                dest = os.path.join(folder, safe_name(req.get('name')))
                data = req.get('content', '')
                if dest.lower().endswith('.ssa'):
                    # cySub 讀取的 .ssa 為 UTF-16 LE（含 BOM）
                    with open(dest, 'wb') as f:
                        f.write(('﻿' + data.lstrip('﻿')).encode('utf-16-le'))
                    return self._send(200, {'path': dest})
                with open(dest, 'w', encoding='utf-8-sig' if dest.lower().endswith(('.ass', '.txt')) else 'utf-8', newline='') as f:
                    f.write(data.lstrip('﻿'))
                return self._send(200, {'path': dest})
            if path == '/api/open':
                req = self._json()
                target = req.get('path') or OUT_ROOT
                target = os.path.abspath(target)
                if not (target.startswith(os.path.abspath(OUT_ROOT)) or target == HERE):
                    return self._send(403, {'error': 'forbidden'})
                os.makedirs(target, exist_ok=True) if not os.path.splitext(target)[1] else None
                if os.name == 'nt':
                    os.startfile(target)
                else:
                    subprocess.Popen(['xdg-open', target])
                return self._send(200, {'ok': True})
            if path == '/api/shortcut':
                create_shortcut()
                return self._send(200, {'ok': True})
            if path == '/api/quit':
                self._send(200, {'ok': True})
                threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
                return
        except Exception as e:
            print(traceback.format_exc(), flush=True)
            return self._send(500, {'error': str(e)})
        return self._send(404, {'error': 'not found'})


def find_running():
    import urllib.request
    for p in PORTS:
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{p}/api/ping', timeout=0.4) as r:
                if json.loads(r.read().decode()).get('app') == APP_ID:
                    return p
        except Exception:
            continue
    return None


def idle_watch():
    # 沒有任何頁面連線超過 45 分鐘、也沒有工作在跑，就自動結束
    while True:
        time.sleep(60)
        busy = JOB is not None and JOB.state == 'running'
        if not busy and time.time() - LAST_SEEN > 45 * 60:
            os._exit(0)


def main():
    os.chdir(HERE)
    running = find_running()
    if running:
        webbrowser.open(f'http://127.0.0.1:{running}/')
        return
    srv = None
    for p in PORTS:
        try:
            srv = ThreadingHTTPServer(('127.0.0.1', p), Handler)
            break
        except OSError:
            continue
    if not srv:
        raise SystemExit('找不到可用的連接埠')
    port = srv.server_address[1]
    # 舊版資料夾的模型直接沿用（背景複製）
    def _adopt():
        try:
            sys.path.insert(0, HERE)
            import auto_karaoke as _ak
            _ak.adopt_models()
        except Exception:
            print(traceback.format_exc(), flush=True)
    threading.Thread(target=_adopt, daemon=True).start()
    # 第一次啟動：自動在桌面建立捷徑
    flag = os.path.join(HERE, 'cache', '.shortcut_done')
    if os.name == 'nt' and not os.path.exists(flag):
        try:
            create_shortcut()
            os.makedirs(os.path.dirname(flag), exist_ok=True)
            open(flag, 'w').write('1')
        except Exception:
            print(traceback.format_exc(), flush=True)
    print(f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] easysub 本機引擎 http://127.0.0.1:{port}/', flush=True)
    threading.Thread(target=idle_watch, daemon=True).start()
    if '--no-browser' not in sys.argv:
        threading.Timer(0.4, lambda: webbrowser.open(f'http://127.0.0.1:{port}/')).start()
    srv.serve_forever()


if __name__ == '__main__':
    main()
