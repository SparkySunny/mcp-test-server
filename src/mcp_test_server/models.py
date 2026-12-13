"""核心数据模型,贯穿「解析 → 生成 → 执行 → 报告」全流程。"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ParamLocation(str, Enum):
    """参数在 HTTP 请求中的位置。"""

    PATH = "path"
    QUERY = "query"
    HEADER = "header"
    COOKIE = "cookie"


class Param(BaseModel):
    """OpenAPI 操作声明的一个请求参数。"""

    name: str
    location: ParamLocation
    required: bool = False
    param_schema: dict[str, Any] = Field(default_factory=dict)


class Endpoint(BaseModel):
    """从 OpenAPI 文档归一化后的接口描述。"""

    method: str
    path: str
    operation_id: str | None = None
    summary: str | None = None
    tag: str | None = None
    requires_auth: bool = False
    params: list[Param] = Field(default_factory=list)
    body_schema: dict[str, Any] | None = None
    body_required: bool = False
    success_statuses: list[int] = Field(default_factory=lambda: [200])

    @property
    def key(self) -> str:
        """接口唯一标识,例如 ``POST /users``。"""
        return f"{self.method.upper()} {self.path}"


class RequestSpec(BaseModel):
    """测试用例对应的具体 HTTP 请求。"""

    method: str
    path: str
    query: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = None
    skip_default_headers: bool = False


class Expectation(BaseModel):
    """用例预期,用于构建断言。"""

    status_in: list[int] = Field(default_factory=lambda: [200])
    jsonpath_exists: list[str] = Field(default_factory=list)
    jsonpath_equals: dict[str, Any] = Field(default_factory=dict)
    max_ms: int | None = None


class TestCase(BaseModel):
    """一条生成或手写的测试用例。"""

    id: str
    endpoint: str
    title: str
    category: str = "custom"
    request: RequestSpec
    expect: Expectation = Field(default_factory=Expectation)
    source: str = "rules"


class AssertionResult(BaseModel):
    """单条断言的执行结果。"""

    name: str
    passed: bool
    detail: str = ""


class CaseResult(BaseModel):
    """单条用例的执行结果。"""

    case_id: str
    title: str
    endpoint: str
    category: str
    source: str = "rules"
    passed: bool
    status_code: int | None = None
    duration_ms: float = 0.0
    assertions: list[AssertionResult] = Field(default_factory=list)
    error: str | None = None


class TestReport(BaseModel):
    """一轮测试的汇总报告。"""

    target: str
    generator: str = "rules"
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    total: int = 0
    passed: int = 0
    failed: int = 0
    duration_ms: float = 0.0
    results: list[CaseResult] = Field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        return (self.passed / self.total * 100) if self.total else 0.0
