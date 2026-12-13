"""MCP 协议端到端测试:内存会话 + 真实 demo API (uvicorn)。

走完整链路:ClientSession initialize → list_tools → call_tool,
工具内部发真实 HTTP 请求到线程里启动的演示服务。
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

import pytest
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from mcp.types import PaginatedRequestParams

from mcp_test_server.server import create_server
from mcp_test_server.state import reset_session

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
TOKEN = "demo-token-123456"

pytestmark = pytest.mark.anyio


@pytest.fixture()
def anyio_backend():
    return "asyncio"


@pytest.fixture()
async def client():
    """连接到内存 MCP 服务器的一个真实 ClientSession。"""
    reset_session()  # 单例状态随每个测试复位
    server = create_server()
    async with create_client_server_memory_streams() as (client_side, server_side):
        server_task = asyncio.create_task(
            server._lowlevel_server.run(
                server_side[0],
                server_side[1],
                server._lowlevel_server.create_initialization_options(),
            )
        )
        try:
            async with ClientSession(
                read_stream=client_side[0], write_stream=client_side[1]
            ) as session:
                await session.initialize()
                yield session
        finally:
            server_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await server_task


async def _text(result) -> str:
    return result.content[0].text


async def test_lists_all_five_tools(client):
    tools = await client.list_tools(params=PaginatedRequestParams())
    names = {tool.name for tool in tools.tools}
    assert names == {"load_spec", "list_endpoints", "generate_tests", "run_tests", "get_report"}
    # 描述应能让 AI 客户端理解工具用途
    descriptions = {tool.name: tool.description or "" for tool in tools.tools}
    assert "OpenAPI" in descriptions["load_spec"]
    assert "报告" in descriptions["get_report"]


async def test_full_workflow_over_protocol(client, demo_base_url):
    """load_spec → generate_tests → run_tests → get_report 全链路。"""
    spec_path = str(EXAMPLES / "openapi.json")
    loaded = await _text(
        await client.call_tool("load_spec", {"source": spec_path, "base_url": demo_base_url})
    )
    assert "6 个接口" in loaded

    generated = await _text(await client.call_tool("generate_tests", {}))
    assert "生成" in generated

    summary = await _text(await client.call_tool("run_tests", {}))
    assert "通过率" in summary

    report = await _text(await client.call_tool("get_report", {}))
    assert report.startswith("# mcp-test-server 测试报告")


async def test_workflow_with_auth_token(client, demo_base_url):
    """带令牌跑全量用例:规则引擎全部通过 (含 unauthorized 用例的 401 预期)。"""
    spec_path = str(EXAMPLES / "openapi.json")
    await client.call_tool(
        "load_spec",
        {
            "source": spec_path,
            "base_url": demo_base_url,
            "headers": {"Authorization": f"Bearer {TOKEN}"},
        },
    )
    await client.call_tool("generate_tests", {})
    summary = await _text(await client.call_tool("run_tests", {}))

    assert "通过率 100.0%" in summary
    report = await _text(await client.call_tool("get_report", {}))
    assert "unauthorized" in report
    assert "| ❌ |" not in report  # 用例明细行没有失败项


async def test_error_messages_reach_the_client(client):
    """未加载文档时,工具错误消息应原样传回客户端。"""
    result = await client.call_tool("list_endpoints", {})
    assert result.is_error
    assert "尚未加载文档" in result.content[0].text
