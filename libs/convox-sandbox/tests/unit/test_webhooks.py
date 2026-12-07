from __future__ import annotations

import json
from typing import Any

import pytest
import respx
from convox_sandbox import AsyncConvox, Convox, ConvoxAPIError
from convox_sandbox.webhooks import WebhookSignatureError, sign, verify_signature

from .conftest import API, conform

HOOK = "5d9b6f0e-6a55-4a3e-9d55-2d1b8f0f6c11"
DELIVERY = "0f0e9b0a-1c2d-4e5f-8a9b-0c1d2e3f4a5b"


def webhook_json(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": HOOK,
        "url": "https://example.com/hook",
        "description": "",
        "events": ["sandbox.state.updated"],
        "enabled": True,
        "created_at": "2026-11-17T10:00:00Z",
        "updated_at": "2026-11-17T10:00:00Z",
    }
    data.update(over)
    return conform("Webhook", data)


def delivery_json(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": DELIVERY,
        "webhook_id": HOOK,
        "event_id": "e-1",
        "event_type": "webhook.test",
        "state": "delivered",
        "attempts": 1,
        "last_status": 200,
        "last_error": "",
        "next_attempt_at": None,
        "payload": {
            "id": "e-1",
            "type": "webhook.test",
            "organization_id": "org",
            "created_at": "2026-11-17T10:00:00Z",
            "data": {},
        },
        "created_at": "2026-11-17T10:00:00Z",
        "updated_at": "2026-11-17T10:00:00Z",
    }
    data.update(over)
    return conform("WebhookDelivery", data)


def test_webhook_crud(api: respx.MockRouter) -> None:
    cx = Convox(deploy_key="k", api_url=API)
    create = api.post("/apis/v1/webhooks").respond(201, json=webhook_json(secret="whsec_abc"))  # noqa: S106
    api.get("/apis/v1/webhooks").respond(200, json={"items": [webhook_json()]})
    api.get(f"/apis/v1/webhooks/{HOOK}").respond(200, json=webhook_json())
    patch = api.patch(f"/apis/v1/webhooks/{HOOK}").respond(200, json=webhook_json(enabled=False))
    delete = api.delete(f"/apis/v1/webhooks/{HOOK}").respond(200, json=webhook_json())

    hook = cx.webhooks.create("https://example.com/hook", events=["sandbox.state.updated"], description="ci")
    body = json.loads(create.calls.last.request.content)
    conform("WebhookRequest", body)
    assert body == {
        "url": "https://example.com/hook",
        "events": ["sandbox.state.updated"],
        "description": "ci",
    }
    assert hook.secret == "whsec_abc"  # noqa: S105
    assert [h.id for h in cx.webhooks.list()] == [HOOK]
    assert cx.webhooks.get(HOOK).secret is None
    assert cx.webhooks.update(HOOK, enabled=False, events=[]).enabled is False
    assert json.loads(patch.calls.last.request.content) == {"enabled": False, "events": []}
    cx.webhooks.delete(HOOK)
    assert delete.called


def test_webhook_create_is_sent_once(api: respx.MockRouter) -> None:
    cx = Convox(deploy_key="k", api_url=API)
    create = api.post("/apis/v1/webhooks").respond(502, text="bad gateway")
    with pytest.raises(ConvoxAPIError):
        cx.webhooks.create("https://example.com/hook")
    assert create.call_count == 1, (
        "the console never replays this response, so a retry could add a second webhook"
    )
    assert "Idempotency-Key" not in create.calls[0].request.headers


async def test_webhook_deliveries_async(api: respx.MockRouter) -> None:
    api.post(f"/apis/v1/webhooks/{HOOK}/test").respond(200, json=delivery_json())
    api.get(f"/apis/v1/webhooks/{HOOK}/deliveries").respond(
        200, json={"items": [delivery_json(state="pending", next_attempt_at="2026-11-17T10:01:00Z")]}
    )
    api.post(f"/apis/v1/webhooks/{HOOK}/deliveries/{DELIVERY}/retry").respond(
        200, json=delivery_json(attempts=2)
    )
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        assert (await cx.webhooks.test(HOOK)).last_status == 200
        pending = await cx.webhooks.deliveries(HOOK)
        assert pending[0].state == "pending"
        assert pending[0].next_attempt_at is not None
        assert (await cx.webhooks.retry(HOOK, DELIVERY)).attempts == 2


def test_verify_signature_matches_the_console() -> None:
    body = b'{"a":1}'
    header = "t=1700000000,v1=38877139021993b830af32feea6e18a8da83eb2f6e49ee50bd9e4cf4ca4d3789"
    assert sign(body, "whsec_test", 1700000000) == header
    assert verify_signature(body, header, "whsec_test", now=1700000100) == {"a": 1}
    assert verify_signature(body.decode(), header, "whsec_test", tolerance=0) == {"a": 1}


@pytest.mark.parametrize(
    ("header", "secret", "now", "match"),
    [
        ("", "whsec_test", 1700000000, "malformed"),
        ("v1=abc", "whsec_test", 1700000000, "malformed"),
        ("t=1700000000", "whsec_test", 1700000000, "malformed"),
        ("t=1700000000,v1=00", "whsec_test", 1700000000, "no signature"),
        (
            "t=1700000000,v1=38877139021993b830af32feea6e18a8da83eb2f6e49ee50bd9e4cf4ca4d3789",
            "whsec_x",
            1700000000,
            "no signature",
        ),
        (
            "t=1700000000,v1=38877139021993b830af32feea6e18a8da83eb2f6e49ee50bd9e4cf4ca4d3789",
            "whsec_test",
            1700001000,
            "tolerance",
        ),
    ],
)
def test_verify_signature_rejects(header: str, secret: str, now: int, match: str) -> None:
    with pytest.raises(WebhookSignatureError, match=match):
        verify_signature(b'{"a":1}', header, secret, now=now)


@pytest.mark.parametrize(
    "header",
    ["t=\uff11\uff17\uff10\uff100000000,v1=00", "t=1700000000,v1=\u00e9", "t=99999999999999999999,v1=00"],
)
def test_verify_signature_odd_input_is_a_signature_error(header: str) -> None:
    with pytest.raises(WebhookSignatureError):
        verify_signature(b"{}", header, "whsec_test", tolerance=0)


def test_verify_signature_refuses_empty_secret() -> None:
    with pytest.raises(WebhookSignatureError, match="empty secret"):
        verify_signature(b"{}", sign(b"{}", "", 1), "")
