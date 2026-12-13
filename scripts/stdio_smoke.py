"""通过真实 stdio 子进程验证 mcp-test-server 入口 (与客户端一致的连接方式)。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _send(proc: subprocess.Popen, payload: dict) -> None:
    line = json.dumps(payload, ensure_ascii=False)
    proc.stdin.write((line + "\n").encode("utf-8"))
    proc.stdin.flush()


def _recv(proc: subprocess.Popen, wanted_id: int, timeout: float = 15.0) -> dict:
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            continue
        message = json.loads(line.decode("utf-8"))
        if message.get("id") == wanted_id:
            return message
    raise TimeoutError(f"no response with id={wanted_id}")


def main() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "mcp_test_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=ROOT,
    )
    try:
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "0"},
                },
            },
        )
        init = _recv(proc, 1)
        name = init["result"]["serverInfo"]["name"]
        print("initialized:", name)
        assert name == "mcp-test-server"

        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = _recv(proc, 2)["result"]["tools"]
        names = [t["name"] for t in tools]
        print("tools:", names)
        assert names == ["load_spec", "list_endpoints", "generate_tests", "run_tests", "get_report"]

        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "load_spec", "arguments": {"source": "examples/openapi.json"}},
            },
        )
        text = _recv(proc, 3)["result"]["content"][0]["text"]
        print("load_spec:", text.splitlines()[0])
        assert "6 个接口" in text
        print("SMOKE OK")
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    main()
