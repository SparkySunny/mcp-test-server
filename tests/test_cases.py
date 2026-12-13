"""规则引擎用例生成单元测试。"""

from __future__ import annotations

from mcp_test_server.cases import build_body, cases_for_endpoint, fake_value, generate_cases
from mcp_test_server.openapi import load_spec_from_dict


def _endpoints(demo_spec):
    return load_spec_from_dict(demo_spec)


def test_all_five_categories_generated(demo_spec):
    endpoints = _endpoints(demo_spec)
    cases = generate_cases(endpoints)
    categories = {case.category for case in cases}
    assert {
        "happy",
        "missing_required",
        "wrong_type",
        "boundary",
        "unauthorized",
    } <= categories


def test_case_ids_are_unique(demo_spec):
    cases = generate_cases(_endpoints(demo_spec))
    ids = [case.id for case in cases]
    assert len(ids) == len(set(ids))


def test_happy_case_targets_success_statuses(demo_spec):
    endpoints = _endpoints(demo_spec)
    create = next(e for e in endpoints if e.key == "POST /users")
    happy = next(c for c in cases_for_endpoint(create) if c.category == "happy")
    assert happy.expect.status_in == [201]
    assert happy.request.body["username"]
    assert happy.request.body["email"].endswith("@example.com")


def test_missing_required_omits_one_field(demo_spec):
    endpoints = _endpoints(demo_spec)
    create = next(e for e in endpoints if e.key == "POST /users")
    missing = [c for c in cases_for_endpoint(create) if c.category == "missing_required"]
    assert missing
    for case in missing:
        assert case.expect.status_in == [400, 422]


def test_unauthorized_only_for_protected_endpoints(demo_spec):
    endpoints = _endpoints(demo_spec)
    login = next(e for e in endpoints if e.key == "POST /auth/login")
    users = next(e for e in endpoints if e.key == "GET /users")
    assert all(c.category != "unauthorized" for c in cases_for_endpoint(login))
    assert any(c.category == "unauthorized" for c in cases_for_endpoint(users))


def test_unauthorized_case_skips_default_headers(demo_spec):
    endpoints = _endpoints(demo_spec)
    users = next(e for e in endpoints if e.key == "GET /users")
    case = next(c for c in cases_for_endpoint(users) if c.category == "unauthorized")
    assert case.request.skip_default_headers is True
    assert case.expect.status_in == [401, 403]


def test_path_parameters_substituted(demo_spec):
    endpoints = _endpoints(demo_spec)
    get_user = next(e for e in endpoints if e.key == "GET /users/{user_id}")
    happy = next(c for c in cases_for_endpoint(get_user) if c.category == "happy")
    assert "{" not in happy.request.path
    assert happy.request.path == "/users/1001"


def test_boundary_values_violate_declared_limits(demo_spec):
    endpoints = _endpoints(demo_spec)
    create = next(e for e in endpoints if e.key == "POST /users")
    boundary = [c for c in cases_for_endpoint(create) if c.category == "boundary"]
    assert boundary
    # 用户名 maxLength=20 → 21 个字符的越界样本
    username_case = next(c for c in boundary if "username" in c.id)
    assert len(username_case.request.body["username"]) == 21


def test_fake_value_type_correct():
    assert fake_value("id", {"type": "integer"}) == 1001
    assert isinstance(fake_value("count", {"type": "integer"}), int)
    assert fake_value("ratio", {"type": "number"}) == 42.0
    assert fake_value("active", {"type": "boolean"}) is True
    assert fake_value("state", {"type": "string", "enum": ["on", "off"]}) == "on"
    assert "@" in fake_value("email", {"type": "string"})
    assert fake_value("user_url", {"type": "string"}).startswith("https://")
    assert fake_value("created_at", {"type": "string"}) == "2026-01-01T08:00:00Z"


def test_bounded_int_respects_minimum():
    assert fake_value("age", {"type": "integer", "minimum": 100}) == 100
    assert fake_value("age", {"type": "integer", "maximum": 10}) == 10


def test_build_body_includes_defaults():
    schema = {
        "type": "object",
        "required": ["name"],
        "properties": {"name": {"type": "string"}, "role": {"type": "string", "default": "user"}},
    }
    body = build_body(schema)
    assert body == {"name": "testserver-user", "role": "user"}


def test_build_body_omit_and_overrides():
    schema = {
        "type": "object",
        "required": ["a", "b"],
        "properties": {"a": {"type": "integer"}, "b": {"type": "string"}},
    }
    assert build_body(schema, omit={"a"}) == {"b": "testserver-user"}
    assert build_body(schema, overrides={"a": 7})["a"] == 7
