#!/usr/bin/env python3
import argparse
import shutil
import sys
from pathlib import Path
from datetime import datetime


def backup_file(path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"{path.name}.{stamp}.bak"
    shutil.copy2(path, dest)
    return dest


def replace_once_guarded(
    content: str,
    old: str,
    new: str,
    marker: str,
    label: str,
    errors: list[str],
) -> tuple[str, bool]:
    if marker in content:
        return content, False
    count = content.count(old)
    if count == 0:
        errors.append(f"[{label}] Target snippet not found; skipped safely.")
        return content, False
    if count > 1:
        errors.append(f"[{label}] Target snippet matched {count} times (ambiguous); skipped safely.")
        return content, False
    return content.replace(old, new, 1), True


def patch_lexer(path: Path, backup_dir: Path, dry_run: bool) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not path.is_file():
        return False, [f"[lexer] File not found: {path}"]

    src = path.read_text(encoding="utf-8")
    old_esc = """                        match esc {
                            'n' => out.push('\\n'), 't' => out.push('\\t'), 'r' => out.push('\\r'),
                            '"' => out.push('"'), '\\\\' => out.push('\\\\'),"""
    new_esc = """                        // FAILSAFE_NUL_FSTRING
                        match esc {
                            'n' => out.push('\\n'), 't' => out.push('\\t'), 'r' => out.push('\\r'),
                            '0' => out.push('\\0'), '"' => out.push('"'), '\\\\' => out.push('\\\\'),"""

    updated, changed = replace_once_guarded(
        src, old_esc, new_esc, "FAILSAFE_NUL_FSTRING", "lexer:fstring_nul", errors
    )
    if changed and not dry_run:
        backup_file(path, backup_dir)
        path.write_text(updated, encoding="utf-8")
    return changed, errors


def patch_bytecode(path: Path, backup_dir: Path, dry_run: bool) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not path.is_file():
        return False, [f"[bytecode] File not found: {path}"]

    src = path.read_text(encoding="utf-8")
    old_chk = """        if min_elem_bytes > 0 && n > self.remaining() / min_elem_bytes {
            return Err(SpadeError::compile("Corrupted bytecode: count exceeds remaining length", None));
        }"""
    new_chk = """        // FAILSAFE_BYTECODE_COUNT_GUARD
        let elem_sz = min_elem_bytes.max(1);
        if n > self.remaining() / elem_sz {
            return Err(SpadeError::compile("Corrupted bytecode: count exceeds remaining length", None));
        }"""

    updated, changed = replace_once_guarded(
        src, old_chk, new_chk, "FAILSAFE_BYTECODE_COUNT_GUARD", "bytecode:count_guard", errors
    )
    if changed and not dry_run:
        backup_file(path, backup_dir)
        path.write_text(updated, encoding="utf-8")
    return changed, errors


def patch_vm(path: Path, backup_dir: Path, dry_run: bool) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not path.is_file():
        return False, [f"[vm] File not found: {path}"]

    src = path.read_text(encoding="utf-8")
    changed_any = False

    updated, c1 = replace_once_guarded(
        src,
        "const MAX_CALL_DEPTH: usize = 256;",
        "const MAX_CALL_DEPTH: usize = 1024; // FAILSAFE_CALL_DEPTH",
        "FAILSAFE_CALL_DEPTH",
        "vm:max_call_depth",
        errors,
    )
    changed_any = changed_any or c1

    old_ev = """    fn invoke_event(&mut self, ev_idx: usize) -> Result<(), SpadeError> {
        let chunk = Arc::clone(&self.module.events.get(ev_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid event index #{ev_idx}")))?.chunk);"""
    new_ev = """    fn invoke_event(&mut self, ev_idx: usize) -> Result<(), SpadeError> {
        // FAILSAFE_NESTED_DEPTH_GUARDS
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let chunk = Arc::clone(&self.module.events.get(ev_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid event index #{ev_idx}")))?.chunk);"""

    updated, c2 = replace_once_guarded(
        updated,
        old_ev,
        new_ev,
        "FAILSAFE_NESTED_DEPTH_GUARDS",
        "vm:invoke_event_depth",
        errors,
    )
    changed_any = changed_any or c2

    if changed_any and not errors and not dry_run:
        backup_file(path, backup_dir)
        path.write_text(updated, encoding="utf-8")
    return changed_any, errors


def patch_codegen_c(path: Path, backup_dir: Path, dry_run: bool) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not path.is_file():
        return False, [f"[codegen_c] File not found: {path}"]

    src = path.read_text(encoding="utf-8")
    old_esc_fn = """fn escape_c_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for b in s.as_bytes() {
        match b {
            b'\\\\' => out.push_str("\\\\\\\\"),
            b'"' => out.push_str("\\\\\\""),
            b'\\n' => out.push_str("\\\\n"),
            b'\\r' => out.push_str("\\\\r"),
            b'\\t' => out.push_str("\\\\t"),
            0x20..=0x7e => out.push(*b as char),
            _ => out.push_str(&format!("\\\\x{:02x}", b)),
        }
    }
    out
}"""

    new_esc_fn = """// FAILSAFE_C_OCTAL_NUL_ESCAPE
fn escape_c_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len().saturating_mul(2).saturating_add(8));
    for b in s.as_bytes() {
        match *b {
            0 => out.push_str("\\\\000"),
            b'\\\\' => out.push_str("\\\\\\\\"),
            b'"' => out.push_str("\\\\\\""),
            b'\\n' => out.push_str("\\\\n"),
            b'\\r' => out.push_str("\\\\r"),
            b'\\t' => out.push_str("\\\\t"),
            0x20..=0x7e => out.push(*b as char),
            other => out.push_str(&format!("\\\\{:03o}", other)),
        }
    }
    out
}"""

    updated, changed = replace_once_guarded(
        src, old_esc_fn, new_esc_fn, "FAILSAFE_C_OCTAL_NUL_ESCAPE", "codegen_c:escape_c_string", errors
    )
    if changed and not dry_run:
        backup_file(path, backup_dir)
        path.write_text(updated, encoding="utf-8")
    return changed, errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe idempotent patcher for SpadeScript compiler/VM.")
    parser.add_argument("--root", type=Path, default=Path("."), help="SpadeScript repository root")
    parser.add_argument("--dry-run", action="store_true", help="Check patches without writing files or backups")
    args = parser.parse_args()

    src_dir = args.root / "src"
    backup_dir = args.root / ".patch_backups"

    targets = [
        ("lexer", src_dir / "lexer.rs", patch_lexer),
        ("bytecode", src_dir / "bytecode.rs", patch_bytecode),
        ("vm", src_dir / "vm.rs", patch_vm),
        ("codegen_c", src_dir / "codegen_c.rs", patch_codegen_c),
    ]

    all_errors: list[str] = []
    any_changed = False

    for name, file_path, fn in targets:
        changed, errs = fn(file_path, backup_dir, args.dry_run)
        status = "patched" if changed else "no-op"
        print(f"{name:10} -> {status} ({file_path})")
        if changed:
            any_changed = True
        all_errors.extend(errs)

    if all_errors:
        print("\nFail-safe notices:", file=sys.stderr)
        for e in all_errors:
            print(f"  - {e}", file=sys.stderr)

    if args.dry_run:
        print("\nDry run complete.")
    elif any_changed:
        print(f"\nBackups saved under: {backup_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
