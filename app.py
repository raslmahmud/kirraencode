#!/usr/bin/env python3
"""KirraEncode - safe multi-box x265 encoding dashboard.

Shows each worker's current file and done/fail/skip counts by reading
worker logs over SSH, with optional start/stop/restart controls per worker
(configured as shell commands, typically ssh). The bash scripts stay the
encoding engine. Python standard library only, no dependencies.

WARNING: controls have no login. Run on a trusted LAN only, never
port-forward this dashboard.

Usage:
  python3 app.py [--config config.json] [--port 8765] [--demo]
"""
import argparse, json, re, subprocess, sys, threading, time
from datetime import datetime
try:
    from zoneinfo import ZoneInfo
    LOG_TZ = ZoneInfo('Australia/Melbourne')
except Exception:  # noqa: BLE001
    LOG_TZ = None
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent

DEMO_WORKERS = [
    {"name": "Worker 1 - Priority TV", "host": "demo", "status": "encoding",
     "current": "Example Show/S01E04.mkv", "done": 42, "fail": 0, "skip": 7,
     "saved_bytes": 18_400_000_000, "progress": {"total": 120, "completed": 49, "temp_bytes": 412_000_000}, "current_elapsed_s": 754,
     "recent": ["DONE Example Show/S01E03.mkv", "START Example Show/S01E04.mkv"], "controls": ["stop", "restart"]},
    {"name": "Worker 2 - Other TV", "host": "demo", "status": "encoding",
     "current": "Example Series/S01E02.mkv", "done": 18, "fail": 1, "skip": 3,
     "saved_bytes": 6_200_000_000, "progress": {"total": 640, "completed": 210, "temp_bytes": 96_000_000}, "current_elapsed_s": 301,
     "recent": ["DONE Example Series/S01E01.mkv", "START Example Series/S01E02.mkv"]},
    {"name": "Worker 3 - Movies", "host": "demo", "status": "encoding",
     "current": "Example Movie (2020).mkv", "done": 5, "fail": 0, "skip": 11,
     "saved_bytes": 4_900_000_000, "progress": {"total": 149, "completed": 16, "temp_bytes": 780_000_000}, "current_elapsed_s": 1490,
     "recent": ["SKIP-HEVC Example.Movie.2020.mkv", "START Example Movie (2020).mkv"]},
]

def parse_log(text):
    done = fail = skip = saved = 0
    current = None
    current_started = None
    current_size = None
    sizes = {}
    recent = []
    for line in text.splitlines():
        m = re.search(r"START .*? (\S.*?)(?: codec=| size=|$)", line)
        if line.startswith("START ") or " START " in line:
            sm = re.search(r"size=(\d+)", line)
            path = re.sub(r"^START \d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", "", line)
            path = re.sub(r" codec=.*$", "", path)
            current = path
            tm = re.search(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", line)
            current_started = tm.group(1) if tm else None
            current_size = int(sm.group(1)) if sm else None
            if sm:
                sizes[path] = int(sm.group(1))
        elif line.startswith("DONE "):
            done += 1
            nm = re.search(r"newsize=(\d+)", line)
            path = re.sub(r"^DONE \d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", "", line)
            path = re.sub(r" newsize=.*$", "", path)
            path = path.split(" -> ")[0]
            if nm and path in sizes:
                saved += max(0, sizes[path] - int(nm.group(1)))
            if current and path in current:
                current = None; current_started = None; current_size = None
        elif line.startswith("FAIL"):
            fail += 1
            if current and current.split("/")[-1] in line:
                current = None; current_started = None; current_size = None
        elif line.startswith("RUN-START") or line.startswith("ALL-DONE"):
            current = None; current_started = None; current_size = None
        elif line.startswith("SKIP"):
            skip += 1
        if line.strip():
            recent.append(line.strip())
    return {"current": current, "current_started": current_started, "current_size": current_size, "done": done, "fail": fail, "skip": skip,
            "saved_bytes": saved, "recent": recent[-8:]}

def public_worker(w, info):
    out = {k: v for k, v in w.items() if not k.endswith("_cmd")}
    out.update(info)
    out["controls"] = [a for a in ("start", "stop", "restart")
                       if w.get(a + "_cmd")]
    return out

def fetch_worker(w):
    """Read a worker log. w['log_cmd'] is a shell command run locally
    (typically an ssh command) that prints the log tail."""
    try:
        out = subprocess.run(w["log_cmd"], shell=True, capture_output=True,
                             text=True, timeout=20)
        if out.returncode != 0:
            return public_worker(w, {"status": "unreachable", "current": None,
                    "done": 0, "fail": 0, "skip": 0, "saved_bytes": 0,
                    "recent": [(out.stderr or "log command failed").strip()[-200:]]})
        info = enrich_progress(w, parse_log(out.stdout))
        status = "encoding" if info["current"] else "idle / finished"
        if info.get("current_elapsed_s", 0) > 8 * 3600:
            status = "stalled? no finish for 8h+ - check worker"
        return public_worker(w, {"status": status, **info})
    except Exception as e:  # noqa: BLE001 - dashboard must not crash
        return public_worker(w, {"status": "error", "current": None, "done": 0,
                "fail": 0, "skip": 0, "saved_bytes": 0, "recent": [str(e)]})

_cache = {}
_cache_lock = threading.Lock()
_refreshing = set()

def _refresh_cmd(cmd):
    try:
        out = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60)
        data = json.loads(out.stdout) if out.returncode == 0 else None
    except Exception:  # noqa: BLE001
        data = None
    with _cache_lock:
        if data is not None or cmd not in _cache:
            _cache[cmd] = (time.time(), data)
        _refreshing.discard(cmd)

