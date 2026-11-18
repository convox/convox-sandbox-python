from __future__ import annotations

import json
from typing import Any

import pytest
import respx
from convox_sandbox import AsyncConvox, Convox, CreateWarmPoolParams, Resources
from pydantic import ValidationError

from .conftest import API, conform

POOLS = "/apis/v1/warm-pools"
PID = "0b6f7c2e-5a1d-4f3e-8c9b-2d4e6f8a1c3e"


def pool_json(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": PID,
        "target": "m-1",
        "target_kind": "machine",
        "snapshot": "convox-python",
        "cpu": 1,
        "memory": 1,
        "disk": 3,
        "gpu": 0,
        "min": 2,
        "max": 2,
        "max_age_minutes": 1440,
        "warm": 1,
        "warming": 1,
    }
    data.update(over)
    return conform("WarmPool", data)


def test_warm_pool_crud(api: respx.MockRouter) -> None:
    cx = Convox(deploy_key="k", api_url=API, target="m-1")
    create = api.post(POOLS).respond(201, json=pool_json())
    pool = cx.warm_pools.create(
        CreateWarmPoolParams(snapshot="convox-python", min=2, resources=Resources(cpu=1))
    )
    assert (pool.warm, pool.warming) == (1, 1)
    body = json.loads(create.calls.last.request.content)
    assert body == {"snapshot": "convox-python", "min": 2, "resources": {"cpu": 1}, "target": "m-1"}
    conform("CreateWarmPoolRequest", body)
    assert create.calls.last.request.headers["idempotency-key"]

    api.get(POOLS).respond(200, json={"items": [pool_json()]})
    assert [p.id for p in cx.warm_pools.list()] == [PID]

    update = api.put(f"{POOLS}/{PID}").respond(200, json=pool_json(min=0, max=1))
    assert cx.warm_pools.update(PID, min=0, max=1).max == 1
    assert json.loads(update.calls.last.request.content) == {"min": 0, "max": 1}

    deleted = api.delete(f"{POOLS}/{PID}").respond(200, json=pool_json())
    cx.warm_pools.delete(PID)
    assert deleted.called


def test_warm_pool_params_validate() -> None:
    with pytest.raises(ValidationError):
        CreateWarmPoolParams(min=-1)
    with pytest.raises(ValidationError):
        CreateWarmPoolParams(min=1, max_age_minutes=5)


async def test_async_warm_pool_get(api: respx.MockRouter) -> None:
    api.get(f"{POOLS}/{PID}").respond(200, json=pool_json(last_error="the machine has no room"))
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        pool = await cx.warm_pools.get(PID)
    assert pool.last_error == "the machine has no room"
