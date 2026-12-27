#!/bin/bash
# Boot a copy-to-RAM entry and screenshot the plymouth splash every 2 s so the progress bar can be
# inspected: build/shots/toram-NN.png. Ends when the live system's self-test marker appears.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT" || exit 1
# Usage: test-toram-progress.sh [--iso FILE]   (default build/backpack.iso)
ISO=build/backpack.iso; [ "${1:-}" = --iso ] && ISO="$2"
mkdir -p build/logs build/shots
rm -f build/qemu-*.sock build/logs/serial-toram.log build/shots/toram-*.p[np][gm]
nohup scripts/test-qemu.sh --headless --iso "$ISO" --direct --append "toram" --tag toram --timeout 300 --keep-alive 10 > build/logs/toram-run.out 2>&1 & QT=$!
until [ -S build/qemu-mon.sock ]; do
  kill -0 $QT 2>/dev/null || { cat build/logs/toram-run.out >&2; exit 1; }
  sleep 1
done
i=0
while ! grep -q BACKPACK-SELFTEST-DONE build/logs/serial-toram.log 2>/dev/null && [ $i -lt 60 ]; do
  i=$((i+1)); n=$(printf '%02d' $i)
  echo "screendump $ROOT/build/shots/toram-$n.ppm" | socat -t3 - UNIX-CONNECT:build/qemu-mon.sock >/dev/null 2>&1
  sleep 2
done
for f in build/shots/toram-*.ppm; do   # without netpbm the .ppm files stay
  if pnmtopng "$f" > "${f%.ppm}.png" 2>/dev/null; then rm -f "$f"; else rm -f "${f%.ppm}.png"; fi
done
echo "captured $(ls build/shots/toram-*.p[np][gm] 2>/dev/null | wc -l) frames; boot: $(grep -ho 'BOOTTIME.*' build/logs/serial-toram.log | head -1)"
