#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# release_all.sh — Cross-compile SpadeScript for Linux & Windows, stage into
# for_built/SpadeScript/{binary,libraries,tools,deps}, package release
# archives + SHA256SUMS.txt, push branch & tag to GitHub, and publish the
# GitHub Release via REST API.
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

BIN_NAME="${BIN_NAME:-spadescript}"
PKG_ROOT_NAME="SpadeScript"
FOR_BUILT_DIR="${FOR_BUILT_DIR:-$REPO_ROOT/for_built}"
LIBS_SRC_DIR="${LIBS_SRC_DIR:-$REPO_ROOT/libraries}"
TOOLS_SRC_DIR="${TOOLS_SRC_DIR:-$REPO_ROOT/tools}"
DEPS_SRC_DIR="${DEPS_SRC_DIR:-$REPO_ROOT/deps}"
REPO="${GITHUB_REPO:-KodingKrish/SpadeScript}"
VERSION="${1:-}"

if [[ -z "$VERSION" && -x "./next_release_ver.sh" ]]; then
  NEXT_TAG="$(./next_release_ver.sh | awk -F': ' '/Next available release version:/ {print $2; exit}')"
  if [[ -n "$NEXT_TAG" ]]; then
    NEXT_VER="${NEXT_TAG#v}"
    sed -i -E "0,/^version = \".*\"/s//version = \"${NEXT_VER}\"/" Cargo.toml
    echo "[info] Auto-selected ${NEXT_TAG} and synced Cargo.toml"
  fi
fi

if [[ -z "$VERSION" ]]; then
  VERSION="$(awk -F'"' '/^version[[:space:]]*=/ { print $2; exit }' Cargo.toml)"
fi
if [[ -z "$VERSION" ]]; then
  echo "[error] Could not determine version. Pass it as first arg, e.g. ./release_all.sh v0.1.0" >&2
  exit 1
fi
[[ "$VERSION" == v* ]] && TAG="$VERSION" || TAG="v$VERSION"

BUILT_TAG_DIR="$FOR_BUILT_DIR/$TAG"
DIST_DIR="$REPO_ROOT/dist/$TAG"
mkdir -p "$BUILT_TAG_DIR" "$DIST_DIR"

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

copy_dir_contents() {
  local src="$1"
  local dst="$2"
  mkdir -p "$dst"
  if [[ -d "$src" ]] && [[ -n "$(ls -A "$src" 2>/dev/null)" ]]; then
    cp -a "$src/." "$dst/"
  fi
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

  local bundle_parent="$BUILT_TAG_DIR/${BIN_NAME}-${TAG}-${label}"
  local app_dir="$bundle_parent/${PKG_ROOT_NAME}"
  rm -rf "$bundle_parent"
  mkdir -p "$app_dir/libraries" "$app_dir/tools" "$app_dir/deps"

  # 1. Compiled executable inside for_built/<TAG>/.../SpadeScript/
  cp "$out_bin" "$app_dir/${PKG_ROOT_NAME}${ext}"

  # 2. Libraries pulled from the repo's libraries/ folder (e.g. ssmath, mathimaitons)
  if [[ -d "$LIBS_SRC_DIR" ]]; then
    copy_dir_contents "$LIBS_SRC_DIR" "$app_dir/libraries"
    echo "[ok] Copied libraries from $LIBS_SRC_DIR -> $app_dir/libraries"
  else
    echo "[warn] Libraries directory '$LIBS_SRC_DIR' not found; leaving $app_dir/libraries empty."
  fi

  # 3. Tools folder ("the other stuff")
  if [[ -d "$TOOLS_SRC_DIR" ]]; then
    copy_dir_contents "$TOOLS_SRC_DIR" "$app_dir/tools"
    echo "[ok] Copied tools from $TOOLS_SRC_DIR -> $app_dir/tools"
  fi

  # 4. Deps folder ("the other stuff" + headers + shared libs)
  copy_dir_contents "$DEPS_SRC_DIR" "$app_dir/deps"
  [[ -f "include/spadescript.h" ]] && cp "include/spadescript.h" "$app_dir/deps/"

  for lib in "target/$target/release/lib${BIN_NAME}.so" \
             "target/$target/release/${BIN_NAME}.dll" \
             "target/$target/release/lib${BIN_NAME}.dylib"; do
    [[ -f "$lib" ]] && cp "$lib" "$app_dir/deps/"
  done

  [[ -f "README.md" ]] && cp "README.md" "$bundle_parent/"
  [[ -f "LICENSE" ]] && cp "LICENSE" "$bundle_parent/"

  if [[ "$label" == windows-* ]]; then
    if command -v zip >/dev/null 2>&1; then
      (cd "$BUILT_TAG_DIR" && zip -qr "$DIST_DIR/${BIN_NAME}-${TAG}-${label}.zip" "${BIN_NAME}-${TAG}-${label}")
      echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.zip"
    else
      (cd "$BUILT_TAG_DIR" && tar -czf "$DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz" "${BIN_NAME}-${TAG}-${label}")
      echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz (zip not installed)"
    fi
  else
    (cd "$BUILT_TAG_DIR" && tar -czf "$DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz" "${BIN_NAME}-${TAG}-${label}")
    echo "[ok] Packaged $DIST_DIR/${BIN_NAME}-${TAG}-${label}.tar.gz"
  fi
}

