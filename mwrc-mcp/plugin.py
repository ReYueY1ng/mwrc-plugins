"""mwrc-mcp: expose the connected Mini World client as an MCP server.

Two tools are published over MCP: ``execute_lua`` runs Lua through the MWRC
WebSocket bridge and ``get_state`` reports whether a client is attached.

Everything this module touches of the core comes from ``mwrc.api``: the plugin
base class, ``client_connected``, ``send_remote_event``, ``subscribe``,
``unsubscribe``, ``host_loop`` and ``logger``. The request/response correlation
that used to live in a sibling ``request_manager.py`` stays in this file because
the loader imports ``plugin.py`` by path, and reaching a sibling module would
need a ``sys.path`` insert.
"""

from __future__ import annotations

import asyncio
import hmac
import os
import uuid
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth import AccessToken, TokenVerifier
from mwrc.api import (
    BasePlugin,
    client_connected,
    host_loop,
    logger,
    send_remote_event,
    subscribe,
    unsubscribe,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 11456
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
EXEC_TYPE = "mwrc_mcp_exec"
RESPONSE_TYPE = "mwrc_mcp_response"


def bind_host() -> str:
    return os.environ.get("MWRC_MCP_HOST", DEFAULT_HOST).strip() or DEFAULT_HOST


def bind_port() -> int:
    raw = os.environ.get("MWRC_MCP_PORT", "").strip()
    if not raw:
        return DEFAULT_PORT
    port = int(raw)
    if not 0 <= port <= 65535:
        raise ValueError(f"MWRC_MCP_PORT must be between 0 and 65535, got {port}")
    return port


def bind_token() -> str:
    return os.environ.get("MWRC_MCP_TOKEN", "").strip()


def is_loopback(host: str) -> bool:
    return host in LOOPBACK_HOSTS or host.startswith("127.")


class _StaticBearerVerifier(TokenVerifier):
    def __init__(self, expected: str) -> None:
        super().__init__()
        self._expected = expected

    async def verify_token(self, token: str) -> AccessToken | None:
        if hmac.compare_digest(token, self._expected):
            return AccessToken(token=token, client_id="mwrc-mcp", scopes=[])
        return None


class PendingRequests:
    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def on_response(self, data: dict[str, Any]) -> None:
        tag = data.get("tag")
        if tag is None:
            return
        future = self._pending.pop(tag, None)
        if future is None or future.done():
            return
        future.set_result(
            {
                "success": data.get("success", False),
                "result": data.get("result"),
                "error": data.get("error"),
            }
        )

    def clear(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.cancel()
        self._pending.clear()

    async def execute(self, code: str) -> dict[str, Any]:
        if not client_connected():
            return {"success": False, "result": None, "error": "No client connected"}

        tag = uuid.uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[tag] = future

        try:
            await send_remote_event(EXEC_TYPE, {"code": code, "tag": tag})
        except Exception as exc:
            self._pending.pop(tag, None)
            return {"success": False, "result": None, "error": f"Send failed: {exc}"}

        try:
            return await asyncio.wait_for(future, timeout=self.timeout)
        except TimeoutError:
            self._pending.pop(tag, None)
            return {
                "success": False,
                "result": None,
                "error": f"Request timed out after {self.timeout}s",
            }


class MwrcMcpPlugin(BasePlugin):
    name = "MwrcMcp"

    def __init__(self) -> None:
        super().__init__()
        self.pending = PendingRequests()
        self._task: asyncio.Task[None] | None = None
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        self._mcp: FastMCP | None = None

    def _build_server(self) -> FastMCP:
        token = bind_token()
        self.host = bind_host()
        self.port = bind_port()
        if not is_loopback(self.host) and not token:
            raise RuntimeError(
                f"refusing to bind MWRC MCP to non-loopback host {self.host!r} without a token; "
                "set MWRC_MCP_TOKEN (clients send 'Authorization: Bearer <token>')"
            )
        auth = _StaticBearerVerifier(token) if token else None
        mcp = FastMCP("mwrc-mcp", version="0.0.1", auth=auth)
        pending = self.pending

        @mcp.tool()
        async def execute_lua(code: str) -> str:
            """Execute Lua code on the connected Mini World client."""
            result = await pending.execute(code)
            if result.get("success"):
                return f"Result: {result.get('result', 'OK')}"
            return f"Error: {result.get('error', 'Unknown error')}"

        @mcp.tool()
        async def get_state() -> str:
            """Get the current MWRC server connection state."""
            if not client_connected():
                return "State: no client connected"
            config = self.context.config if self.context is not None else None
            if config is None:
                return "State: client connected"
            return f"State: client connected on {config.host}:{config.port}"

        return mcp

    async def tools(self) -> list[str]:
        if self._mcp is None:
            return []
        return [tool.name for tool in await self._mcp.list_tools()]

    def on_enable(self) -> None:
        self._mcp = self._build_server()
        subscribe(RESPONSE_TYPE, self.pending.on_response)
        self._task = host_loop().create_task(self._run_server())
        logger.info(
            f"{self.name} enabled - MCP server starting on {self.host}:{self.port}"
            + (" (bearer token required)" if bind_token() else "")
        )

    def on_disable(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        for handle in list(self.subs):
            unsubscribe(handle)
        self.pending.clear()
        self._mcp = None
        logger.info(f"{self.name} disabled - MCP server stopped")

    def on_unload(self) -> None:
        self.on_disable()

    async def _run_server(self) -> None:
        mcp = self._mcp
        if mcp is None:
            return
        try:
            await mcp.run_http_async(host=self.host, port=self.port)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.error(f"MCP server error: {exc}")
