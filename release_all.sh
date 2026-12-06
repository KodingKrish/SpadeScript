#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# release_all.sh — Cross-compile SpadeScript for Linux, Windows & macOS,
# package release archives, push to Git, and publish a GitHub Release.
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

BIN_NAME="${BIN_NAME:-spadescript}"
VERSION="${1:-}"

if [[ -z "$VERSION" ]]; then
  VERSION="$(awk -F'"' '/^version[[:space:]]*=/ { print $2; exit }' Cargo.toml)"
fi
if [[ -z "$VERSION" ]]; then
  echo "[error] Could not determine version. Pass it as first arg, e.g. ./release_all.sh v0.1.0" >&2
  exit 1
fi
[[ "$VERSION" == v* ]] && TAG="$VERSION" || TAG="v$VERSION"

DIST_DIR="$REPO_ROOT/dist/$TAG"
mkdir -p "$DIST_DIR"

# Target definitions: "label|rust_target|exe_suffix"
TARGETS=(
  "linux-x64|x86_64-unknown-linux-gnu|"
  "windows-x64|x86_64-pc-windows-gnu|.exe"
)

ensure_target() {
  local target="$1"
  if rustup target list --installed | grep -qx "$target"; then
    return 0
  fi
  echo "[info] Installing Rust target $target..."
  rustup target add "$target" || return 1
}

build_and_pack() {
  local label="$1"
  local target="$2"
  local ext="$3"

  echo ""
  echo "=== Building $label ($target) ==="
  if ! ensure_target "$target"; then
    echo "[warn] Skipping $label: target $target could not be installed."
    return 0
  fi

  if ! cargo build --release --target "$target"; then
    echo "[warn] Skipping $label: build failed for $target (missing cross-linker/SDK on this host)."
    return 0
  fi

  local out_bin="target/$target/release/${BIN_NAME}${ext}"
  if [[ ! -f "$out_bin" ]]; then
    echo "[warn] Skipping $label: expected binary at $out_bin not found."
    return 0
  fi

  local stage_dir="$DIST_DIR/${BIN_NAME}-${TAG}-${label}"
  rm -rf "$stage_dir"
  mkdir -p "$stage_dir"

  cp "$out_bin" "$stage_dir/"
  [[ -f "include/spadescript.h" ]] && cp "include/spadescript.h" "$stage_dir/"
  [[ -f "README.md" ]] && cp "README.md" "$stage_dir/"
  [[ -f "LICENSE" ]] && cp "LICENSE" "$stage_dir/"

  # Also include shared library if produced alongside binary
  for lib in "target/$target/release/lib${BIN_NAME}.so" \
             "target/$target/release/${BIN_NAME}.dll" \
             "target/$target/release/lib${BIN_NAME}.dylib"; do
    [[ -f "$lib" ]] && cp "$lib" "$stage_dir/"
  done

  if [[ "$label" == windows-* ]]; then
    if command -v zip >/dev/null 2>&1; then
      (cd "$DIST_DIR" && zip -qr "${BIN_NAME}-${TAG}-${label}.zip" "${BIN_NAME}-${TAG}-${label}")
      echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.zip"
    else
      (cd "$DIST_DIR" && tar -czf "${BIN_NAME}-${TAG}-${label}.tar.gz" "${BIN_NAME}-${TAG}-${label}")
      echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz (zip not installed)"
    fi
  else
    (cd "$DIST_DIR" && tar -czf "${BIN_NAME}-${TAG}-${label}.tar.gz" "${BIN_NAME}-${TAG}-${label}")
    echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz"
  fi
}

for entry in "${TARGETS[@]}"; do
  IFS='|' read -r label target ext <<< "$entry"
  build_and_pack "$label" "$target" "$ext"
done

# Generate checksums if any archives were created
shopt -s nullglob
archives=("$DIST_DIR"/*.tar.gz "$DIST_DIR"/*.zip)
shopt -u nullglob
if [[ ${#archives[@]} -gt 0 ]]; then
  (
    cd "$DIST_DIR"
    names=()
    for a in "${archives[@]}"; do
      [[ -f "$a" ]] && names+=("$(basename "$a")")
    done
    sha256sum "${names[@]}" > SHA256SUMS.txt
  )
  echo "[ok] Wrote SHA256SUMS.txt"
fi

# Git commit, tag & push
echo ""
echo "=== Pushing Git changes & tag $TAG ==="
git add -A
if ! git diff --cached --quiet; then
  git commit -m "Release $TAG"
else
  echo "[info] No unstaged/staged changes to commit."
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
git push -u origin "$BRANCH"

if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  echo "[info] Tag $TAG already exists locally."
else
  git tag -a "$TAG" -m "Release $TAG"
fi
git push origin "$TAG"

# Publish GitHub Release if gh CLI is available
if command -v gh >/dev/null 2>&1; then
  echo ""
  echo "=== Creating GitHub Release $TAG ==="
  assets=()
  for f in "$DIST_DIR"/*.tar.gz "$DIST_DIR"/*.zip "$DIST_DIR"/SHA256SUMS.txt; do
    [[ -f "$f" ]] && assets+=("$f")
  done

  if gh release view "$TAG" >/dev/null 2>&1; then
    if [[ ${#assets[@]} -gt 0 ]]; then
      gh release upload "$TAG" "${assets[@]}" --clobber
    fi
    echo "[ok] Updated existing GitHub Release $TAG"
  else
    if [[ ${#assets[@]} -gt 0 ]]; then
      gh release create "$TAG" "${assets[@]}" --title "$TAG" --notes "Release $TAG"
    else
      gh release create "$TAG" --title "$TAG" --notes "Release $TAG"
    fi
    echo "[ok] Created GitHub Release $TAG"
  fi
else
  echo "[info] 'gh' CLI not found; pushed tag $TAG. Create the GitHub Release manually or via CI."
fi

echo ""
echo "=== DONE ($TAG) ==="