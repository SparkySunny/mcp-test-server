"""HTTP 执行器:发送请求、评估断言。

``transport`` 允许注入自定义 httpx 传输层 (单元测试中使用 ``MockTransport``)。
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from mcp_test_server.models import (
    AssertionResult,
    CaseResult,
    Expectation,
    TestCase,
    TestReport,
)

_MISSING = object()
_TOKEN_PATTERN = re.compile(r"\.([^.\[\]]+)|\[(\d+)\]")


class Executor:
    """对目标服务执行测试用例并评估断言。"""

    def __init__(
        self,
        base_url: str,
        *,
        default_headers: dict[str, str] | None = None,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        verify: bool = True,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            verify=verify,
            transport=transport,
        )
        self._default_headers: dict[str, str] = dict(default_headers or {})

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Executor:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def run(self, cases: list[TestCase]) -> TestReport:
        """顺序执行用例并汇总为报告。"""
        started = time.perf_counter()
        results = [self.run_case(case) for case in cases]
        return TestReport(
            target=str(self._client.base_url),
            generator=results[0].source if results else "rules",
            total=len(results),
            passed=sum(1 for r in results if r.passed),
            failed=sum(1 for r in results if not r.passed),
            duration_ms=(time.perf_counter() - started) * 1000,
            results=results,
        )

    def run_case(self, case: TestCase) -> CaseResult:
        started = time.perf_counter()
        spec = case.request
        try:
            headers = {} if spec.skip_default_headers else dict(self._default_headers)
            headers.update(spec.headers)
            response = self._client.request(
                spec.method.upper(),
                spec.path,
                params=spec.query or None,
                headers=headers,
                json=spec.body if spec.body is not None else None,
            )
        except httpx.HTTPError as exc:
            return _finish(case, started, passed=False, error=f"请求失败: {exc}")

        duration_ms = (time.perf_counter() - started) * 1000
        assertions = _evaluate(response, case.expect, duration_ms)
        return _finish(
            case,
            started,
            passed=all(a.passed for a in assertions),
            status_code=response.status_code,
            duration_ms=duration_ms,
            assertions=assertions,
        )


# --------------------------------------------------------------------------
# 断言


def _evaluate(
    response: httpx.Response, expect: Expectation, duration_ms: float
) -> list[AssertionResult]:
    results = [
        AssertionResult(
            name="status",
            passed=response.status_code in expect.status_in,
            detail=f"期望 {expect.status_in},实际 {response.status_code}",
        )
    ]
    if expect.max_ms is not None:
        results.append(
            AssertionResult(
                name="max_ms",
                passed=duration_ms <= expect.max_ms,
                detail=f"期望 <= {expect.max_ms}ms,实际 {duration_ms:.0f}ms",
            )
        )
    if expect.jsonpath_exists or expect.jsonpath_equals:
        try:
            payload: Any = response.json()
        except ValueError:
            payload = None
            has_payload = False
        else:
            has_payload = True
        for expression in expect.jsonpath_exists:
            value = resolve_jsonpath(payload, expression) if has_payload else _MISSING
            passed = has_payload and not is_missing(value)
            results.append(
                AssertionResult(
                    name=f"exists {expression}",
                    passed=passed,
                    detail="字段存在" if passed else f"响应中未找到 {expression}",
                )
            )
        for expression, expected in expect.jsonpath_equals.items():
            value = resolve_jsonpath(payload, expression) if has_payload else _MISSING
            found = has_payload and not is_missing(value)
            passed = found and value == expected
            actual = repr(value) if found else "<missing>"
            results.append(
                AssertionResult(
                    name=f"equals {expression}",
                    passed=passed,
                    detail=f"期望 {expected!r},实际 {actual}",
                )
            )
    return results


def resolve_jsonpath(data: Any, path: str) -> Any:
    """解析实用的 JSONPath 子集:``$.a.b``、``$.items[0].id`` 及其组合。

    路径无法解析时返回 :data:`_MISSING` 哨兵。
    """
    if path.startswith("$"):
        path = path[1:]
    if not path:
        return data
    if not path.startswith((".", "[")):
        path = "." + path  # 允许 "a.b[0]" 省略起始点号
    current = data
    for dot, index in _TOKEN_PATTERN.findall(path):
        if dot:
            if isinstance(current, dict) and dot in current:
                current = current[dot]
            else:
                return _MISSING
        else:
            i = int(index)
            if isinstance(current, list) and i < len(current):
                current = current[i]
            else:
                return _MISSING
    return current


def is_missing(value: Any) -> bool:
    """判断 :func:`resolve_jsonpath` 是否解析失败。"""
    return value is _MISSING


def _finish(
    case: TestCase,
    started: float,
    *,
    passed: bool,
    status_code: int | None = None,
    duration_ms: float | None = None,
    assertions: list[AssertionResult] | None = None,
    error: str | None = None,
) -> CaseResult:
    if duration_ms is None:
        duration_ms = (time.perf_counter() - started) * 1000
    return CaseResult(
        case_id=case.id,
        title=case.title,
        endpoint=case.endpoint,
        category=case.category,
        source=case.source,
        passed=passed,
        status_code=status_code,
        duration_ms=duration_ms,
        assertions=assertions or [],
        error=error,
    )