for entry in "${TARGETS[@]}"; do
  IFS='|' read -r label target ext <<< "$entry"
  build_and_pack "$label" "$target" "$ext"
done

# Generate checksums only for archives that actually exist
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

# Prompt and sanitize GitHub PAT cleanly
if [[ -z "${GH_PAT:-}" ]]; then
  read -r -s -p "Enter GitHub PAT: " GH_PAT
  echo ""
fi
GH_PAT="$(printf '%s' "$GH_PAT" | tr -d '[:space:]')"

if [[ -z "$GH_PAT" ]]; then
  echo "[error] GH_PAT is empty; cannot authenticate with GitHub." >&2
  exit 1
fi

AUTH_CODE="$(curl -sS -o /dev/null -w "%{http_code}" \
  -H "Authorization: Bearer ${GH_PAT}" \
  -H "Accept: application/vnd.github+json" \
  https://api.github.com/user)"

if [[ "$AUTH_CODE" != "200" ]]; then
  echo "[error] GitHub token authentication failed (HTTP $AUTH_CODE). Check token value/scopes and retry." >&2
  exit 1
fi
echo "[ok] GitHub PAT verified (HTTP 200)."

# Commit, tag, and push to GitHub using PAT (and scrub token from origin URL on exit)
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
else
  echo "[info] No staged changes to commit."
fi

git remote set-url origin "https://KodingKrish:${GH_PAT}@${REMOTE_HOST}"
git push -u origin "$BRANCH"

if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  echo "[info] Tag $TAG already exists locally."
else
  git tag -a "$TAG" -m "Release $TAG"
fi
git push origin "$TAG"

# Create or fetch GitHub Release and upload assets
RESP_FILE="$(mktemp)"
trap 'rm -f "$RESP_FILE"; cleanup_remote' EXIT

HTTP_CODE="$(curl -sS -o "$RESP_FILE" -w "%{http_code}" -X POST \
  -H "Authorization: Bearer ${GH_PAT}" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${REPO}/releases" \
  -d "{\"tag_name\":\"${TAG}\",\"name\":\"${TAG}\",\"body\":\"Release ${TAG}\"}")"

if [[ "$HTTP_CODE" = "422" ]]; then
  HTTP_CODE="$(curl -sS -o "$RESP_FILE" -w "%{http_code}" \
    -H "Authorization: Bearer ${GH_PAT}" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/${REPO}/releases/tags/${TAG}")"
fi

if [[ "$HTTP_CODE" != "200" && "$HTTP_CODE" != "201" ]]; then
  echo "[error] Failed to create/fetch release $TAG (HTTP $HTTP_CODE):" >&2
  cat "$RESP_FILE" >&2
  echo "" >&2
  exit 1
fi

UPLOAD_URL="$(python3 -c 'import json, sys; data = json.load(open(sys.argv[1])); print(data["upload_url"].split("{")[0])' "$RESP_FILE")"

shopt -s nullglob
assets=("$DIST_DIR"/*.tar.gz "$DIST_DIR"/*.zip "$DIST_DIR"/SHA256SUMS.txt)
shopt -u nullglob

for asset in "${assets[@]}"; do
  [[ -f "$asset" ]] || continue
  fname="$(basename "$asset")"
  echo "Uploading $fname..."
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
echo "=== DONE ($TAG) ==="