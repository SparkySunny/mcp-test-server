"""确定性的规则引擎用例生成。

规则引擎完全依据 OpenAPI 文档推导用例,离线可用、输出可复现:

- ``happy``            - 全参数按类型正确填充的样本值
- ``missing_required`` - 缺失一个必填字段 / 查询参数
- ``wrong_type``       - 一个字段被替换为不兼容类型
- ``boundary``         - 数值范围 / 字符串长度越界一步
- ``unauthorized``     - 不携带凭据调用受保护接口

符合业务语义的样本值 (真实用户名、密码等) 超出了规范文档能表达的范围;
这类用例请交给 LLM 生成器。
"""

from __future__ import annotations

import re
from typing import Any

from mcp_test_server.models import (
    Endpoint,
    Expectation,
    ParamLocation,
    RequestSpec,
    TestCase,
)

_CLIENT_ERROR = [400, 422]
_UNAUTHORIZED = [401, 403]
_MAX_MISSING = 2
_MAX_BOUNDARY = 2


def generate_cases(endpoints: list[Endpoint]) -> list[TestCase]:
    """为每个接口生成用例。"""
    cases: list[TestCase] = []
    for endpoint in endpoints:
        cases.extend(cases_for_endpoint(endpoint))
    return cases


def cases_for_endpoint(endpoint: Endpoint) -> list[TestCase]:
    """为单个接口生成所有适用的用例。"""
    cases = [_happy_case(endpoint)]
    cases.extend(_missing_required_cases(endpoint))
    wrong_type = _wrong_type_case(endpoint)
    if wrong_type is not None:
        cases.append(wrong_type)
    cases.extend(_boundary_cases(endpoint))
    if endpoint.requires_auth:
        cases.append(_unauthorized_case(endpoint))
    return cases


# --------------------------------------------------------------------------
# 用例构建


def _happy_case(endpoint: Endpoint) -> TestCase:
    return TestCase(
        id=_case_id(endpoint, "happy"),
        endpoint=endpoint.key,
        title=f"正常调用 {endpoint.key}",
        category="happy",
        request=_endpoint_request(endpoint),
        expect=Expectation(status_in=list(endpoint.success_statuses)),
    )


def _missing_required_cases(endpoint: Endpoint) -> list[TestCase]:
    cases: list[TestCase] = []
    body_fields = _required_body_fields(endpoint)
    if body_fields:
        for name in body_fields[:_MAX_MISSING]:
            cases.append(
                TestCase(
                    id=_case_id(endpoint, "missing-required", f"-{name}"),
                    endpoint=endpoint.key,
                    title=f"缺少必填字段 {name}",
                    category="missing_required",
                    request=_endpoint_request(endpoint, body_omit={name}),
                    expect=Expectation(status_in=list(_CLIENT_ERROR)),
                )
            )
        return cases
    required = [p for p in endpoint.params if p.required and p.location is not ParamLocation.PATH]
    for param in required[:_MAX_MISSING]:
        cases.append(
            TestCase(
                id=_case_id(endpoint, "missing-required", f"-{param.name}"),
                endpoint=endpoint.key,
                title=f"缺少必填参数 {param.name}",
                category="missing_required",
                request=_endpoint_request(endpoint, query_omit={param.name}),
                expect=Expectation(status_in=list(_CLIENT_ERROR)),
            )
        )
    return cases


def _wrong_type_case(endpoint: Endpoint) -> TestCase | None:
    body_fields = _required_body_fields(endpoint)
    if body_fields:
        name = body_fields[0]
        prop = _body_property(endpoint, name)
        wrong = _incompatible_value(prop)
        if wrong is not None:
            return TestCase(
                id=_case_id(endpoint, "wrong-type", f"-{name}"),
                endpoint=endpoint.key,
                title=f"字段类型错误 {name}",
                category="wrong_type",
                request=_endpoint_request(endpoint, body_overrides={name: wrong}),
                expect=Expectation(status_in=list(_CLIENT_ERROR)),
            )
        return None
    for param in _typed_params(endpoint):
        wrong = _incompatible_value(param.param_schema)
        if wrong is None:
            continue
        return TestCase(
            id=_case_id(endpoint, "wrong-type", f"-{param.name}"),
            endpoint=endpoint.key,
            title=f"参数类型错误 {param.name}",
            category="wrong_type",
            request=_endpoint_request(endpoint, param_overrides={param.name: wrong}),
            expect=Expectation(status_in=list(_CLIENT_ERROR)),
        )
    return None


