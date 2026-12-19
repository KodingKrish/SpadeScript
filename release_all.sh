#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# release_all.sh — Unified release automation for SpadeScript:
#   1. Resolves GitHub tag & auto-increments version (or accepts manual arg).
#   2. Builds native Linux x64 binary + libspadescript.so.
#   3. Builds Windows x64 binary + spadescript.dll.
#   4. Builds WebAssembly (spadescript.wasm) + packages web bundle.
#   5. Gathers SHA256SUMS.txt for all binaries, libraries, and archives.
#   6. Commits, tags, creates GitHub Release, and uploads all artifacts.
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

OWNER="KodingKrish"
REPO_NAME="SpadeScript"
REPO="${GITHUB_REPO:-${OWNER}/${REPO_NAME}}"
BIN_NAME="${BIN_NAME:-spadescript}"
PKG_ROOT_NAME="SpadeScript"
FOR_BUILT_DIR="$REPO_ROOT/for_built"
LIBS_SRC_DIR="$REPO_ROOT/libraries"
TOOLS_SRC_DIR="$REPO_ROOT/tools"
DEPS_SRC_DIR="$REPO_ROOT/deps"

# Check GitHub PAT early if we need it for releases
if [[ -z "${GH_PAT:-}" ]]; then
  read -r -s -p "Enter GitHub PAT (leave blank to build local archives only): " GH_PAT_INPUT
  echo ""
  GH_PAT="$(printf '%s' "$GH_PAT_INPUT" | tr -d '[:space:]')"
fi

VERSION="${1:-}"

# Auto-version calculation if not supplied
if [[ -z "$VERSION" ]]; then
  BASE_VER="$(grep -m1 '^version' Cargo.toml | sed -E 's/.*"([0-9]+\.[0-9]+\.[0-9]+)".*/\1/')"
  MAJOR="${BASE_VER%%.*}"
  REST="${BASE_VER#*.}"
  MINOR="${REST%%.*}"
  PATCH="${REST#*.}"

  if [[ -n "${GH_PAT:-}" ]]; then
    echo "[info] Querying GitHub releases for existing tags..."
    EXISTING_TAGS="$(curl -fsSL \
      -H "Authorization: Bearer ${GH_PAT}" \
      -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/${REPO}/releases?per_page=100" 2>/dev/null \
      | python3 -c 'import json, sys
try:
    data = json.load(sys.stdin)
    if isinstance(data, list):
        print("\n".join(r["tag_name"] for r in data if isinstance(r, dict) and "tag_name" in r))
except Exception:
    pass' || true)"

    while grep -qx "v${MAJOR}.${MINOR}.${PATCH}" <<< "${EXISTING_TAGS}"; do
      PATCH=$((PATCH + 1))
    done
  fi

  VERSION="${MAJOR}.${MINOR}.${PATCH}"
  sed -i -E "0,/^version = \".*\"/s//version = \"${VERSION}\"/" Cargo.toml
  echo "[info] Active release version: v${VERSION} (synced to Cargo.toml)"
fi

[[ "$VERSION" == v* ]] && TAG="$VERSION" || TAG="v$VERSION"
BUILT_TAG_DIR="$FOR_BUILT_DIR/$TAG"
DIST_DIR="$REPO_ROOT/dist/$TAG"
mkdir -p "$BUILT_TAG_DIR" "$DIST_DIR"

ensure_target() {
  local target="$1"
  if rustup target list --installed | grep -qx "$target"; then
    return 0
  fi
  echo "[info] Installing Rust target $target..."
  rustup target add "$target" || return 1
}

copy_dir_contents() {
  local src="$1"
  local dst="$2"
  mkdir -p "$dst"
  if [[ -d "$src" ]] && [[ -n "$(ls -A "$src" 2>/dev/null)" ]]; then
    cp -a "$src/." "$dst/"
  fi
}

# 1. Native desktop targets
TARGETS=(
  "linux-x64|x86_64-unknown-linux-gnu|"
  "windows-x64|x86_64-pc-windows-gnu|.exe"
)

