# Webhooks

Convox posts sandbox and snapshot events to HTTPS endpoints you register. Each organization can have 10.

```python
from convox_sandbox import Convox

cx = Convox()
hook = cx.webhooks.create("https://example.com/convox", events=["sandbox.state.updated"])
store_secret(hook.secret)  # returned only here
print(cx.webhooks.test(hook.id).state)  # "delivered" when the endpoint answered 2xx
```

Events: `sandbox.created`, `sandbox.state.updated`, `snapshot.created`, `snapshot.state.updated` and
`snapshot.removed`. No `events` means all of them. Every delivery is a JSON body:

```json
{"id": "…", "type": "sandbox.state.updated", "organization_id": "…", "created_at": "…",
 "data": {"id": "…", "name": "agent", "state": "stopped", "old_state": "stopping", "target": "…", "labels": {}}}
```

## Verifying a delivery

The `X-Convox-Signature` header is `t=<unix seconds>,v1=<hex>`, where the hex is HMAC-SHA256 of
`"<t>.<raw body>"` keyed with the webhook's secret. Check it against the raw body before parsing:

```python
from convox_sandbox.webhooks import WebhookSignatureError, verify_signature

try:
    event = verify_signature(request_body_bytes, request.headers["X-Convox-Signature"], secret)
except WebhookSignatureError:
    return 400
```

`verify_signature` rejects deliveries more than 5 minutes old (`tolerance=`). The TypeScript SDK has the same
`verifySignature`. Deliveries also carry `X-Convox-Event`, `X-Convox-Webhook-Id` and `X-Convox-Delivery-Id`; use the
event `id` to drop duplicates.

## Retries

Any 2xx is a success. Anything else, or no answer within 10 seconds, is retried after 30 s, 2 min, 10 min, 1 h, 6 h
and 24 h, then the delivery fails. Redirects are not followed, and URLs must be `https` on a public host.
`cx.webhooks.deliveries(id)` lists the latest 100 deliveries (kept 30 days) and `cx.webhooks.retry(id, delivery_id)`
sends one again now.
