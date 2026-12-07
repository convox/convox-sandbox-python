"""The HTTP layer: one pooled client, typed errors, and safe retries."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import httpx

from convox_sandbox._errors import (
    ConvoxAPIError,
    ConvoxConnectionError,
    ConvoxTimeoutError,
    error_for_status,
)
from convox_sandbox._retry import (
    IN_PROGRESS_CODE,
    RETRY_CODES,
    RETRY_STATUSES,
    backoff,
    in_progress_backoff,
    parse_retry_after,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from convox_sandbox._config import ResolvedConfig

logger = logging.getLogger("convox_sandbox")

_TOKEN_IN_PATH = re.compile(r"/(ssh-access|signed-preview-url)/[^/?]+")


def _loggable(path: str) -> str:
    """Return the path with access tokens removed, for log lines."""
    return _TOKEN_IN_PATH.sub(r"/\1/[redacted]", path)


def _error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    return str(err.get("code") or "") if isinstance(err, dict) else ""


def _retry_delay(response: httpx.Response, attempt: int) -> float | None:
    """Seconds to wait before sending the request again, or None when it should not be sent again."""
    code = _error_code(response)
    if response.status_code == 409:  # noqa: PLR2004
        return in_progress_backoff(attempt) if code == IN_PROGRESS_CODE else None
    if response.status_code in RETRY_STATUSES and code in RETRY_CODES:
        return backoff(attempt, parse_retry_after(response.headers.get("Retry-After")))
    return None


def raise_for_error(response: httpx.Response) -> None:
    """Raise the typed error for a non-2xx response. The body must already be read."""
    if response.is_success:
        return
    code, message, request_id = "error", response.reason_phrase or "request failed", None
    try:
        body = response.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            code = str(err.get("code") or code)
            message = str(err.get("message") or message)
            request_id = err.get("request_id")
    except ValueError:
        if response.text:
            message = response.text.strip()[:500]
    request_id = request_id or response.headers.get("X-Request-Id")
    raise error_for_status(
        response.status_code,
        message,
        code,
        request_id,
        parse_retry_after(response.headers.get("Retry-After")),
    )


class AsyncHttp:
    """Sends requests to the sandbox API. Connections open lazily and are pooled."""

    def __init__(self, config: ResolvedConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """Prepare a client; no connection is made until the first request."""
        self._config = config
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def config(self) -> ResolvedConfig:
        """The resolved configuration."""
        return self._config

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._config.api_url,
                timeout=httpx.Timeout(self._config.request_timeout),
                headers={
                    "User-Agent": self._config.user_agent,
                    "X-Deploy-Token": self._config.deploy_key.get_secret_value(),
                    "Accept": "application/json",
                },
                transport=self._transport,
                follow_redirects=False,
            )
        return self._client

    async def aclose(self) -> None:
        """Close pooled connections."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,  # noqa: ANN401
        content: Any = None,  # noqa: ANN401
        headers: dict[str, str] | None = None,
        retry: bool = False,
    ) -> httpx.Response:
        """Send a request and return the read response, raising a typed error for non-2xx statuses.

        Only requests marked ``retry`` are retried: idempotent methods, and POSTs carrying an
        Idempotency-Key that the caller reuses across attempts.
        """
        attempts = (self._config.max_retries if retry else 0) + 1
        for attempt in range(1, attempts + 1):
            logger.debug("%s %s attempt=%d", method, _loggable(path), attempt)
            try:
                response = await self._get_client().request(
                    method, path, params=params, json=json, content=content, headers=headers
                )
                await response.aread()
            except httpx.TimeoutException as exc:
                if attempt < attempts:
                    await asyncio.sleep(backoff(attempt))
                    continue
                raise ConvoxTimeoutError(f"{method} {_loggable(path)} timed out") from exc
            except httpx.TransportError as exc:
                if attempt < attempts:
                    await asyncio.sleep(backoff(attempt))
                    continue
                raise ConvoxConnectionError(f"could not reach {self._config.api_url}: {exc}") from exc

            delay = _retry_delay(response, attempt)
            if delay is not None and attempt < attempts:
                await asyncio.sleep(delay)
                continue
            raise_for_error(response)
            return response
        raise ConvoxAPIError("retries exhausted")  # pragma: no cover - the loop always returns or raises

    @asynccontextmanager
    async def stream(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,  # noqa: ANN401
        content: Any = None,  # noqa: ANN401
        headers: dict[str, str] | None = None,
        read_timeout: float | None = None,
    ) -> AsyncIterator[httpx.Response]:
        """Send a request and yield the response for streaming. Never retried."""
        timeout = httpx.Timeout(
            self._config.request_timeout, read=read_timeout or self._config.request_timeout
        )
        request = self._get_client().build_request(
            method, path, params=params, json=json, content=content, headers=headers, timeout=timeout
        )
        try:
            response = await self._get_client().send(request, stream=True)
        except httpx.TimeoutException as exc:
            raise ConvoxTimeoutError(f"{method} {_loggable(path)} timed out") from exc
        except httpx.TransportError as exc:
            raise ConvoxConnectionError(f"could not reach {self._config.api_url}: {exc}") from exc
        try:
            if not response.is_success:
                await response.aread()
                raise_for_error(response)
            yield response
        except httpx.TimeoutException as exc:
            raise ConvoxTimeoutError(f"{method} {path} stopped responding") from exc
        except httpx.TransportError as exc:
            raise ConvoxConnectionError(f"connection lost during {method} {path}: {exc}") from exc
        finally:
            await response.aclose()