def cached_cmd(cmd, ttl):
    """JSON command result, stale-while-revalidate: NEVER blocks a request.

    Progress counts walk big SMB trees and swap status goes over SSH, so
    running them inline made /api/workers take 5-20s+ and the page sat on
    "Loading". Return the last known value instantly and refresh in a
    background thread when it is older than ttl."""
    now = time.time()
    with _cache_lock:
        hit = _cache.get(cmd)
        stale = hit is None or now - hit[0] >= ttl
        if stale and cmd not in _refreshing:
            _refreshing.add(cmd)
            threading.Thread(target=_refresh_cmd, args=(cmd,), daemon=True).start()
    return hit[1] if hit else None

_workers_cache = {"ts": 0, "payload": None}
_workers_lock = threading.Lock()

def refresh_workers():
    """Fetch all worker logs in parallel and cache the payload."""
    from concurrent.futures import ThreadPoolExecutor
    cfg = Handler.workers_cfg
    with ThreadPoolExecutor(max_workers=max(1, len(cfg))) as ex:
        workers = list(ex.map(fetch_worker, cfg))
    payload = [{**w, "saved": human(w.get("saved_bytes", 0))} for w in workers]
    with _workers_lock:
        _workers_cache["ts"] = time.time()
        _workers_cache["payload"] = payload
    return payload

def workers_payload():
    """Cached workers, instant. Placeholder cards until first refresh lands."""
    with _workers_lock:
        payload = _workers_cache["payload"]
    if payload is not None:
        return payload
    return [{**public_worker(w, {"status": "loading", "current": None,
             "done": 0, "fail": 0, "skip": 0, "saved_bytes": 0, "recent": []}),
             "saved": human(0)} for w in Handler.workers_cfg]

def _workers_loop():
    while True:
        try:
            refresh_workers()
        except Exception:  # noqa: BLE001 - keep serving stale cache
            pass
        time.sleep(10)

def enrich_progress(w, info):
    if w.get("progress_cmd"):
        prog = cached_cmd(w["progress_cmd"], 180)
        if isinstance(prog, dict):
            info["progress"] = prog
    started = info.get("current_started")
    if started and info.get("current"):
        try:
            begun = datetime.strptime(started, "%Y-%m-%d %H:%M:%S")
            if LOG_TZ:
                begun = begun.replace(tzinfo=LOG_TZ)
                info["current_elapsed_s"] = max(0, int(
                    (datetime.now(LOG_TZ) - begun).total_seconds()))
            else:
                info["current_elapsed_s"] = max(0, int(
                    (datetime.now() - begun).total_seconds()))
        except ValueError:
            pass
    return info

def run_control(index, action):
    if Handler.demo:
        return {"ok": True, "message": f"demo: {action} worker {index} (simulated)"}
    if action not in ("start", "stop", "restart"):
        return {"ok": False, "message": "unknown action"}
    if not (0 <= index < len(Handler.workers_cfg)):
        return {"ok": False, "message": "unknown worker"}
    cmd = Handler.workers_cfg[index].get(action + "_cmd")
    if not cmd:
        return {"ok": False, "message": f"no {action}_cmd configured for this worker"}
    try:
        out = subprocess.run(cmd, shell=True, capture_output=True,
                             text=True, timeout=60)
        msg = (out.stdout + out.stderr).strip()[-300:]
        return {"ok": out.returncode == 0,
                "message": msg or f"{action} sent"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}

