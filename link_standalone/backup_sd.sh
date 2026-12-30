#!/bin/bash
# Full copy of a board's SD card on this laptop. The card is only read. Put the card into the laptop, then:  ./backup_sd.sh tx   or   ./backup_sd.sh rx
[ "$1" = tx ] || [ "$1" = rx ] || { echo "Which card is in the laptop?   ./backup_sd.sh tx    or    ./backup_sd.sh rx"; exit 1; }
[ -z "$2" ] || { echo "only one word: tx or rx"; exit 1; }
set -o pipefail
LSBLK=${LSBLK:-lsblk}; OUT=${OUT:-/home/ahmed/sd_backup}; FILE="$OUT/${1}_board_$(date +%Y%m%d_%H%M).img.zst"
# whole disks that are not this laptop's own: memory card or USB, up to 140 GB, with a card in them
mapfile -t D < <($LSBLK -dnbo NAME,TRAN,TYPE,SIZE,RM -P | grep 'TYPE="disk"' | grep -E 'NAME="mmcblk|TRAN="usb"' | sed -E 's/.*NAME="([^"]+)".*SIZE="([0-9]+)".*/\1 \2/' | awk '$2 > 1e9 && $2 < 140e9 {print $1}')
[ ${#D[@]} = 1 ] || { echo "Found ${#D[@]} memory cards / USB disks (${D[*]}). Exactly one must be connected: the SD card of the board."; exit 1; }
DEV=/dev/${D[0]}; SIZE=$($LSBLK -dnbo SIZE "$DEV"); [ "$SIZE" -gt 0 ] || { echo "cannot read the size of $DEV"; exit 1; }
mkdir -p "$OUT"; FREE=$(df --output=avail -B1 "$OUT" | tail -n 1)
echo "SD card: $DEV, $((SIZE / 1000000000)) GB     copy: $FILE     free on the laptop: $((FREE / 1000000000)) GB"; $LSBLK -o NAME,SIZE,FSTYPE,LABEL,MODEL "$DEV"
[ "$FREE" -gt $((SIZE / 2)) ] || echo "Attention: little space on the laptop. The copy is compressed and usually much smaller than the card; it stops with an error if it does not fit."
read -r -p "Is this the $1 board's card? Copy it (the card is only read)? [y/n] " A; [ "$A" = y ] || exit 1
SUM=$(mktemp); trap 'rm -f "$SUM"' EXIT
sudo dd if="$DEV" bs=4M status=progress | tee >(sha256sum | cut -d' ' -f1 > "$SUM") | zstd -T0 -3 -q -o "$FILE" || { echo "FAILED. The incomplete copy is $FILE"; exit 1; }
sleep 1; echo "checking the copy ..."; GOT=$(zstd -dcq "$FILE" | tee >(wc -c > "$SUM.n") | sha256sum | cut -d' ' -f1); sleep 1; N=$(cat "$SUM.n"); rm -f "$SUM.n"
if [ "$GOT" = "$(cat "$SUM")" ] && [ "$N" = "$SIZE" ]; then echo "$GOT  $(basename "$FILE")" >> "$OUT/sha256.txt"; echo "OK: complete and checked: $FILE ($(du -h "$FILE" | cut -f1))"
else echo "FAILED: the copy is not the same as the card ($N of $SIZE bytes). Do not rely on $FILE"; exit 1; fi
