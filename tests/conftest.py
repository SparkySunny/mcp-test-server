"""pytest 共享夹具。"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
if str(EXAMPLES) not in sys.path:
    sys.path.insert(0, str(EXAMPLES))


@pytest.fixture()
def demo_spec() -> dict:
    import json

    return json.loads((EXAMPLES / "openapi.json").read_text(encoding="utf-8"))


@pytest.fixture()
def session():
    """每个测试拿到干净的单例会话,结束后复位。"""
    from mcp_test_server.state import get_session, reset_session

    reset_session()
    yield get_session()
    reset_session()


@pytest.fixture()
def demo_base_url():
    """线程内启动真实 demo API (uvicorn),提供实际可访问的地址。"""
    import uvicorn
    from demo_api import create_app

    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        pytest.fail("demo API 启动超时")
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)
