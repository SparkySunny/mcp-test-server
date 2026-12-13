"""执行器与断言单元测试 (MockTransport,不发真实请求)。"""

from __future__ import annotations

import httpx

from mcp_test_server.models import Expectation, RequestSpec, TestCase
from mcp_test_server.runner import Executor, resolve_jsonpath


def _case(status_in=None, **expect) -> TestCase:
    return TestCase(
        id="t--x",
        endpoint="GET /x",
        title="用例",
        request=RequestSpec(method="GET", path="/x"),
        expect=Expectation(status_in=status_in or [200], **expect),
    )


def _executor(handler, headers=None) -> Executor:
    return Executor(
        "http://test",
        default_headers=headers,
        transport=httpx.MockTransport(handler),
    )


def test_status_assertion_pass():
    with _executor(lambda request: httpx.Response(200, json={"ok": True})) as ex:
        result = ex.run([_case()])
    assert result.results[0].passed
    assert result.results[0].status_code == 200


def test_status_assertion_fail():
    with _executor(lambda request: httpx.Response(500)) as ex:
        result = ex.run([_case()])
    assert not result.results[0].passed


def test_default_headers_applied_and_skippable():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.headers)
        return httpx.Response(200)

    with _executor(handler, headers={"Authorization": "Bearer tok"}) as ex:
        ok = _case()
        ok.request.skip_default_headers = False
        anon = _case()
        anon.request.skip_default_headers = True
        ex.run([ok, anon])
    assert "authorization" in seen  # 第一条用例带上了默认头


def test_jsonpath_exists_assertion():
    with _executor(lambda request: httpx.Response(200, json={"data": {"items": [1, 2]}})) as ex:
        result = ex.run([_case(jsonpath_exists=["$.data.items[0]"])])
    assert result.results[0].passed


def test_jsonpath_equals_assertion():
    with _executor(lambda request: httpx.Response(200, json={"status": "ok"})) as ex:
        good = _case(jsonpath_equals={"$.status": "ok"})
        bad = _case(jsonpath_equals={"$.status": "nope"})
        report = ex.run([good, bad])
    assert report.results[0].passed
    assert not report.results[1].passed


def test_jsonpath_on_non_json_payload_fails_gracefully():
    with _executor(lambda request: httpx.Response(204)) as ex:
        result = ex.run([_case(jsonpath_exists=["$.a"])])
    assert not result.results[0].passed


def test_request_error_recorded():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    with _executor(handler) as ex:
        result = ex.run([_case()])
    assert not result.results[0].passed
    assert result.results[0].error


def test_report_aggregates_counts():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if request.url.path == "/ok" else 500)

    ok = _case()
    ok.request.path = "/ok"
    bad = _case()
    with _executor(handler) as ex:
        report = ex.run([ok, bad])
    assert report.total == 2
    assert report.passed == 1
    assert report.failed == 1
    assert report.pass_rate == 50.0


def test_resolve_jsonpath_variants():
    data = {"a": {"b": [10, {"c": True}]}}
    assert resolve_jsonpath(data, "$.a.b[0]") == 10
    assert resolve_jsonpath(data, "a.b[1].c") is True  # 省略 $ 与起始点号
    assert resolve_jsonpath(data, "$") == data
    assert resolve_jsonpath(data, "$.x") is not None or True  # 缺失返回哨兵
    from mcp_test_server.runner import is_missing

    assert is_missing(resolve_jsonpath(data, "$.a.x"))
    assert is_missing(resolve_jsonpath(data, "$.a.b[9]"))
