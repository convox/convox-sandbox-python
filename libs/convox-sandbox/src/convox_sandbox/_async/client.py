"""The sandbox client."""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import json
import time
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import TypeAdapter

from convox_sandbox._async._http import AsyncHttp
from convox_sandbox._async.sandbox import AsyncSandbox
from convox_sandbox._async.secret import AsyncSecretService
from convox_sandbox._async.snapshot import AsyncSnapshotService
from convox_sandbox._async.warm_pool import AsyncWarmPoolService
from convox_sandbox._async.webhook import AsyncWebhookService
from convox_sandbox._config import ConvoxConfig, resolve_config
from convox_sandbox._errors import (
    ConvoxAPIError,
    ConvoxConflictError,
    ConvoxNotFoundError,
    ConvoxTimeoutError,
)
from convox_sandbox._image import Image
from convox_sandbox._models import (
    CreateSandboxFromImageParams,
    CreateSandboxFromSnapshotParams,
    SandboxInfo,
    SandboxState,
    Target,
    Usage,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from types import TracebackType

    import httpx

_targets = TypeAdapter(builtins.list[Target])

POLL_MIN = 0.25
POLL_MAX = 2.0


class AsyncConvox:
    """Creates and manages sandboxes.

    No network call happens until the first method call. A missing deploy key raises
    :class:`ConvoxAuthError` immediately. Use one client per event loop.

    Attributes:
        snapshot: Create, list and delete snapshots.
        warm_pools: Keep sandboxes started so matching creates return at once.
        webhooks: Register signed HTTPS callbacks for sandbox and snapshot events.
        secrets: Store values sandboxes use through the egress proxy without holding them.

    Example:
        >>> async with AsyncConvox() as cx:
        ...     sandbox = await cx.create()
        ...     print((await sandbox.process.exec("echo hi")).result)
        ...     await sandbox.delete()

    """

    def __init__(
        self,
        config: ConvoxConfig | None = None,
        *,
        deploy_key: str | None = None,
        api_url: str | None = None,
        target: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Resolve configuration from arguments, ``config`` and the environment.

        Raises:
            ConvoxAuthError: No deploy key was found.

        """
        self._config = resolve_config(config, deploy_key=deploy_key, api_url=api_url, target=target)
        self._http = AsyncHttp(self._config, transport)
        self.snapshot = AsyncSnapshotService(self._http)
        self.warm_pools = AsyncWarmPoolService(self._http)
        self.webhooks = AsyncWebhookService(self._http)
        self.secrets = AsyncSecretService(self._http)

    def __repr__(self) -> str:
        """Show the API URL; the deploy key is never shown."""
        return f"AsyncConvox(api_url={self._config.api_url!r}, target={self._config.target!r})"

    async def create(
        self,
        params: CreateSandboxFromImageParams | CreateSandboxFromSnapshotParams | None = None,
        *,
        timeout: float = 60,
        on_snapshot_create_logs: Callable[[str], None] | None = None,
    ) -> AsyncSandbox:
        """Create a sandbox and wait until it is started.

        A retried request carries the same Idempotency-Key, so a network retry never creates a second sandbox.
        A create that still times out may have made the sandbox: ``get()`` it by name before creating again.

        An :class:`Image` is built the first time it is used on a target and cached as a snapshot named after
        its contents; later sandboxes from the same ``Image`` skip the build. ``timeout`` covers builds too.

        Args:
            params: Image, resources, labels, timers and more. Defaults create a Python sandbox.
            timeout: Seconds to wait for the sandbox to start; 0 waits without limit.
            on_snapshot_create_logs: Called with build output when an ``Image`` or snapshot builds.

        Raises:
            ConvoxTimeoutError: The sandbox did not start in time. It still exists.

        """
        params = params or CreateSandboxFromSnapshotParams()
        deadline = None if timeout == 0 else time.monotonic() + timeout
        image = getattr(params, "image", None)
        body: dict[str, Any] = params.model_dump(
            exclude_none=True, mode="json", exclude={"image"} if isinstance(image, Image) else None
        )
        if "target" not in body and self._config.target:
            body["target"] = self._config.target
        if isinstance(image, Image):
            body["snapshot"] = await self.snapshot.ensure_image(
                image, body.get("target"), on_snapshot_create_logs, deadline
            )
        response = await self._http.request(
            "POST",
            "/apis/v1/sandboxes",
            json=body,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        sandbox = AsyncSandbox(self, SandboxInfo.model_validate(response.json()), params.language or "python")
        if on_snapshot_create_logs is not None and sandbox.info.snapshot and not sandbox.image:
            remaining = 0 if deadline is None else max(0.001, deadline - time.monotonic())
            with contextlib.suppress(ConvoxConflictError, ConvoxTimeoutError):
                await self.snapshot.follow_logs(
                    sandbox.info.snapshot, on_snapshot_create_logs, target=sandbox.target, timeout=remaining
                )
        remaining = 0 if deadline is None else max(0.001, deadline - time.monotonic())
        await self._wait(sandbox, {SandboxState.STARTED}, remaining)
        return sandbox

    async def get(self, id_or_name: str) -> AsyncSandbox:
        """Fetch a sandbox by id or name."""
        response = await self._http.request(
            "GET", f"/apis/v1/sandboxes/{quote(id_or_name, safe='')}", retry=True
        )
        return AsyncSandbox(self, SandboxInfo.model_validate(response.json()))

    async def list(self, labels: dict[str, str] | None = None) -> AsyncIterator[AsyncSandbox]:
        """Iterate over the organization's sandboxes, fetching further pages as needed.

        Args:
            labels: Only sandboxes carrying every one of these labels.

        """
        cursor = ""
        while True:
            params: dict[str, str] = {}
            if labels:
                params["labels"] = json.dumps(labels)
            if cursor:
                params["cursor"] = cursor
            response = await self._http.request("GET", "/apis/v1/sandboxes", params=params, retry=True)
            page = response.json()
            for item in page.get("items", []):
                yield AsyncSandbox(self, SandboxInfo.model_validate(item))
            cursor = page.get("next_cursor") or ""
            if not cursor:
                return

    async def delete(self, sandbox: AsyncSandbox, timeout: float = 60) -> None:  # noqa: ARG002
        """Delete a sandbox, its pod and its archived workspace."""
        response = await self._http.request(
            "DELETE",
            f"/apis/v1/sandboxes/{quote(sandbox.id, safe='')}",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        sandbox._update(response.json())

    async def start(self, sandbox: AsyncSandbox, timeout: float = 60) -> None:
        """Start a stopped or archived sandbox and wait until it is started.

        Right after an archive the target may still be releasing the sandbox's volume. The server answers
        ``volume_busy`` and this call waits and retries; if it still raises, the sandbox kept its state.
        """
        response = await self._http.request(
            "POST",
            f"/apis/v1/sandboxes/{quote(sandbox.id, safe='')}/start",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        sandbox._update(response.json())
        await self._wait(sandbox, {SandboxState.STARTED}, timeout)

    async def stop(self, sandbox: AsyncSandbox, timeout: float = 60) -> None:
        """Stop a sandbox and wait until it is stopped. Packages installed outside $HOME do not survive."""
        response = await self._http.request(
            "POST",
            f"/apis/v1/sandboxes/{quote(sandbox.id, safe='')}/stop",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        sandbox._update(response.json())
        await self._wait(
            sandbox, {SandboxState.STOPPED, SandboxState.ARCHIVED, SandboxState.DESTROYED}, timeout
        )

    async def archive(self, sandbox: AsyncSandbox, timeout: float = 600) -> None:
        """Archive a stopped sandbox and wait until it is archived."""
        response = await self._http.request(
            "POST",
            f"/apis/v1/sandboxes/{quote(sandbox.id, safe='')}/archive",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        sandbox._update(response.json())
        if sandbox.state == SandboxState.STOPPED and not sandbox.volume:
            return
        await self._wait(sandbox, {SandboxState.ARCHIVED, SandboxState.DESTROYED}, timeout)

    async def list_targets(self) -> builtins.list[Target]:
        """List the racks sandboxes can run on."""
        response = await self._http.request("GET", "/apis/v1/targets", retry=True)
        return _targets.validate_python(response.json()["items"])

    async def get_usage(self, from_: datetime | None = None, to: datetime | None = None) -> Usage:
        """Sum the organization's recorded sandbox time between ``from_`` and ``to``.

        ``from_`` defaults to the start of the current UTC month and ``to`` to now. Times without a
        timezone are read as UTC.
        """
        params: dict[str, str] = {}
        if from_ is not None:
            params["from"] = _rfc3339(from_)
        if to is not None:
            params["to"] = _rfc3339(to)
        response = await self._http.request("GET", "/apis/v1/usage", params=params, retry=True)
        return Usage.model_validate(response.json())

    async def _wait(self, sandbox: AsyncSandbox, states: set[SandboxState], timeout: float) -> None:
        deadline = None if timeout == 0 else time.monotonic() + timeout
        delay = POLL_MIN
        while sandbox.state not in states:
            if sandbox.state == SandboxState.ERROR:
                raise ConvoxAPIError(
                    f"sandbox {sandbox.id} failed: {sandbox.error_reason or 'unknown error'}",
                    code="sandbox_error",
                )
            if sandbox.state == SandboxState.DESTROYED:
                raise ConvoxAPIError(f"sandbox {sandbox.id} was deleted", code="sandbox_destroyed")
            if deadline is not None and time.monotonic() >= deadline:
                raise ConvoxTimeoutError(
                    f"sandbox {sandbox.id} is still {sandbox.state.value} after {timeout}s (it still exists)"
                )
            await asyncio.sleep(delay)
            delay = min(POLL_MAX, delay * 2)
            try:
                await sandbox.refresh_data()
            except ConvoxNotFoundError:
                # The API reads a deleted sandbox as not found; an ephemeral one is deleted when it stops.
                if SandboxState.DESTROYED not in states:
                    raise
                sandbox._info = sandbox._info.model_copy(update={"state": SandboxState.DESTROYED})

    async def close(self) -> None:
        """Close pooled connections."""
        await self._http.aclose()

    async def __aenter__(self) -> AsyncConvox:
        """Use the client; connections close on exit."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close pooled connections."""
        await self.close()


def _rfc3339(t: datetime) -> str:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.isoformat()
