"""Webhooks: signed HTTPS callbacks for sandbox and snapshot events."""

from __future__ import annotations

import builtins
import uuid
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import TypeAdapter

from convox_sandbox._models import WebhookDelivery, WebhookEvent, WebhookInfo

if TYPE_CHECKING:
    from convox_sandbox._async._http import AsyncHttp

_webhooks = TypeAdapter(builtins.list[WebhookInfo])
_deliveries = TypeAdapter(builtins.list[WebhookDelivery])


class AsyncWebhookService:
    """Register endpoints for sandbox and snapshot events. Reach it as ``client.webhooks``.

    Example:
        >>> hook = await cx.webhooks.create("https://example.com/convox", events=["sandbox.state.updated"])
        >>> save_secret(hook.secret)

    """

    def __init__(self, http: AsyncHttp) -> None:
        """Use the client's HTTP connection."""
        self._http = http

    @staticmethod
    def _path(webhook_id: str) -> str:
        return f"/apis/v1/webhooks/{quote(webhook_id, safe='')}"

    async def create(
        self,
        url: str,
        events: builtins.list[WebhookEvent] | None = None,
        description: str | None = None,
    ) -> WebhookInfo:
        """Register ``url`` for ``events``, or every event. The ``secret`` is returned only here.

        The request is sent once. If it times out, the webhook may exist with a secret you never saw:
        ``list()`` and ``delete()`` the one for this ``url`` before creating again.
        """
        body: dict[str, Any] = {"url": url}
        if events is not None:
            body["events"] = events
        if description is not None:
            body["description"] = description
        response = await self._http.request("POST", "/apis/v1/webhooks", json=body)
        return WebhookInfo.model_validate(response.json())

    async def list(self) -> builtins.list[WebhookInfo]:
        """List the organization's webhooks."""
        response = await self._http.request("GET", "/apis/v1/webhooks", retry=True)
        return _webhooks.validate_python(response.json()["items"])

    async def get(self, webhook_id: str) -> WebhookInfo:
        """Fetch a webhook."""
        response = await self._http.request("GET", self._path(webhook_id), retry=True)
        return WebhookInfo.model_validate(response.json())

    async def update(
        self,
        webhook_id: str,
        *,
        url: str | None = None,
        events: builtins.list[WebhookEvent] | None = None,
        description: str | None = None,
        enabled: bool | None = None,
    ) -> WebhookInfo:
        """Change a webhook. Pass ``events=[]`` to receive every event."""
        body = {
            k: v
            for k, v in {"url": url, "events": events, "description": description, "enabled": enabled}.items()
            if v is not None
        }
        response = await self._http.request("PATCH", self._path(webhook_id), json=body, retry=True)
        return WebhookInfo.model_validate(response.json())

    async def delete(self, webhook_id: str) -> None:
        """Delete a webhook. Its pending deliveries are dropped."""
        await self._http.request(
            "DELETE", self._path(webhook_id), headers={"Idempotency-Key": str(uuid.uuid4())}, retry=True
        )

    async def test(self, webhook_id: str) -> WebhookDelivery:
        """Send a ``webhook.test`` event now and return how the endpoint answered."""
        response = await self._http.request("POST", f"{self._path(webhook_id)}/test")
        return WebhookDelivery.model_validate(response.json())

    async def deliveries(self, webhook_id: str) -> builtins.list[WebhookDelivery]:
        """List the webhook's latest 100 deliveries, newest first."""
        response = await self._http.request("GET", f"{self._path(webhook_id)}/deliveries", retry=True)
        return _deliveries.validate_python(response.json()["items"])

    async def retry(self, webhook_id: str, delivery_id: str) -> WebhookDelivery:
        """Send a delivery again now."""
        response = await self._http.request(
            "POST", f"{self._path(webhook_id)}/deliveries/{quote(delivery_id, safe='')}/retry"
        )
        return WebhookDelivery.model_validate(response.json())