def _boundary_cases(endpoint: Endpoint) -> list[TestCase]:
    candidates: list[tuple[str, Any, str]] = []  # (名称, 取值, 位置)
    for name in _required_body_fields(endpoint):
        for value in _boundary_values(_body_property(endpoint, name)):
            candidates.append((name, value, "body"))
    for param in endpoint.params:
        if param.location is ParamLocation.PATH:
            continue
        for value in _boundary_values(param.param_schema):
            candidates.append((param.name, value, "param"))
    cases: list[TestCase] = []
    for name, value, kind in candidates[:_MAX_BOUNDARY]:
        if kind == "body":
            request = _endpoint_request(endpoint, body_overrides={name: value})
        else:
            request = _endpoint_request(endpoint, param_overrides={name: value})
        cases.append(
            TestCase(
                id=_case_id(endpoint, "boundary", f"-{name}"),
                endpoint=endpoint.key,
                title=f"边界值越界 {name}={value!r}",
                category="boundary",
                request=request,
                expect=Expectation(status_in=list(_CLIENT_ERROR)),
            )
        )
    return cases


def _unauthorized_case(endpoint: Endpoint) -> TestCase:
    return TestCase(
        id=_case_id(endpoint, "unauthorized"),
        endpoint=endpoint.key,
        title="未携带鉴权凭据",
        category="unauthorized",
        request=_endpoint_request(endpoint, skip_default_headers=True),
        expect=Expectation(status_in=list(_UNAUTHORIZED)),
    )


def _endpoint_request(
    endpoint: Endpoint,
    *,
    body_omit: set[str] | frozenset[str] = frozenset(),
    body_overrides: dict[str, Any] | None = None,
    query_omit: set[str] | frozenset[str] = frozenset(),
    param_overrides: dict[str, Any] | None = None,
    skip_default_headers: bool = False,
) -> RequestSpec:
    """构建具体请求,为每个参数填充样本值。"""
    values: dict[str, Any] = {p.name: fake_value(p.name, p.param_schema) for p in endpoint.params}
    if param_overrides:
        values.update(param_overrides)

    query: dict[str, Any] = {}
    headers: dict[str, str] = {}
    for param in endpoint.params:
        if param.location is ParamLocation.QUERY:
            if param.name not in query_omit:
                query[param.name] = values[param.name]
        elif param.location is ParamLocation.HEADER:
            headers[param.name] = str(values[param.name])
        elif param.location is ParamLocation.COOKIE:
            headers["Cookie"] = f"{param.name}={values[param.name]}"
    path = _fill_path(endpoint.path, values)

    body: Any = None
    if endpoint.body_schema is not None:
        body = build_body(endpoint.body_schema, omit=body_omit, overrides=body_overrides)
    return RequestSpec(
        method=endpoint.method,
        path=path,
        query=query,
        headers=headers,
        body=body,
        skip_default_headers=skip_default_headers,
    )


# --------------------------------------------------------------------------
# 样本值合成


def fake_value(name: str, schema: dict[str, Any] | None) -> Any:
    """为参数或属性生成类型正确的样本值。"""
    schema = schema or {}
    if schema.get("enum"):
        return schema["enum"][0]
    if "default" in schema:
        return schema["default"]
    if "example" in schema:
        return schema["example"]

    value_type = schema.get("type", "string")
    lowered = name.lower()
    id_like = lowered == "id" or lowered.endswith(("_id", "id"))
    if value_type == "integer":
        return _bounded_int(schema, preferred=1001 if id_like else 42)
    if value_type == "number":
        return float(_bounded_int(schema))
    if value_type == "boolean":
        return True
    if value_type == "array":
        return [fake_value(name, schema.get("items") or {})]
    if value_type == "object":
        return build_body(schema) or {}

    # 字符串
    fmt = schema.get("format", "")
    if fmt == "email" or "email" in lowered:
        return "user@example.com"
    if fmt == "date-time" or lowered.endswith(("_at", "_time")):
        return "2026-01-01T08:00:00Z"
    if fmt == "date" or lowered.endswith("_date"):
        return "2026-01-01"
    if "password" in lowered:
        return "Passw0rd!demo"
    if "url" in lowered or fmt == "uri":
        return "https://example.com"
    if lowered == "id" or lowered.endswith(("_id", "id")):
        return 1001
    max_length = schema.get("maxLength")
    if isinstance(max_length, int) and 0 < max_length < 12:
        return "testserver"[:max_length]
    return "testserver-user"


