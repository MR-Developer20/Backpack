#!/bin/bash
# Write the Backpack ISO to a USB disk (or a raw image file) and add an ext4 persistence partition.
#
# Usage:
#   sudo mkusb.sh [--size 5G] [--dry-run] [--force] [--yes] [--iso FILE] /dev/sdX
#        mkusb.sh --image FILE [--image-size 8G] [--size 5G] [--dry-run] [--yes] [--iso FILE]
#
#   --size        persistence partition size (default 5G; sfdisk size syntax)
#   --image FILE  write to a raw disk image instead of a device (no root needed; used by QEMU tests)
#   --image-size  size of the image file to create (default 8G, sparse)
#   --dry-run     print the commands without running them
#   --force       allow disks larger than 256G (safety against wiping a data drive)
#   --yes         skip the interactive confirmation
#   --keep-persistence  (device mode) update the system only: rewrite the ISO, then restore the
#                 existing `persistence` partition at its old position WITHOUT formatting it
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ISO="$ROOT/build/backpack.iso"; SIZE=5G; DRY=0; FORCE=0; YES=0; IMAGE=""; IMAGE_SIZE=8G; TARGET=""; KEEP=0
MAX_BYTES=$((256*1024*1024*1024))

while [ $# -gt 0 ]; do
  case "$1" in
    --size|--iso|--image|--image-size) [ $# -ge 2 ] || { echo "$1 needs a value" >&2; exit 2; };;
  esac
  case "$1" in
    --size) SIZE="$2"; shift;; --dry-run) DRY=1;; --force) FORCE=1;; --yes) YES=1;;
    --iso) ISO="$2"; shift;; --image) IMAGE="$2"; shift;; --image-size) IMAGE_SIZE="$2"; shift;;
    --keep-persistence) KEEP=1;;
    -h|--help) sed -n '2,15p' "$0"; exit 0;;
    -*) echo "unknown option: $1" >&2; exit 2;;
    *) TARGET="$1";;
  esac; shift
done
[ -f "$ISO" ] || { echo "ISO not found: $ISO (run make build)" >&2; exit 2; }
[ "$(dd if="$ISO" bs=1 skip=32769 count=5 status=none | tr -d '\0')" = CD001 ] || { echo "$ISO is not an ISO 9660 image" >&2; exit 2; }
for t in sfdisk mkfs.ext4 lsblk python3; do
  command -v "$t" >/dev/null || PATH="$PATH:/usr/sbin:/sbin" command -v "$t" >/dev/null || { echo "$t is missing (Debian/Ubuntu packages: fdisk e2fsprogs util-linux python3)" >&2; exit 2; }
done
export PATH="$PATH:/usr/sbin:/sbin"
ISO_BYTES="$(stat -Lc %s "$ISO")"   # -L: the ISO may be a symlink

run() { echo "+ $*"; [ $DRY = 1 ] || "$@"; }
append() { echo "+ echo '$1' | sfdisk --quiet --append $2"; [ $DRY = 1 ] || printf '%s\n' "$1" | sfdisk --quiet --append "$2"; }

