"""卖家精灵双通道客户端：REST API 与 MCP。

两个实现共享同一组方法签名，Port 只做选择与错误翻译，因此：
- Key 到位前可用 CSV 兜底实现（见 port.py）；
- 官方 API / MCP Server 就绪后切换通道，listing 模块与 UI 无需改动。
"""
from __future__ import annotations

import json
import time
from typing import Any

from ..contracts import CapabilityError


class SellerSpriteRestClient:
    """官方 REST API 通道。"""

    def __init__(self, base_url: str, api_key: str, timeout: int = 30) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key
        self.timeout = max(int(timeout or 30), 5)

    def _request(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """统一请求封装。

        说明：卖家精灵的具体接口路径与鉴权头格式以官方文档为准，
        这里保留一份最小实现，Key 与文档到位后只需改这一个方法。
        """
        import urllib.error
        import urllib.request

        if not self.api_key:
            raise CapabilityError("卖家精灵 API Key 未配置", kind="unconfigured")
        url = f"{self.base_url}{path}"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                # 官方通常在 header 传 token；具体名称按文档调整
                "Authorization": f"Bearer {self.api_key}",
                "secret-key": self.api_key,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            retryable = exc.code >= 500 or exc.code == 429
            raise CapabilityError(
                f"卖家精灵 API HTTP {exc.code}: {detail}",
                kind="upstream_error",
                retryable=retryable,
            ) from exc
        except urllib.error.URLError as exc:
            raise CapabilityError(
                f"卖家精灵 API 连接失败: {exc.reason}", kind="network_error", retryable=True
            ) from exc

        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise CapabilityError("卖家精灵返回非 JSON 内容", kind="protocol_error") from exc

        code = data.get("code")
        if code not in (None, 0, 200, "0", "200", "OK", "ok", True):
            raise CapabilityError(
                f"卖家精灵接口报错: {data.get('message') or data.get('msg') or code}",
                kind="upstream_error",
            )
        return data

    # ---------- 契约方法（路径按官方文档调整） ----------
    def fetch_competitor(self, asin: str, marketplace: str = "US") -> dict[str, Any]:
        data = self._request("/v1/product/detail", {"asin": asin, "marketplace": marketplace})
        return {"asin": asin, "marketplace": marketplace, "raw": data.get("data") or data}

    def fetch_keywords(self, asin: str, marketplace: str = "US") -> list[dict[str, Any]]:
        data = self._request("/v1/product/keywords", {"asin": asin, "marketplace": marketplace})
        payload = data.get("data") or {}
        items = payload.get("keywords") if isinstance(payload, dict) else payload
        return list(items or [])

    def fetch_reverse_asin(self, image_url: str, marketplace: str = "US") -> list[dict[str, Any]]:
        data = self._request("/v1/product/image-search", {"imageUrl": image_url, "marketplace": marketplace})
        payload = data.get("data") or {}
        items = payload.get("items") if isinstance(payload, dict) else payload
        return list(items or [])

    def ping(self) -> tuple[bool, str, int]:
        started = time.time()
        try:
            self._request("/v1/ping", {})
        except CapabilityError as exc:
            return False, str(exc), int((time.time() - started) * 1000)
        return True, "API 通道连通", int((time.time() - started) * 1000)


class SellerSpriteMcpClient:
    """MCP 通道。

    stdio 传输需要常驻子进程（MCP 会话有状态），由 listing/worker 侧统一管理；
    能力层只做「一次性调用」：每次调用建立会话、调用工具、关闭会话。
    对于高频场景建议后续升级为常驻连接池。
    """

    def __init__(self, mcp_config: dict[str, Any]) -> None:
        self.config = mcp_config or {}
        self.timeout = max(int(self.config.get("timeout_seconds") or 30), 5)

    def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        import asyncio

        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError as exc:  # pragma: no cover - 依赖已确认存在
            raise CapabilityError("未安装 mcp 依赖", kind="unconfigured") from exc

        transport = (self.config.get("transport") or "http").lower()
        command = self.config.get("command") or ""
        url = self.config.get("url") or ""

        if transport == "stdio":
            if not command:
                raise CapabilityError("MCP 未配置启动命令", kind="unconfigured")
            params = StdioServerParameters(
                command=command,
                args=list(self.config.get("args") or []),
                env=dict(self.config.get("env") or {}) or None,
            )

            async def _run_stdio():
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        return await session.call_tool(tool_name, arguments)

            return asyncio.run(_run_stdio())

        if not url:
            raise CapabilityError("MCP 未配置服务地址", kind="unconfigured")
        raise CapabilityError(
            "MCP HTTP 传输需要官方 Server 地址与鉴权方式，配置到位后启用",
            kind="unconfigured",
        )

    def fetch_competitor(self, asin: str, marketplace: str = "US") -> dict[str, Any]:
        result = self._call_tool("competitor_detail", {"asin": asin, "marketplace": marketplace})
        return {"asin": asin, "marketplace": marketplace, "raw": _mcp_payload(result)}

    def fetch_keywords(self, asin: str, marketplace: str = "US") -> list[dict[str, Any]]:
        result = self._call_tool("competitor_keywords", {"asin": asin, "marketplace": marketplace})
        payload = _mcp_payload(result)
        return list((payload or {}).get("keywords") or payload or [])

    def fetch_reverse_asin(self, image_url: str, marketplace: str = "US") -> list[dict[str, Any]]:
        result = self._call_tool("image_search", {"image_url": image_url, "marketplace": marketplace})
        payload = _mcp_payload(result)
        return list((payload or {}).get("items") or payload or [])

    def ping(self) -> tuple[bool, str, int]:
        started = time.time()
        try:
            tools = self._list_tools()
        except CapabilityError as exc:
            return False, str(exc), int((time.time() - started) * 1000)
        return True, f"MCP 连通，可用工具 {len(tools)} 个", int((time.time() - started) * 1000)

    def _list_tools(self) -> list[str]:
        import asyncio

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        transport = (self.config.get("transport") or "http").lower()
        if transport != "stdio" or not self.config.get("command"):
            raise CapabilityError("MCP 通道尚未配置", kind="unconfigured")
        params = StdioServerParameters(
            command=self.config["command"],
            args=list(self.config.get("args") or []),
            env=dict(self.config.get("env") or {}) or None,
        )

        async def _run():
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    return [tool.name for tool in listed.tools]

        return asyncio.run(_run())


def _mcp_payload(result: Any) -> Any:
    """把 MCP 调用结果转成普通 Python 结构。"""
    content = getattr(result, "content", None)
    if not content:
        return None
    texts: list[str] = []
    for item in content:
        text = getattr(item, "text", None)
        if text:
            texts.append(text)
    if not texts:
        return None
    joined = "\n".join(texts)
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return {"text": joined}
