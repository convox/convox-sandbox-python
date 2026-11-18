"""Verify Convox webhook deliveries.

Every delivery carries ``X-Convox-Signature: t=<unix>,v1=<hex>``, where the hex is HMAC-SHA256 of
``"<t>.<raw body>"`` keyed with the webhook's secret. Verify against the raw request body, before parsing it.

Example:
    >>> from convox_sandbox.webhooks import verify_signature
    >>> event = verify_signature(request.body, request.headers["X-Convox-Signature"], secret)

"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from typing import Any

SIGNATURE_HEADER = "X-Convox-Signature"
DEFAULT_TOLERANCE = 300
_DIGITS = re.compile(r"[0-9]{1,12}")


class WebhookSignatureError(ValueError):
    """The delivery's signature is missing, malformed, wrong or too old."""


def sign(payload: bytes, secret: str, timestamp: int) -> str:
    """Return the signature header value for ``payload`` sent at ``timestamp``."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256)
    return f"t={timestamp},v1={mac.hexdigest()}"


def verify_signature(
    payload: bytes | str,
    header: str,
    secret: str,
    tolerance: int = DEFAULT_TOLERANCE,
    now: float | None = None,
) -> dict[str, Any]:
    """Check a delivery and return its event.

    Raises:
        WebhookSignatureError: The header is malformed, no ``v1`` signature matches, or the timestamp is more
            than ``tolerance`` seconds from now (pass ``tolerance=0`` to skip the age check).

    """
    if not secret:
        msg = "an empty secret cannot verify a delivery"
        raise WebhookSignatureError(msg)
    body = payload.encode() if isinstance(payload, str) else payload
    timestamp: int | None = None
    candidates: list[bytes] = []
    for part in (header or "").split(","):
        key, _, value = part.strip().partition("=")
        if key == "t" and _DIGITS.fullmatch(value):
            timestamp = int(value)
        elif key == "v1" and value:
            candidates.append(value.encode("utf-8", "replace"))
    if timestamp is None or not candidates:
        msg = "malformed signature header"
        raise WebhookSignatureError(msg)
    if tolerance > 0 and abs((time.time() if now is None else now) - timestamp) > tolerance:
        msg = "the signature timestamp is outside the tolerance"
        raise WebhookSignatureError(msg)
    expected = sign(body, secret, timestamp).partition(",v1=")[2].encode()
    if not any(hmac.compare_digest(expected, c) for c in candidates):
        msg = "no signature matches"
        raise WebhookSignatureError(msg)
    event: dict[str, Any] = json.loads(body)
    return event
