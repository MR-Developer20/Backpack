#!/bin/bash
# Test scripts/mkusb.sh with a small stand-in ISO: image files as any user, and as root with loop
# devices also device mode (update that keeps persistence, refusals). Never touches a real drive.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; MK="$ROOT/scripts/mkusb.sh"
W="$(mktemp -d)"; LOOPS=()
cleanup() { for l in "${LOOPS[@]}"; do umount "$l"* 2>/dev/null || true; losetup -d "$l" 2>/dev/null || true; done; rm -rf "$W"; }
trap cleanup EXIT
ok() { echo "ok: $*"; }
die() { echo "FAIL: $*" >&2; exit 1; }

iso() {  # FILE MIB FILL: an MBR with the ISO's two partitions, a volume descriptor, filler
  python3 - "$@" <<'P'
import struct, sys
path, mib, fill = sys.argv[1], int(sys.argv[2]), sys.argv[3].encode()
n = mib << 20
b = bytearray(fill * n)
b[440:512] = struct.pack("<IH", 0x1234567, 0) + b"\x80\0\0\0\0\0\0\0" + struct.pack("<II", 0, n // 512) \
    + b"\0\0\0\0\xef\0\0\0" + struct.pack("<II", 2048, 2048) + bytes(32) + b"\x55\xaa"
b[32768:32774] = b"\x01CD001"
b[32768 + 80:32768 + 84] = struct.pack("<I", n // 2048)
open(path, "wb").write(b)
P
}
start_of() { sfdisk --json "$1" | python3 -c 'import json,sys; print(json.load(sys.stdin)["partitiontable"]["partitions"][2]["start"])'; }
refused() { local why="$1"; shift; if "$@" > "$W/out" 2>&1; then cat "$W/out"; die "not refused: $why"; fi; grep -q "$why" "$W/out" || { cat "$W/out"; die "expected '$why'"; }; ok "refused: $why"; }

mkdir "$W/Marc's files"; A="$W/Marc's files/a.iso"; IMG="$W/Marc's files/stick.img"
iso "$A" 8 A; iso "$W/b.iso" 40 B; iso "$W/huge.iso" 1100 C; ln -s huge.iso "$W/latest.iso"
echo junk > "$W/junk.iso"

"$MK" --yes --iso "$A" --image "$IMG" --image-size 2G --size 200M > "$W/out" || { cat "$W/out"; die "image mode"; }
if grep -q "^note:" "$W/out"; then die "a note although there is headroom"; fi
[ "$(start_of "$IMG")" = $((8 * 2048 + 2097152)) ] || die "no headroom before persistence"
dd if="$IMG" of="$W/p3" bs=1M skip=1032 count=200 status=none
[ "$(blkid -s LABEL -o value "$W/p3")" = persistence ] || die "label"
e2fsck -fn "$W/p3" > /dev/null 2>&1 || die "e2fsck"
debugfs -R 'cat persistence.conf' "$W/p3" 2>/dev/null | grep -qx /var/lib/backpack || die "persistence.conf"
ok "image mode, apostrophe in the paths, 1 GiB headroom"
"$MK" --yes --iso "$A" --image "$W/small.img" --image-size 300M --size 200M > "$W/out"
grep -q "^note: no room for the usual 1 GB" "$W/out" || die "the missing headroom is not mentioned"
[ "$(start_of "$W/small.img")" -lt 30000 ] || die "small target"
ok "no headroom on a small target"
refused "not an ISO 9660 image" "$MK" --yes --iso "$W/junk.iso" --image "$W/x.img"
refused "nothing was written" "$MK" --yes --iso "$A" --image "$W/x.img" --image-size 1G --size 5G
refused "does not fit" "$MK" --yes --iso "$W/huge.iso" --image "$W/x.img" --image-size 1G --size 100M
refused "needs a value" "$MK" --iso
[ ! -e "$W/x.img" ] || die "a refused run left an image"

if [ "$(id -u)" != 0 ] || ! losetup -f >/dev/null 2>&1; then echo "skipped: device mode (needs root and loop devices)"; exit 0; fi
truncate -s 3G "$W/disk.img"; D="$(losetup -Pf --show "$W/disk.img")"; LOOPS+=("$D")
# mkusb.sh takes whole disks only and lsblk calls these "loop": say "disk" for our own device
mkdir "$W/bin"; cat > "$W/bin/lsblk" <<P
#!/bin/sh
[ "\$*" = "-dno TYPE $D" ] && { echo disk; exit 0; }
exec $(command -v lsblk) "\$@"
P
chmod +x "$W/bin/lsblk"; export PATH="$W/bin:$PATH"
"$MK" --yes --iso "$A" --size 200M "$D" > "$W/out" 2>&1 || { cat "$W/out"; die "device mode"; }
mkdir "$W/m"; mount "$D"p3 "$W/m"; echo saved > "$W/m/file"
refused "mounted" "$MK" --yes --iso "$W/b.iso" --keep-persistence "$D"
umount "$W/m"
refused "overlap" "$MK" --yes --iso "$W/latest.iso" --keep-persistence "$D"
"$MK" --dry-run --iso "$W/b.iso" --keep-persistence "$D" | grep -q mkfs && die "a dry-run update speaks of mkfs"
"$MK" --yes --iso "$W/b.iso" --keep-persistence "$D" > "$W/out" 2>&1 || { cat "$W/out"; die "update"; }
mount "$D"p3 "$W/m"; [ "$(cat "$W/m/file")" = saved ] || die "saved file lost"; umount "$W/m"
cmp <(tail -c +513 "$W/b.iso") <(tail -c +513 "$D" | head -c $((40 * 1048576 - 512))) || die "image not written"
ok "update keeps persistence"
# an update that dies half way: the partition is still found and the update can be run again
cat > "$W/bin/dd" <<P
#!/bin/sh
case "\$*" in *skip=512*) $(command -v dd) if="$W/b.iso" of="$D" bs=4M count=3 iflag=skip_bytes oflag=seek_bytes skip=512 seek=512 status=none; exit 1;; esac
exec $(command -v dd) "\$@"
P
chmod +x "$W/bin/dd"
"$MK" --yes --iso "$W/b.iso" --keep-persistence "$D" > "$W/out" 2>&1 && die "the cut update did not fail"
rm "$W/bin/dd"; partx -u "$D" 2>/dev/null || true
"$MK" --yes --iso "$W/b.iso" --keep-persistence "$D" > "$W/out" 2>&1 || { cat "$W/out"; die "retry after a cut update"; }
mount "$D"p3 "$W/m"; [ "$(cat "$W/m/file")" = saved ] || die "saved file lost after the cut update"; umount "$W/m"
ok "an interrupted update can be repeated"
python3 - "$D"p3 "$MK" "$A" "$D" <<'P' || die "a held partition was not refused"
import os, subprocess, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_EXCL)   # what LVM, LUKS, RAID and btrfs members look like
r = subprocess.run([sys.argv[2], "--yes", "--iso", sys.argv[3], "--size", "200M", sys.argv[4]], capture_output=True, text=True)
sys.exit(0 if r.returncode == 2 and "is in use" in r.stderr else print(r) or 1)
P
ok "refused: a partition another program holds"
echo "all passed"
