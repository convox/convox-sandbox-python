"""Retry policy: exponential backoff with full jitter, honouring Retry-After."""

from __future__ import annotations

import random

RETRY_STATUSES = frozenset({429, 502, 503, 504})
# A retryable status that carries one of the Console's error codes is retried only for these. Every other
# code is a request that failed for good, and some leave something behind that a second attempt would hit.
# No code at all means a proxy answered.
RETRY_CODES = frozenset({"", "rate_limited", "volume_busy", "agent_unavailable"})
# The first attempt is still running on the server. The same Idempotency-Key gets its result once it ends.
IN_PROGRESS_CODE = "idempotency_in_progress"


def in_progress_backoff(attempt: int) -> float:
    """Seconds to wait for a first attempt that is still running: 2, 4, 8, with no jitter to wait less."""
    return min(MAX_DELAY, 2.0**attempt)


BASE_DELAY = 0.5
MAX_DELAY = 8.0


def backoff(attempt: int, retry_after: float | None = None) -> float:
    """Seconds to wait before retry number ``attempt`` (1-based)."""
    if retry_after is not None and retry_after >= 0:
        return min(retry_after, 60.0)
    cap = min(MAX_DELAY, BASE_DELAY * (2 ** (attempt - 1)))
    return random.uniform(0, cap)  # noqa: S311 - jitter, not security


def parse_retry_after(value: str | None) -> float | None:
    """Parse a Retry-After header given in seconds."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None
