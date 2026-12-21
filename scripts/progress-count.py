#!/usr/bin/env python3
"""Count main source files vs finished x265 outputs for a worker.

Prints one JSON object: {"total": N, "completed": M, "temp_bytes": B}
Extras (sample/trailer/...) are excluded, same rule as the workers.
Usage:
  progress-count.py --base DIR --pair SRC:DST [--pair SRC:DST ...]
                    [--show NAME ...] [--temp-glob GLOB ...]
--show limits counting to those subfolders of SRC (and DST).
"""
import argparse, glob, json, os, re, sys

EXTS = {".mkv", ".mp4", ".avi", ".mov", ".wmv", ".m4v"}
EXTRA = re.compile(r"sample|trailer|teaser|featurette|extras|behind|deleted|interview", re.I)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--pair", action="append", required=True, help="SRC:DST folder names under base")
    ap.add_argument("--show", action="append", default=[])
    ap.add_argument("--temp-glob", action="append", default=[])
    a = ap.parse_args()
    total = completed = 0
    for pair in a.pair:
        src_name, dst_name = pair.split(":", 1)
        roots = a.show or [""]
        for show in roots:
            src = os.path.join(a.base, src_name, show)
            dst = os.path.join(a.base, dst_name, show)
            for dirpath, _dirs, files in os.walk(src):
                rel_dir = os.path.relpath(dirpath, src)
                for f in files:
                    stem, ext = os.path.splitext(f)
                    if ext.lower() not in EXTS or EXTRA.search(f):
                        continue
                    total += 1
                    out = os.path.join(dst, rel_dir, stem + ".mkv")
                    if os.path.isfile(out) and os.path.getsize(out) > 0:
                        completed += 1
    temp = 0
    for g in a.temp_glob:
        for path in glob.glob(g):
            try:
                temp += os.path.getsize(path)
            except OSError:
                pass
    json.dump({"total": total, "completed": completed, "temp_bytes": temp}, sys.stdout)
    print()

if __name__ == "__main__":
    main()