def _bounded_int(schema: dict[str, Any], preferred: int = 42) -> int:
    """在声明范围内选一个整数样本值。"""
    value = preferred
    minimum, maximum = schema.get("minimum"), schema.get("maximum")
    if isinstance(minimum, (int, float)) and value < minimum:
        value = int(minimum)
    if isinstance(maximum, (int, float)) and value > maximum:
        value = int(maximum)
    return value


def build_body(
    schema: dict[str, Any] | None,
    *,
    omit: set[str] | frozenset[str] = frozenset(),
    overrides: dict[str, Any] | None = None,
    depth: int = 0,
) -> Any:
    """从 JSON schema 构建样本请求体 (必填字段 + 默认值)。"""
    if not isinstance(schema, dict) or depth > 8:
        return None
    schema_type = schema.get("type")
    if "properties" in schema or schema_type == "object":
        properties = schema.get("properties") or {}
        result: dict[str, Any] = {}
        for name in schema.get("required") or []:
            if name in omit:
                continue
            result[name] = overrides.get(name) if overrides and name in overrides else None
            if result[name] is None:
                result[name] = fake_value(name, properties.get(name) or {})
        for name, prop in properties.items():
            if name in result or "default" not in prop:
                continue
            result[name] = prop["default"]
        return result
    if schema_type == "array":
        return [build_body(schema.get("items") or {}, depth=depth + 1)]
    if schema_type:
        return fake_value("value", schema)
    return None


def _incompatible_value(schema: dict[str, Any] | None) -> Any:
    """返回与声明类型冲突的取值。"""
    value_type = (schema or {}).get("type")
    if value_type in ("integer", "number"):
        return "not-a-number"
    if value_type == "string":
        return 12345
    if value_type == "boolean":
        return "not-a-boolean"
    return None


def _boundary_values(schema: dict[str, Any] | None) -> list[Any]:
    """违反声明的数值范围 / 字符串长度的取值。"""
    schema = schema or {}
    values: list[Any] = []
    if schema.get("type") in ("integer", "number"):
        if isinstance(schema.get("minimum"), (int, float)):
            values.append(schema["minimum"] - 1)
        if isinstance(schema.get("maximum"), (int, float)):
            values.append(schema["maximum"] + 1)
    elif schema.get("type") == "string":
        if isinstance(schema.get("maxLength"), int):
            values.append("x" * (schema["maxLength"] + 1))
        elif isinstance(schema.get("minLength"), int) and schema["minLength"] >= 2:
            values.append("x" * (schema["minLength"] - 1))
    return values


# --------------------------------------------------------------------------
# 辅助函数


def _required_body_fields(endpoint: Endpoint) -> list[str]:
    schema = endpoint.body_schema
    if not isinstance(schema, dict):
        return []
    if schema.get("type") != "object" and "properties" not in schema:
        return []
    return [name for name in schema.get("required") or [] if isinstance(name, str)]


def _body_property(endpoint: Endpoint, name: str) -> dict[str, Any]:
    properties = (endpoint.body_schema or {}).get("properties") or {}
    return properties.get(name) or {}


def _typed_params(endpoint: Endpoint) -> list[Any]:
    """带类型声明的参数,优先非 path 位置。"""
    return [
        p
        for p in endpoint.params
        if p.param_schema.get("type") in ("integer", "number", "string", "boolean")
    ]


def _fill_path(path: str, values: dict[str, Any]) -> str:
    """将 ``{param}`` 路径模板替换为样本值。"""

    def replace(match: re.Match[str]) -> str:
        return str(values.get(match.group(1), match.group(0)))

    return re.sub(r"\{([^}:]+)(?::[^}]+)?\}", replace, path)


def _case_id(endpoint: Endpoint, category: str, suffix: str = "") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{endpoint.method.lower()}-{endpoint.path}")
    return f"{slug.strip('-')}--{category}{suffix}"
