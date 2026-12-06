#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# fix_attributes_e0004.sh — Update src/parser.rs so arbitrary [Attribute]
# annotations (such as [Meow], [Export], [ExportGroup(...)]) are parsed as
# metadata/AttributeDirective statements instead of falling back to expression
# identifier lookups that trigger E0004 ("Undefined identifier").
# ==============================================================================

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

TARGET_FILE="src/parser.rs"
if [[ ! -f "$TARGET_FILE" ]]; then
  echo "[error] $TARGET_FILE not found in $REPO_ROOT" >&2
  exit 1
fi

cp "$TARGET_FILE" "${TARGET_FILE}.bak.attrs"

python3 - <<'PY'
from pathlib import Path

path = Path("src/parser.rs")
src = path.read_text(encoding="utf-8")

old_standalone = '''    fn is_standalone_attr_name(name: &str) -> bool {
        matches!(
            name,
            "ExportGroup"
                | "ExportSubgroup"
                | "Tool"
                | "GlobalClass"
                | "Icon"
                | "Category"
        )
    }'''

new_standalone = '''    fn is_standalone_attr_name(_name: &str) -> bool {
        true
    }'''

old_return_check = '''        let next_kind = &self.peek().kind;
        if Self::is_attr_follower_token(next_kind)
            || Self::is_standalone_attr_name(&name)
                && matches!(next_kind, TokenKind::Semi | TokenKind::Eof)
        {
            return Ok(Some(Attribute { name, args, span }));
        }'''

new_return_check = '''        let next_kind = &self.peek().kind;
        if Self::is_attr_follower_token(next_kind)
            || Self::is_standalone_attr_name(&name)
        {
            return Ok(Some(Attribute { name, args, span }));
        }'''

old_stmt_block = '''        if !attrs.is_empty() {
            while matches!(&self.peek().kind, TokenKind::Semi) {
                self.advance();
            }
            if attrs.len() == 1 && Self::is_standalone_attr_name(&attrs[0].name)
                && !Self::is_attr_follower_token(&self.peek().kind)
            {
                return Ok(Stmt::AttributeDirective(attrs.into_iter().next().unwrap()));
            }
            let mut stmt = self.parse_stmt_inner()?;
            attach_attributes_to_stmt(&mut stmt, attrs);
            return Ok(stmt);
        }'''

new_stmt_block = '''        if !attrs.is_empty() {
            while matches!(&self.peek().kind, TokenKind::Semi) {
                self.advance();
            }
            if !Self::is_attr_follower_token(&self.peek().kind) {
                return Ok(Stmt::AttributeDirective(attrs.into_iter().next().unwrap()));
            }
            let mut stmt = self.parse_stmt_inner()?;
            attach_attributes_to_stmt(&mut stmt, attrs);
            return Ok(stmt);
        }'''

if old_standalone not in src:
    raise SystemExit("Could not find expected is_standalone_attr_name block in src/parser.rs")
if old_return_check not in src:
    raise SystemExit("Could not find expected attribute follower check in src/parser.rs")
if old_stmt_block not in src:
    raise SystemExit("Could not find expected parse_stmt attribute block in src/parser.rs")

src = src.replace(old_standalone, new_standalone, 1)
src = src.replace(old_return_check, new_return_check, 1)
src = src.replace(old_stmt_block, new_stmt_block, 1)

path.write_text(src, encoding="utf-8")
print("[ok] Patched src/parser.rs")
PY

cargo check
echo "=== DONE ==="
