#!/usr/bin/env bash
set -euo pipefail

cd /home/root1/SpadeScript

python3 - <<'PY'
import re

path = "src/codegen_c.rs"
with open(path, "r", encoding="utf-8") as f:
    src = f.read()

pattern = re.compile(
    r"fn c_escape_str\(s: &str\) -> String \{.*?\n\}",
    re.DOTALL,
)

replacement = """fn c_escape_str(s: &str) -> String {
    let mut out = String::from("\\"");
    let bytes = s.as_bytes();
    for (i, &b) in bytes.iter().enumerate() {
        match b {
            b'\\"' => out.push_str("\\\\\\""),
            b'\\\\' => out.push_str("\\\\\\\\"),
            b'\\n' => out.push_str("\\\\n"),
            b'\\r' => out.push_str("\\\\r"),
            b'\\t' => out.push_str("\\\\t"),
            0x20..=0x7E => out.push(b as char),
            0x00 => {
                let next_is_octal = bytes
                    .get(i + 1)
                    .map(|&nxt| (b'0'..=b'7').contains(&nxt))
                    .unwrap_or(false);
                if next_is_octal {
                    out.push_str("\\\\000");
                } else {
                    out.push_str("\\\\0");
                }
            }
            other => {
                let next_is_hex = bytes
                    .get(i + 1)
                    .map(|&nxt| nxt.is_ascii_hexdigit())
                    .unwrap_or(false);
                if next_is_hex {
                    let _ = write!(out, "\\\\x{other:02x}\\" \\"");
                } else {
                    let _ = write!(out, "\\\\x{other:02x}");
                }
            }
        }
    }
    out.push('\\"');
    out
}"""

updated, count = pattern.subn(replacement, src, count=1)
assert count == 1, f"Expected 1 match for c_escape_str, found {count}"

with open(path, "w", encoding="utf-8") as f:
    f.write(updated)
print("Replaced c_escape_str in src/codegen_c.rs")
PY

cargo build --release
python3 stress_50_suite/StressTester_45.py
python3 stress_50_suite/ALL_StressTester.py