def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>KirraEncode</title>
<link rel="icon" type="image/webp" href="/icon.webp">
<style>
:root{color-scheme:light dark;--accent:#7c3aed}
body{font-family:system-ui,sans-serif;margin:0;padding:20px;max-width:1100px;margin-inline:auto}
h1{margin:0 0 4px} .sub{opacity:.7;margin-bottom:20px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}
.card{border:1px solid color-mix(in srgb,currentColor 20%,transparent);border-radius:14px;padding:16px}
.card h2{margin:0 0 2px;font-size:1.05rem}
.status{font-weight:600;color:var(--accent)}
.current{word-break:break-all;opacity:.85;margin:10px 0;min-height:2.4em}
.nums{display:flex;gap:16px;flex-wrap:wrap}
.nums b{font-size:1.3rem;display:block}
.nums span{opacity:.65;font-size:.8rem}
pre{white-space:pre-wrap;word-break:break-all;font-size:.72rem;opacity:.75;
 border-top:1px solid color-mix(in srgb,currentColor 15%,transparent);padding-top:10px}
button{background:var(--accent);color:#fff;border:0;border-radius:8px;padding:8px 16px;cursor:pointer}
.controls{display:flex;gap:8px;margin-top:12px}
.controls button{background:transparent;color:var(--accent);border:1px solid var(--accent);padding:6px 14px}
.controls button:disabled{opacity:.4;cursor:wait}
.bar{height:14px;border-radius:7px;background:color-mix(in srgb,currentColor 14%,transparent);overflow:hidden;margin:6px 0 4px}
.bar>i{display:block;height:100%;background:var(--accent);border-radius:7px;transition:width .6s}
.bar.indet>i{width:35%;animation:slide 1.6s ease-in-out infinite alternate}
@keyframes slide{from{margin-left:0}to{margin-left:65%}}
.barlabel{font-size:.82rem;opacity:.8}
.swap{margin-top:22px}
.swap .card{margin-bottom:12px}
</style></head><body>
<h1><img src="/icon.webp" alt="" width="44" height="44" style="vertical-align:-10px;border-radius:10px"> KirraEncode</h1>
<div class="sub">Safe multi-box x265 encoding &middot; originals untouched &middot;
<span id="when"></span> <button onclick="load()">Refresh</button></div>
<div class="grid" id="grid">Loading&hellip;</div>
<div class="swap" id="swap"></div>
<script>
const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function fmtDur(s){ if(s==null) return ''; s=+s; const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;
  return h?`${h}h ${m}m`:m?`${m}m ${x}s`:`${x}s`; }
function fmtBytes(n){ if(n==null) return ''; const u=['B','KB','MB','GB','TB']; let i=0;
  while(Math.abs(n)>=1024&&i<4){n/=1024;i++;} return n.toFixed(1)+' '+u[i]; }
function bars(w){
  let h='';
  const p=w.progress;
  if(p && p.total>0){
    const pct=Math.min(100, Math.round(100*p.completed/p.total));
    h+=`<div class="barlabel">Overall: <b>${p.completed} / ${p.total}</b> x265 outputs ready (${pct}%) &middot; rest already HEVC / skipped</div>
        <div class="bar"><i style="width:${pct}%"></i></div>`;
  }
  if(w.current){
    const bits=[];
    if(w.current_elapsed_s!=null) bits.push('elapsed '+fmtDur(w.current_elapsed_s));
    if(p && p.temp_bytes!=null) bits.push('temp '+fmtBytes(p.temp_bytes));
    if(w.current_size) bits.push('original '+fmtBytes(w.current_size));
    h+=`<div class="barlabel">Current file${bits.length?' &middot; '+bits.join(' &middot; '):''}</div>
        <div class="bar indet"><i></i></div>`;
  }
  return h;
}
const INITIAL = /*__INITIAL__*/null;
function render(data){
  document.getElementById('when').textContent = 'updated ' + new Date().toLocaleTimeString();
  document.getElementById('grid').innerHTML = data.map((w,i) => `
   <div class="card"><h2>${esc(w.name)}</h2><div class="status">${esc(w.status)}</div>
   <div class="current">${w.current ? 'Encoding: ' + esc(w.current) : 'No file in progress'}</div>
   ${bars(w)}
   <div class="nums">
     <div><b>${w.done}</b><span>done</span></div>
     <div><b>${w.fail}</b><span>failed</span></div>
     <div><b>${w.skip}</b><span>skipped</span></div>
     <div><b>${esc(w.saved)}</b><span>saved</span></div>
   </div>
   ${(w.controls&&w.controls.length)?`<div class="controls">${w.controls.map(a=>`<button onclick="control(${i},'${a}',this)">${a[0].toUpperCase()+a.slice(1)}</button>`).join('')}</div>`:''}
   <pre>${esc((w.recent||[]).join('\\n'))}</pre></div>`).join('');
}
let loading = false;
async function load(){
  if(loading) return; loading = true;
  try{
  const r = await fetch('/api/workers', {signal: AbortSignal.timeout(10000)});
  render(await r.json());
  try{
    const sr = await fetch('/api/swap'); const sw = await sr.json();
    const trees = sw.trees || {};
    const names = Object.keys(trees);
    document.getElementById('swap').innerHTML = names.length ?
      `<h2>Swap into library</h2>` + names.map(t=>{ const v=trees[t];
        const pct = v.status==='done' ? 100 : v.status==='swapping' ? 50 : 0;
        return `<div class="card"><h2>${esc(t)}</h2><div class="status">${esc(v.label||v.status)}</div>
        <div class="bar"><i style="width:${pct}%"></i></div>
        <div class="barlabel">${esc(v.detail||'')}${v.holding_bytes!=null?' &middot; holding '+fmtBytes(v.holding_bytes):''}${v.updated?' &middot; '+esc(v.updated):''}</div></div>`;}).join('')
      : '';
  }catch(e){ document.getElementById('swap').innerHTML=''; }
  }catch(e){
    const g = document.getElementById('grid');
    if(g.textContent.includes('Loading'))
      g.innerHTML = '<div class="card">Could not load workers (' + esc(e.message) + '). Retrying automatically&hellip;</div>';
  }finally{ loading = false; }
}
async function control(i, action, btn){
  if(!confirm(action + ' this worker?')) return;
  btn.disabled = true; btn.textContent = 'Working...';
  try{
    const r = await fetch(`/api/workers/${i}/${action}`, {method:'POST', headers:{'X-KirraEncode':'1'}});
    const d = await r.json();
    alert(d.message || (d.ok ? 'Done' : 'Failed'));
  }catch(e){ alert('Request failed: ' + e); }
  load();
}
if(INITIAL) render(INITIAL);
load(); setTimeout(load, 4000); setTimeout(load, 10000); setInterval(load, 20000);
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    workers_cfg = []
    swap_status_cmd = None
    demo = False

    def log_message(self, *args):
        pass

    def do_POST(self):
        m = re.fullmatch(r"/api/workers/(\d+)/(start|stop|restart)", self.path)
        if self.headers.get("X-KirraEncode") != "1":
            # Blocks cross-site form/fetch posts from other websites to the
            # LAN dashboard; the dashboard's own buttons send this header.
            self.send_response(403); body = b"missing X-KirraEncode header"
        elif not m:
            self.send_response(404); body = b"not found"
        else:
            result = run_control(int(m.group(1)), m.group(2))
            body = json.dumps(result).encode()
            self.send_response(200 if result["ok"] else 400)
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/swap":
            if self.demo:
                payload = {"trees": {"TV-Series": {"status": "pending",
                    "label": "Waiting for workers to finish",
                    "detail": "Originals move to holding, nothing deleted."}}}
            elif self.swap_status_cmd:
                payload = cached_cmd(self.swap_status_cmd, 60) or {"trees": {}}
            else:
                payload = {"trees": {}}
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        elif self.path == "/api/workers":
            if self.demo:
                payload = [{**w, "saved": human(w.get("saved_bytes", 0))}
                           for w in DEMO_WORKERS]
            else:
                payload = workers_payload()
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        elif self.path == "/icon.webp":
            icon = ROOT / "assets" / "icon.webp"
            if icon.exists():
                body = icon.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/webp")
                self.send_header("Cache-Control", "public, max-age=86400")
            else:
                self.send_response(404); body = b"not found"
        elif self.path in ("/", "/index.html"):
            # Server-render first paint: embed cached workers so cards show
            # instantly even before the first /api/workers fetch returns.
            if self.demo:
                initial = [{**w, "saved": human(w.get("saved_bytes", 0))}
                           for w in DEMO_WORKERS]
            else:
                initial = workers_payload()
            body = PAGE.replace("/*__INITIAL__*/null",
                json.dumps(initial).replace("</", "<\\/")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        else:
            self.send_response(404)
            body = b"not found"
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

def main():
    ap = argparse.ArgumentParser(description="KirraEncode dashboard")
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--demo", action="store_true", help="show sample data")
    args = ap.parse_args()

    Handler.demo = args.demo
    cfg_path = Path(args.config)
    if not args.demo:
        if not cfg_path.exists():
            print(f"No config at {cfg_path}. Copy config.example.json to "
                  f"config.json and edit, or run with --demo.", file=sys.stderr)
            return 1
        cfg = json.loads(cfg_path.read_text())
        Handler.workers_cfg = cfg["workers"]
        Handler.swap_status_cmd = cfg.get("swap_status_cmd")

    if not args.demo:
        # Pre-warm slow progress/swap counts in background so bars appear
        # on an early refresh; requests never wait for them.
        for w in Handler.workers_cfg:
            if w.get("progress_cmd"):
                cached_cmd(w["progress_cmd"], 180)
        if Handler.swap_status_cmd:
            cached_cmd(Handler.swap_status_cmd, 60)
        threading.Thread(target=_workers_loop, daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print(f"KirraEncode on http://{args.host}:{args.port}/"
          f"{' (demo data)' if args.demo else ''}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
