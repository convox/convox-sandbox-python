"""Warm pools: sandboxes kept started so matching creates return at once."""

from __future__ import annotations

import builtins
import uuid
from typing import TYPE_CHECKING
from urllib.parse import quote

from pydantic import TypeAdapter

from convox_sandbox._models import CreateWarmPoolParams, WarmPoolInfo

if TYPE_CHECKING:
    from convox_sandbox._async._http import AsyncHttp

_pools = TypeAdapter(builtins.list[WarmPoolInfo])


class AsyncWarmPoolService:
    """Create, resize and delete warm pools. Reach it as ``client.warm_pools``.

    Example:
        >>> pool = await cx.warm_pools.create(CreateWarmPoolParams(snapshot="convox-python", min=2))
        >>> sandbox = await cx.create(CreateSandboxFromSnapshotParams(snapshot="convox-python"))

    """

    def __init__(self, http: AsyncHttp) -> None:
        """Use the client's HTTP connection."""
        self._http = http

    @staticmethod
    def _path(pool_id: str) -> str:
        return f"/apis/v1/warm-pools/{quote(pool_id, safe='')}"

    async def create(self, params: CreateWarmPoolParams) -> WarmPoolInfo:
        """Create a pool. It starts filling in the background."""
        body = params.model_dump(exclude_none=True, mode="json")
        if "target" not in body and self._http.config.target:
            body["target"] = self._http.config.target
        response = await self._http.request(
            "POST",
            "/apis/v1/warm-pools",
            json=body,
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        return WarmPoolInfo.model_validate(response.json())

    async def list(self) -> builtins.list[WarmPoolInfo]:
        """List the organization's pools."""
        response = await self._http.request("GET", "/apis/v1/warm-pools", retry=True)
        return _pools.validate_python(response.json()["items"])

    async def get(self, pool_id: str) -> WarmPoolInfo:
        """Fetch a pool, with its current warm and warming counts."""
        response = await self._http.request("GET", self._path(pool_id), retry=True)
        return WarmPoolInfo.model_validate(response.json())

    async def update(
        self,
        pool_id: str,
        *,
        min: int | None = None,  # noqa: A002
        max: int | None = None,  # noqa: A002
        max_age_minutes: int | None = None,
    ) -> WarmPoolInfo:
        """Resize a pool or change how long unclaimed sandboxes live."""
        body = {
            k: v
            for k, v in {"min": min, "max": max, "max_age_minutes": max_age_minutes}.items()
            if v is not None
        }
        response = await self._http.request("PUT", self._path(pool_id), json=body, retry=True)
        return WarmPoolInfo.model_validate(response.json())

    async def delete(self, pool_id: str) -> None:
        """Delete a pool and stop its unclaimed sandboxes."""
        await self._http.request(
            "DELETE", self._path(pool_id), headers={"Idempotency-Key": str(uuid.uuid4())}, retry=True
        )
