#!/usr/bin/env bash
set -euo pipefail

OWNER="KodingKrish"
REPO="SpadeScript"

if [[ -z "${GH_PAT:-}" ]]; then
  echo "[error] GH_PAT is not set. Export it first: export GH_PAT='your_token'" >&2
  exit 1
fi

BASE_VER="$(grep -m1 '^version' Cargo.toml | sed -E 's/.*"([0-9]+\.[0-9]+\.[0-9]+)".*/\1/')"
MAJOR="${BASE_VER%%.*}"
REST="${BASE_VER#*.}"
MINOR="${REST%%.*}"
PATCH="${REST#*.}"

EXISTING_TAGS="$(curl -fsSL \
  -H "Authorization: Bearer ${GH_PAT}" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${OWNER}/${REPO}/releases?per_page=100" \
  | python3 -c 'import json, sys; data = json.load(sys.stdin); print("\n".join(r["tag_name"] for r in data if isinstance(r, dict) and "tag_name" in r))')"

while grep -qx "v${MAJOR}.${MINOR}.${PATCH}" <<< "${EXISTING_TAGS}"; do
  PATCH=$((PATCH + 1))
done

VERSION="${MAJOR}.${MINOR}.${PATCH}"
TAG="v${VERSION}"
echo "[info] Next available release version: ${TAG}"
