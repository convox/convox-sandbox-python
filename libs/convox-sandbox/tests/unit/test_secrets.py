from __future__ import annotations

import json

import respx
from convox_sandbox import AsyncConvox, Convox, CreateSandboxFromSnapshotParams

from .conftest import API, conform, sandbox_json


def secret_json(**over: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "OPENAI_API_KEY",
        "hosts": ["api.openai.com"],
        "created_at": "2026-11-17T10:00:00Z",
        "updated_at": "2026-11-17T10:00:00Z",
    }
    data.update(over)
    return conform("Secret", data)


def test_secret_crud(api: respx.MockRouter) -> None:
    cx = Convox(deploy_key="k", api_url=API)
    create = api.post("/apis/v1/secrets").respond(201, json=secret_json())
    api.get("/apis/v1/secrets").respond(200, json={"items": [secret_json()]})
    api.get("/apis/v1/secrets/OPENAI_API_KEY").respond(200, json=secret_json())
    put = api.put("/apis/v1/secrets/OPENAI_API_KEY").respond(200, json=secret_json(hosts=["*.openai.com"]))
    delete = api.delete("/apis/v1/secrets/OPENAI_API_KEY").respond(200, json=secret_json())

    info = cx.secrets.create("OPENAI_API_KEY", "sk-x", hosts=["api.openai.com"])
    body = json.loads(create.calls.last.request.content)
    conform("SecretRequest", body)
    assert body == {"name": "OPENAI_API_KEY", "value": "sk-x", "hosts": ["api.openai.com"]}
    assert info.hosts == ["api.openai.com"]
    assert [s.name for s in cx.secrets.list()] == ["OPENAI_API_KEY"]
    assert cx.secrets.get("OPENAI_API_KEY").name == "OPENAI_API_KEY"
    assert cx.secrets.update("OPENAI_API_KEY", hosts=["*.openai.com"]).hosts == ["*.openai.com"]
    assert json.loads(put.calls.last.request.content) == {"hosts": ["*.openai.com"]}
    cx.secrets.delete("OPENAI_API_KEY")
    assert delete.called


async def test_create_with_secrets_and_domains(api: respx.MockRouter) -> None:
    create = api.post("/apis/v1/sandboxes").respond(
        201, json=sandbox_json(secrets=["OPENAI_API_KEY"], domain_allow_list=["api.openai.com"])
    )
    async with AsyncConvox(deploy_key="k", api_url=API, target="m-1") as cx:
        sandbox = await cx.create(
            CreateSandboxFromSnapshotParams(secrets=["OPENAI_API_KEY"], domain_allow_list=["api.openai.com"])
        )
    body = json.loads(create.calls.last.request.content)
    conform("CreateSandboxRequest", body)
    assert body["secrets"] == ["OPENAI_API_KEY"]
    assert sandbox.info.domain_allow_list == ["api.openai.com"]
    assert sandbox.info.secrets == ["OPENAI_API_KEY"]


async def test_async_secret_crud(api: respx.MockRouter) -> None:
    api.post("/apis/v1/secrets").respond(201, json=secret_json())
    api.get("/apis/v1/secrets").respond(200, json={"items": [secret_json()]})
    api.get("/apis/v1/secrets/OPENAI_API_KEY").respond(200, json=secret_json())
    put = api.put("/apis/v1/secrets/OPENAI_API_KEY").respond(200, json=secret_json())
    delete = api.delete("/apis/v1/secrets/OPENAI_API_KEY").respond(200, json=secret_json())
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        assert (await cx.secrets.create("OPENAI_API_KEY", "v", ["api.openai.com"])).name == "OPENAI_API_KEY"
        assert len(await cx.secrets.list()) == 1
        assert (await cx.secrets.get("OPENAI_API_KEY")).hosts == ["api.openai.com"]
        await cx.secrets.update("OPENAI_API_KEY", value="rotated")
        assert json.loads(put.calls.last.request.content) == {"value": "rotated"}
        await cx.secrets.delete("OPENAI_API_KEY")
    assert delete.called
