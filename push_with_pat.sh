#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="/home/root1/SpadeScript"
REMOTE_HOST="github.com/KodingKrish/SpadeScript.git"
BRANCH="${1:-main}"
MSG="${2:-feat: add SpadeScript.load warm-up and organize workspace}"

cd "$REPO_DIR"

if [ -z "${GH_PAT:-}" ]; then
    read -r -s -p "Enter GitHub PAT: " GH_PAT
    echo ""
fi

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git init
    git branch -M "$BRANCH"
fi

git config user.name "${GIT_USER_NAME:-KodingKrish}"
git config user.email "${GIT_USER_EMAIL:-KodingKrish@users.noreply.github.com}"

git add -A
if ! git diff --cached --quiet; then
    git commit -m "$MSG"
fi

AUTH_URL="https://KodingKrish:${GH_PAT}@${REMOTE_HOST}"
git remote add origin "$AUTH_URL" 2>/dev/null || git remote set-url origin "$AUTH_URL"

# Push, then scrub the token from git's stored remote URL right away
trap 'git remote set-url origin "https://${REMOTE_HOST}" >/dev/null 2>&1 || true' EXIT
git push -u origin "$BRANCH"
