from __future__ import annotations

from datetime import datetime, timezone

import respx
from convox_sandbox import AsyncConvox, Convox

from .conftest import API, conform


def usage_json() -> dict[str, object]:
    totals = {"sandboxes": 2, "cpu_seconds": 7200, "memory_gib_seconds": 3600, "disk_gib_seconds": 10800}
    return conform(
        "Usage",
        {
            **totals,
            "from": "2026-11-01T00:00:00Z",
            "to": "2026-11-17T00:00:00Z",
            "by_target": [{**totals, "target": "m-1", "target_kind": "machine"}],
        },
    )


def test_get_usage_defaults(api: respx.MockRouter) -> None:
    route = api.get("/apis/v1/usage").respond(200, json=usage_json())
    usage = Convox(deploy_key="k", api_url=API).get_usage()
    assert route.calls.last.request.url.query == b""
    assert usage.cpu_seconds == 7200
    assert usage.from_ == datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert usage.by_target[0].target == "m-1"


async def test_get_usage_window_naive_is_utc(api: respx.MockRouter) -> None:
    route = api.get("/apis/v1/usage").respond(200, json=usage_json())
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        await cx.get_usage(datetime(2026, 11, 1), datetime(2026, 11, 2, tzinfo=timezone.utc))  # noqa: DTZ001
    params = route.calls.last.request.url.params
    assert params["from"] == "2026-11-01T00:00:00+00:00"
    assert params["to"] == "2026-11-02T00:00:00+00:00"
