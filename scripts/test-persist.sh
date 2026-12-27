#!/bin/bash
# Persistence test matrix: for BIOS and UEFI, boot a fresh USB image 3 times:
#   1. normal boot  -> expect PERSIST-MARKER-CREATED
#   2. normal boot  -> expect PERSIST-MARKER-FOUND
#   3. toram boot   -> expect PERSIST-MARKER-FOUND and /home on the persistence device
# Usage: test-persist.sh [--iso FILE]   (default build/backpack.iso; make test-persist passes $(ISO))
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; IMG="$ROOT/build/test-usb.img"; T="$ROOT/scripts/test-qemu.sh"
ISO="$ROOT/build/backpack.iso"
while [ $# -gt 0 ]; do
  case "$1" in
    --iso) ISO="$2"; shift;;
    *) echo "unknown arg: $1" >&2; exit 2;;
  esac; shift
done
[ -f "$ISO" ] || { echo "missing ISO: $ISO" >&2; exit 2; }
pass=0; fail=0
check() { # check TAG EXPECT   right after a boot: its exit status (3 = missing tools, failed units, no GUI) counts
  local rc=$?
  if [ $rc = 0 ] && grep -q "$2" "$ROOT/build/logs/serial-$1.log" && grep -q BACKPACK-SELFTEST-DONE "$ROOT/build/logs/serial-$1.log"; then
    echo "PASS $1: $2 ($(grep -o 'HOME-MOUNT: .*' "$ROOT/build/logs/serial-$1.log"))"; pass=$((pass+1))
  else echo "FAIL $1: expected $2, test-qemu.sh exit $rc"; grep -aE '^(PERSIST|HOME-MOUNT|STATE|MISSING|FAILED-UNIT|LIVE-USER|GUI-SESSION|TOUCH-SESSION)' "$ROOT/build/logs/serial-$1.log" | head -n 12; fail=$((fail+1)); fi
}
for fw in bios uefi; do
  U=""; [ $fw = uefi ] && U="--uefi"
  "$ROOT/scripts/mkusb.sh" --image "$IMG" --iso "$ISO" --yes >/dev/null
  "$T" --headless $U --iso "$ISO" --disk "$IMG" --tag "persist-$fw-1" --timeout 300 >/dev/null 2>&1; check "persist-$fw-1" PERSIST-MARKER-CREATED
  "$T" --headless $U --iso "$ISO" --disk "$IMG" --tag "persist-$fw-2" --timeout 300 >/dev/null 2>&1; check "persist-$fw-2" PERSIST-MARKER-FOUND
  "$T" --headless $U --iso "$ISO" --disk "$IMG" --direct --append toram --tag "persist-$fw-toram" --timeout 300 >/dev/null 2>&1; check "persist-$fw-toram" PERSIST-MARKER-FOUND
done
echo "persistence: $pass passed, $fail failed"; [ $fail = 0 ]
