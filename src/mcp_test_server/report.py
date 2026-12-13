"""Markdown 报告渲染 (对 AI 客户端展示友好)。"""

from __future__ import annotations

from mcp_test_server.models import TestReport

_TITLE_LIMIT = 40


def render_markdown(report: TestReport) -> str:
    """将测试报告渲染为 Markdown。"""
    lines: list[str] = [
        "# mcp-test-server 测试报告",
        "",
        f"- **目标服务**:`{report.target}`",
        f"- **用例来源**:{report.generator}",
        f"- **执行时间**:{report.started_at:%Y-%m-%d %H:%M:%S} UTC",
        f"- **结果**:共 {report.total} 条,通过 {report.passed} ✅,失败 {report.failed} ❌,"
        f"通过率 {report.pass_rate:.1f}%",
        f"- **总耗时**:{report.duration_ms:.0f} ms",
        "",
        "## 用例明细",
        "",
        "| # | 接口 | 用例 | 类别 | 结果 | HTTP | 耗时 |",
        "|--:|------|------|------|:----:|:----:|-----:|",
    ]
    for index, result in enumerate(report.results, 1):
        icon = "✅" if result.passed else "❌"
        title = (
            result.title
            if len(result.title) <= _TITLE_LIMIT
            else result.title[: _TITLE_LIMIT - 1] + "…"
        )
        status = str(result.status_code) if result.status_code is not None else "-"
        lines.append(
            f"| {index} | `{result.endpoint}` | {title} | {result.category} "
            f"| {icon} | {status} | {result.duration_ms:.0f}ms |"
        )

    failures = [result for result in report.results if not result.passed]
    if failures:
        lines += ["", "## 失败详情", ""]
        for result in failures:
            lines.append(f"### ❌ `{result.case_id}`")
            if result.error:
                lines.append(f"- 请求错误:{result.error}")
            for assertion in result.assertions:
                if not assertion.passed:
                    lines.append(f"- 断言 `{assertion.name}`:{assertion.detail}")
            lines.append("")

    return "\n".join(lines) + "\n"
