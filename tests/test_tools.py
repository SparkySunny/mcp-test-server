"""工具函数层测试:直接调用 MCP 工具,注入 MockTransport (不发真实请求)。"""

from __future__ import annotations

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_test_server.server import create_server

EXAMPLES_SPEC = "examples/openapi.json"

pytestmark = pytest.mark.anyio


async def call(server, name: str, **arguments) -> str:
    result = await server.call_tool(name, arguments)
    return result.content[0].text


@pytest.fixture()
def anyio_backend():
    return "asyncio"


@pytest.fixture()
def server():
    return create_server()


def _mock_session(session, spec_path=EXAMPLES_SPEC):
    """在会话里注入 MockTransport,指向一个假的 base_url。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/users":
            page = request.url.params.get("page", "")
            if page and not page.lstrip("-").isdigit():
                return httpx.Response(422, json={"detail": "page 类型错误"})
        if request.headers.get("authorization"):
            return httpx.Response(200, json={"code": 0, "data": {"ok": True}})
        return httpx.Response(401, json={"detail": "无效的访问令牌"})

    from mcp_test_server.openapi import load_spec

    session.endpoints = load_spec(spec_path)
    session.base_url = "http://mock"
    session.default_headers = {"Authorization": "Bearer tok"}
    session.transport = httpx.MockTransport(handler)
    return session


async def test_load_spec_reports_endpoint_count(server, session):
    text = await call(server, "load_spec", source=EXAMPLES_SPEC, base_url="http://x")
    assert "6 个接口" in text
    assert session.spec_source == EXAMPLES_SPEC
    assert len(session.endpoints) == 6


async def test_load_spec_missing_file_is_friendly(server):
    with pytest.raises(ToolError, match="文档加载失败"):
        await call(server, "load_spec", source="no/such/file.json")


async def test_list_endpoints_before_load(server):
    with pytest.raises(ToolError, match="尚未加载文档"):
        await call(server, "list_endpoints")


async def test_list_endpoints_formats_lines(server, session):
    await call(server, "load_spec", source=EXAMPLES_SPEC)
    text = await call(server, "list_endpoints")
    assert "`GET /users`" in text
    assert "[需鉴权]" in text


async def test_generate_tests_all_and_single(server, session):
    await call(server, "load_spec", source=EXAMPLES_SPEC)
    text = await call(server, "generate_tests")
    assert "生成" in text
    assert session.cases
    users_case_ids = {c.id for c in session.cases if c.endpoint == "POST /users"}
    assert users_case_ids  # POST /users 应有完整的一批用例

    # 只生成单个接口时应替换该接口的用例,保留其他接口的
    text = await call(server, "generate_tests", endpoint="GET /health")
    assert "1 个接口" in text
    health_cases = [c for c in session.cases if c.endpoint == "GET /health"]
    assert len(health_cases) == 1  # health 只有 1 条 happy 用例
    # 其他接口的用例被保留
    assert users_case_ids <= {c.id for c in session.cases}


async def test_generate_tests_unknown_endpoint(server, session):
    await call(server, "load_spec", source=EXAMPLES_SPEC)
    with pytest.raises(ToolError, match="未找到接口"):
        await call(server, "generate_tests", endpoint="GET /nope")


async def test_generate_tests_use_llm_without_config(server, session):
    import os

    for var in ("MCP_TEST_LLM_BASE_URL", "MCP_TEST_LLM_API_KEY", "MCP_TEST_LLM_MODEL"):
        os.environ.pop(var, None)
    await call(server, "load_spec", source=EXAMPLES_SPEC)
    with pytest.raises(ToolError, match="环境变量"):
        await call(server, "generate_tests", use_llm=True)


async def test_run_tests_without_base_url(server, session):
    await call(server, "load_spec", source=EXAMPLES_SPEC)  # base_url 缺省
    with pytest.raises(ToolError, match="base_url"):
        await call(server, "run_tests")


async def test_run_tests_reports_summary(server, session):
    _mock_session(session)
    await call(server, "generate_tests", endpoint="GET /health")
    text = await call(server, "run_tests", endpoint="GET /health")
    assert "通过率" in text
    assert "全部通过" in text


async def test_run_tests_auto_generates_when_missing(server, session):
    _mock_session(session)
    text = await call(server, "run_tests", endpoint="GET /health")
    assert "通过率" in text
    assert session.report is not None


async def test_run_tests_unauthorized_case_fails_without_token(server, session):
    """不带令牌的接口 (unauthorized 用例) 在有默认头时也会专门剥离头 → 401。"""
    _mock_session(session)
    text = await call(server, "generate_tests", endpoint="GET /users")
    text = await call(server, "run_tests", endpoint="GET /users")
    assert "通过率 100.0%" in text  # unauthorized 用例剥离头收 401,happy 带头收 200


async def test_get_report_before_run(server, session):
    _mock_session(session)
    await call(server, "load_spec", source=EXAMPLES_SPEC, base_url="http://mock")
    with pytest.raises(ToolError, match="尚未执行测试"):
        await call(server, "get_report")


async def test_get_report_renders_markdown(server, session):
    _mock_session(session)
    await call(server, "run_tests", endpoint="GET /health")
    text = await call(server, "get_report")
    assert text.startswith("# mcp-test-server 测试报告")
    assert "| 1 | `GET /health`" in text
