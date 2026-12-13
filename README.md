# mcp-test-server

[![CI](https://github.com/SparkySunny/mcp-test-server/actions/workflows/ci.yml/badge.svg)](https://github.com/SparkySunny/mcp-test-server/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue)](https://pypi.org/project/mcp/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

基于 MCP (Model Context Protocol) 的 API 测试服务器:把一套完整的接口测试工具链
(OpenAPI 解析 → 用例生成 → 执行 → 报告) 交给 AI 客户端调用。装进 Claude Desktop、
Cursor 或任何支持 MCP 的客户端后,一句"帮我测一下这个接口"即可驱动全流程。

## 提供的工具

| 工具 | 作用 |
|------|------|
| `load_spec` | 加载 OpenAPI 3.x 文档 (本地文件或 URL),指定被测服务地址与默认请求头 |
| `list_endpoints` | 列出文档中的全部接口 (方法、路径、说明、鉴权要求) |
| `generate_tests` | 生成测试用例:规则引擎 (离线、确定性) 或 LLM (可选,失败自动回退) |
| `run_tests` | 执行用例,评估断言 (状态码 / JSONPath 字段 / 响应时间) |
| `get_report` | 获取完整 Markdown 测试报告 (含失败明细) |

## 用例生成策略

| 模式 | 说明 |
|------|------|
| **规则引擎** (默认) | 纯粹依据 OpenAPI 文档推导:正常调用、缺失必填、类型错误、边界越界、未鉴权五类用例;离线可用,输出可复现 |
| **LLM 生成** (可选) | 通过 OpenAI 兼容接口 (`/chat/completions`) 按业务语义设计用例;单个接口失败时自动回退规则引擎 |

## 快速开始

### 安装

```bash
git clone https://github.com/SparkySunny/mcp-test-server.git
cd mcp-test-server
uv sync --extra demo        # 或: pip install -e ".[demo]"
```

### 接入 Claude Desktop

编辑 `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`,
Windows: `%APPDATA%\Claude\`):

```json
{
  "mcpServers": {
    "test-server": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/mcp-test-server", "run", "mcp-test-server"]
    }
  }
}
```

> 已通过 `pip install -e .` 安装时,`command` 可直接写 `mcp-test-server`。
> 也可以用 `python -m mcp_test_server` 启动。

### 接入 Cursor

编辑 `~/.cursor/mcp.json`,格式与上例相同 (见 [examples/cursor_mcp.json](examples/cursor_mcp.json))。

### 试一试

```bash
python examples/demo_api.py        # 启动演示服务 http://127.0.0.1:8000
```

然后对 Claude 说:

> 帮我测试 http://127.0.0.1:8000,接口文档在 examples/openapi.json,
> 鉴权令牌是 demo-token-123456

Claude 会依次调用 `load_spec` → `list_endpoints` → `generate_tests` → `run_tests`
→ `get_report`,并告诉你结果:

```
✅ 用例 21 | 通过 21 | 失败 0 | 通过率 100.0% | 耗时 49ms
```

## LLM 生成 (可选)

配置环境变量后,`generate_tests` 可用 `use_llm=true` 让大模型按业务语义设计用例。
任何 OpenAI 兼容服务都可以:DeepSeek、Qwen (DashScope 兼容模式)、GLM、Kimi、
本地 vLLM / Ollama。

| 环境变量 | 说明 | 示例 |
|----------|------|------|
| `MCP_TEST_LLM_BASE_URL` | OpenAI 兼容服务地址 | `https://api.deepseek.com/v1` |
| `MCP_TEST_LLM_API_KEY` | API 密钥 | `sk-...` |
| `MCP_TEST_LLM_MODEL` | 模型名 | `deepseek-chat` |

在 Claude Desktop 的 `mcpServers.test-server` 中加入 `"env"` 字段即可传入:

```json
{
  "command": "uv",
  "args": ["--directory", "/absolute/path/to/mcp-test-server", "run", "mcp-test-server"],
  "env": {
    "MCP_TEST_LLM_BASE_URL": "https://api.deepseek.com/v1",
    "MCP_TEST_LLM_API_KEY": "sk-...",
    "MCP_TEST_LLM_MODEL": "deepseek-chat"
  }
}
```

## 工作原理

```
Claude / Cursor 等 AI 客户端
        │  MCP (stdio)
        ▼
┌─────────────────────────────────────────────┐
│               mcp-test-server               │
│                                             │
│  load_spec ──► OpenAPI 解析 ($ref 就地解析)  │
│  list_endpoints                             │
│  generate_tests ──► 规则引擎 / LLM 生成      │
│  run_tests ──► httpx 执行 + 断言评估        │
│  get_report ──► Markdown 渲染              │
└─────────────────────────────────────────────┘
        │  HTTP
        ▼
   被测 API 服务
```

- **解析**:支持 Apifox / Postman / Swagger / FastAPI 导出的 OpenAPI 3.x 文档,
  本地 `$ref` 就地解析,接口按文档顺序保留
- **断言**:状态码、JSONPath 字段存在性 / 等值、响应时间上限
- **鉴权**:通过 `load_spec` 的 `headers` 参数注入令牌;规则引擎会自动生成
  "未携带凭据"用例验证 401/403

## 兼容性

- MCP Python SDK `mcp>=2.3`,标准 stdio 传输
- Python 3.10+

## 开发

```bash
uv sync --extra dev --extra demo
ruff format --check . && ruff check .
pytest --cov
```

测试套件覆盖:OpenAPI 解析、规则生成、执行器断言、工具函数 (注入 MockTransport),
以及基于内存会话的真实 MCP 协议端到端链路。

## 许可证

[MIT](LICENSE)
