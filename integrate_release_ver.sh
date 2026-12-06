#!/usr/bin/env bash
set -euo pipefail

TARGET="release_all.sh"
NEXT_VER_SCRIPT="./next_release_ver.sh"

if [[ ! -f "$TARGET" ]]; then
  echo "[error] $TARGET not found in $(pwd)" >&2
  exit 1
fi

if [[ ! -f "$NEXT_VER_SCRIPT" ]]; then
  echo "[error] $NEXT_VER_SCRIPT not found in $(pwd). Create it first." >&2
  exit 1
fi

chmod +x "$NEXT_VER_SCRIPT"
cp "$TARGET" "${TARGET}.bak"
echo "[info] Backed up $TARGET -> ${TARGET}.bak"

python3 - <<'PY'
from pathlib import Path

p = Path("release_all.sh")
src = p.read_text(encoding="utf-8")

hook = """# --- Auto-bump release version if tag/release already exists ---
if [[ -f "./next_release_ver.sh" ]]; then
  eval "$("./next_release_ver.sh" | awk -F': ' '/Next available release version:/ {print "TAG=" $2; ver=substr($2,2); print "VERSION=" ver}')"
  if [[ -n "${VERSION:-}" && -f "Cargo.toml" ]]; then
    sed -i -E "0,/^version = \\".*\\"/s//version = \\"${VERSION}\\"/" Cargo.toml
    echo "[info] Synced Cargo.toml version to ${VERSION}"
  fi
fi
# ------------------------------------------------------------------
"""

if "next_release_ver.sh" not in src:
    lines = src.splitlines(keepends=True)
    insert_idx = 1 if lines and lines[0].startswith("#!") else 0
    while insert_idx < len(lines) and (
        lines[insert_idx].strip() == "" or lines[insert_idx].startswith("set ")
    ):
        insert_idx += 1
    lines.insert(insert_idx, "\n" + hook + "\n")
    src = "".join(lines)

# Replace hardcoded v0.1.0 / 0.1.0 archive/release references with ${TAG} / ${VERSION}
# (leaves Cargo.toml / rustc / etc. alone unless already using release vars)
src = src.replace("v0.1.0", "${TAG}")
src = src.replace("spadescript-0.1.0", "spadescript-${VERSION}")

p.write_text(src, encoding="utf-8")
print("[ok] Updated release_all.sh")
PY

echo "--- Diff against ${TARGET}.bak ---"
diff -u "${TARGET}.bak" "$TARGET" || true
