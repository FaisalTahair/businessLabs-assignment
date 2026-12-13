"""Launch all three services plus the static UI console.

Task 1 -> http://127.0.0.1:8001
Task 2 -> http://127.0.0.1:8002
Task 3 -> http://127.0.0.1:8003
UI     -> http://127.0.0.1:8000
"""

from __future__ import annotations

import functools
import os
import socket
import subprocess
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UI_DIR = ROOT / "ui"

SERVICES = [
    (
        "Task 1 knowledge-brain",
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8001"],
        ROOT / "task1-knowledge-brain",
        {},
    ),
    (
        "Task 2 inbox-agent",
        ["node", "--import", "tsx", "src/server.ts"],
        ROOT / "task2-inbox-agent",
        {"PORT": "8002"},
    ),
    (
        "Task 3 meeting-to-scope",
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8003"],
        ROOT / "task3-meeting-to-scope",
        {},
    ),
]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def load_dotenv(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE lines; real environment variables win."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            values[key] = value.strip().strip("\"'")
    return values


def stop(processes: list[tuple[str, subprocess.Popen[bytes]]]) -> None:
    for _, process in processes:
        if process.poll() is None:
            process.terminate()
    deadline = time.time() + 5
    for label, process in processes:
        try:
            process.wait(timeout=max(0.1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        print(f"stopped {label}")


def main() -> int:
    processes: list[tuple[str, subprocess.Popen[bytes]]] = []
    httpd: ThreadingHTTPServer | None = None
    try:
        for label, _, cwd, _ in SERVICES:
            if not cwd.is_dir():
                print(f"missing service directory for {label}: {cwd}", file=sys.stderr)
                return 1
        if not (UI_DIR / "index.html").is_file():
            print(f"missing UI entry: {UI_DIR / 'index.html'}", file=sys.stderr)
            return 1

        busy = [port for port in (8000, 8001, 8002, 8003) if port_in_use(port)]
        if busy:
            ports = ", ".join(str(port) for port in busy)
            print(f"ports already in use: {ports}; stop the existing services first", file=sys.stderr)
            return 1

        file_env = load_dotenv(ROOT / ".env")
        for label, command, cwd, extra_env in SERVICES:
            env = {**file_env, **os.environ, "PYTHONUNBUFFERED": "1", **extra_env}
            try:
                process = subprocess.Popen(command, cwd=cwd, env=env)
            except OSError as exc:
                print(f"failed to start {label}: {exc}", file=sys.stderr)
                return 1
            processes.append((label, process))
            print(f"started {label}")

        time.sleep(1)
        failed = [(label, process.returncode) for label, process in processes if process.poll() is not None]
        if failed:
            for label, code in failed:
                print(f"{label} exited during startup (code {code})", file=sys.stderr)
            return 1

        handler = functools.partial(QuietHandler, directory=str(UI_DIR))
        httpd = ThreadingHTTPServer(("127.0.0.1", 8000), handler)
        print("UI: http://127.0.0.1:8000  (Ctrl+C stops everything)")
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down…")
    finally:
        if httpd is not None:
            httpd.server_close()
        stop(processes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
