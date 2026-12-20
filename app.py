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
import argparse, json, re, subprocess, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent

DEMO_WORKERS = [
    {"name": "Worker 1 - Priority TV", "host": "demo", "status": "encoding",
     "current": "Example Show/S01E04.mkv", "done": 42, "fail": 0, "skip": 7,
     "saved_bytes": 18_400_000_000,
     "recent": ["DONE Example Show/S01E03.mkv", "START Example Show/S01E04.mkv"], "controls": ["stop", "restart"]},
    {"name": "Worker 2 - Other TV", "host": "demo", "status": "encoding",
     "current": "Example Series/S01E02.mkv", "done": 18, "fail": 1, "skip": 3,
     "saved_bytes": 6_200_000_000,
     "recent": ["DONE Example Series/S01E01.mkv", "START Example Series/S01E02.mkv"]},
    {"name": "Worker 3 - Movies", "host": "demo", "status": "encoding",
     "current": "Example Movie (2020).mkv", "done": 5, "fail": 0, "skip": 11,
     "saved_bytes": 4_900_000_000,
     "recent": ["SKIP-HEVC Example.Movie.2020.mkv", "START Example Movie (2020).mkv"]},
]

def parse_log(text):
    done = fail = skip = saved = 0
    current = None
    sizes = {}
    recent = []
    for line in text.splitlines():
        m = re.search(r"START .*? (\S.*?)(?: codec=| size=|$)", line)
        if line.startswith("START ") or " START " in line:
            sm = re.search(r"size=(\d+)", line)
            path = re.sub(r"^START \d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", "", line)
            path = re.sub(r" codec=.*$", "", path)
            current = path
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
                current = None
        elif line.startswith("FAIL"):
            fail += 1
        elif line.startswith("SKIP"):
            skip += 1
        if line.strip():
            recent.append(line.strip())
    return {"current": current, "done": done, "fail": fail, "skip": skip,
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
        info = parse_log(out.stdout)
        status = "encoding" if info["current"] else "idle / finished"
        return public_worker(w, {"status": status, **info})
    except Exception as e:  # noqa: BLE001 - dashboard must not crash
        return public_worker(w, {"status": "error", "current": None, "done": 0,
                "fail": 0, "skip": 0, "saved_bytes": 0, "recent": [str(e)]})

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
</style></head><body>
<h1><img src="/icon.webp" alt="" width="44" height="44" style="vertical-align:-10px;border-radius:10px"> KirraEncode</h1>
<div class="sub">Safe multi-box x265 encoding &middot; originals untouched &middot;
<span id="when"></span> <button onclick="load()">Refresh</button></div>
<div class="grid" id="grid">Loading&hellip;</div>
<script>
async function load(){
  const r = await fetch('/api/workers'); const data = await r.json();
  document.getElementById('when').textContent = 'updated ' + new Date().toLocaleTimeString();
  document.getElementById('grid').innerHTML = data.map((w,i) => `
   <div class="card"><h2>${w.name}</h2><div class="status">${w.status}</div>
   <div class="current">${w.current ? 'Encoding: ' + w.current : 'No file in progress'}</div>
   <div class="nums">
     <div><b>${w.done}</b><span>done</span></div>
     <div><b>${w.fail}</b><span>failed</span></div>
     <div><b>${w.skip}</b><span>skipped</span></div>
     <div><b>${w.saved}</b><span>saved</span></div>
   </div>
   ${(w.controls&&w.controls.length)?`<div class="controls">${w.controls.map(a=>`<button onclick="control(${i},'${a}',this)">${a[0].toUpperCase()+a.slice(1)}</button>`).join('')}</div>`:''}
   <pre>${(w.recent||[]).join('\\n')}</pre></div>`).join('');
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
load(); setInterval(load, 30000);
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    workers_cfg = []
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
        if self.path == "/api/workers":
            workers = DEMO_WORKERS if self.demo else [fetch_worker(w) for w in self.workers_cfg]
            payload = [{**w, "saved": human(w.get("saved_bytes", 0))} for w in workers]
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
            body = PAGE.encode()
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
        Handler.workers_cfg = json.loads(cfg_path.read_text())["workers"]

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"KirraEncode on http://{args.host}:{args.port}/"
          f"{' (demo data)' if args.demo else ''}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
