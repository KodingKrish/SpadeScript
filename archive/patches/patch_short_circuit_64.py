#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMPILER_PATH = ROOT / "src" / "compiler.rs"
STRESS_64_PATH = ROOT / "stress_50_suite" / "StressTester_64.py"

SHORT_CIRCUIT_ARMS = """            Expr::Binary { left, op: BinaryOp::Or, right, .. } => {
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
"""

LEGACY_BINARY_ARM = """            Expr::Binary { left, op, right, .. } => {
                self.compile_expr(left, chunk)?; self.compile_expr(right, chunk)?;
                chunk.emit(match op {
                    BinaryOp::Add => OpCode::Add, BinaryOp::Sub => OpCode::Sub, BinaryOp::Mul => OpCode::Mul,
                    BinaryOp::Div => OpCode::Div, BinaryOp::Mod => OpCode::Mod, BinaryOp::Eq => OpCode::Eq,
                    BinaryOp::Neq => OpCode::Neq, BinaryOp::Lt => OpCode::Lt, BinaryOp::Gt => OpCode::Gt,
                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte, BinaryOp::And => OpCode::And, BinaryOp::Or => OpCode::Or,
                }, span.line, span.col);
            }"""


def patch_compiler() -> None:
    if not COMPILER_PATH.is_file():
        print(f"Missing {COMPILER_PATH}", file=sys.stderr)
        sys.exit(1)

    content = COMPILER_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    has_or_arm = "Expr::Binary { left, op: BinaryOp::Or, right, .. }" in content
    has_and_arm = "Expr::Binary { left, op: BinaryOp::And, right, .. }" in content

    if has_or_arm and has_and_arm:
        print("[ok] src/compiler.rs already contains BinaryOp::Or and BinaryOp::And short-circuit arms.")
        return

    if LEGACY_BINARY_ARM in content:
        updated = content.replace(
            LEGACY_BINARY_ARM,
            SHORT_CIRCUIT_ARMS
            + """            Expr::Binary { left, op, right, .. } => {
                self.compile_expr(left, chunk)?; self.compile_expr(right, chunk)?;
                chunk.emit(match op {
                    BinaryOp::Add => OpCode::Add, BinaryOp::Sub => OpCode::Sub, BinaryOp::Mul => OpCode::Mul,
                    BinaryOp::Div => OpCode::Div, BinaryOp::Mod => OpCode::Mod, BinaryOp::Eq => OpCode::Eq,
                    BinaryOp::Neq => OpCode::Neq, BinaryOp::Lt => OpCode::Lt, BinaryOp::Gt => OpCode::Gt,
                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte,
                    BinaryOp::And | BinaryOp::Or => unreachable!(),
                }, span.line, span.col);
            }""",
            1,
        )
        COMPILER_PATH.write_text(updated, encoding="utf-8")
        print("[ok] Replaced legacy BinaryOp arm with short-circuiting Or/And arms.")
        return

    print("[err] Could not verify or patch BinaryOp::Or/And arms in src/compiler.rs", file=sys.stderr)
    sys.exit(1)


def build_and_test() -> None:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    if cargo_bin.is_dir():
        env["PATH"] = f"{cargo_bin}:{env.get('PATH', '')}"

    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        print("[err] cargo not found in PATH", file=sys.stderr)
        sys.exit(1)

    print("[build] Building release binary...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

    rel_bin = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
    dist_bin = ROOT / "dist" / "linux" / "spadescript"
    if rel_bin.is_file() and dist_bin.parent.is_dir():
        shutil.copy2(rel_bin, dist_bin)
        os.chmod(dist_bin, 0o755)
        print(f"[sync] Updated {dist_bin}")

    if STRESS_64_PATH.is_file():
        print(f"[test] Running {STRESS_64_PATH}...")
        res = subprocess.run([sys.executable, str(STRESS_64_PATH), "--bin", str(rel_bin)], capture_output=True, text=True)
        print("  RC:", res.returncode)
        if res.stdout.strip():
            print("  STDOUT:", res.stdout.strip())
        if res.stderr.strip():
            print("  STDERR:", res.stderr.strip())
        if res.returncode != 0:
            sys.exit(res.returncode)


if __name__ == "__main__":
    patch_compiler()
    build_and_test()
