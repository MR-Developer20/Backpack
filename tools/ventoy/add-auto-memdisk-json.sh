#!/bin/sh
# Write a Ventoy auto_memdisk ventoy.json onto the exFAT partition of build/ventoy-usb.img
# (run in a privileged container with /work = the repo).
set -e
apt-get update -qq >/dev/null 2>&1
apt-get install -y -q exfat-fuse fuse3 util-linux >/dev/null 2>&1
cd /work/build || { echo "no /work/build" >&2; exit 1; }
IMG=ventoy-usb.img
# free loops leaked by an earlier run of THIS image only (never `losetup -D`)
for l in $(losetup -j "$IMG" | cut -d: -f1); do losetup -d "$l" || true; done
LOOP=$(losetup --show -f -o 1048576 "$IMG")
trap 'losetup -d "$LOOP" 2>/dev/null || true' EXIT
mkdir -p /mnt/vtoy
mount.exfat-fuse "$LOOP" /mnt/vtoy
mkdir -p /mnt/vtoy/ventoy
cat > /mnt/vtoy/ventoy/ventoy.json <<'JSON'
{
    "auto_memdisk": [
        "/backpack.iso"
    ]
}
JSON
sync
echo "=== ventoy partition now:"; ls -la /mnt/vtoy/ /mnt/vtoy/ventoy/
echo "=== ventoy.json:"; cat /mnt/vtoy/ventoy/ventoy.json
fusermount3 -u /mnt/vtoy 2>/dev/null || umount /mnt/vtoy
echo DONE
