#!/usr/bin/env python3
"""
Tests `[Attribute]` declarations & directives alongside a `.ss` script using
SpadeScript's `api` server protocol (`VARS\n` -> `OK\n<k=v>\nEND\n`),
verifying both `spadescript metadata` JSON export and `spadescript run`.
"""

import json
import os
import socket
import subprocess
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "target" / "release" / "spadescript"


def main() -> int:
    assert BIN.is_file(), f"Release binary not found at {BIN}; run cargo build --release first."

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    port = sock.getsockname()[1]
    stop = threading.Event()
    seen_cmds = []

    def serve():
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(0.5)
                buf = b""
                while True:
                    try:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                        if buf.endswith(b"\n"):
                            break
                    except socket.timeout:
                        break
                text = buf.decode(errors="replace")
                seen_cmds.append(text)
                lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                if lines and lines[0].startswith("AUTH "):
                    lines = lines[1:]
                if lines and lines[0] == "VARS":
                    conn.sendall(b"OK\nvariable=42\nservice=spadescript\nEND\n")
                else:
                    conn.sendall(b"OK\nEND\n")

    t = threading.Thread(target=serve, daemon=True)
    t.start()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            ss_file = Path(tmp) / "server_attrs.ss"
            ss_file.write_text(
                f'''
[ExportGroup["Server Link"]]
[Export] var endpoint = ["127.0.0.1:{port}"];

api 127.0.0.1:{port} as "SRV";

[Tool]
define server_banner[prefix] {{
    return[prefix + ":127.0.0.1:{port}"];
}};

write[server_banner["srv"]];
''',
                encoding="utf-8",
            )

            meta_res = subprocess.run(
                [str(BIN), "metadata", str(ss_file)],
                text=True,
                capture_output=True,
                check=True,
            )
            meta_json = json.loads(meta_res.stdout.strip())
            print("Metadata JSON:", json.dumps(meta_json, indent=2))
            assert meta_json.get("ok") is True
            attr_names = {
                a["name"]
                for item in meta_json.get("directives", []) + meta_json.get("declarations", [])
                for a in ([item] if "name" in item and "attributes" not in item else item.get("attributes", []))
            }
            assert {"ExportGroup", "Export", "Tool"}.issubset(attr_names), f"Missing attributes: {attr_names}"

            run_res = subprocess.run(
                [str(BIN), "run", str(ss_file)],
                env={**os.environ, "SPADE_VM": "1"},
                text=True,
                capture_output=True,
                check=True,
            )
            print("Seen wire commands:", seen_cmds)
            print("Runtime stdout:", run_res.stdout.strip())
            assert f"srv:127.0.0.1:{port}" in run_res.stdout
    finally:
        stop.set()
        sock.close()

    print("[PASS] Attribute metadata + API server handshake and execution succeeded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
