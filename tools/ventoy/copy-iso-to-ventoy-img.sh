#!/bin/sh
# Copy build/backpack.iso onto the exFAT partition of build/ventoy-usb.img (run in a privileged
# container with /work = the repo).
set -e
apt-get update -qq >/dev/null 2>&1
apt-get install -y -q exfat-fuse fuse3 util-linux >/dev/null 2>&1
cd /work/build || { echo "no /work/build" >&2; exit 1; }
IMG=ventoy-usb.img
# free loops leaked by an earlier run of THIS image only (never `losetup -D`: it detaches every
# loop device on the host, the container shares them)
for l in $(losetup -j "$IMG" | cut -d: -f1); do losetup -d "$l" || true; done
LOOP=$(losetup --show -f -o 1048576 "$IMG")   # exFAT data partition starts at 1 MiB
trap 'losetup -d "$LOOP" 2>/dev/null || true' EXIT
echo "loop=$LOOP"; ls -l "$LOOP" 2>&1
mkdir -p /mnt/vtoy
if mount.exfat-fuse "$LOOP" /mnt/vtoy 2>/tmp/e; then
  echo "mounted"; cp /work/build/backpack.iso /mnt/vtoy/; sync; ls -l /mnt/vtoy/
  fusermount3 -u /mnt/vtoy 2>/dev/null || umount /mnt/vtoy
  echo "COPY-OK"
else
  echo "mount failed:"; cat /tmp/e; exit 1
fi
chown "$(stat -c %u /work/build):$(stat -c %g /work/build)" "$IMG"
