"""mcp-test-server:基于 MCP 协议的 API 测试服务器。

为 AI 客户端 (Claude Desktop / Cursor 等) 提供一组接口测试工具:
加载 OpenAPI 文档、生成用例、执行测试并产出报告。
"""

from mcp_test_server.models import (
    AssertionResult,
    CaseResult,
    Endpoint,
    Expectation,
    Param,
    ParamLocation,
    RequestSpec,
    TestCase,
    TestReport,
)

__version__ = "0.1.0"

__all__ = [
    "AssertionResult",
    "CaseResult",
    "Endpoint",
    "Expectation",
    "Param",
    "ParamLocation",
    "RequestSpec",
    "TestCase",
    "TestReport",
    "__version__",
]
