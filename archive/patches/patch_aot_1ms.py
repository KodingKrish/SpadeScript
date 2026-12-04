#!/usr/bin/env python3
"""
Patch src/codegen_c.rs to tighten hot list/index runtime helpers and compiler flags
for faster Native AOT execution (~1 ms target on sorting benchmarks).
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "src" / "codegen_c.rs"
BACKUP = ROOT / ".upgrade_backup_aot_1ms" / "codegen_c.rs"


def main() -> int:
    if not TARGET.is_file():
        print(f"[FAIL] Missing {TARGET}", file=sys.stderr)
        return 1

    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(TARGET, BACKUP)

    src = TARGET.read_text(encoding="utf-8")

    old_list_push = """static inline void ss_list_push(SSList *l, SSVal val) {
    if (l->len >= l->cap) { l->cap *= 2; l->items = (SSVal *)realloc(l->items, l->cap * sizeof(SSVal)); }
    l->items[l->len++] = val;
}"""

    new_list_push = """static inline void ss_list_grow(SSList *l) {
    size_t next_cap = l->cap < 16 ? 16 : (l->cap + (l->cap >> 1));
    SSVal *next_items = (SSVal *)realloc(l->items, next_cap * sizeof(SSVal));
    if (!next_items) ss_throw("Out of memory growing list");
    l->items = next_items;
    l->cap = next_cap;
}
static inline void ss_list_push(SSList *l, SSVal val) {
    if (__builtin_expect(l->len >= l->cap, 0)) { ss_list_grow(l); }
    l->items[l->len++] = val;
}"""

    old_index = """static inline SSVal ss_index(SSVal obj, SSVal idx) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        int64_t i = idx.as.i;
        if (i < 0 || (size_t)i >= obj.as.list->len) ss_throw("List index out of bounds");
        return obj.as.list->items[i];
    }"""

    new_index = """static inline SSVal ss_index(SSVal obj, SSVal idx) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        SSList *l = obj.as.list;
        uint64_t u = (uint64_t)idx.as.i;
        if (__builtin_expect(u >= (uint64_t)l->len, 0)) ss_throw("List index out of bounds");
        return l->items[u];
    }"""

    old_set_index = """static inline void ss_set_index(SSVal obj, SSVal idx, SSVal val) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        int64_t i = idx.as.i;
        if (i < 0 || (size_t)i >= obj.as.list->len) ss_throw("List index out of bounds");
        obj.as.list->items[i] = val;
        return;
    }"""

    new_set_index = """static inline void ss_set_index(SSVal obj, SSVal idx, SSVal val) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        SSList *l = obj.as.list;
        uint64_t u = (uint64_t)idx.as.i;
        if (__builtin_expect(u >= (uint64_t)l->len, 0)) ss_throw("List index out of bounds");
        l->items[u] = val;
        return;
    }"""

    old_flags = """    let status = Command::new(&cc)
        .args([
            "-O3",
            "-std=c11","""

    new_flags = """    let status = Command::new(&cc)
        .args([
            "-O3",
            "-march=native",
            "-ffast-math",
            "-std=c11","""

    for label, old_s in [
        ("ss_list_push", old_list_push),
        ("ss_index", old_index),
        ("ss_set_index", old_set_index),
        ("compiler flags", old_flags),
    ]:
        if old_s not in src:
            shutil.copy2(BACKUP, TARGET)
            print(f"[FAIL] Anchor not found in {TARGET}: {label}", file=sys.stderr)
            return 1

    patched = (
        src.replace(old_list_push, new_list_push, 1)
        .replace(old_index, new_index, 1)
        .replace(old_set_index, new_set_index, 1)
        .replace(old_flags, new_flags, 1)
    )

    TARGET.write_text(patched, encoding="utf-8")
    print(f"[OK] Patched {TARGET} (backup at {BACKUP})")

    bench = ROOT / "BenchSortCompare.py"
    if bench.is_file():
        cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
        if Path(cargo).exists():
            print("[RUN] Building release binary...")
            subprocess.run([cargo, "build", "--release"], cwd=str(ROOT), check=False)
        print("[RUN] Running BenchSortCompare.py --n 400...")
        subprocess.run([sys.executable, str(bench), "--n", "400"], cwd=str(ROOT), check=False)

    return 0


if __name__ == "__main__":
    sys.exit(main())