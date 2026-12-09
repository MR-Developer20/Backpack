#!/bin/sh
# Build the eDEX-UI .deb inside the backpack-edex container (scripts/build-edex-deb.sh runs it).
# Each step logs to a file and prints its tail; a failing step prints more and stops the build
# (piping into `tail` would hide npm / electron-builder failures behind tail's exit status).
set -e
cd /work/touchmode/edex || { echo "no /work/touchmode/edex" >&2; exit 1; }
export npm_config_cache=/tmp/npmcache ELECTRON_CACHE=/tmp/ecache ELECTRON_BUILDER_CACHE=/tmp/ebcache
export USE_SYSTEM_FPM=false DEBUG=electron-builder
LOGS="$(mktemp -d)"
step() { # step NAME TAIL_LINES COMMAND...
  name=$1; n=$2; shift 2
  if "$@" > "$LOGS/$name.log" 2>&1; then tail -n "$n" "$LOGS/$name.log"
  else rc=$?; tail -n 60 "$LOGS/$name.log"; echo "=== $name FAILED (exit $rc)" >&2; exit "$rc"; fi
}
echo "=== prebuild (rsync+minify+install into prebuild-src)"
rm -rf prebuild-src dist
rsync -a src/ prebuild-src --exclude node_modules
step minify 3 node prebuild-minify.js
step npm-install 4 sh -c 'cd prebuild-src && npm install --no-audit --no-fund'
echo "=== electron-builder deb x64"
step electron-builder 25 ./node_modules/.bin/electron-builder build -l --x64
echo "=== dist output:"; ls -la dist/*.deb
