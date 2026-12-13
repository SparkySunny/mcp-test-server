"""解析 OpenAPI 3.x 文档,归一化为 :class:`Endpoint` 列表。

支持对 ``#/components/...`` 布局 (Apifox、Postman、Swagger、FastAPI 导出) 的
``$ref`` 就地解析,涵盖参数、请求体与嵌套 schema;远程引用不会被跟踪。
接口按文档出现顺序保留,便于有状态场景 (创建 → 查询 → 删除) 依序执行。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import yaml

from mcp_test_server.models import Endpoint, Param, ParamLocation

_MAX_REF_DEPTH = 32
_HTTP_METHODS = ("get", "put", "post", "delete", "patch", "options", "head")


class SpecError(ValueError):
    """文档不是可用的 OpenAPI 3.x 规范时抛出。"""


def read_source(source: str | Path, *, follow_redirects: bool = True) -> dict[str, Any]:
    """从本地文件路径或 http(s) URL 读取规范文档。"""
    text = str(source)
    if text.startswith(("http://", "https://")):
        response = httpx.get(text, timeout=20.0, follow_redirects=follow_redirects)
        response.raise_for_status()
        return _parse_document(response.text)
    path = Path(text)
    if not path.exists():
        raise SpecError(f"spec file not found: {path}")
    return _parse_document(path.read_text(encoding="utf-8"))


def _parse_document(text: str) -> dict[str, Any]:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            return yaml.safe_load(text)
        except yaml.YAMLError as exc:  # pragma: no cover - defensive
            raise SpecError(f"spec is neither valid JSON nor YAML: {exc}") from exc


def load_spec(
    source: str | Path, *, follow_redirects: bool = True
) -> list[Endpoint]:
    """加载 OpenAPI 文档 (路径或 URL) 并归一化接口列表。"""
    return load_spec_from_dict(read_source(source, follow_redirects=follow_redirects))


def load_spec_from_dict(data: dict[str, Any]) -> list[Endpoint]:
    """归一化一份已解析的 OpenAPI 文档。"""
    if "openapi" not in data:
        raise SpecError("missing 'openapi' field; an OpenAPI 3.x document is required")
    version = str(data["openapi"])
    if not version.startswith("3."):
        raise SpecError(f"unsupported OpenAPI version {version!r}, expected 3.x")

    global_security = data.get("security") or []
    endpoints: list[Endpoint] = []
    for path, path_item in (data.get("paths") or {}).items():
        resolved = deref_document(path_item, data)
        for method in _HTTP_METHODS:
            operation = resolved.get(method)
            if operation is None:
                continue
            endpoints.append(_build_endpoint(method, path, resolved, operation, global_security))
    return endpoints


def _build_endpoint(
    method: str,
    path: str,
    path_item: dict[str, Any],
    operation: dict[str, Any],
    global_security: list[Any],
) -> Endpoint:
    params = _collect_params(operation, path_item)
    body_schema, body_required = _extract_body(operation)

    # 操作级的 `security: []` 显式关闭全局鉴权方案
    security = operation.get("security", global_security)
    requires_auth = bool(security)

    success = [
        int(code)
        for code in (operation.get("responses") or {})
        if str(code).isdigit() and 200 <= int(code) < 300
    ]

    tags = operation.get("tags") or []
    return Endpoint(
        method=method.upper(),
        path=path,
        operation_id=operation.get("operationId"),
        summary=operation.get("summary"),
        tag=tags[0] if tags else None,
        requires_auth=requires_auth,
        params=params,
        body_schema=body_schema,
        body_required=body_required,
        success_statuses=success or [200],
    )


def _collect_params(operation: dict[str, Any], path_item: dict[str, Any]) -> list[Param]:
    """合并路径级与操作级参数 (操作级优先)。"""
    merged: dict[tuple[str, ParamLocation], dict[str, Any]] = {}
    for raw in path_item.get("parameters", []) + operation.get("parameters", []):
        location = str(raw.get("in", "query"))
        try:
            parsed = ParamLocation(location)
        except ValueError as exc:  # pragma: no cover - defensive
            raise SpecError(f"unsupported parameter location {location!r}") from exc
        merged[(str(raw.get("name", "")), parsed)] = raw
    return [
        Param(
            name=name,
            location=location,
            required=bool(raw.get("required", False)),
            param_schema=raw.get("schema") or {},
        )
        for (name, location), raw in merged.items()
    ]


def _extract_body(operation: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    request_body = operation.get("requestBody")
    if request_body is None:
        return None, False
    content = request_body.get("content") or {}
    schema: dict[str, Any] | None = None
    for media_type in ("application/json", "*/*"):
        if media_type in content:
            schema = content[media_type].get("schema")
            break
    if schema is None and content:  # 退回到第一个媒体类型
        schema = next(iter(content.values())).get("schema")
    return schema, bool(request_body.get("required", False))


def deref_document(node: Any, root: Any) -> Any:
    """就地解析文档片段中的本地 ``$ref`` 引用链。

    引用必须指向 ``root`` 内部 (``#/components/...``),即 Apifox / Postman /
    Swagger / FastAPI 产出的布局。
    """
    return _resolve(node, root, 0, {})


def _resolve(node: Any, root: Any, depth: int, cache: dict[str, Any]) -> Any:
    if depth > _MAX_REF_DEPTH:
        raise SpecError("maximum $ref nesting depth exceeded (possible cycle)")
    if isinstance(node, dict):
        if "$ref" in node:
            ref = str(node["$ref"])
            if not ref.startswith("#/"):
                raise SpecError(f"only local $ref are supported, got {ref!r}")
            if ref not in cache:
                target: Any = root
                for part in ref[2:].split("/"):
                    part = part.replace("~1", "/").replace("~0", "~")
                    if not isinstance(target, dict) or part not in target:
                        raise SpecError(f"unresolvable $ref: {ref}")
                    target = target[part]
                cache[ref] = _resolve(target, root, depth + 1, cache)
            resolved = cache[ref]
            extra = {k: v for k, v in node.items() if k != "$ref"}
            if not extra:
                return resolved
            if isinstance(resolved, dict):
                return {**resolved, **_resolve(extra, root, depth + 1, cache)}
            return resolved
        return {k: _resolve(v, root, depth + 1, cache) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(item, root, depth + 1, cache) for item in node]
    return node
