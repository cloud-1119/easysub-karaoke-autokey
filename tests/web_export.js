// 在 Node 裡載入 easysub.html 內嵌的腳本，對同一份歌詞資料呼叫 buildSubtitleFile，
// 把結果印到 stdout。用來比對網頁版與命令列版的匯出（tasks 1.1 / 3.2）。
//
// 用法：
//   node tests/web_export.js <lines.json> <ass|ssa>
//   node tests/web_export.js --encode-test   （檢查 .ssa 的 UTF-16 LE 位元組，tasks 3.3）
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(ROOT, 'easysub.html'), 'utf8');
const m = html.match(/<script>([\s\S]*?)<\/script>/g);
if (!m) throw new Error('找不到內嵌腳本');
// 取最大的那段（主程式）
const code = m.map((s) => s.replace(/^<script>|<\/script>$/g, '')).sort((a, b) => b.length - a.length)[0];

// 最小 DOM 替身：讓頂層程式能跑，但不執行 init()（readyState 保持 loading）
function stub() {
  const fn = function () {
    return stub();
  };
  return new Proxy(fn, {
    get: (t, k) => {
      if (k === Symbol.toPrimitive) return () => '';
      if (k === Symbol.iterator) return function* () {};
      if (k === 'then') return undefined;
      if (k in t) return t[k];
      return stub();
    },
    apply: () => stub(),
    construct: () => stub(),
    set: () => true,
  });
}
const sandbox = {
  console,
  document: new Proxy({ readyState: 'loading', addEventListener() {}, createElement: () => stub() }, { get: (t, k) => (k in t ? t[k] : stub()) }),
  window: null,
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  navigator: {},
  location: { protocol: 'file:', hostname: '', href: 'file:///' },
  setTimeout,
  clearTimeout,
  setInterval() {},
  requestAnimationFrame() {},
  URL,
  TextEncoder,
  TextDecoder,
  Blob: class {},
  fetch: async () => ({}),
  performance: { now: () => 0 },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
try {
  vm.runInContext(code + '\n;globalThis.__api = { buildSubtitleFile, newProject, encodeSubtitleBytes };', sandbox, { filename: 'easysub-inline.js' });
} catch (e) {
  console.error('載入腳本失敗：', e && e.stack);
  process.exit(2);
}
const api = sandbox.__api;

if (process.argv[2] === '--encode-test') {
  const bytes = Buffer.from(api.encodeSubtitleBytes('x.ssa', '[Script Info]\r\n'));
  const head = bytes.subarray(0, 2).toString('hex');
  const decoded = bytes.toString('utf16le').replace(/^﻿/, '');
  console.log(JSON.stringify({ head, decoded }));
  process.exit(0);
}

const [, , linesPath, fmt = 'ass', flag] = process.argv;
const data = JSON.parse(fs.readFileSync(linesPath, 'utf8'));
const p = api.newProject();
p.info.playResX = data.resx;
p.info.playResY = data.resy;
p.info.title = 'baseline';
p.lines = data.lines.map((ln, i) => ({ id: 'l' + i, style: ln.style, start: ln.start, end: ln.end, syls: ln.syls.map((s) => ({ t: s.t, r: s.r || '', s: s.s, e: s.e })) }));
const r = api.buildSubtitleFile(p, fmt, flag !== '--no-comments');
process.stdout.write('﻿' + r.text);
