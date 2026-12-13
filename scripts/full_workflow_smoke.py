"""全流程真实验证:启动 demo API + stdio 走完 5 个工具。"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):  # Windows GBK 控制台
    with contextlib.suppress(OSError, ValueError):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))

import uvicorn  # noqa: E402
from demo_api import create_app  # noqa: E402


def start_demo() -> str:
    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning")
    )
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return f"http://127.0.0.1:{port}"


def main() -> None:
    base_url = start_demo()
    print("demo api:", base_url)

    proc = subprocess.Popen(
        [sys.executable, "-m", "mcp_test_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=ROOT,
    )
    next_id = 1

    def call_tool(name: str, arguments: dict) -> str:
        nonlocal next_id
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": next_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        result = _recv(proc, next_id)
        next_id += 1
        return result["result"]["content"][0]["text"]

    try:
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "0"},
                },
            },
        )
        _recv(proc, 0)
        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        print(
            call_tool(
                "load_spec",
                {
                    "source": "examples/openapi.json",
                    "base_url": base_url,
                    "headers": {"Authorization": "Bearer demo-token-123456"},
                },
            )
        )
        print()
        print(call_tool("generate_tests", {}))
        print()
        print(call_tool("run_tests", {}))
        print()
        report = call_tool("get_report", {})
        print(report.splitlines()[0])
        print(report.splitlines()[3])
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _send(proc: subprocess.Popen, payload: dict) -> None:
    line = json.dumps(payload, ensure_ascii=False)
    proc.stdin.write((line + "\n").encode("utf-8"))
    proc.stdin.flush()


def _recv(proc: subprocess.Popen, wanted_id: int, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            continue
        message = json.loads(line.decode("utf-8"))
        if message.get("id") == wanted_id:
            return message
    raise TimeoutError(f"no response with id={wanted_id}")


if __name__ == "__main__":
    main()
