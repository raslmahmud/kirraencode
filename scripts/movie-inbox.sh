#!/bin/bash
# KirraEncode legal movie inbox: drop legally obtained movie files into
# $BASE/Movie-Inbox; compresses to x265 (or copies if already HEVC) into
# Movies-x265/<name>/<name>.mkv, originals moved to Movie-Inbox/processed/.
# Nothing is deleted. Run from cron, e.g. every 10 minutes.
set -u
BASE="${BASE:-/path/to/media}"
INBOX="$BASE/Movie-Inbox"
DONE_DIR="$INBOX/processed"
OUTROOT="$BASE/Movies-x265"
LOG="${LOG:-$HOME/movie-inbox.log}"
TMPDIR_LOCAL="${TMPDIR_LOCAL:-/var/tmp/kirraencode}"
mkdir -p "$INBOX" "$DONE_DIR" "$OUTROOT" "$TMPDIR_LOCAL" "$(dirname "$LOG")"
touch "$LOG"
exec 9>/tmp/movie-inbox.lock
if ! flock -n 9; then exit 0; fi

# Yield CPU to the main movie worker unless forced (test mode).
if [ "${FORCE:-0}" != "1" ] && pgrep -x ffmpeg >/dev/null 2>&1; then
  # Only yield to our worker's ffmpeg (Emby transcodes also use ffmpeg).
  if ps aux | grep "[m]ovieworker-hub6" >/dev/null 2>&1; then exit 0; fi
fi

find "$INBOX" -maxdepth 2 -type f \( -iname "*.mkv" -o -iname "*.mp4" -o -iname "*.avi" -o -iname "*.mov" -o -iname "*.wmv" -o -iname "*.m4v" \) -print0 |
while IFS= read -r -d '' f; do
  case "$f" in "$DONE_DIR"/*) continue;; esac
  # Wait until the copy-in has finished: mtime at least 120s old.
  now=$(date +%s); mt=$(stat -c%Y "$f")
  if [ $((now-mt)) -lt 120 ] && [ "${FORCE:-0}" != "1" ]; then
    echo "WAIT-COPYING $f" >> "$LOG"; continue
  fi
  name=$(basename "$f"); name=${name%.*}
  outdir="$OUTROOT/$name"; out="$outdir/$name.mkv"
  if [ -f "$out" ]; then
    echo "SKIP-EXISTS $f -> $out" >> "$LOG"
    mv "$f" "$DONE_DIR/" 2>>"$LOG" || true
    continue
  fi
  codec=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "$f")
  mkdir -p "$outdir"
  echo "START $(date '+%F %T') $f codec=$codec size=$(stat -c%s "$f")" >> "$LOG"
  t0=$SECONDS; ok=0
  if [ "$codec" = "hevc" ]; then
    if cp "$f" "$out.tmp.mkv" && mv "$out.tmp.mkv" "$out"; then ok=1; echo "COPIED-HEVC $f" >> "$LOG"; fi
  else
    tmp="$TMPDIR_LOCAL/inbox-encode.tmp.mkv"; rm -f "$tmp"
    for submode in copy srt none; do
      subargs=(-c:s copy); mapargs=(-map 0:v:0 -map "0:a?" -map "0:s?")
      [ "$submode" = srt ] && subargs=(-c:s srt)
      if [ "$submode" = none ]; then subargs=(-sn); mapargs=(-map 0:v:0 -map "0:a?"); fi
      if nice -n 10 ffmpeg -nostdin -v error -i "$f" "${mapargs[@]}" -c:v libx265 -crf 23 -preset faster -c:a aac -b:a 160k "${subargs[@]}" -y "$tmp" 2>>"$LOG"; then
        ok=1; [ "$submode" != copy ] && echo "SUBMODE-$submode $f" >> "$LOG"; break
      fi
      rm -f "$tmp"
      [ $((SECONDS-t0)) -ge 180 ] && break
    done
    if [ "$ok" = 1 ]; then
      if cp "$tmp" "$out.tmp.mkv" && mv "$out.tmp.mkv" "$out"; then rm -f "$tmp"; else ok=0; rm -f "$out.tmp.mkv"; fi
    fi
  fi
  if [ "$ok" = 1 ]; then
    echo "DONE $(date '+%F %T') $f -> $out newsize=$(stat -c%s "$out") seconds=$((SECONDS-t0))" >> "$LOG"
    mv "$f" "$DONE_DIR/" 2>>"$LOG" || echo "WARN could not move original $f" >> "$LOG"
  else
    echo "FAIL $f (left in inbox)" >> "$LOG"
    rmdir "$outdir" 2>/dev/null || true
  fi
done
