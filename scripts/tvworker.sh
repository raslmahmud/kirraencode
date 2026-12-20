#!/bin/bash
# KirraEncode TV worker (priority folders).
# Own whole show folders only - never overlap another worker's folders.
# Originals untouched; output goes to a separate -x265 folder.
# Settings: x265 CRF 23, preset faster, AAC 160k, subtitles copy with
# srt/none fallback, main episodes only, skip HEVC/existing.
# Configure via environment, and list your show folders (one per line)
# in $SHOWS_FILE, or edit the example list below.
# Usage: bash tvworker.sh test "<relpath under TV-Series>" | run
set -u
SRC="${SRC:-/path/to/TV-Series}"
DST="${DST:-/path/to/TV-Series-x265}"
LOG="${LOG:-$HOME/tv-x265.log}"
TMPDIR_LOCAL="${TMPDIR_LOCAL:-/var/tmp/kirraencode}"
mkdir -p "$DST" "$TMPDIR_LOCAL"
touch "$LOG"
exec 9>/tmp/kirraencode-tv.lock
if ! flock -n 9; then echo "already running" >&2; exit 1; fi

SHOWS=("Example Show (2020)" "Another Show")
if [ -n "${SHOWS_FILE:-}" ] && [ -f "$SHOWS_FILE" ]; then
  mapfile -t SHOWS < "$SHOWS_FILE"
fi

process_file() {
  local f="$1"
  local rel=${f#$SRC/}
  case "$rel" in *-sample*|*-Sample*|*sample*|*Sample*|*trailer*|*Trailer*|*teaser*|*Teaser*|*featurette*|*Featurette*|*extras*|*Extras*|*behind*|*deleted*|*interview*)
    echo "SKIP-EXTRA $rel" >> "$LOG"; return 0;; esac
  local out="$DST/${rel%.*}.mkv"
  if [ -f "$out" ]; then echo "SKIP-EXISTS $rel" >> "$LOG"; return 0; fi
  local codec
  codec=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "$f")
  if [ "$codec" = "hevc" ]; then echo "SKIP-HEVC $rel" >> "$LOG"; return 0; fi
  mkdir -p "$(dirname "$out")"
  local tmp="$TMPDIR_LOCAL/encode.tmp.mkv"
  rm -f "$tmp"
  echo "START $(date '+%F %T') $rel codec=$codec size=$(stat -c%s "$f")" >> "$LOG"
  local t0=$SECONDS
  # Subtitle fallback: some formats (e.g. mov_text) cannot copy into
  # Matroska. Try copy, then srt, then none.
  # Only fall back on quick failures so a mid-encode failure is not retried.
  local ok=0 submode
  for submode in copy srt none; do
    local subargs=(-c:s copy) mapargs=(-map 0:v:0 -map "0:a?" -map "0:s?")
    [ "$submode" = srt ] && subargs=(-c:s srt)
    if [ "$submode" = none ]; then subargs=(-sn); mapargs=(-map 0:v:0 -map "0:a?"); fi
    if ffmpeg -nostdin -v error -i "$f" "${mapargs[@]}" -c:v libx265 -crf 23 -preset faster -c:a aac -b:a 160k "${subargs[@]}" -y "$tmp" 2>>"$LOG"; then
      ok=1; [ "$submode" != copy ] && echo "SUBMODE-$submode $rel" >> "$LOG"; break
    fi
    rm -f "$tmp"
    [ $((SECONDS-t0)) -ge 180 ] && break
  done
  if [ "$ok" = 1 ]; then
    if cp "$tmp" "$out.tmp.mkv" && mv "$out.tmp.mkv" "$out"; then
      rm -f "$tmp"
      echo "DONE $(date '+%F %T') $rel newsize=$(stat -c%s "$out") seconds=$((SECONDS-t0))" >> "$LOG"
    else
      rm -f "$out.tmp.mkv"
      echo "FAIL-COPY $rel" >> "$LOG"; return 1
    fi
  else
    rm -f "$tmp"; echo "FAIL $rel" >> "$LOG"; return 1
  fi
}

case "${1:-}" in
  test)
    [ -n "${2:-}" ] || { echo "test needs relpath" >&2; exit 2; }
    echo "TEST-RUN $(date '+%F %T') $2" >> "$LOG"
    process_file "$SRC/$2"
    echo "TEST-END $(date '+%F %T')" >> "$LOG"
    tail -5 "$LOG"
    ;;
  run)
    echo "RUN-START $(date '+%F %T') shows=${#SHOWS[@]}" >> "$LOG"
    for d in "${SHOWS[@]}"; do
      [ -d "$SRC/$d" ] || { echo "MISSING-SHOW $d" >> "$LOG"; continue; }
      find "$SRC/$d" -type f \( -iname "*.mkv" -o -iname "*.mp4" -o -iname "*.avi" -o -iname "*.mov" -o -iname "*.wmv" -o -iname "*.m4v" \) -print0 |
      while IFS= read -r -d '' f; do process_file "$f"; done
    done
    echo "ALL-DONE $(date '+%F %T')" >> "$LOG"
    ;;
  *)
    echo "usage: $0 test <relpath> | run" >&2; exit 2;;
esac
