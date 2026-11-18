from __future__ import annotations

import json

import pytest
import respx
from convox_sandbox import (
    Convox,
    ConvoxValidationError,
    CreateSandboxFromImageParams,
    CreateSandboxFromSnapshotParams,
)

from .conftest import API, conform, error_json, sandbox_json


def test_create_sends_network_limits(api: respx.MockRouter) -> None:
    create = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json(network_allow_list="8.8.8.0/24"))
    cx = Convox(deploy_key="k", api_url=API, target="m-1")

    sandbox = cx.create(
        CreateSandboxFromImageParams(image="python:3.12-slim-bookworm", network_allow_list="8.8.8.0/24")
    )

    body = json.loads(create.calls.last.request.content)
    assert body["network_allow_list"] == "8.8.8.0/24"
    assert "network_block_all" not in body
    conform("CreateSandboxRequest", body)
    assert sandbox.info.network_allow_list == "8.8.8.0/24"
    assert sandbox.info.network_block_all is False


def test_create_block_all(api: respx.MockRouter) -> None:
    create = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json(network_block_all=True))
    cx = Convox(deploy_key="k", api_url=API, target="m-1")

    sandbox = cx.create(CreateSandboxFromSnapshotParams(network_block_all=True))

    body = json.loads(create.calls.last.request.content)
    assert body["network_block_all"] is True
    conform("CreateSandboxRequest", body)
    assert sandbox.info.network_block_all is True
    assert sandbox.info.network_allow_list is None


def test_network_limits_unavailable_is_a_validation_error(api: respx.MockRouter) -> None:
    api.post("/apis/v1/sandboxes").respond(
        400, json=error_json("network_limits_unavailable", "not available yet")
    )
    cx = Convox(deploy_key="k", api_url=API, target="m-1")
    with pytest.raises(ConvoxValidationError) as exc:
        cx.create(CreateSandboxFromSnapshotParams(network_block_all=True))
    assert exc.value.code == "network_limits_unavailable"
