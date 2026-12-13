"""会话状态:在一次 MCP 会话内串联「加载 → 生成 → 执行 → 报告」。

模块级单例持有当前加载的接口、已生成的用例与最近一次报告。
``set_transport`` 为测试注入 httpx ``MockTransport`` 提供入口。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from mcp_test_server.models import Endpoint, TestCase, TestReport


@dataclass
class TestSession:
    """一次 MCP 会话的全部可变状态。"""

    spec_source: str | None = None
    base_url: str | None = None
    default_headers: dict[str, str] = field(default_factory=dict)
    endpoints: list[Endpoint] = field(default_factory=list)
    cases: list[TestCase] = field(default_factory=list)
    generator: str = "rules"
    report: TestReport | None = None
    transport: httpx.BaseTransport | None = None

    def reset(self) -> None:
        """清空全部状态 (重新加载文档前调用)。"""
        self.spec_source = None
        self.base_url = None
        self.default_headers.clear()
        self.endpoints.clear()
        self.cases.clear()
        self.generator = "rules"
        self.report = None
        self.transport = None

    def find_endpoint(self, key: str) -> Endpoint | None:
        """按 ``METHOD /path`` 或 operationId 查找接口。"""
        wanted = key.strip()
        for endpoint in self.endpoints:
            if endpoint.key == wanted or endpoint.path == wanted:
                return endpoint
            if endpoint.operation_id and endpoint.operation_id == wanted:
                return endpoint
        # 大小写不敏感的兜底匹配
        lowered = wanted.lower()
        for endpoint in self.endpoints:
            if endpoint.key.lower() == lowered:
                return endpoint
        return None


_session = TestSession()


def get_session() -> TestSession:
    """获取当前会话的单例状态。"""
    return _session


def reset_session() -> None:
    """重置单例 (主要供测试使用)。"""
    _session.reset()
