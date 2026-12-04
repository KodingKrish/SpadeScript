#!/usr/bin/env python3
import argparse
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path


def start_mock_api_server(vars_map: dict[str, str], passkey: str = ""):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    srv.settimeout(0.1)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                data = b""
                while not data.endswith(b"\n"):
                    try:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    except socket.timeout:
                        break
                lines = [ln.strip() for ln in data.decode("utf-8", errors="replace").splitlines() if ln.strip()]
                if not lines:
                    continue
                first = lines[0]
                if first.startswith("PING"):
                    conn.sendall(b"OK\nEND\n")
                    continue
                if passkey:
                    if not first.startswith("AUTH ") or first[5:].strip() != passkey:
                        conn.sendall(b"ERR AUTH\n")
                        continue
                    cmd = lines[1] if len(lines) > 1 else ""
                else:
                    cmd = first

                if cmd == "VARS":
                    out = ["OK"]
                    for k, v in vars_map.items():
                        out.append(f"{k}={v.replace(chr(10), '\\n')}")
                    out.append("END")
                    conn.sendall(("\n".join(out) + "\n").encode("utf-8"))
                else:
                    conn.sendall(b"OK\nEND\n")

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return port, stop, srv, t


def run_vm(bin_path: Path, ss_path: Path, extra_env: dict[str, str] | None = None, timeout: int = 10):
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    try:
        p = subprocess.run([str(bin_path), "run", str(ss_path), "--vm"], capture_output=True, text=True, env=env, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, True


def main():
    ap = argparse.ArgumentParser(description="Test SpadeScript API server/client and declare rename")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    args = ap.parse_args()

    bin_path = Path(args.bin)
    if not bin_path.is_file():
        print(f"[err] Binary not found: {bin_path}", file=sys.stderr)
        sys.exit(2)

    port, stop, srv, t = start_mock_api_server({"greeting": "hai_from_server", "answer": "42"})
    try:
        with tempfile.TemporaryDirectory(prefix="ss_api_decl__") as tmpdir:
            tmp = Path(tmpdir)

            c1 = tmp / "api_addr.ss"
            c1.write_text(f'api 127.0.0.1:{port} as "SRV";\nwrite[api.SRV.greeting];\nwrite[api.SRV.answer];\n', encoding="utf-8")
            rc, out, err, to = run_vm(bin_path, c1)
            print(f"[api_host_port] rc={rc} to={to} out={out.strip()!r} err={err.strip()!r}")

            c2 = tmp / "api_env.ss"
            c2.write_text('api mockservice as "MS";\nwrite[api.MS.greeting];\n', encoding="utf-8")
            rc, out, err, to = run_vm(bin_path, c2, {"SPADE_API_MOCKSERVICE": f"127.0.0.1:{port}"})
            print(f"[api_env_alias] rc={rc} to={to} out={out.strip()!r} err={err.strip()!r}")

            c3 = tmp / "api_passkey_serve.ss"
            c3.write_text('api.current.passkey["secret123"];\nvar p = [api.current.serve[0]];\napi.current.stop[];\nwrite[p > 0];\n', encoding="utf-8")
            rc, out, err, to = run_vm(bin_path, c3)
            print(f"[api_passkey_serve] rc={rc} to={to} out={out.strip()!r} err={err.strip()!r}")

            c4 = tmp / "declare_fn.ss"
            c4.write_text('define customfunc[] {\n    return["from_custom"];\n};\ndeclare[customfunc[] | name: "hai"];\nwrite[hai[]];\n', encoding="utf-8")
            rc, out, err, to = run_vm(bin_path, c4)
            print(f"[declare_rename] rc={rc} to={to} out={out.strip()!r} err={err.strip()!r}")
    finally:
        stop.set()
        srv.close()
        t.join(timeout=1.0)


if __name__ == "__main__":
    main()
