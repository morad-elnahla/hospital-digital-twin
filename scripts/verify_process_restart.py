"""Prove that the configured Neon service survives replacement of the entire Python process."""

import contextlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def child():
    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(
        uvicorn.Config("app:app", log_level="error", access_log=False)
    )

    def stop():
        sys.stdin.readline()
        server.should_exit = True

    threading.Thread(target=stop, daemon=True).start()
    print(sock.getsockname()[1], flush=True)
    server.run(sockets=[sock])


@contextlib.contextmanager
def instance():
    process = subprocess.Popen(
        [sys.executable, __file__, "--child"],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        port = int(process.stdout.readline())
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Backend exited during startup")
            try:
                if request(base, "/readyz").get("ready"):
                    break
            except OSError:
                pass
            time.sleep(1)
        else:
            raise TimeoutError("Backend readiness timed out")
        yield base, process.pid
    finally:
        if process.poll() is None:
            process.stdin.write("stop\n")
            process.stdin.flush()
            process.wait(timeout=40)
        process.stdin.close()
        process.stdout.close()


def request(base, path, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(
        urllib.request.Request(base + path, data=data, headers=headers), timeout=90
    ) as response:
        return json.load(response)


def main():
    from hospital_agents.llm import load_env

    load_env(ROOT / ".env")
    if not os.environ.get("DATABASE_URL"):
        raise RuntimeError("PostgreSQL configuration required")
    with instance() as (base, first):
        token = request(
            base,
            "/api/login",
            body={
                "username": "manager",
                "password": os.environ["HDT_MANAGER_PASSWORD"],
            },
        )["token"]
        snapshot = request(base, "/api/sandbox", token)
        history = request(base, "/api/decisions", token)
    with instance() as (base, second):
        assert first != second
        assert request(base, "/api/sandbox", token) == snapshot
        assert request(base, "/api/decisions", token) == history
        request(base, "/api/logout", token, {})
    print(
        json.dumps(
            {
                "different_processes": True,
                "session_survived": True,
                "sandbox_equal": True,
                "decision_history_equal": True,
                "decision_count": len(history),
            }
        )
    )


if __name__ == "__main__":
    child() if "--child" in sys.argv else main()
