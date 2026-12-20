#!/bin/bash
# KirraEncode TV worker (nonpriority folders).
# Own whole show folders only - never overlap another worker's folders.
# Originals untouched; output goes to a separate -x265 folder.
# Settings: x265 CRF 23, preset faster, AAC 160k, subtitles copy with
# srt/none fallback, main episodes only, skip HEVC/existing.
# Configure via environment, and list your show folders (one per line)
# in $SHOWS_FILE, or edit the example list below.
set -u
SRC="${SRC:-/path/to/TV-Series}"
DST="${DST:-/path/to/TV-Series-x265}"
LOG="${LOG:-$HOME/tv-x265.log}"
mkdir -p "$DST"
touch "$LOG"
exec 9>/tmp/kirraencode-tv-nonpriority.lock
if ! flock -n 9; then echo "already running" >&2; exit 1; fi

SHOWS=("Example Show (2020)" "Another Show")
if [ -n "${SHOWS_FILE:-}" ] && [ -f "$SHOWS_FILE" ]; then
  mapfile -t SHOWS < "$SHOWS_FILE"
fi

for d in "${SHOWS[@]}"; do
  [ -d "$SRC/$d" ] || { echo "MISSING-SHOW $d" >> "$LOG"; continue; }
  find "$SRC/$d" -type f \( -iname "*.mkv" -o -iname "*.mp4" -o -iname "*.avi" -o -iname "*.mov" -o -iname "*.wmv" -o -iname "*.m4v" \) -print0 |
  while IFS= read -r -d '' f; do
    rel=${f#$SRC/}
    case "$rel" in *-sample*|*-Sample*|*sample*|*Sample*|*trailer*|*Trailer*|*teaser*|*Teaser*|*featurette*|*Featurette*|*extras*|*Extras*|*behind*|*deleted*|*interview*)
      echo "SKIP-EXTRA $rel" >> "$LOG"; continue;; esac
    out="$DST/${rel%.*}.mkv"
    if [ -f "$out" ]; then echo "SKIP-EXISTS $rel" >> "$LOG"; continue; fi
    codec=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "$f")
    if [ "$codec" = "hevc" ]; then echo "SKIP-HEVC $rel" >> "$LOG"; continue; fi
    mkdir -p "$(dirname "$out")"
    echo "START $(date '+%F %T') $rel codec=$codec size=$(stat -c%s "$f")" >> "$LOG"
    t0=$SECONDS
    ok=0
    for submode in copy srt none; do
      subargs=(-c:s copy); mapargs=(-map 0:v:0 -map "0:a?" -map "0:s?")
      [ "$submode" = srt ] && subargs=(-c:s srt)
      if [ "$submode" = none ]; then subargs=(-sn); mapargs=(-map 0:v:0 -map "0:a?"); fi
      if ffmpeg -nostdin -v error -i "$f" "${mapargs[@]}" -c:v libx265 -crf 23 -preset faster -c:a aac -b:a 160k "${subargs[@]}" -y "$out.tmp.mkv" 2>>"$LOG"; then
        ok=1; [ "$submode" != copy ] && echo "SUBMODE-$submode $rel" >> "$LOG"; break
      fi
      rm -f "$out.tmp.mkv"
      [ $((SECONDS-t0)) -ge 180 ] && break
    done
    if [ "$ok" = 1 ]; then
      mv "$out.tmp.mkv" "$out"
      echo "DONE $(date '+%F %T') $rel newsize=$(stat -c%s "$out") seconds=$((SECONDS-t0))" >> "$LOG"
    else
      rm -f "$out.tmp.mkv"; echo "FAIL $rel" >> "$LOG"
    fi
  done
done
echo "ALL-DONE $(date '+%F %T')" >> "$LOG"
