# KirraEncode

<p align="center"><img src="assets/icon-192.png" width="128" alt="KirraEncode icon"></p>

Safe multi-box x265 encoding for home labs. Plain ffmpeg scripts do the
encoding on each machine; a small web dashboard shows every worker in one
place. No database, no agents to install on workers, no replacing originals.

## Screenshot

![KirraEncode dashboard (demo data)](docs/screenshot-dashboard.png)

Born from a real setup: several home-lab machines splitting a large TV library plus movies, each owning whole
folders with no overlap.

## Principles

- **Originals untouched.** Output goes to a separate `-x265` folder with the
  same structure. Nothing is deleted or replaced in place.
- **Split by folder, never overlap.** Each worker owns whole shows/folders.
- **Skip what's done.** Already-HEVC and already-finished files are skipped,
  so restarting a worker is always safe.
- **Main files only.** Samples, trailers and extras are ignored.
- **Scripts are the engine.** The GUI only displays and (later) controls;
  if the GUI dies, encoding continues.

## Encoding settings

CPU libx265, CRF 23, preset `faster`, AAC 160k, subtitles copied with
`srt` then `none` fallback (some subtitle formats cannot be copied into
Matroska). Local temp file first, then copied to the NAS share.

## Quick install (Debian/Ubuntu)

One command, CasaOS-style — installs Python, downloads KirraEncode to
`/opt/kirraencode`, creates a systemd service and starts it:

```bash
curl -fsSL https://raw.githubusercontent.com/KirraSyncAU/kirraencode/main/install.sh | sudo bash
```

Then open `http://<host>:8765/` on your LAN.

Options: `--with-docker` / `--no-docker`, `--branch NAME`, `--dry-run`
(print actions, change nothing), `--uninstall` (add `--purge` to also
delete `/opt/kirraencode`). Re-running the installer updates in place and
preserves `config.json` and state.

Manual install:

```bash
git clone https://github.com/KirraSyncAU/kirraencode.git
cd kirraencode
cp config.example.json config.json   # edit as needed
python3 app.py                       # http://localhost:8765/
```

> LAN only: no login in v1 — never port-forward port 8765.

## Quick start

```sh
python3 app.py --demo          # sample data, no workers needed
cp config.example.json config.json   # edit worker names / SSH log commands
python3 app.py                 # http://localhost:8765/
```

Python 3 standard library only. Workers need `ffmpeg` with `libx265`,
`ffprobe`, `flock`, and SSH key access from the dashboard host.

## Layout

- `app.py` - dashboard (current file, done/fail/skip, space saved, optional
  start/stop/restart controls per worker via `start_cmd`/`stop_cmd`/
  `restart_cmd` in config.json)

> **Warning:** controls have no login. Trusted LAN only - never port-forward
> this dashboard.
- `scripts/` - the worker scripts that run on each machine
  - `tvworker.sh` - priority TV shows, one box
  - `tvworker-other.sh` - remaining TV shows, Proxmox LXC
  - `movieworker.sh` - Movie-Database then Movies, FygoOS NAS
  - `movie-inbox.sh` - drop-folder: legally obtained movies dropped in
    `Movie-Inbox` are compressed into `Movies-x265/<name>/` for Jellyfin,
    originals moved to `Movie-Inbox/processed/`

## Docker

```sh
cp config.example.json config.json   # edit workers
docker compose up -d --build         # http://localhost:8765/
```

## Proxmox LXC

On the Proxmox host, from this folder:

```sh
bash lxc/create-proxmox-lxc.sh        # creates CT 120, 1 core / 512 MB
```

Or inside an existing Debian/Ubuntu container: `bash lxc/install-in-lxc.sh`.

## Roadmap

- [x] Start/stop/restart workers from the dashboard
- [ ] Folder assignment editor with overlap checking
- [ ] Preset editor (CRF / preset / audio bitrate)
- [ ] Per-file progress from ffmpeg stats
- [ ] Jellyfin library rescan trigger after inbox jobs
- [x] Docker image and Proxmox LXC installer

## Licence

MIT. See [LICENSE](LICENSE).


## Progress bars and automated swap

Each worker card shows an overall progress bar (x265 outputs ready out of
main source files; the rest are already HEVC or skipped extras), the current
file with elapsed time and temp size, and an animated current-file bar
(exact per-file % is not knowable from temp growth, so it stays indeterminate
rather than guessing). Optional per-worker `progress_cmd` in config prints
JSON `{"total": N, "completed": M, "temp_bytes": B}` (see
`scripts/progress-count.py`); results are cached for 3 minutes.

With a top-level `swap_status_cmd` printing the watcher's status JSON, the
dashboard also shows a "Swap into library" section per tree
(pending / swapping / done, holding size). The watcher
(`swap-watcher.py`, cron every 15 minutes on the VM) swaps a tree only when
every worker owning it finished naturally (ALL-DONE in log, process gone):
report first, then swap, originals to `_originals-holding`, nothing deleted,
blocked files untouched, idempotent via its state file.
