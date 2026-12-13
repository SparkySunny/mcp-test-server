"""出站目标白名单 (MCP_TEST_ALLOWED_TARGETS) 测试。"""

from __future__ import annotations

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_test_server.server import create_server
from mcp_test_server.targets import (
    ENV_VAR,
    NotWhitelistedError,
    TargetNotAllowedError,
    check_target,
    ensure_allowed,
    parse_allowlist,
)

pytestmark = pytest.mark.anyio


@pytest.fixture()
def anyio_backend():
    return "asyncio"


@pytest.fixture()
def server():
    return create_server()


async def call(server, name: str, **arguments) -> str:
    result = await server.call_tool(name, arguments)
    return result.content[0].text


# ---------------------------------------------------------------------------
# 解析与匹配


def test_unset_allowlist_disables_check(monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert parse_allowlist(None) is None
    assert parse_allowlist("  ") is None
    check_target("http://169.254.169.254/latest/meta-data")  # 不限制则直接通过


def test_host_rule_matches_any_scheme_and_port(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com")
    check_target("http://api.example.com:8080/v1")
    check_target("https://api.example.com/openapi.json")
    with pytest.raises(TargetNotAllowedError, match="白名单"):
        check_target("https://api.example.org/x")


def test_port_rule_honors_default_port_normalization(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "127.0.0.1:8000")
    check_target("http://127.0.0.1:8000/users")
    check_target("http://127.0.0.1:8000")
    with pytest.raises(TargetNotAllowedError):
        check_target("http://127.0.0.1:8001/users")


def test_default_port_matches_bare_host_rule(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "example.com:80")
    check_target("http://example.com/a")  # 默认端口 80 归一化
    with pytest.raises(TargetNotAllowedError):
        check_target("https://example.com/a")  # 443 ≠ 80


def test_scheme_rule_restricts_scheme(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "https://api.example.com")
    check_target("https://api.example.com:9000/v1")
    with pytest.raises(TargetNotAllowedError):
        check_target("http://api.example.com:9000/v1")


def test_wildcard_matches_subdomains_only(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "*.example.com")
    check_target("https://api.example.com/v1")
    check_target("https://a.b.example.com/v1")
    with pytest.raises(TargetNotAllowedError):
        check_target("https://example.com/v1")  # 裸域不命中
    with pytest.raises(TargetNotAllowedError):
        check_target("https://notexample.com/v1")  # 后缀相同不算子域


def test_multiple_entries_separated_by_comma_or_space(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com, 127.0.0.1:8000\t*.internal")
    check_target("https://api.example.com/x")
    check_target("http://127.0.0.1:8000/x")
    check_target("http://db.internal/x")
    with pytest.raises(TargetNotAllowedError):
        check_target("https://evil.com/x")


def test_non_http_target_is_rejected(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com")
    with pytest.raises(TargetNotAllowedError, match="http/https"):
        check_target("ftp://api.example.com/file")
    with pytest.raises(TargetNotAllowedError, match="http/https"):
        check_target("not a url")


def test_userinfo_does_not_disguise_host(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com")
    # http://允许域@内网地址/ 的真实主机是内网地址,不命中
    with pytest.raises(TargetNotAllowedError):
        check_target("http://api.example.com@127.0.0.1:6379/x")


def test_bad_allowlist_entry_fails_closed(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com, !!!")
    with pytest.raises(TargetNotAllowedError, match="无法解析为主机名"):
        check_target("https://api.example.com/x")


def test_ipv6_bracketed_host(monkeypatch):
    monkeypatch.setenv(ENV_VAR, "[::1]:8000")
    check_target("http://[::1]:8000/users")
    with pytest.raises(TargetNotAllowedError):
        check_target("http://[::1]:8001/users")


# ---------------------------------------------------------------------------
# 规则对象直接断言 (ensure_allowed, 不经环境变量)


def _rules(raw: str):
    parsed = parse_allowlist(raw)
    assert parsed is not None
    return parsed


def test_ensure_allowed_none_rules_always_passes():
    ensure_allowed("http://anything.example", None)


def test_rule_object_hierarchy():
    with pytest.raises(NotWhitelistedError):
        ensure_allowed("https://api.example.com/x", _rules("api.example.org"))


# ---------------------------------------------------------------------------
# 工具层:load_spec / run_tests 的白名单拦截


async def test_load_spec_rejects_disallowed_base_url(server, session, monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com")
    with pytest.raises(ToolError, match="被测服务地址被拒绝"):
        await call(
            server, "load_spec", source="examples/openapi.json", base_url="http://169.254.169.254"
        )
    assert session.endpoints == []  # 拒绝发生在加载之前,不残留半初始化状态


async def test_load_spec_rejects_disallowed_spec_url(server, session, monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com")
    with pytest.raises(ToolError, match="白名单"):
        await call(server, "load_spec", source="http://192.168.1.10/openapi.json")


async def test_load_spec_allows_whitelisted_base_url(server, session, monkeypatch):
    monkeypatch.setenv(ENV_VAR, "api.example.com")
    text = await call(
        server, "load_spec", source="examples/openapi.json", base_url="https://api.example.com"
    )
    assert "6 个接口" in text


async def test_run_tests_rechecks_allowlist(server, session, monkeypatch):
    # base_url 在白名单外 (load_spec 时未设白名单),执行阶段收紧后拒绝
    from mcp_test_server.openapi import load_spec as load_spec_raw

    session.endpoints = load_spec_raw("examples/openapi.json")
    session.base_url = "http://10.0.0.5:9000"
    session.transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    monkeypatch.setenv(ENV_VAR, "api.example.com")
    with pytest.raises(ToolError, match="被测服务地址被拒绝"):
        await call(server, "run_tests")


async def test_run_tests_passes_when_whitelisted(server, session, monkeypatch):
    from mcp_test_server.openapi import load_spec as load_spec_raw

    session.endpoints = load_spec_raw("examples/openapi.json")
    session.base_url = "http://mock.test"
    session.transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    monkeypatch.setenv(ENV_VAR, "mock.test")
    text = await call(server, "run_tests")
    assert "用例" in text
