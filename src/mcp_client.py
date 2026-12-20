"""Streamable HTTP MCP client for the Sim Hours relay and world servers."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"
BACKOFF_SECONDS = (2.0, 4.0, 8.0)
RETRY_STATUSES = {502, 503, 504}
WORLD_READ_TIMEOUT_S = 60.0
DEFAULT_MAX_ATTEMPTS = 4
_WATCH_METHODS = {"initialize", "tools/list"}


class MCPError(RuntimeError):
    def __init__(self, message: str, code: Any = None):
        super().__init__(message)
        self.code = code


def _parse_sse(body: str) -> dict[str, Any] | None:
    """Return the last JSON-RPC object carried in an SSE body."""
    messages: list[dict[str, Any]] = []
    data_lines: list[str] = []

    def flush() -> None:
        if not data_lines:
            return
        raw = "\n".join(data_lines).strip()
        data_lines.clear()
        if not raw or raw == "[DONE]":
            return
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            logger.debug("skipping non-JSON SSE data")
            return
        if isinstance(parsed, dict):
            messages.append(parsed)

    for line in body.splitlines():
        if line == "":
            flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    flush()
    if not messages:
        return None
    for message in reversed(messages):
        if "result" in message or "error" in message:
            return message
    return messages[-1]


def sse_message_complete(body: str) -> bool:
    """True when the SSE text already contains one JSON-RPC result or error."""
    parsed = _parse_sse(body)
    return isinstance(parsed, dict) and ("result" in parsed or "error" in parsed)


class _BufferedResponse:
    def __init__(self, status_code: int, headers: httpx.Headers, text: str):
        self.status_code = status_code
        self.headers = headers
        self.text = text


async def _read_mcp_body(response: httpx.Response) -> str:
    """Read a JSON body fully. For SSE, stop at the first JSON-RPC result."""
    content_type = (response.headers.get("content-type") or "").lower()
    if "text/event-stream" not in content_type:
        raw = await response.aread()
        return raw.decode(response.encoding or "utf-8", errors="replace")
    chunks: list[str] = []
    async for piece in response.aiter_text():
        chunks.append(piece)
        text = "".join(chunks)
        if sse_message_complete(text):
            return text
    return "".join(chunks)


def unwrap_tool_result(result: Any) -> Any:
    """If content is a text part, parse it as JSON when it is valid JSON."""
    if not isinstance(result, dict):
        return result
    content = result.get("content")
    if isinstance(content, list):
        texts: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                texts.append(str(part.get("text", "")))
        if texts:
            joined = "\n".join(texts).strip()
            if joined:
                try:
                    return json.loads(joined)
                except json.JSONDecodeError:
                    return joined
    structured = result.get("structuredContent")
    if structured is not None:
        return structured
    return result


class AsyncMCPClient:
    def __init__(
        self,
        url: str,
        bearer_token: str | None = None,
        timeout: float = WORLD_READ_TIMEOUT_S,
        retry_transient: bool = True,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ):
        self.url = url
        self.bearer_token = bearer_token or None
        self.timeout = timeout
        self.retry_transient = retry_transient
        self.max_attempts = max(1, int(max_attempts))
        self.session_id: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._tools_lock = asyncio.Lock()
        self._id_lock = asyncio.Lock()
        self._next_id = 1
        self.shared_session = False
        self.delivery_mode = False
        self._tools_cache: list[dict[str, Any]] | None = None

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            # connect stays short. read/write use self.timeout so a long-poll
            # can outlast endpoint_inbox_next (at most 25s) without ReadTimeout.
            # pool is capped so a burst of deliveries fails fast instead of stalling.
            pool_timeout = min(float(self.timeout), 10.0)
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=15.0, pool=pool_timeout),
                follow_redirects=True,
                limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def reset_session(self) -> None:
        """Drop the MCP session and the HTTP connection so the next call handshakes again."""
        self.session_id = None
        self._initialized = False
        self._tools_cache = None
        await self.aclose()

    async def _post_once(self, payload: dict[str, Any]) -> _BufferedResponse:
        client = await self._http()
        async with client.stream(
            "POST", self.url, headers=self._headers(), json=payload
        ) as response:
            text = await _read_mcp_body(response)
            return _BufferedResponse(response.status_code, response.headers, text)

    def _attempt_budget(self, attempts: int | None) -> int:
        if attempts is None:
            return max(1, int(self.max_attempts or DEFAULT_MAX_ATTEMPTS))
        return max(1, int(attempts))

    async def _post(self, payload: dict[str, Any], attempts: int | None = None) -> _BufferedResponse:
        last_error: Exception | None = None
        attempts = self._attempt_budget(attempts)
        method = str(payload.get("method") or "request")
        watch = method in _WATCH_METHODS
        for attempt in range(attempts):
            started = time.perf_counter()
            try:
                response = await self._post_once(payload)
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000
                detail = str(exc) or repr(exc)
                logger.warning(
                    "MCP %s attempt %s/%s failed %s elapsed_ms=%.0f detail=%s",
                    method,
                    attempt + 1,
                    attempts,
                    type(exc).__name__,
                    elapsed_ms,
                    detail,
                )
                if not self.retry_transient:
                    raise
                last_error = exc
                if attempt + 1 >= attempts:
                    raise
                delay = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
                logger.warning(
                    "MCP %s retrying in %.1fs after %s",
                    method,
                    delay,
                    type(exc).__name__,
                )
                await asyncio.sleep(delay)
                continue
            elapsed_ms = (time.perf_counter() - started) * 1000
            if watch:
                logger.info(
                    "MCP %s attempt %s/%s status=%s content_type=%s elapsed_ms=%.0f",
                    method,
                    attempt + 1,
                    attempts,
                    response.status_code,
                    response.headers.get("content-type"),
                    elapsed_ms,
                )
            if response.status_code in RETRY_STATUSES and attempt + 1 < attempts:
                delay = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
                logger.warning(
                    "MCP %s HTTP %s, retrying in %.1fs",
                    method,
                    response.status_code,
                    delay,
                )
                await asyncio.sleep(delay)
                continue
            if response.status_code >= 400:
                detail = response.text[:500]
                raise MCPError(f"MCP HTTP {response.status_code}: {detail}", response.status_code)
            return response
        if last_error:
            raise last_error
        raise MCPError("MCP request failed")

    def _decode(self, response: httpx.Response) -> dict[str, Any] | None:
        session = response.headers.get("mcp-session-id")
        if session:
            self.session_id = session
        content_type = (response.headers.get("content-type") or "").lower()
        body = response.text
        if not body.strip():
            return None
        if "text/event-stream" in content_type:
            return _parse_sse(body)
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise MCPError(f"MCP response was not JSON: {body[:300]}") from exc
        if isinstance(parsed, dict):
            return parsed
        raise MCPError("MCP response JSON was not an object")

    async def _rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        attempts: int | None = None,
    ) -> Any:
        async with self._id_lock:
            request_id = self._next_id
            self._next_id += 1
        message: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            message["params"] = params
        response = await self._post(message, attempts=attempts)
        decoded = self._decode(response)
        if not decoded:
            raise MCPError(f"{method} returned an empty body")
        if decoded.get("error"):
            error = decoded["error"]
            if isinstance(error, dict):
                raise MCPError(str(error.get("message") or error), error.get("code"))
            raise MCPError(str(error))
        return decoded.get("result")

    async def _notify(self, method: str) -> None:
        response = await self._post({"jsonrpc": "2.0", "method": method})
        self._decode(response)

    async def ensure_initialized(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            result = await self._rpc(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {
                        "name": "verified-delivery-harness",
                        "version": "1.0.0",
                    },
                },
            )
            logger.info(
                "MCP initialized server=%s session=%s",
                (result or {}).get("serverInfo", {}).get("name") if isinstance(result, dict) else None,
                bool(self.session_id),
            )
            await self._notify("notifications/initialized")
            self._initialized = True

    async def list_tools(self) -> list[dict[str, Any]]:
        if self._tools_cache is not None:
            return list(self._tools_cache)
        async with self._tools_lock:
            if self._tools_cache is not None:
                return list(self._tools_cache)
            await self.ensure_initialized()
            result = await self._rpc("tools/list", {})
            data = unwrap_tool_result(result)
            if isinstance(data, dict):
                tools = data.get("tools", [])
                listed = [tool for tool in tools if isinstance(tool, dict)]
            elif isinstance(data, list):
                listed = [tool for tool in data if isinstance(tool, dict)]
            else:
                listed = []
            self._tools_cache = listed
            return list(listed)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        attempts: int | None = None,
    ) -> Any:
        await self.ensure_initialized()
        result = await self._rpc(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            attempts=attempts,
        )
        if isinstance(result, dict) and result.get("isError"):
            text = unwrap_tool_result(result)
            raise MCPError(f"Tool {name} failed: {text}")
        return unwrap_tool_result(result)
