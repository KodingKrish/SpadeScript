#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CP = ROOT / "src" / "compiler.rs"

txt = CP.read_text(encoding="utf-8").replace("\r\n", "\n")

old_bin = """            Expr::Binary { left, op, right, .. } => {
                self.compile_expr(left, chunk)?; self.compile_expr(right, chunk)?;
                chunk.emit(match op {
                    BinaryOp::Add => OpCode::Add, BinaryOp::Sub => OpCode::Sub, BinaryOp::Mul => OpCode::Mul,
                    BinaryOp::Div => OpCode::Div, BinaryOp::Mod => OpCode::Mod, BinaryOp::Eq => OpCode::Eq,
                    BinaryOp::Neq => OpCode::Neq, BinaryOp::Lt => OpCode::Lt, BinaryOp::Gt => OpCode::Gt,
                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte, BinaryOp::And => OpCode::And, BinaryOp::Or => OpCode::Or,
                }, span.line, span.col);
            }"""

new_bin = """            Expr::Binary { left, op: BinaryOp::Or, right, .. } => {
                self.compile_expr(left, chunk)?;
                let true_c = chunk.add_const(Constant::Bool(true));
                let false_c = chunk.add_const(Constant::Bool(false));

                // If left is false, jump to evaluate right
                let false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);

                // Left was true: push True and jump to end
                chunk.emit(OpCode::LoadConst(true_c), span.line, span.col);
                let end_jump = chunk.emit(OpCode::Jump(0), span.line, span.col);

                // Left was false: evaluate right
                let next_ip = chunk.code.len();
                chunk.patch_jump(false_jump, next_ip);
                self.compile_expr(right, chunk)?;

                let r_false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadConst(true_c), span.line, span.col);
                let r_end_jump = chunk.emit(OpCode::Jump(0), span.line, span.col);

                let r_next_ip = chunk.code.len();
                chunk.patch_jump(r_false_jump, r_next_ip);
                chunk.emit(OpCode::LoadConst(false_c), span.line, span.col);

                let finish_ip = chunk.code.len();
                chunk.patch_jump(end_jump, finish_ip);
                chunk.patch_jump(r_end_jump, finish_ip);
            }
            Expr::Binary { left, op: BinaryOp::And, right, .. } => {
                self.compile_expr(left, chunk)?;
                let false_c = chunk.add_const(Constant::Bool(false));
                let true_c = chunk.add_const(Constant::Bool(true));

                // If left is false, short-circuit immediately
                let false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);

                // Left was true: evaluate right
                self.compile_expr(right, chunk)?;
                let r_false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadConst(true_c), span.line, span.col);
                let end_jump = chunk.emit(OpCode::Jump(0), span.line, span.col);

                // Either left or right was false: push False
                let next_ip = chunk.code.len();
                chunk.patch_jump(false_jump, next_ip);
                chunk.patch_jump(r_false_jump, next_ip);
                chunk.emit(OpCode::LoadConst(false_c), span.line, span.col);

                let finish_ip = chunk.code.len();
                chunk.patch_jump(end_jump, finish_ip);
            }
            Expr::Binary { left, op, right, .. } => {
                self.compile_expr(left, chunk)?; self.compile_expr(right, chunk)?;
                chunk.emit(match op {
                    BinaryOp::Add => OpCode::Add, BinaryOp::Sub => OpCode::Sub, BinaryOp::Mul => OpCode::Mul,
                    BinaryOp::Div => OpCode::Div, BinaryOp::Mod => OpCode::Mod, BinaryOp::Eq => OpCode::Eq,
                    BinaryOp::Neq => OpCode::Neq, BinaryOp::Lt => OpCode::Lt, BinaryOp::Gt => OpCode::Gt,
                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte,
                    BinaryOp::And | BinaryOp::Or => unreachable!(),
                }, span.line, span.col);
            }"""

if old_bin not in txt:
    print("Error: Target pattern not found in src/compiler.rs", file=sys.stderr)
    sys.exit(1)

CP.write_text(txt.replace(old_bin, new_bin, 1), encoding="utf-8")
print("[ok] Patched src/compiler.rs with short-circuiting logic.")

env = os.environ.copy()
cargo_bin = Path.home() / ".cargo" / "bin"
if cargo_bin.exists():
    env["PATH"] = f"{cargo_bin}:{env.get('PATH', '')}"

cargo = shutil.which("cargo", path=env.get("PATH"))
if not cargo:
    print("Error: cargo not found in PATH", file=sys.stderr)
    sys.exit(1)

print("Rebuilding release binary...")
subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

# Keep dist/linux binary up-to-date
rel_bin = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
dist_lin = ROOT / "dist" / "linux" / "spadescript"
if dist_lin.parent.is_dir() and rel_bin.is_file():
    shutil.copy2(rel_bin, dist_lin)
    os.chmod(dist_lin, 0o755)
    print(f"  [sync] Updated {dist_lin}")

# Re-test StressTester_64.py
t64 = ROOT / "stress_50_suite" / "StressTester_64.py"
if t64.is_file():
    bin_path = ROOT / "target" / "release" / "spadescript"
    print(f"\nRunning {t64.name} ...")
    res = subprocess.run([sys.executable, str(t64), "--bin", str(bin_path)], capture_output=True, text=True)
    if res.returncode == 0:
        print(f"  [PASS] {t64.name} -> {res.stdout.strip()}")
    else:
        print(f"  [FAIL] {t64.name} -> {res.stderr or res.stdout}")
        sys.exit(1)

print("\nDone!")
