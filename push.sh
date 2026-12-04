#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REMOTE_URL="https://github.com/KodingKrish/SpadeScript.git"
BRANCH="${1:-main}"

cd "$REPO_DIR"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git init
    git branch -M "$BRANCH"
fi

if git remote get-url origin >/dev/null 2>&1; then
    git remote set-url origin "$REMOTE_URL"
else
    git remote add origin "$REMOTE_URL"
fi

git add -A

if git diff --cached --quiet; then
    echo "No staged changes to commit."
else
    MSG="${2:-chore: organize workspace and update SpadeScript}"
    git commit -m "$MSG"
fi

git push -u origin "$BRANCH"
