#!/usr/bin/env bash
set -euo pipefail

if [[ ! -f "release_all.sh.bak" ]]; then
  echo "[error] release_all.sh.bak not found" >&2
  exit 1
fi

cp "release_all.sh.bak" "release_all.sh"

python3 - <<'PY'
from pathlib import Path

p = Path("release_all.sh")
src = p.read_text(encoding="utf-8")

# Fix unbound ${TAG} in the early error message
src = src.replace(
    "e.g. ./release_all.sh ${TAG}",
    "e.g. ./release_all.sh v0.1.0",
)

target = '''VERSION="${1:-}"

if [[ -z "$VERSION" ]]; then
  VERSION="$(awk -F'"' '/^version[[:space:]]*=/ { print $2; exit }' Cargo.toml)"
fi'''

replacement = '''VERSION="${1:-}"

if [[ -z "$VERSION" && -x "./next_release_ver.sh" ]]; then
  NEXT_TAG="$(./next_release_ver.sh | awk -F': ' '/Next available release version:/ {print $2; exit}')"
  if [[ -n "$NEXT_TAG" ]]; then
    NEXT_VER="${NEXT_TAG#v}"
    sed -i -E "0,/^version = \\".*\\"/s//version = \\"${NEXT_VER}\\"/" Cargo.toml
    echo "[info] Auto-selected ${NEXT_TAG} and synced Cargo.toml"
  fi
fi

if [[ -z "$VERSION" ]]; then
  VERSION="$(awk -F'"' '/^version[[:space:]]*=/ { print $2; exit }' Cargo.toml)"
fi'''

if target not in src:
    raise SystemExit("Expected VERSION lookup block not found in release_all.sh")

src = src.replace(target, replacement, 1)
p.write_text(src, encoding="utf-8")
print("[ok] Updated release_all.sh cleanly")
PY

diff -u release_all.sh.bak release_all.sh || true
