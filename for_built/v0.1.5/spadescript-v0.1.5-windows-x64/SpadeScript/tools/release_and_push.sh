#!/usr/bin/env bash
set -euo pipefail

export GIT_TERMINAL_PROMPT=0

REPO_ROOT="/home/root1/SpadeScript"
cd "$REPO_ROOT"

TAG="${1:-v0.1.0-$(date +%Y%m%d-%H%M%S)}"
COMMIT_MSG="${2:-chore: build OS/lang/web targets, run tests, and prepare release ${TAG}}"
STRESS_LIMIT="${STRESS_LIMIT:-10}"

GH_PAT="${GH_PAT:-${GITHUB_TOKEN:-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}}"
export GH_PAT

# Configure non-interactive credential store so git never prompts for Username/Password
git config --global credential.helper store
printf 'https://KodingKrish:%s@github.com\n' "$GH_PAT" > "$HOME/.git-credentials"
chmod 600 "$HOME/.git-credentials"

REMOTE_HOST="github.com/KodingKrish/SpadeScript.git"
AUTH_URL="https://KodingKrish:${GH_PAT}@${REMOTE_HOST}"
git remote set-url origin "$AUTH_URL"
trap 'git remote set-url origin "https://${REMOTE_HOST}" >/dev/null 2>&1 || true' EXIT

echo "[1/6] Fetching and merging remote origin/main first..."
git config user.name "${GIT_USER_NAME:-KodingKrish}"
git config user.email "${GIT_USER_EMAIL:-KodingKrish@users.noreply.github.com}"
git fetch origin main
if git show-ref --verify --quiet refs/remotes/origin/main; then
  git merge --no-edit origin/main
fi

echo "[2/6] Building OS bundles, language wrappers, and web bundle..."
python3 "$REPO_ROOT/tools/build_spadescript_all.py" --emit-warm

echo "[3/6] Packaging compiled OS and language targets into dist/releases/..."
REL_DIR="$REPO_ROOT/dist/releases"
rm -rf "$REL_DIR"
mkdir -p "$REL_DIR"

if [ -d "$REPO_ROOT/dist/os" ]; then
  for os_path in "$REPO_ROOT/dist/os"/*; do
    [ -d "$os_path" ] || continue
    os_name="$(basename "$os_path")"
    tar -czf "$REL_DIR/spadescript-os-${os_name}-${TAG}.tar.gz" -C "$REPO_ROOT/dist/os" "$os_name"
  done
fi

if [ -d "$REPO_ROOT/dist/lang" ]; then
  for lang_path in "$REPO_ROOT/dist/lang"/*; do
    [ -d "$lang_path" ] || continue
    lang_name="$(basename "$lang_path")"
    tar -czf "$REL_DIR/spadescript-lang-${lang_name}-${TAG}.tar.gz" -C "$REPO_ROOT/dist/lang" "$lang_name"
  done
fi

if [ -d "$REPO_ROOT/dist/web" ]; then
  tar -czf "$REL_DIR/spadescript-web-${TAG}.tar.gz" -C "$REPO_ROOT/dist" "web"
fi

ls -lh "$REL_DIR"

echo "[4/6] Running tests, StressTesters, benchmarks, and archive checks..."
python3 "$REPO_ROOT/tools/run_all_tests_and_benchmarks.py" --stress-limit "$STRESS_LIMIT"
for archive in "$REL_DIR"/*.tar.gz; do
  tar -tzf "$archive" >/dev/null
done
echo "Verified $(find "$REL_DIR" -maxdepth 1 -name '*.tar.gz' | wc -l) release archive(s)."

echo "[5/6] Committing and pushing repository changes to GitHub..."
git add -A
if ! git diff --cached --quiet; then
  git commit -m "$COMMIT_MSG"
fi

git tag -f "$TAG"
git push -u origin main
git push -f origin "refs/tags/${TAG}"

echo "[6/6] Publishing compiled OS & language archives to GitHub Release ${TAG}..."
python3 "$REPO_ROOT/tools/publish_github_release.py" \
  --repo "KodingKrish/SpadeScript" \
  --tag "$TAG" \
  --title "SpadeScript ${TAG}" \
  --notes "Compiled OS bundles, language targets, and test report for ${TAG}." \
  --assets-dir "$REL_DIR"
