#!/bin/bash
# Download the openwifi SD image over a slow link: 8 parallel connections, resumable.
# Safe to stop (Ctrl+C or close the window) and run again: it continues where it stopped.
# The first part already downloaded by curl (openwifi-*.img.xz) is reused, not re-downloaded.
# Usage: ./07_download_sd_image.sh
set -uo pipefail
URL=https://users.ugent.be/~xjiao/openwifi-1.5.0-shahecheng.img.xz
TOTAL=3318391904                       # Content-Length reported by the server
D=/home/ahmed/openwifi-hw_backup_2026-11-17/sd_image
F=$D/openwifi-1.5.0-shahecheng.img.xz
S=$D/segments; JOBS=8; SEGSIZE=33554432
mkdir -p "$S"
exec 9>"$S/.lock"; flock -n 9 || { echo "Already running in another window."; exit 1; }
[ "$(stat -c %s "$F" 2>/dev/null || echo 0)" -eq $TOTAL ] && { echo "Already complete: $F"; exit 0; }
# The size of the first part is stored once, so segment limits never move between runs.
[ -f "$S/base" ] || { stat -c %s "$F" 2>/dev/null || echo 0; } > "$S/base.new"
[ -f "$S/base" ] || mv "$S/base.new" "$S/base"
BASE=$(cat "$S/base")
if [ "$BASE" -gt 0 ] && [ "$(stat -c %s "$F" 2>/dev/null || echo 0)" -ne "$BASE" ]; then
  echo "ERROR: $F is not $BASE bytes any more, stopping."; exit 1; fi
REMOTE=$(curl -sIL --max-time 60 $URL | tr -d '\r' | awk 'tolower($1)=="content-length:"{n=$2} END{print n}')
if [ -n "$REMOTE" ] && [ "$REMOTE" != "$TOTAL" ]; then echo "ERROR: file on server changed ($REMOTE bytes)."; exit 1; fi

fetch() {  # $1 = first byte, $2 = last byte
  local seg want have range code tmp
  seg=$(printf '%s/%010d' "$S" "$1"); want=$(( $2 - $1 + 1 ))
  while :; do
    have=$(stat -c %s "$seg" 2>/dev/null || echo 0)
    [ "$have" -eq "$want" ] && return 0
    [ "$have" -gt "$want" ] && { rm -f "$seg"; have=0; }
    # -f: never save an HTTP error page; a stalled connection (<300 B/s for 60 s) is dropped and retried
    curl -sf --connect-timeout 30 --speed-limit 300 --speed-time 60 -r $(( $1 + have ))-$2 "$URL" >> "$seg" || sleep 5
  done
}
export -f fetch; export S URL
LIST=$(for ((b=BASE; b<TOTAL; b+=SEGSIZE)); do e=$((b+SEGSIZE-1)); ((e>=TOTAL)) && e=$((TOTAL-1)); echo "$b $e"; done)
got() { echo $(( BASE + $(find "$S" -name '[0-9]*' -printf '%s\n' | awk '{s+=$1} END{printf "%d", s}') )); }
echo "$LIST" | xargs -P $JOBS -L 1 bash -c 'fetch $0 $1' 9>&- &
XP=$!
trap 'echo; echo "Stopped. Run the script again to continue."; pkill -P $XP; kill $XP 2>/dev/null; exit 130' INT TERM HUP
T0=$(date +%s); G0=$(got)
echo "openwifi SD image: internet -> laptop, $JOBS connections, starting at $((G0/1000000)) MB"
while kill -0 $XP 2>/dev/null; do
  sleep 5; G=$(got); DT=$(( $(date +%s) - T0 )); R=$(( (G-G0)/DT ))
  if [ $R -gt 0 ]; then ETA=$(( (TOTAL-G)/R )); E=$(printf '%dh %02dm' $((ETA/3600)) $((ETA%3600/60))); else E="?"; fi
  LINE=$(printf '%d / %d MB  (%d%%)  avg %d KB/s  time left %s' $((G/1000000)) $((TOTAL/1000000)) $((G*100/TOTAL)) $((R/1000)) "$E")
  printf '\r%s  %s      ' "$(date +%H:%M:%S)" "$LINE"; echo "$(date '+%F %T') $LINE" > "$D/progress.txt"
done
wait $XP; echo
echo "Joining parts and checking..."
{ [ "$BASE" -gt 0 ] && cat "$F"; find "$S" -name '[0-9]*' | sort | xargs cat; } > "$F.joined"
[ "$(stat -c %s "$F.joined")" -eq $TOTAL ] || { echo "ERROR: wrong size after joining, parts kept in $S"; exit 1; }
xz -t "$F.joined" || { echo "ERROR: xz check failed, parts kept in $S"; exit 1; }
mv "$F.joined" "$F" && echo "DONE: $F is complete and passed the xz check. Parts in $S can be deleted."
