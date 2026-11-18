from __future__ import annotations

import json

import respx
from convox_sandbox import Convox, CreateSandboxFromSnapshotParams

from .conftest import API, SB, SID, conform, sandbox_json


def test_get_metrics(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    metrics = conform(
        "SandboxMetrics",
        {
            "timestamp": "2026-11-17T10:00:00Z",
            "cpu_utilization": 12.5,
            "cpu_limit": 1,
            "memory_usage": 268435456,
            "memory_limit": 1073741824,
            "memory_utilization": 25,
            "disk_usage": 1024,
            "disk_limit": 3221225472,
            "disk_utilization": 0,
            "disk_approximate": False,
        },
    )
    api.get(f"{SB}/toolbox/metrics").respond(200, json=metrics)
    got = Convox(deploy_key="k", api_url=API).get(SID).get_metrics()
    assert got.cpu_utilization == 12.5
    assert got.memory_limit == 1 << 30


def test_create_with_otel_endpoint(api: respx.MockRouter) -> None:
    create = api.post("/apis/v1/sandboxes").respond(
        201, json=sandbox_json(otel_endpoint_override="https://otel.example.com")
    )
    sandbox = Convox(deploy_key="k", api_url=API, target="m-1").create(
        CreateSandboxFromSnapshotParams(otel_endpoint_override="https://otel.example.com")
    )
    body = json.loads(create.calls.last.request.content)
    conform("CreateSandboxRequest", body)
    assert body["otel_endpoint_override"] == "https://otel.example.com"
    assert sandbox.info.otel_endpoint_override == "https://otel.example.com"
