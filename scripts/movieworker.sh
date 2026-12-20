#!/bin/bash
# KirraEncode movie worker: Movie-Database first, then Movies.
# x265 CRF 23, preset faster, AAC 160k, subtitles copy with srt/none
# fallback, main files only, skip HEVC/existing, originals untouched.
# Set BASE to your media share mount.
set -u
BASE="${BASE:-/path/to/media}"
LOG="${LOG:-$HOME/movie-x265.log}"
TMPDIR_LOCAL="${TMPDIR_LOCAL:-/var/tmp/kirraencode}"
mkdir -p "$TMPDIR_LOCAL"
touch "$LOG"
exec 9>/tmp/movieworker.lock
if ! flock -n 9; then echo "already running" >&2; exit 1; fi

process_tree() {
  local src="$1" dst="$2"
  mkdir -p "$dst"
  find "$src" -type f \( -iname "*.mkv" -o -iname "*.mp4" -o -iname "*.avi" -o -iname "*.mov" -o -iname "*.wmv" -o -iname "*.m4v" \) -print0 |
  while IFS= read -r -d '' f; do
    rel=${f#$src/}
    case "$rel" in *-sample*|*-Sample*|*sample*|*Sample*|*trailer*|*Trailer*|*teaser*|*Teaser*|*featurette*|*Featurette*|*extras*|*Extras*|*behind*|*deleted*|*interview*)
      echo "SKIP-EXTRA $src/$rel" >> "$LOG"; continue;; esac
    out="$dst/${rel%.*}.mkv"
    if [ -f "$out" ]; then echo "SKIP-EXISTS $src/$rel" >> "$LOG"; continue; fi
    codec=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "$f")
    if [ "$codec" = "hevc" ]; then echo "SKIP-HEVC $src/$rel" >> "$LOG"; continue; fi
    mkdir -p "$(dirname "$out")"
    tmp="$TMPDIR_LOCAL/encode.tmp.mkv"
    rm -f "$tmp"
    echo "START $(date '+%F %T') $src/$rel codec=$codec size=$(stat -c%s "$f")" >> "$LOG"
    t0=$SECONDS
    ok=0
    for submode in copy srt none; do
      subargs=(-c:s copy); mapargs=(-map 0:v:0 -map "0:a?" -map "0:s?")
      [ "$submode" = srt ] && subargs=(-c:s srt)
      if [ "$submode" = none ]; then subargs=(-sn); mapargs=(-map 0:v:0 -map "0:a?"); fi
      if ffmpeg -nostdin -v error -i "$f" "${mapargs[@]}" -c:v libx265 -crf 23 -preset faster -c:a aac -b:a 160k "${subargs[@]}" -y "$tmp" 2>>"$LOG"; then
        ok=1; [ "$submode" != copy ] && echo "SUBMODE-$submode $src/$rel" >> "$LOG"; break
      fi
      rm -f "$tmp"
      [ $((SECONDS-t0)) -ge 180 ] && break
    done
    if [ "$ok" = 1 ]; then
      if cp "$tmp" "$out.tmp.mkv" && mv "$out.tmp.mkv" "$out"; then
        rm -f "$tmp"
        echo "DONE $(date '+%F %T') $src/$rel newsize=$(stat -c%s "$out") seconds=$((SECONDS-t0))" >> "$LOG"
      else
        rm -f "$out.tmp.mkv"; echo "FAIL-COPY $src/$rel" >> "$LOG"
      fi
    else
      rm -f "$tmp"; echo "FAIL $src/$rel" >> "$LOG"
    fi
  done
}

case "${1:-run}" in
  run)
    echo "RUN-START $(date '+%F %T') base=$BASE" >> "$LOG"
    process_tree "$BASE/Movie-Database" "$BASE/Movie-Database-x265"
    process_tree "$BASE/Movies" "$BASE/Movies-x265"
    echo "ALL-DONE $(date '+%F %T')" >> "$LOG"
    ;;
  *)
    echo "usage: $0 run" >&2; exit 2;;
esac
