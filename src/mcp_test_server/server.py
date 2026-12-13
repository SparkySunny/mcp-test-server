"""MCP 服务器定义:向 AI 客户端暴露接口测试工具链。

五个工具构成一条完整工作流::

    load_spec → list_endpoints → generate_tests → run_tests → get_report

同步工具函数由 SDK 调度到工作线程执行,因此内部的阻塞 HTTP 调用
(httpx / LLM 接口) 不会阻塞事件循环。
"""

from __future__ import annotations

import logging

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_test_server.cases import generate_cases as rules_generate
from mcp_test_server.llm import (
    LLMConfig,
    LLMGenerationError,
    LLMGenerator,
    LLMNotConfiguredError,
)
from mcp_test_server.models import Endpoint, TestCase
from mcp_test_server.openapi import SpecError, load_spec
from mcp_test_server.report import render_markdown
from mcp_test_server.runner import Executor
from mcp_test_server.state import TestSession, get_session
from mcp_test_server.targets import TargetNotAllowedError, active_allowlist, check_target

logger = logging.getLogger(__name__)

_MAX_LISTED_ENDPOINTS = 50
_MAX_FAILURE_PREVIEW = 3


def create_server() -> MCPServer:
    """构建并返回配置好全部工具的 MCP 服务器实例。"""
    server = MCPServer(
        "mcp-test-server",
        instructions=(
            "接口测试工具链。典型流程:先 load_spec 加载 OpenAPI 文档并指定目标服务地址,"
            "需要鉴权时通过 headers 传入令牌;list_endpoints 查看接口;"
            "generate_tests 生成用例 (可选 use_llm);run_tests 执行;"
            "get_report 获取 Markdown 报告。"
        ),
    )

    @server.tool(
        name="load_spec",
        description=(
            "加载 OpenAPI 3.x 文档 (JSON/YAML,支持本地文件路径或 URL)。"
            "base_url 为被测服务地址 (例如 http://127.0.0.1:8000),"
            "headers 为附加到每个请求的默认请求头 (例如鉴权令牌)。"
        ),
    )
    def load_spec_tool(
        source: str, base_url: str = "", headers: dict[str, str] | None = None
    ) -> str:
        session = get_session()
        # 出站地址全部过白名单 (配置了 MCP_TEST_ALLOWED_TARGETS 时):
        # 文档 URL 与被测服务地址都是模型可控输入,先检后取,拒绝不发起请求
        try:
            allowlisted = active_allowlist() is not None
        except TargetNotAllowedError as exc:
            raise ToolError(f"白名单配置无法解析: {exc}") from exc
        if allowlisted and source.startswith(("http://", "https://")):
            try:
                check_target(source)
            except TargetNotAllowedError as exc:
                raise ToolError(f"文档地址被拒绝: {exc}") from exc
        if base_url:
            try:
                check_target(base_url)
            except TargetNotAllowedError as exc:
                raise ToolError(f"被测服务地址被拒绝: {exc}") from exc
        try:
            # 白名单生效时不跟随重定向,防止「白名单内地址 302 → 内网」绕过
            endpoints = load_spec(source, follow_redirects=not allowlisted)
        except SpecError as exc:
            raise ToolError(f"文档加载失败: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ToolError(f"文档下载失败: {exc}") from exc
        session.spec_source = source
        session.base_url = base_url or None
        session.default_headers = dict(headers or {})
        session.endpoints = endpoints
        session.cases.clear()
        session.report = None
        auth_count = sum(1 for e in endpoints if e.requires_auth)
        return (
            f"已加载 `{source}`:共 {len(endpoints)} 个接口,其中 {auth_count} 个需要鉴权。\n"
            f"下一步:list_endpoints 查看接口,或 generate_tests 生成用例。"
        )

    @server.tool(
        name="list_endpoints",
        description="列出已加载文档中的全部接口 (方法、路径、说明、鉴权要求)。",
    )
    def list_endpoints_tool() -> str:
        session = _require_session()
        if not session.endpoints:
            raise ToolError("尚未加载文档,请先调用 load_spec")
        lines: list[str] = [f"共 {len(session.endpoints)} 个接口:", ""]
        for endpoint in session.endpoints[:_MAX_LISTED_ENDPOINTS]:
            summary = endpoint.summary or "-"
            auth = " [需鉴权]" if endpoint.requires_auth else ""
            lines.append(f"- `{endpoint.key}` — {summary}{auth}")
        if len(session.endpoints) > _MAX_LISTED_ENDPOINTS:
            lines.append(f"- …其余 {len(session.endpoints) - _MAX_LISTED_ENDPOINTS} 个省略")
        return "\n".join(lines)

    @server.tool(
        name="generate_tests",
        description=(
            "生成测试用例。endpoint 留空则为全部接口生成,否则只针对一个接口"
            " (支持 `GET /users/1` 格式、纯路径或 operationId)。"
            "use_llm=true 时通过 OpenAI 兼容接口用 LLM 生成"
            " (需配置 MCP_TEST_LLM_* 环境变量),失败自动回退规则引擎。"
        ),
    )
    def generate_tests_tool(endpoint: str = "", use_llm: bool = False) -> str:
        session = _require_session()
        if not session.endpoints:
            raise ToolError("尚未加载文档,请先调用 load_spec")

        targets = _select_endpoints(session, endpoint)
        cases: list[TestCase] = []
        if use_llm:
            try:
                llm = LLMGenerator(LLMConfig.from_env())
            except LLMNotConfiguredError as exc:
                raise ToolError(str(exc)) from exc
            for target in targets:
                try:
                    cases.extend(llm.generate_for_endpoint(target))
                except LLMGenerationError as exc:  # 单接口失败回退规则
                    logger.warning("接口 %s 的 LLM 生成失败,回退规则: %s", target.key, exc)
                    cases.extend(rules_generate([target]))
        else:
            cases = rules_generate(targets)
        if not cases:
            raise ToolError("未能生成任何用例,请检查文档内容或 endpoint 参数")

        # 保留其他接口已有的用例,便于分批生成
        kept = [c for c in session.cases if c.endpoint not in {t.key for t in targets}]
        merged = kept + cases
        session.cases = merged
        session.generator = "llm" if any(c.source == "llm" for c in merged) else "rules"

        counts: dict[str, int] = {}
        for case in cases:
            counts[case.category] = counts.get(case.category, 0) + 1
        detail = ", ".join(f"{name} {count}" for name, count in sorted(counts.items()))
        return (
            f"已为 {len(targets)} 个接口生成 {len(cases)} 条用例 ({detail}) "
            f"[{session.generator}]。\n下一步:run_tests 执行。"
        )

    @server.tool(
        name="run_tests",
        description=(
            "执行已生成的用例并返回结果摘要。endpoint 留空执行全部,"
            "否则只执行对应接口的用例。尚未生成时会自动按规则引擎生成。"
        ),
    )
    def run_tests_tool(endpoint: str = "") -> str:
        session = _require_session()
        if not session.endpoints:
            raise ToolError("尚未加载文档,请先调用 load_spec")
        if not session.base_url:
            raise ToolError("未指定被测服务地址,请在 load_spec 时传入 base_url")
        try:  # 复查白名单:环境变量可能在加载后被收紧
            check_target(session.base_url)
        except TargetNotAllowedError as exc:
            raise ToolError(f"被测服务地址被拒绝: {exc}") from exc

        targets = _select_endpoints(session, endpoint)
        keys = {t.key for t in targets}
        cases = [case for case in session.cases if case.endpoint in keys]
        if not cases:
            cases = rules_generate(targets)
            session.cases = [c for c in session.cases if c.endpoint not in keys] + cases
            session.generator = "llm" if any(c.source == "llm" for c in session.cases) else "rules"

        with Executor(
            session.base_url,
            default_headers=session.default_headers,
            transport=session.transport,
        ) as executor:
            report = executor.run(cases)
        session.report = report

        summary = (
            f"✅ 用例 {report.total} | 通过 {report.passed} | 失败 {report.failed} "
            f"| 通过率 {report.pass_rate:.1f}% | 耗时 {report.duration_ms:.0f}ms"
        )
        failures = [r for r in report.results if not r.passed]
        if failures:
            preview = "\n".join(
                f"- ❌ {f.case_id}: HTTP {f.status_code if f.status_code is not None else '-'}"
                for f in failures[:_MAX_FAILURE_PREVIEW]
            )
            summary += f"\n失败预览:\n{preview}"
            if len(failures) > _MAX_FAILURE_PREVIEW:
                summary += f"\n…其余 {len(failures) - _MAX_FAILURE_PREVIEW} 条见 get_report"
        else:
            summary += "\n全部通过 🎉"
        return summary

    @server.tool(
        name="get_report",
        description="获取最近一次执行的完整 Markdown 测试报告 (含失败明细)。",
    )
    def get_report_tool() -> str:
        session = _require_session()
        if session.report is None:
            raise ToolError("尚未执行测试,请先调用 run_tests")
        return render_markdown(session.report)

    return server


def main() -> None:
    """标准输入输出传输启动 (Claude Desktop / Cursor 等客户端的默认方式)。"""
    create_server().run()


def _require_session() -> TestSession:
    return get_session()


def _select_endpoints(session: TestSession, endpoint: str) -> list[Endpoint]:
    """将 endpoint 过滤参数解析为目标接口列表。"""
    if not endpoint:
        return list(session.endpoints)
    found = session.find_endpoint(endpoint)
    if found is None:
        available = ", ".join(e.key for e in session.endpoints[:10])
        raise ToolError(f"未找到接口 {endpoint!r},可用接口: {available}")
    return [found]


if __name__ == "__main__":
    main()
