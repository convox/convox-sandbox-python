"""Snapshots: images built once per target, and saved sandbox files."""

from __future__ import annotations

import asyncio
import builtins
import time
import uuid
from typing import TYPE_CHECKING
from urllib.parse import quote

from pydantic import TypeAdapter

from convox_sandbox._errors import (
    ConvoxAPIError,
    ConvoxConflictError,
    ConvoxNotFoundError,
    ConvoxTimeoutError,
)
from convox_sandbox._image import Image
from convox_sandbox._models import CreateSnapshotParams, SnapshotInfo, SnapshotState

if TYPE_CHECKING:
    from collections.abc import Callable

    from convox_sandbox._async._http import AsyncHttp

_snapshots = TypeAdapter(builtins.list[SnapshotInfo])

POLL_MIN = 0.5
POLL_MAX = 5.0
LOG_WAIT = 24 * 3600


def _remaining(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    return max(0.0, deadline - time.monotonic())


class AsyncSnapshotService:
    """Create, list and delete snapshots. Reach it as ``client.snapshot``.

    Example:
        >>> image = Image.debian_slim("3.12").pip_install("numpy")
        >>> snap = await cx.snapshot.create(CreateSnapshotParams(name="numpy", image=image), on_logs=print)
        >>> sandbox = await cx.create(CreateSandboxFromSnapshotParams(snapshot="numpy"))

    """

    def __init__(self, http: AsyncHttp) -> None:
        """Use the client's HTTP connection."""
        self._http = http

    @staticmethod
    def _path(id_or_name: str, *parts: str) -> str:
        return "/".join([f"/apis/v1/snapshots/{quote(id_or_name, safe='')}", *parts])

    async def create(
        self,
        params: CreateSnapshotParams,
        *,
        on_logs: Callable[[str], None] | None = None,
        timeout: float = 0,
    ) -> SnapshotInfo:
        """Create a snapshot and wait until it is active.

        A registry image is registered at once. An :class:`Image` is uploaded and built on the target;
        ``on_logs`` receives the build output as it arrives.

        Args:
            params: The name, and a registry image or an ``Image``.
            on_logs: Called with chunks of build output.
            timeout: Seconds to wait for the build; 0 waits without limit.

        Raises:
            ConvoxConflictError: The name is taken.
            ConvoxAPIError: The build failed (``code="snapshot_failed"``).
            ConvoxTimeoutError: The build did not finish in time. It keeps building.

        """
        if not isinstance(params.image, Image):
            response = await self._http.request(
                "POST",
                "/apis/v1/snapshots",
                json={"name": params.name, "image": params.image},
                headers={"Idempotency-Key": str(uuid.uuid4())},
                retry=True,
            )
            return SnapshotInfo.model_validate(response.json())
        deadline = None if timeout == 0 else time.monotonic() + timeout
        await self._build(params.name, params.image, params.target or self._http.config.target)
        return await self._wait_active(params.name, on_logs, deadline)

    async def _build(self, name: str, image: Image, target: str | None) -> SnapshotInfo:
        query = {"name": name, "agent": "true"}
        if target:
            query["target"] = target
        response = await self._http.request(
            "POST",
            "/apis/v1/snapshots/build",
            params=query,
            content=image.context(),
            headers={"Content-Type": "application/gzip"},
        )
        return SnapshotInfo.model_validate(response.json())

    async def get(self, name: str) -> SnapshotInfo:
        """Fetch a snapshot by name or id."""
        response = await self._http.request("GET", self._path(name), retry=True)
        return SnapshotInfo.model_validate(response.json())

    async def list(self) -> builtins.list[SnapshotInfo]:
        """List the built-in snapshots and the organization's."""
        response = await self._http.request("GET", "/apis/v1/snapshots", retry=True)
        return _snapshots.validate_python(response.json()["items"])

    async def delete(self, snapshot: SnapshotInfo | str) -> None:
        """Delete a snapshot. Sandboxes already made from it keep running."""
        name = snapshot.id if isinstance(snapshot, SnapshotInfo) else snapshot
        await self._http.request(
            "DELETE", self._path(name), headers={"Idempotency-Key": str(uuid.uuid4())}, retry=True
        )

    async def ensure_image(
        self,
        image: Image,
        target: str | None,
        on_logs: Callable[[str], None] | None,
        deadline: float | None,
    ) -> str:
        """Return the cached snapshot name for an image, building it first if no snapshot has it yet."""
        name = image.snapshot_name()
        try:
            info = await self.get(name)
        except ConvoxNotFoundError:
            try:
                info = await self._build(name, image, target)
            except ConvoxConflictError as exc:
                if exc.code != "snapshot_name_taken":
                    raise
                info = await self.get(name)
        if info.state == SnapshotState.ERROR:
            reason = info.error_reason or "unknown error"
            msg = f"snapshot {name} failed to build: {reason}; delete it to retry"
            raise ConvoxAPIError(msg, code="snapshot_failed")
        if info.state != SnapshotState.ACTIVE:
            await self._wait_active(name, on_logs, deadline)
        return name

    async def follow_logs(
        self,
        name: str,
        on_logs: Callable[[str], None],
        *,
        target: str | None = None,
        timeout: float = 0,
    ) -> None:
        """Stream a snapshot's build output to ``on_logs`` until the build ends.

        Args:
            name: The snapshot name or id.
            on_logs: Called with chunks of build output.
            target: Whose build to follow. Defaults to the target the snapshot was first built on.
            timeout: Seconds to follow for; 0 follows until the build ends.

        """
        params = {"target": target} if target else None
        async with self._http.stream(
            "GET", self._path(name, "logs"), params=params, read_timeout=timeout or LOG_WAIT
        ) as response:
            async for chunk in response.aiter_text():
                if chunk:
                    on_logs(chunk)

    async def _wait_active(
        self, name: str, on_logs: Callable[[str], None] | None, deadline: float | None
    ) -> SnapshotInfo:
        if on_logs is not None:
            try:
                await self.follow_logs(name, on_logs, timeout=_remaining(deadline) or 0)
            except ConvoxConflictError:
                pass
            except ConvoxTimeoutError:
                if deadline is not None and time.monotonic() >= deadline:
                    raise
        delay = POLL_MIN
        while True:
            info = await self.get(name)
            if info.state == SnapshotState.ACTIVE:
                return info
            if info.state == SnapshotState.ERROR:
                msg = f"snapshot {name} failed: {info.error_reason or 'unknown error'}"
                raise ConvoxAPIError(msg, code="snapshot_failed")
            if deadline is not None and time.monotonic() >= deadline:
                msg = f"snapshot {name} is still {info.state.value}; it keeps building"
                raise ConvoxTimeoutError(msg)
            await asyncio.sleep(delay)
            delay = min(POLL_MAX, delay * 2)
