"""OpenAPI 解析器单元测试。"""

from __future__ import annotations

import pytest

from mcp_test_server.openapi import SpecError, load_spec_from_dict


def _spec(**paths):
    return {"openapi": "3.0.0", "info": {"title": "t", "version": "1"}, "paths": paths}


def test_rejects_non_openapi_documents():
    with pytest.raises(SpecError, match="openapi"):
        load_spec_from_dict({"swagger": "2.0"})


def test_rejects_unsupported_version():
    with pytest.raises(SpecError, match="3.x"):
        load_spec_from_dict({"openapi": "2.0"})


def test_endpoint_order_follows_document():
    spec = _spec(
        **{
            "/z": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/a": {"post": {"responses": {"201": {"description": "ok"}}}},
        }
    )
    endpoints = load_spec_from_dict(spec)
    assert [e.key for e in endpoints] == ["GET /z", "POST /a"]


def test_success_statuses_from_2xx_responses():
    spec = _spec(
        **{
            "/users": {
                "post": {"responses": {"201": {"description": "ok"}, "400": {"description": "bad"}}}
            }
        }
    )
    endpoint = load_spec_from_dict(spec)[0]
    assert endpoint.success_statuses == [201]


def test_requires_auth_from_global_security():
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "t", "version": "1"},
        "security": [{"bearerAuth": []}],
        "paths": {
            "/a": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/b": {"get": {"security": [], "responses": {"200": {"description": "ok"}}}},
        },
    }
    endpoints = {e.path: e for e in load_spec_from_dict(spec)}
    assert endpoints["/a"].requires_auth is True
    assert endpoints["/b"].requires_auth is False


def test_local_ref_resolution(demo_spec):
    """FastAPI 导出的文档使用 components 引用,应能就地解析。"""
    endpoints = load_spec_from_dict(demo_spec)
    assert len(endpoints) >= 6
    create = next(e for e in endpoints if e.key == "POST /users")
    assert create.body_schema is not None
    required = create.body_schema.get("required")
    assert "username" in required
    assert "email" in required


def test_path_and_query_params(demo_spec):
    endpoints = load_spec_from_dict(demo_spec)
    get_user = next(e for e in endpoints if e.key == "GET /users/{user_id}")
    by_name = {p.name: p for p in get_user.params}
    assert by_name["user_id"].required
    assert by_name["user_id"].location.value == "path"
    list_users = next(e for e in endpoints if e.key == "GET /users")
    query = {p.name: p for p in list_users.params}
    assert query["page"].param_schema.get("default") == 1


def test_unresolvable_ref_raises():
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "t", "version": "1"},
        "paths": {"/a": {"get": {"parameters": [{"$ref": "#/components/parameters/Nope"}]}}},
    }
    with pytest.raises(SpecError, match="unresolvable"):
        load_spec_from_dict(spec)


def test_remote_ref_rejected():
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "t", "version": "1"},
        "paths": {"/a": {"get": {"parameters": [{"$ref": "https://example.com/x#/y"}]}}},
    }
    with pytest.raises(SpecError, match="local"):
        load_spec_from_dict(spec)
