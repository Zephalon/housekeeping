#!/bin/bash
# Image of the system disk to the NAS. Settings can be changed in backup.conf, see backup.conf.example.
# Covers everything up to the end of the last partition, not the unused rest of the disk.
# Restore: write the .img to a disk that is at least as large as the image
# (Raspberry Pi Imager > "Use custom", or dd).
set -Eeuo pipefail
export LC_ALL=C PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

[ "$EUID" -eq 0 ] || exec sudo "$0" "$@"

BASE_DIR=$(dirname "$(readlink -f "$0")")
NAS_MOUNT="/media/nas"
BACKUP_DIR="${NAS_MOUNT}/backup/$(hostname -s)"
BACKUP_NAME="system_backup"
KEEP=2
LOG_FILE="${BASE_DIR}/state/backup.log"
STATUS_FILE="${BASE_DIR}/state/backup.status.json"
LOCK_FILE="/run/lock/housekeeping-backup.lock"
# Compared between the image and the running system, as "partition:file".
# Only list files that do not change during a backup
CHECK_FILES=("1:/boot/firmware/kernel8.img" "2:/etc/fstab")

# shellcheck source=/dev/null
if [ -f "${BASE_DIR}/backup.conf" ]; then . "${BASE_DIR}/backup.conf"; fi
mkdir -p "$(dirname "$LOG_FILE")" "$(dirname "$STATUS_FILE")"

IMAGE="${BACKUP_DIR}/${BACKUP_NAME}-$(date +%Y%m%d).img"
PARTIAL="${IMAGE}.partial"
LOOP=""
MNT=""
STARTED=$(date +%s)

# Show output on a terminal, always append it to the log
if [ -t 1 ]; then exec > >(tee -a "$LOG_FILE") 2>&1; else exec >>"$LOG_FILE" 2>&1; fi

log() { echo "$(date '+%F %T') $*"; }

write_status() { # $1 = ok|failed, $2 = message
    printf '{"state":"%s","time":%s,"message":"%s"}\n' "$1" "$(date +%s)" "$2" >"$STATUS_FILE"
}

release_image() {
    [ -z "$MNT" ] || { umount "$MNT" 2>/dev/null || true; rmdir "$MNT" 2>/dev/null || true; MNT=""; }
    [ -z "$LOOP" ] || { losetup -d "$LOOP" 2>/dev/null || true; LOOP=""; }
}

fail() {
    trap - ERR INT TERM
    log "FAILED: $*"
    release_image
    # The mount may be gone, so never touch the path without checking it
    if mountpoint -q "$NAS_MOUNT"; then rm -f "$PARTIAL" || true; fi
    write_status failed "$*"
    exit 1
}
trap 'fail "line ${LINENO}: ${BASH_COMMAND%% *}"' ERR
trap 'fail "interrupted"' INT TERM

exec 9>"$LOCK_FILE"
flock -n 9 || { log "Another backup is still running, skipping"; exit 0; }

log "=== Backup started"

# Trigger the automount, then make sure the NAS is really there.
# Otherwise the image would end up on the disk it is reading from.
timeout 60 ls "$NAS_MOUNT" >/dev/null 2>&1 || fail "NAS not reachable"
findmnt -n -t cifs "$NAS_MOUNT" >/dev/null || fail "NAS not mounted"
mkdir -p "$BACKUP_DIR"

# A power cut leaves an unfinished image behind. The lock makes sure that nobody is writing it right now
find "$BACKUP_DIR" -maxdepth 1 -name "${BACKUP_NAME}-*.img.partial" -delete

ROOT_PART=$(findmnt -n -o SOURCE /)
DISK=$(lsblk -n -o PKNAME "$ROOT_PART")
[ -b "/dev/${DISK}" ] || fail "system disk not found"

# An MBR disk can be cut after its last partition. GPT keeps a second table at the end.
if [ "$(blkid -o value -s PTTYPE "/dev/${DISK}")" = "dos" ]; then
    END=0
    for part in /sys/block/"$DISK"/"$DISK"*/; do
        part_end=$(( $(<"${part}start") + $(<"${part}size") ))
        if [ "$part_end" -gt "$END" ]; then END=$part_end; fi
    done
else
    END=$(<"/sys/block/${DISK}/size")
fi
BYTES=$(( END * 512 ))

FREE=$(df --output=avail -B1 "$BACKUP_DIR" | tail -1)
[ "$FREE" -gt $(( BYTES + 10 * 1024 ** 3 )) ] || fail "not enough free space on the NAS"

log "Writing /dev/${DISK} ($(( BYTES / 1000 ** 3 )) GB) to ${IMAGE}"
sync
# Direct reads bypass stale block cache; low priority keeps DNS and home automation responsive
nice -n 15 ionice -c 2 -n 7 dd if="/dev/${DISK}" of="$PARTIAL" bs=4M count="$BYTES" \
    iflag=direct,fullblock,count_bytes conv=fsync status=none
[ "$(stat -c %s "$PARTIAL")" -eq "$BYTES" ] || fail "image has the wrong size"

log "Verifying image"
LOOP=$(losetup -r -f --show -P "$PARTIAL")
udevadm settle || true
MNT=$(mktemp -d /run/housekeeping-backup.XXXX)
for entry in "${CHECK_FILES[@]}"; do
    num=${entry%%:*}; live=${entry#*:}
    mountpoint -q "$MNT" && umount "$MNT"
    if [ "$num" = 1 ]; then
        mount -o ro "${LOOP}p1" "$MNT"; in_image="${MNT}/${live#/boot/firmware/}"
    else
        mount -o ro,noload "${LOOP}p${num}" "$MNT"; in_image="${MNT}${live}"
    fi
    cmp -s "$live" "$in_image" || fail "verification failed for ${live}"
done
release_image

mv -f "$PARTIAL" "$IMAGE"

# Only reached after a verified backup: keep the newest images
find "$BACKUP_DIR" -maxdepth 1 -name "${BACKUP_NAME}-*.img" | sort | head -n "-${KEEP}" | while read -r old; do
    log "Removing old backup $(basename "$old")"
    rm -f -- "$old"
done

MINUTES=$(( ($(date +%s) - STARTED) / 60 ))
write_status ok "$(( BYTES / 1000 ** 3 )) GB in ${MINUTES} min"
log "OK: finished in ${MINUTES} min"
