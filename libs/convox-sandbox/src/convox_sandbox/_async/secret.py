"""Secrets: values sandboxes use through the egress proxy without ever holding them."""

from __future__ import annotations

import builtins
import uuid
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import TypeAdapter

from convox_sandbox._models import SecretInfo

if TYPE_CHECKING:
    from convox_sandbox._async._http import AsyncHttp

_secrets = TypeAdapter(builtins.list[SecretInfo])


class AsyncSecretService:
    """Store secrets for sandboxes. Reach it as ``client.secrets``.

    A sandbox created with ``secrets=["OPENAI_API_KEY"]`` sees a placeholder in ``$OPENAI_API_KEY``.
    When it calls one of the secret's ``hosts`` over HTTPS, the console's egress proxy replaces the
    placeholder with the value in the request headers. The value never enters the sandbox.

    Example:
        >>> await cx.secrets.create("OPENAI_API_KEY", os.environ["OPENAI_API_KEY"], hosts=["api.openai.com"])
        >>> sandbox = await cx.create(CreateSandboxFromSnapshotParams(secrets=["OPENAI_API_KEY"]))

    """

    def __init__(self, http: AsyncHttp) -> None:
        """Use the client's HTTP connection."""
        self._http = http

    @staticmethod
    def _path(name: str) -> str:
        return f"/apis/v1/secrets/{quote(name, safe='')}"

    async def create(self, name: str, value: str, hosts: builtins.list[str]) -> SecretInfo:
        """Store a secret that may only be sent to ``hosts`` (``api.openai.com``, ``*.example.com``)."""
        response = await self._http.request(
            "POST",
            "/apis/v1/secrets",
            json={"name": name, "value": value, "hosts": hosts},
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        return SecretInfo.model_validate(response.json())

    async def list(self) -> builtins.list[SecretInfo]:
        """List the organization's secrets, without values."""
        response = await self._http.request("GET", "/apis/v1/secrets", retry=True)
        return _secrets.validate_python(response.json()["items"])

    async def get(self, name: str) -> SecretInfo:
        """Fetch a secret's hosts and timestamps."""
        response = await self._http.request("GET", self._path(name), retry=True)
        return SecretInfo.model_validate(response.json())

    async def update(
        self, name: str, *, value: str | None = None, hosts: builtins.list[str] | None = None
    ) -> SecretInfo:
        """Rotate the value or change the hosts. Running sandboxes use the change within 30 seconds."""
        body: dict[str, Any] = {}
        if value is not None:
            body["value"] = value
        if hosts is not None:
            body["hosts"] = hosts
        response = await self._http.request("PUT", self._path(name), json=body, retry=True)
        return SecretInfo.model_validate(response.json())

    async def delete(self, name: str) -> None:
        """Delete a secret. Sandboxes that use it keep their placeholder, which then goes out unreplaced."""
        await self._http.request(
            "DELETE", self._path(name), headers={"Idempotency-Key": str(uuid.uuid4())}, retry=True
        )
