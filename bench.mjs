// Does trimming an idle app (memory.reclaim) help? Runs a throwaway headless Chromium in its own scope.
// usage: node bench.mjs [--smoke | --selftest]
import { execFileSync, spawn } from 'node:child_process';
import { appendFileSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

const smoke = process.argv.includes('--smoke');
const TABS = smoke ? 2 : 6, MB_PER_TAB = 50, REPS = smoke ? 1 : 6, PRESSURE_REPS = smoke ? 1 : 5;
const IDLE_S = smoke ? 3 : 15, SETTLE_S = smoke ? 3 : 20;
const OUT = join(import.meta.dirname, smoke ? 'smoke.jsonl' : 'results.jsonl');

const sleep = (s) => new Promise((r) => setTimeout(r, s * 1000));
const read = (p) => readFileSync(p, 'utf8');
const num = (text, re) => Number(text.match(re)[1]);
const avail = () => num(read('/proc/meminfo'), /MemAvailable:\s+(\d+)/) / 1024;
const zram = () => Number(read('/sys/block/zram0/mm_stat').trim().split(/\s+/)[2]) / 2 ** 20;
const psiFull = () => num(read('/proc/pressure/memory'), /full .*total=(\d+)/) / 1000; // ms
const median = (a) => { const s = [...a].sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

// Half text-like objects, half partly random bytes, so compression is realistic rather than all zeros.
const page = `<!doctype html><body><script>
const W='memory page kernel window browser tab idle process swap cache render node value'.split(' ');
const word=()=>W[Math.random()*W.length|0]+(Math.random()*1e6|0);
window.keep=[];
for(let i=0;i<${MB_PER_TAB * 500};i++)keep.push(JSON.parse(JSON.stringify({id:i,t:Array.from({length:60},word).join(' ')})));
window.bin=new Uint8Array(${MB_PER_TAB / 2}*1048576);
for(let o=0;o<bin.length;o+=4096)crypto.getRandomValues(bin.subarray(o,o+1200));
for(let i=0;i<1500;i++)document.body.append(Object.assign(document.createElement('p'),{textContent:keep[i].t}));
window.touch=()=>{let s=0;for(const k of keep)s+=k.t.charCodeAt(0)+k.id;for(let o=0;o<bin.length;o+=4096)s+=bin[o];return s};
document.title='ready';
</script>`;

async function cdp(url) {
  const ws = new WebSocket(url);
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
  let id = 0; const waiting = new Map();
  ws.onmessage = (e) => { const m = JSON.parse(e.data); const w = waiting.get(m.id); if (w) { waiting.delete(m.id); m.error ? w[1](new Error(m.error.message)) : w[0](m.result); } };
  return {
    send: (method, params = {}) => new Promise((ok, no) => {
      const n = ++id; const timer = setTimeout(() => no(new Error('timeout ' + method)), 120000);
      waiting.set(n, [(v) => { clearTimeout(timer); ok(v); }, no]);
      ws.send(JSON.stringify({ id: n, method, params }));
    }),
    close: () => ws.close(),
  };
}

async function startBrowser(unit) {
  const dir = mkdtempSync(join(tmpdir(), 'appsleep-'));
  writeFileSync(join(dir, 'p.html'), page);
  const proc = spawn('systemd-run', ['--user', '--scope', '--quiet', `--unit=${unit}`,
    'env', 'DBUS_SESSION_BUS_ADDRESS=disabled:', 'chromium', '--headless=new', // no bus: stops Chromium moving itself to another scope
    `--user-data-dir=${join(dir, 'profile')}`, '--remote-debugging-port=0', '--no-first-run', 'about:blank'], { stdio: 'ignore' });
  const stop = async () => {
    try { execFileSync('systemctl', ['--user', 'stop', `${unit}.scope`]); } catch {}
    try { execFileSync('pkill', ['-f', dir]); } catch {}
    await sleep(1);
    rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  };
  try {
    const portFile = join(dir, 'profile', 'DevToolsActivePort');
    for (let i = 0; !existsSync(portFile); i++) { if (i > 150 || proc.exitCode) throw new Error('chromium did not start'); await sleep(0.2); }
    await sleep(0.5);
    const [port, path] = read(portFile).split('\n');
    const browser = await cdp(`ws://127.0.0.1:${port}${path}`);
    const tabs = [];
    for (let i = 0; i < TABS; i++) {
      const { targetId } = await browser.send('Target.createTarget', { url: `file://${join(dir, 'p.html')}?${i}` });
      const tab = await cdp(`ws://127.0.0.1:${port}/devtools/page/${targetId}`);
      for (let j = 0; ; j++) {
        const r = await tab.send('Runtime.evaluate', { expression: 'document.title' });
        if (r.result.value === 'ready') break;
        if (j > 300) throw new Error('page did not load'); await sleep(0.2);
      }
      tabs.push({ targetId, tab });
    }
    const group = read(`/proc/${proc.pid}/cgroup`).trim().split('::')[1];
    if (!group.endsWith(`${unit}.scope`)) throw new Error('unexpected cgroup ' + group); // never trim anything but our own scope
    const outside = execFileSync('pgrep', ['-f', dir], { encoding: 'utf8' }).trim().split('\n')
      .filter((p) => { try { return !read(`/proc/${p}/cgroup`).includes(group); } catch { return false; } });
    if (outside.length) throw new Error('browser processes outside our scope: ' + outside);
    return { browser, tabs, cg: '/sys/fs/cgroup' + group, stop };
  } catch (e) { await stop(); throw e; }
}

function snapshot(cg) {
  const stat = read(`${cg}/memory.stat`);
  return {
    avail: avail(), zram: zram(),
    group: Number(read(`${cg}/memory.current`)) / 2 ** 20,
    swap: Number(read(`${cg}/memory.swap.current`)) / 2 ** 20,
    refaults: num(stat, /workingset_refault_anon (\d+)/) + num(stat, /workingset_refault_file (\d+)/),
  };
}

function reclaim(cg, arm) {
  if (arm === 'none') return 0;
  const bytes = Math.floor(Number(read(`${cg}/memory.current`)) * (arm === 'half' ? 0.5 : 1));
  const t = performance.now();
  try { writeFileSync(`${cg}/memory.reclaim`, String(bytes)); } catch (e) { if (e.code !== 'EAGAIN') throw e; } // EAGAIN = reclaimed less than asked
  return performance.now() - t;
}

// Per tab: time to show it (screenshot) and to read all of its data again.
async function wake(browser, tabs) {
  const show = [], full = [];
  for (const { targetId, tab } of tabs) {
    const t = performance.now();
    await browser.send('Target.activateTarget', { targetId });
    await tab.send('Page.captureScreenshot', { format: 'jpeg', quality: 50 });
    show.push(performance.now() - t);
    await tab.send('Runtime.evaluate', { expression: 'touch()' });
    full.push(performance.now() - t);
  }
  return { show, full };
}

// Another app suddenly needs memory. Stops early if the machine stalls, to protect the user's apps.
const HOG = `
import os,sys,time,re
keep=[];t=time.time();got=0
for i in range(int(sys.argv[1])//64):
    keep.append(bytearray(os.urandom(24<<20))+bytearray(40<<20));got+=64
    if float(re.search(r'full avg10=([\\d.]+)',open('/proc/pressure/memory').read())[1])>20: break
print(time.time()-t,got)
`;
function hog(mb) {
  const [s, got] = execFileSync('systemd-run', ['--user', '--scope', '--quiet', 'python3', '-I', '-c', HOG, String(mb)], { encoding: 'utf8', timeout: 120000 }).trim().split(' ').map(Number);
  return { hogSeconds: s, hogMB: got };
}

async function trial(phase, arm, rep, hogMB) {
  const b = await startBrowser(`appsleep-${process.pid}-${phase}-${arm}-${rep}`);
  try {
    await wake(b.browser, b.tabs); // first pass warms up rendering so it isn't counted later
    await sleep(IDLE_S);
    const before = snapshot(b.cg);
    const reclaimMs = reclaim(b.cg, arm);
    await sleep(SETTLE_S);
    const after = snapshot(b.cg);
    let pressure = {};
    if (phase === 'pressure') {
      const p = psiFull(), size = hogMB ?? Math.round(before.avail + 200);
      pressure = { ...hog(size), stallMs: psiFull() - p };
      await sleep(5);
    }
    const w = await wake(b.browser, b.tabs);
    const end = snapshot(b.cg);
    const row = { phase, arm, rep, before, after, end, reclaimMs, ...pressure, show: w.show, full: w.full };
    appendFileSync(OUT, JSON.stringify(row) + '\n');
    console.log(phase, arm, rep, `gain=${(after.avail - before.avail).toFixed(0)}M show=${median(w.show).toFixed(0)}ms`, pressure.hogSeconds ?? '');
    return row;
  } finally { await b.stop(); await sleep(smoke ? 1 : 5); }
}

if (process.argv.includes('--selftest')) {
  console.assert(median([3, 1, 2]) === 2 && median([4, 1, 2, 3]) === 2.5, 'median');
  console.assert(num('full avg10=0 total=5000', /full .*total=(\d+)/) === 5000, 'num');
  console.log('ok'); process.exit(0);
}
writeFileSync(OUT, '');
for (let r = 0; r < REPS; r++) {
  const arms = ['none', 'half', 'full'];
  for (const arm of [...arms.slice(r % 3), ...arms.slice(0, r % 3)]) await trial('idle', arm, r); // rotate order to cancel drift
}
let hogMB; // same size for every pressure trial
for (let r = 0; r < PRESSURE_REPS; r++) {
  for (const arm of r % 2 ? ['full', 'none'] : ['none', 'full']) {
    if (avail() < 1000) { console.log('skipped: under 1000M available'); continue; }
    const row = await trial('pressure', arm, r, hogMB);
    hogMB ??= Math.round(row.before.avail + 200);
  }
}

const rows = read(OUT).trim().split('\n').map(JSON.parse);
const table = [];
for (const phase of ['idle', 'pressure']) for (const arm of ['none', 'half', 'full']) {
  const g = rows.filter((x) => x.phase === phase && x.arm === arm);
  if (!g.length) continue;
  const m = (f) => Math.round(median(g.map(f)) * 10) / 10;
  table.push({
    phase, arm, n: g.length,
    availGainMB: m((x) => x.after.avail - x.before.avail),
    groupDropMB: m((x) => x.before.group - x.after.group),
    zramAddMB: m((x) => x.after.zram - x.before.zram),
    showMs: m((x) => median(x.show)), worstShowMs: Math.round(Math.max(...g.flatMap((x) => x.show))),
    fullMs: m((x) => median(x.full)), reclaimMs: m((x) => x.reclaimMs),
    refaults: m((x) => x.end.refaults - x.before.refaults),
    ...(phase === 'pressure' && { hogS: m((x) => x.hogSeconds), stallMs: m((x) => x.stallMs), hogMB: m((x) => x.hogMB) }),
  });
}
console.table(table);
writeFileSync(join(dirname(OUT), smoke ? 'smoke-summary.json' : 'summary.json'), JSON.stringify(table, null, 1));