for entry in "${TARGETS[@]}"; do
  IFS='|' read -r label target ext <<< "$entry"
  echo ""
  echo "=== Building $label ($target) ==="
  if ! ensure_target "$target"; then
    echo "[warn] Skipping $label: target $target not installed."
    continue
  fi

  if ! cargo build --release --target "$target"; then
    echo "[warn] Skipping $label: build failed for $target."
    continue
  fi

  out_bin="target/$target/release/${BIN_NAME}${ext}"
  if [[ ! -f "$out_bin" ]]; then
    echo "[warn] Skipping $label: binary $out_bin missing."
    continue
  fi

  bundle_parent="$BUILT_TAG_DIR/${BIN_NAME}-${TAG}-${label}"
  app_dir="$bundle_parent/${PKG_ROOT_NAME}"
  rm -rf "$bundle_parent"
  mkdir -p "$app_dir/libraries" "$app_dir/tools" "$app_dir/deps"

  # Copy primary executable
  cp "$out_bin" "$app_dir/${PKG_ROOT_NAME}${ext}"

  # Copy libraries and tools
  [[ -d "$LIBS_SRC_DIR" ]] && copy_dir_contents "$LIBS_SRC_DIR" "$app_dir/libraries"
  [[ -d "$TOOLS_SRC_DIR" ]] && copy_dir_contents "$TOOLS_SRC_DIR" "$app_dir/tools"
  [[ -d "$DEPS_SRC_DIR" ]] && copy_dir_contents "$DEPS_SRC_DIR" "$app_dir/deps"
  [[ -f "include/spadescript.h" ]] && cp "include/spadescript.h" "$app_dir/deps/"

  # Copy compiled .so, .dll, and .a artifacts to deps/ AND stage them for root archive upload
  for libfile in "target/$target/release/lib${BIN_NAME}.so" \
                 "target/$target/release/${BIN_NAME}.dll" \
                 "target/$target/release/lib${BIN_NAME}.a" \
                 "target/$target/release/${BIN_NAME}.lib"; do
    if [[ -f "$libfile" ]]; then
      cp "$libfile" "$app_dir/deps/"
      cp "$libfile" "$DIST_DIR/"
      echo "[ok] Staged dynamic library: $(basename "$libfile")"
    fi
  done

  [[ -f "README.md" ]] && cp "README.md" "$bundle_parent/"
  [[ -f "LICENSE" ]] && cp "LICENSE" "$bundle_parent/"

  if [[ "$label" == windows-* ]]; then
    if command -v zip >/dev/null 2>&1; then
      (cd "$BUILT_TAG_DIR" && zip -qr "$DIST_DIR/${BIN_NAME}-${TAG}-${label}.zip" "${BIN_NAME}-${TAG}-${label}")
      echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.zip"
    else
      (cd "$BUILT_TAG_DIR" && tar -czf "$DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz" "${BIN_NAME}-${TAG}-${label}")
      echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz"
    fi
  else
    (cd "$BUILT_TAG_DIR" && tar -czf "$DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz" "${BIN_NAME}-${TAG}-${label}")
    echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz"
  fi
done

# 2. WebAssembly Target
echo ""
echo "=== Building WebAssembly (wasm32-unknown-unknown) ==="
if ensure_target "wasm32-unknown-unknown"; then
  if cargo build --lib --release --target wasm32-unknown-unknown; then
    mkdir -p web
    cp "target/wasm32-unknown-unknown/release/${BIN_NAME}.wasm" "web/${BIN_NAME}.wasm"
    cp "web/${BIN_NAME}.wasm" "$DIST_DIR/${BIN_NAME}-${TAG}.wasm"
    (cd web && tar -czf "$DIST_DIR/${BIN_NAME}-${TAG}-web.tar.gz" "${BIN_NAME}.wasm" spadescript.js index.html)
    echo "[ok] Packaged WebAssembly assets -> $DIST_DIR/${BIN_NAME}-${TAG}-web.tar.gz"
  else
    echo "[warn] WASM build failed."
  fi
fi

