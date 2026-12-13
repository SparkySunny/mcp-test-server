"""出站目标白名单:可选的 SSRF 防护层。

工具参数中的文档 URL 与被测服务地址是模型可控输入,直接放行任意地址时,
恶意文档或提示注入即可驱使服务器对内网发起请求 (SSRF)。设置环境变量
``MCP_TEST_ALLOWED_TARGETS`` 后仅白名单内目标可访问,条目以逗号或空白分隔:

- ``api.example.com``              该主机,任意 scheme / 端口
- ``127.0.0.1:8000``               该主机 + 端口 (IPv6 需带方括号,如 ``[::1]:8000``)
- ``https://api.example.com``      指定 scheme 的该主机
- ``*.example.com``                该域任意子域 (不含裸域,裸域需单独列出)

未设置时不做限制 —— 面向本地开发;服务器被共享或暴露给不可信模型时务必配置。
白名单生效期间文档拉取不跟随重定向,防止「白名单内地址 302 → 内网」绕过。
"""

from __future__ import annotations

import os
import re

import httpx

ENV_VAR = "MCP_TEST_ALLOWED_TARGETS"
_DEFAULT_PORTS = {"http": 80, "https": 443}
_ENTRY_SPLIT = re.compile(r"[\s,]+")
_HOST_RE = re.compile(r"^[A-Za-z0-9.*-]+$")
_IPV6_RE = re.compile(r"^[A-Fa-f0-9:]+$")


class TargetNotAllowedError(ValueError):
    """目标地址不在白名单内,或白名单/目标本身无法解析。"""


class NotWhitelistedError(TargetNotAllowedError):
    """目标可解析、可访问,但未命中任何白名单规则。"""


class _Rule:
    """一条白名单规则:scheme 与端口缺省表示不限。"""

    __slots__ = ("scheme", "host", "port")

    def __init__(self, host: str, port: int | None = None, scheme: str | None = None) -> None:
        self.scheme = scheme
        self.host = host.lower()
        self.port = port

    def matches(self, scheme: str, host: str, port: int) -> bool:
        if self.scheme is not None and self.scheme != scheme:
            return False
        if self.port is not None and self.port != port:
            return False
        if self.host.startswith("*."):
            suffix = self.host[1:]  # ".example.com"
            return host.endswith(suffix) and len(host) > len(suffix)
        return host == self.host


def parse_allowlist(raw: str | None) -> list[_Rule] | None:
    """解析白名单原始串;空值返回 ``None`` 表示不限制。"""
    if raw is None or not raw.strip():
        return None
    return [_parse_entry(entry) for entry in _ENTRY_SPLIT.split(raw.strip())]


def _parse_entry(entry: str) -> _Rule:
    text = entry.strip()
    scheme: str | None = None
    if "://" in text:
        scheme, _, text = text.partition("://")
        scheme = scheme.lower()
        if scheme not in _DEFAULT_PORTS:
            raise TargetNotAllowedError(f"白名单条目 {entry!r} 的 scheme 须为 http/https")
    if text.startswith("["):  # IPv6 字面量: [::1] 或 [::1]:8000
        host, _, rest = text.partition("]")
        host = host[1:]
        port_text = rest[1:] if rest.startswith(":") else ""
        if not host or not _IPV6_RE.match(host):
            raise TargetNotAllowedError(f"白名单条目 {entry!r} 无法解析为 IPv6 地址")
    else:
        host, sep, port_text = text.partition(":")
        if sep and (not port_text or not port_text.isdigit()):
            raise TargetNotAllowedError(f"白名单条目 {entry!r} 端口须为数字")
        if not host or not _HOST_RE.match(host):
            raise TargetNotAllowedError(f"白名单条目 {entry!r} 无法解析为主机名")
    return _Rule(host, int(port_text) if port_text else None, scheme)


def ensure_allowed(url: str, rules: list[_Rule] | None) -> None:
    """目标 URL 必须命中规则之一,否则抛 :class:`TargetNotAllowedError`。"""
    if rules is None:
        return
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise TargetNotAllowedError(f"无法解析目标地址 {url!r}") from exc
    scheme = parsed.scheme
    host = (parsed.host or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        raise TargetNotAllowedError(f"目标 {url!r} 不是可访问的 http/https 地址")
    port = parsed.port or _DEFAULT_PORTS[scheme]
    for rule in rules:
        if rule.matches(scheme, host, port):
            return
    raise NotWhitelistedError(f"目标 {url!r} 不在白名单内")


def active_allowlist() -> list[_Rule] | None:
    """读取当前环境变量并解析;供调用方判断白名单是否生效。"""
    return parse_allowlist(os.environ.get(ENV_VAR))


def check_target(url: str) -> None:
    """按 ``MCP_TEST_ALLOWED_TARGETS`` 检查目标,不通过时抛出带白名单明细的异常。"""
    raw = os.environ.get(ENV_VAR)
    rules = parse_allowlist(raw)
    if rules is None:
        return
    try:
        ensure_allowed(url, rules)
    except NotWhitelistedError:
        raise TargetNotAllowedError(
            f"目标 {url!r} 不在 {ENV_VAR} 白名单内 (允许: {raw.strip()})"
        ) from None
