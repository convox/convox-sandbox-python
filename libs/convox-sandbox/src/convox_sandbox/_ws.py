"""Websocket connections, behind one small interface that the generated sync code can share.

unasync rewrites ``asyncio`` names, so the async and sync clients live here rather than in ``_async``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING

from websockets.asyncio.client import connect as async_connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.sync.client import connect as sync_connect

from convox_sandbox._errors import ConvoxAPIError, ConvoxConnectionError, ConvoxTimeoutError, error_for_status

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection as AsyncClientConnection
    from websockets.sync.client import ClientConnection

    from convox_sandbox._config import ResolvedConfig

MAX_FRAME = 4 << 20


def websocket_url(config: ResolvedConfig, path: str) -> str:
    """Turn an API path into a ws:// or wss:// URL."""
    base = config.api_url.rstrip("/")
    if base.startswith("https://"):
        base = "wss://" + base[len("https://") :]
    elif base.startswith("http://"):
        base = "ws://" + base[len("http://") :]
    return base + path


def _headers(config: ResolvedConfig) -> dict[str, str]:
    return {"X-Deploy-Token": config.deploy_key.get_secret_value()}


def _handshake_error(exc: InvalidStatus) -> ConvoxAPIError:
    response = exc.response
    code, message, request_id = "error", f"websocket handshake failed with {response.status_code}", None
    try:
        body = json.loads(response.body or b"")
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            code = str(err.get("code") or code)
            message = str(err.get("message") or message)
            request_id = err.get("request_id")
    except ValueError:
        pass
    return error_for_status(
        response.status_code, message, code, request_id or response.headers.get("X-Request-Id")
    )


class Closed(Exception):  # noqa: N818
    """The websocket closed."""


# websockets logs every handshake header at DEBUG, and one of them is the deploy key. This logger never
# reports DEBUG as enabled, whatever the application's logging is set to.
_handshake_log = logging.getLogger("convox_sandbox.websocket")
_handshake_log.setLevel(logging.INFO)


class AsyncWebSocket:
    """An open websocket. ``recv`` returns bytes for binary frames and str for text frames."""

    def __init__(self, conn: AsyncClientConnection) -> None:
        """Wrap a connection."""
        self._conn = conn

    @classmethod
    async def connect(cls, config: ResolvedConfig, path: str) -> AsyncWebSocket:
        """Open a websocket to an API path with the deploy key."""
        try:
            conn = await async_connect(
                websocket_url(config, path),
                additional_headers=_headers(config),
                user_agent_header=config.user_agent,
                open_timeout=config.request_timeout,
                max_size=MAX_FRAME,
                compression=None,
                logger=_handshake_log,
            )
        except InvalidStatus as exc:
            raise _handshake_error(exc) from exc
        except (OSError, WebSocketException, asyncio.TimeoutError) as exc:
            raise ConvoxConnectionError(f"could not open a websocket to {config.api_url}: {exc}") from exc
        return cls(conn)

    async def send(self, data: bytes) -> None:
        """Send a binary frame."""
        try:
            await self._conn.send(data)
        except ConnectionClosed as exc:
            raise Closed from exc

    async def recv(self, timeout: float | None = None) -> bytes | str:
        """Receive the next frame.

        Raises ConvoxTimeoutError after ``timeout`` seconds without one, and Closed once the connection ends.
        """
        try:
            return await asyncio.wait_for(self._conn.recv(), timeout)
        except asyncio.TimeoutError as exc:
            raise ConvoxTimeoutError(f"no terminal output within {timeout}s") from exc
        except ConnectionClosed as exc:
            raise Closed from exc

    async def close(self) -> None:
        """Close the websocket."""
        await self._conn.close()


class WebSocket:
    """An open websocket. ``recv`` returns bytes for binary frames and str for text frames."""

    def __init__(self, conn: ClientConnection) -> None:
        """Wrap a connection."""
        self._conn = conn

    @classmethod
    def connect(cls, config: ResolvedConfig, path: str) -> WebSocket:
        """Open a websocket to an API path with the deploy key."""
        try:
            conn = sync_connect(
                websocket_url(config, path),
                additional_headers=_headers(config),
                user_agent_header=config.user_agent,
                open_timeout=config.request_timeout,
                max_size=MAX_FRAME,
                compression=None,
                logger=_handshake_log,
            )
        except InvalidStatus as exc:
            raise _handshake_error(exc) from exc
        except (OSError, WebSocketException, TimeoutError) as exc:
            raise ConvoxConnectionError(f"could not open a websocket to {config.api_url}: {exc}") from exc
        return cls(conn)

    def send(self, data: bytes) -> None:
        """Send a binary frame."""
        try:
            self._conn.send(data)
        except ConnectionClosed as exc:
            raise Closed from exc

    def recv(self, timeout: float | None = None) -> bytes | str:
        """Receive the next frame.

        Raises ConvoxTimeoutError after ``timeout`` seconds without one, and Closed once the connection ends.
        """
        try:
            return self._conn.recv(timeout)
        except TimeoutError as exc:
            raise ConvoxTimeoutError(f"no terminal output within {timeout}s") from exc
        except ConnectionClosed as exc:
            raise Closed from exc

    def close(self) -> None:
        """Close the websocket."""
        self._conn.close()