# 3. Checksums
echo ""
echo "=== Generating Checksums ==="
shopt -s nullglob
all_dist_files=("$DIST_DIR"/*)
shopt -u nullglob
if [[ ${#all_dist_files[@]} -gt 0 ]]; then
  (
    cd "$DIST_DIR"
    rm -f SHA256SUMS.txt
    sha256sum * > SHA256SUMS.txt
  )
  echo "[ok] Generated $DIST_DIR/SHA256SUMS.txt"
fi

# 4. GitHub Release (if GH_PAT provided)
if [[ -z "${GH_PAT:-}" ]]; then
  echo ""
  echo "=== LOCAL BUILD COMPLETE ($TAG) ==="
  echo "Artifacts are stored in $DIST_DIR:"
  ls -lh "$DIST_DIR"
  exit 0
fi

echo ""
echo "=== Publishing Release to GitHub ($TAG) ==="
AUTH_CODE="$(curl -sS -o /dev/null -w "%{http_code}" \
  -H "Authorization: Bearer ${GH_PAT}" \
  -H "Accept: application/vnd.github+json" \
  https://api.github.com/user)"

if [[ "$AUTH_CODE" != "200" ]]; then
  echo "[error] GitHub PAT authentication failed (HTTP $AUTH_CODE)." >&2
  exit 1
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
REMOTE_HOST="github.com/${REPO}.git"
ORIG_REMOTE="$(git remote get-url origin 2>/dev/null || echo "https://${REMOTE_HOST}")"
CLEAN_REMOTE="https://${REMOTE_HOST}"

cleanup_remote() {
  git remote set-url origin "$ORIG_REMOTE" >/dev/null 2>&1 || true
}
trap cleanup_remote EXIT

git config user.name "${GIT_USER_NAME:-KodingKrish}"
git config user.email "${GIT_USER_EMAIL:-KodingKrish@users.noreply.github.com}"

git add -A
if ! git diff --cached --quiet; then
  git commit -m "Release $TAG"
fi

git remote set-url origin "https://KodingKrish:${GH_PAT}@${REMOTE_HOST}"
git push -u origin "$BRANCH"

if ! git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  git tag -a "$TAG" -m "Release $TAG"
fi
git push origin "$TAG"

RESP_FILE="$(mktemp)"
trap 'rm -f "$RESP_FILE"; cleanup_remote' EXIT

HTTP_CODE="$(curl -sS -o "$RESP_FILE" -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${GH_PAT}" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${REPO}/releases" \
  -d "{\"tag_name\":\"${TAG}\",\"name\":\"${TAG}\",\"body\":\"SpadeScript release ${TAG} with full native binaries, dynamic libraries (.so / .dll), and WebAssembly web runtime.\"}")"

if [[ "$HTTP_CODE" == "422" ]]; then
  HTTP_CODE="$(curl -sS -o "$RESP_FILE" -w "%{http_code}" \
    -H "Authorization: Bearer ${GH_PAT}" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/${REPO}/releases/tags/${TAG}")"
fi

if [[ "$HTTP_CODE" != "200" && "$HTTP_CODE" != "201" ]]; then
  echo "[error] Failed to create or access GitHub release (HTTP $HTTP_CODE):" >&2
  cat "$RESP_FILE" >&2
  echo "" >&2
  exit 1
fi

UPLOAD_URL="$(python3 -c 'import json, sys; data = json.load(open(sys.argv[1])); print(data["upload_url"].split("{")[0])' "$RESP_FILE")"

shopt -s nullglob
upload_assets=("$DIST_DIR"/*)
shopt -u nullglob

for asset in "${upload_assets[@]}"; do
  [[ -f "$asset" ]] || continue
  fname="$(basename "$asset")"
  echo "Uploading: $fname..."
  curl -fsSL -X POST \
    -H "Authorization: Bearer ${GH_PAT}" \
    -H "Accept: application/vnd.github+json" \
    -H "Content-Type: application/octet-stream" \
    --data-binary @"$asset" \
    "${UPLOAD_URL}?name=${fname}" >/dev/null
  echo "[ok] Uploaded $fname"
done

git remote set-url origin "$CLEAN_REMOTE"
echo ""
echo "=== RELEASE $TAG PUBLISHED SUCCESSFULLY ==="