# persistence.conf: targeted union directories (not "/ union")
CONF_DIR="$(mktemp -d)"; PLAN="$(mktemp)"; trap 'rm -rf "$CONF_DIR" "$PLAN"' EXIT
# Try the partition change on a sparse stand-in (the ISO's MBR, TARGET_BYTES long) before anything is erased.
# LAYOUT is set to the line sfdisk gets: on a fresh install the partition starts 1 GiB after the ISO
# when there is room, so that a later, larger ISO still fits (--keep-persistence).
HEADROOM=2097152   # sectors
fits() { truncate -s 0 "$PLAN"; truncate -s "$1" "$PLAN"; dd if="$ISO" of="$PLAN" bs=512 count=1 conv=notrunc status=none; echo "$2" | sfdisk --quiet --append "$PLAN" >/dev/null 2>&1; }
plan() {  # TARGET_BYTES [SFDISK_LINE]
  [ "$ISO_BYTES" -le "$1" ] || { echo "the ISO ($((ISO_BYTES/1048576)) MiB) does not fit on the target ($(($1/1048576)) MiB)" >&2; exit 2; }
  if [ $# -ge 2 ]; then
    LAYOUT="$2"
  else
    LAYOUT="$(( ((ISO_BYTES + 1048575) / 1048576) * 2048 + HEADROOM )),$SIZE,L"
    fits "$1" "$LAYOUT" || { LAYOUT=",$SIZE,L"; NOTE=1; }
  fi
  fits "$1" "$LAYOUT" || { echo "no room for the persistence partition ($LAYOUT) after the ISO: nothing was written; try a smaller --size" >&2; exit 2; }
  [ -z "${NOTE:-}" ] || echo "note: no room for the usual 1 GB of free space: a bigger release may not fit in an update later. A smaller --size keeps that possible."
}
printf '%s\n' /home /var/lib/backpack /etc/NetworkManager > "$CONF_DIR/persistence.conf"

if [ -n "$IMAGE" ]; then
  # ---------------------------------------------------------------- image mode
  [ -z "$TARGET" ] || { echo "--image and a device are mutually exclusive" >&2; exit 2; }
  echo "Target: image file $IMAGE ($IMAGE_SIZE), persistence $SIZE"
  [ "$(readlink -f "$IMAGE")" != "$(readlink -f "$ISO")" ] || { echo "--image and --iso are the same file" >&2; exit 2; }
  truncate -s "$IMAGE_SIZE" "$PLAN"; plan "$(stat -c %s "$PLAN")"
  run mkdir -p "$(dirname "$IMAGE")"
  run rm -f "$IMAGE"
  run truncate -s "$IMAGE_SIZE" "$IMAGE"
  run dd if="$ISO" of="$IMAGE" bs=4M conv=notrunc status=none
  append "$LAYOUT" "$IMAGE"
  if [ $DRY = 0 ]; then
    read -r START SECTORS < <(sfdisk --json "$IMAGE" | python3 -c 'import json,sys; p=json.load(sys.stdin)["partitiontable"]["partitions"][-1]; print(p["start"], p["size"])')
    run mkfs.ext4 -q -F -L persistence -E "offset=$((START*512))" -d "$CONF_DIR" "$IMAGE" "$((SECTORS/2))K"
  else
    echo "+ mkfs.ext4 -q -F -L persistence -E offset=<part3 start> -d <persistence.conf dir> $IMAGE <part3 size>"
  fi
  echo "Done: $IMAGE"; [ $DRY = 1 ] || sfdisk -l "$IMAGE" | tail -n 3
  exit 0
fi

# --------------------------------------------------------------------- device mode
[ -n "$TARGET" ] || { echo "usage: mkusb.sh [options] /dev/sdX   (or --image FILE)" >&2; exit 2; }
[ -b "$TARGET" ] || { echo "not a block device: $TARGET" >&2; exit 2; }
if [ $DRY = 0 ] && [ "$(id -u)" != 0 ]; then echo "device mode needs root (sudo)" >&2; exit 2; fi
TYPE="$(lsblk -dno TYPE "$TARGET")"; [ "$TYPE" = disk ] || { echo "$TARGET is a $TYPE, not a whole disk" >&2; exit 2; }
BYTES="$(lsblk -dnbo SIZE "$TARGET")"
SECTOR="$(lsblk -dnbo LOG-SEC "$TARGET" | tr -d ' ')"
[ "$SECTOR" = 512 ] || { echo "$TARGET uses $SECTOR-byte sectors: the image needs a drive with 512-byte sectors" >&2; exit 2; }
if [ "$BYTES" -gt "$MAX_BYTES" ] && [ $FORCE = 0 ]; then
  echo "$TARGET is $((BYTES/1024/1024/1024)) GiB (> 256 GiB). Refusing without --force." >&2; exit 2
fi
if lsblk -no MOUNTPOINT "$TARGET" | grep -q .; then echo "$TARGET has mounted partitions; unmount first" >&2; exit 2; fi
# Whole disks behind /, /boot, /boot/efi, /usr, the live medium and active swap. findmnt -v drops
# btrfs subvolume suffixes ("/dev/sda3[/root]"); lsblk -s walks up through LVM, LUKS and RAID.
system_disks() {
  local m src
  {
    for m in / /boot /boot/efi /efi /usr /run/live/medium; do
      if [ -e "$m" ]; then findmnt -nvo SOURCE -T "$m" 2>/dev/null || true; fi
    done
    tail -n +2 /proc/swaps 2>/dev/null | while read -r src _; do
      case "$src" in
        /dev/*) echo "$src" ;;
        *) findmnt -nvo SOURCE -T "${src//\\040/ }" 2>/dev/null || true ;; # a swap file
      esac
    done
  } | sort -u | while read -r src; do
    case "$src" in /dev/*) lsblk -nlpso NAME,TYPE "$src" 2>/dev/null | awk '$2 == "disk" {print $1}' || true ;; esac
  done | sort -u
}
if system_disks | grep -qxF -- "$(readlink -f "$TARGET")"; then
  echo "$TARGET holds the running system (/, /boot, swap or the live medium)" >&2; exit 2
fi

echo "Target device:"; lsblk -o NAME,SIZE,MODEL,TRAN,FSTYPE,LABEL,MOUNTPOINT "$TARGET"
if [ $KEEP = 1 ]; then
  # locate the existing persistence partition; its start/size (512-byte sectors) come from sysfs
  PNAME=""
  for n in $(lsblk -nlo NAME "$TARGET"); do   # as root read the label itself: udev's record may be old
    [ "$(blkid -p -s LABEL -o value "/dev/$n" 2>/dev/null || lsblk -dnro LABEL "/dev/$n")" = persistence ] && { PNAME="$n"; break; }
  done
  [ -n "$PNAME" ] || { echo "no partition labelled 'persistence' on $TARGET; run without --keep-persistence" >&2; exit 2; }
  P_START="$(cat "/sys/class/block/$PNAME/start")"; P_SIZE="$(cat "/sys/class/block/$PNAME/size")"
  ISO_SECTORS=$(( (ISO_BYTES + 511) / 512 ))
  if [ "$ISO_SECTORS" -gt "$P_START" ]; then
    echo "new ISO ($ISO_SECTORS sectors) would overlap the persistence partition (starts at $P_START)." >&2
    echo "Run without --keep-persistence (this erases persistence)." >&2; exit 2
  fi
  echo "System on $TARGET will be replaced. Persistence /dev/$PNAME (start $P_START, $((P_SIZE/2048)) MiB) is KEPT."
else
  echo "Everything on $TARGET will be erased. ISO: $ISO, persistence: $SIZE"
fi
if [ $KEEP = 1 ]; then plan "$BYTES" "$P_START,$P_SIZE,L"; else plan "$BYTES"; fi
# A member of a mounted btrfs/ZFS pool, LVM, LUKS or RAID shows no mount point, but is held exclusively.
if [ $DRY = 0 ]; then
  while read -r n; do
    python3 -c 'import os,sys; os.close(os.open(sys.argv[1], os.O_RDONLY|os.O_EXCL))' "$n" 2>/dev/null \
      || { echo "$n is in use (LVM, encryption, RAID or a file system pool): refusing" >&2; exit 2; }
  done < <(lsblk -nlpo NAME "$TARGET")
fi
if [ $YES = 0 ] && [ $DRY = 0 ]; then
  read -r -p "Type the device name ($TARGET) to continue: " ANSWER
  [ "$ANSWER" = "$TARGET" ] || { echo "aborted"; exit 1; }
fi
if [ $KEEP = 1 ]; then
  # The new partition table, persistence entry included, goes first: an update that is interrupted
  # (stick pulled, power loss) leaves the partition findable and can simply be run again.
  run dd if="$PLAN" of="$TARGET" bs=512 count=1 conv=fsync status=none
  run dd if="$ISO" of="$TARGET" bs=4M iflag=skip_bytes oflag=seek_bytes skip=512 seek=512 conv=fsync status=progress
else
  run dd if="$ISO" of="$TARGET" bs=4M conv=fsync status=progress
  append "$LAYOUT" "$TARGET"
fi
# Re-read the partition table. partprobe warns + exits non-zero on an isohybrid ISO's fake
# 2048-byte block descriptor, which is harmless (sfdisk already wrote the table) — tolerate it.
echo "+ partprobe $TARGET (re-read partition table)"
if [ $DRY = 0 ]; then
  partprobe "$TARGET" 2>/dev/null || partx -u "$TARGET" 2>/dev/null || blockdev --rereadpt "$TARGET" 2>/dev/null || true
  udevadm settle 2>/dev/null || true
fi
if [ $DRY = 0 ]; then
  PART="$(sfdisk --json "$TARGET" | python3 -c 'import json,sys; print(json.load(sys.stdin)["partitiontable"]["partitions"][-1]["node"])')"
  for _ in $(seq 1 10); do [ -b "$PART" ] && break; sleep 1; done
  if [ $KEEP = 1 ]; then
    LBL="$(blkid -s LABEL -o value "$PART" 2>/dev/null || true)"
    [ "$LBL" = persistence ] && echo "persistence kept on $PART" || { echo "WARNING: $PART label is '$LBL', expected 'persistence'" >&2; exit 1; }
  else
    run mkfs.ext4 -q -F -L persistence -d "$CONF_DIR" "$PART"
  fi
  run sync
elif [ $KEEP = 1 ]; then
  echo "+ blkid ${TARGET}<3> (check that the label is still 'persistence'; nothing is formatted)"
else
  echo "+ mkfs.ext4 -q -F -L persistence -d <persistence.conf dir> ${TARGET}<3>"
fi
echo "Done. You can remove $TARGET."
