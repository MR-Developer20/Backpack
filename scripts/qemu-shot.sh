#!/bin/bash
# Screenshot the running QEMU guest to build/shots/NAME.png
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; SOCK="${QEMU_MON:-$ROOT/build/qemu-mon.sock}"; N=$1
P="$ROOT/build/shots/$N"; mkdir -p "$ROOT/build/shots"; rm -f "$P.png" "$P.ppm"
echo "screendump $P.ppm" | socat - "UNIX-CONNECT:$SOCK" >/dev/null; sleep 1
[ -s "$P.ppm" ] || { echo "no screenshot (is the VM running?)" >&2; exit 1; }
if pnmtopng "$P.ppm" > "$P.png" 2>/dev/null; then rm -f "$P.ppm"; echo "build/shots/$N.png"
else rm -f "$P.png"; echo "build/shots/$N.ppm (install netpbm for a .png)"; fi
