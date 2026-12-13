"""可选的 LLM 用例生成:通过 OpenAI 兼容的 ``/chat/completions`` 接口。

任何实现该端点的服务都可以:OpenAI、DeepSeek、Qwen (DashScope 兼容模式)、
GLM、Kimi 或本地 vLLM / Ollama。配置通过环境变量提供:

- ``MCP_TEST_LLM_BASE_URL`` - 服务地址,例如 ``https://api.deepseek.com/v1``
- ``MCP_TEST_LLM_API_KEY``  - API 密钥
- ``MCP_TEST_LLM_MODEL``    - 模型名,例如 ``deepseek-chat``

未配置时 :class:`LLMGenerator` 构造即抛错,调用方应回退到规则引擎。
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import httpx

from mcp_test_server.models import Endpoint, TestCase

logger = logging.getLogger(__name__)


class LLMGenerationError(RuntimeError):
    """LLM 无法为接口生成可用用例时抛出。"""


class LLMNotConfiguredError(RuntimeError):
    """未配置 LLM 环境变量时抛出。"""


_SYSTEM_PROMPT = """\
你是资深的接口测试工程师,根据给定的 OpenAPI 接口信息设计测试用例。
只输出 JSON,结构为:
{"cases": [
  {"id": "短横线小写", "title": "中文标题",
   "category": "happy|missing_required|wrong_type|boundary|unauthorized",
   "request": {"method": "GET", "path": "/users/1", "query": {}, "headers": {}, "body": null},
   "expect": {"status_in": [200], "jsonpath_exists": [], "jsonpath_equals": {}, "max_ms": null}}
]}
要求:
- 只针对给定的这一个接口,生成 3~6 条用例;
- 必须包含 1 条正常路径 (category=happy);
- path 参数必须替换为具体值,不要保留花括号占位符;
- 未鉴权用例仅在该接口声明了鉴权 (requires_auth=true) 时生成;
- status_in 填写该用例预期的 HTTP 状态码列表;
- 正常用例的取值要符合参数的业务含义 (邮箱、日期、枚举等)。"""

_FENCE_PATTERN = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


class LLMConfig:
    """从环境变量读取的 LLM 连接配置。"""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60.0) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @classmethod
    def from_env(cls) -> LLMConfig:
        base_url = os.environ.get("MCP_TEST_LLM_BASE_URL", "").strip()
        api_key = os.environ.get("MCP_TEST_LLM_API_KEY", "").strip()
        model = os.environ.get("MCP_TEST_LLM_MODEL", "").strip()
        if not (base_url and api_key and model):
            raise LLMNotConfiguredError(
                "未配置 LLM 环境变量,请设置 MCP_TEST_LLM_BASE_URL / "
                "MCP_TEST_LLM_API_KEY / MCP_TEST_LLM_MODEL,或改用规则生成"
            )
        return cls(base_url, api_key, model)


class LLMGenerator:
    """每次调用为一个接口生成用例。"""

    def __init__(self, config: LLMConfig, client: httpx.Client | None = None) -> None:
        self._config = config
        self._client = client or httpx.Client(timeout=config.timeout)

    def generate_for_endpoint(self, endpoint: Endpoint) -> list[TestCase]:
        payload = {
            "model": self._config.model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(_endpoint_brief(endpoint), ensure_ascii=False),
                },
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        response = self._client.post(
            f"{self._config.base_url.rstrip('/')}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {self._config.api_key}"},
        )
        if response.status_code != 200:
            raise LLMGenerationError(
                f"LLM 接口返回 HTTP {response.status_code}: {response.text[:200]}"
            )
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMGenerationError(f"LLM 响应结构异常: {exc}") from exc
        return _parse_cases(content, endpoint)


def _endpoint_brief(endpoint: Endpoint) -> dict[str, Any]:
    """接口的紧凑 JSON 描述,作为上下文提供给 LLM。"""
    return {
        "method": endpoint.method,
        "path": endpoint.path,
        "summary": endpoint.summary,
        "requires_auth": endpoint.requires_auth,
        "params": [
            {
                "name": param.name,
                "in": param.location.value,
                "required": param.required,
                "schema": param.param_schema,
            }
            for param in endpoint.params
        ],
        "body_schema": endpoint.body_schema,
        "success_statuses": endpoint.success_statuses,
    }


def _parse_cases(content: str, endpoint: Endpoint) -> list[TestCase]:
    text = content.strip()
    fenced = _FENCE_PATTERN.search(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMGenerationError(f"LLM 输出不是合法 JSON: {exc}") from exc

    raw_cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(raw_cases, list):
        raise LLMGenerationError("LLM 输出缺少 cases 数组")

    cases: list[TestCase] = []
    for raw in raw_cases:
        if not isinstance(raw, dict):
            continue
        try:
            case = TestCase.model_validate({**raw, "endpoint": raw.get("endpoint") or endpoint.key})
        except Exception:  # noqa: BLE001 - 逐条容错,丢掉不合格的用例
            logger.debug("丢弃不合法的 LLM 用例: %r", raw)
            continue
        case.endpoint = endpoint.key
        case.source = "llm"
        case.request.method = case.request.method.upper()
        cases.append(case)
    if not cases:
        raise LLMGenerationError("LLM 未返回任何有效用例")
    return cases
