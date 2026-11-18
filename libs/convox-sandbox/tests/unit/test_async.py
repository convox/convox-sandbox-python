from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import respx
from convox_sandbox import AsyncConvox, ConvoxServerError, FileDownloadRequest, SandboxState

from .conftest import API, SB, bulk_download_tar, error_json, ndjson, sandbox_json


async def test_async_quick_start(api: respx.MockRouter) -> None:
    api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json("creating"))
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json("creating")),
            httpx.Response(200, json=sandbox_json()),
        ]
    )
    api.post(f"{SB}/toolbox/process/execute").respond(
        200, content=ndjson({"type": "output", "data": "hi\n"}, {"type": "exit", "exit_code": 0})
    )
    deleted = api.delete(SB).respond(200, json=sandbox_json("destroyed"))

    async with AsyncConvox(deploy_key="k", api_url=API) as cx, await cx.create() as sandbox:
        assert sandbox.state is SandboxState.STARTED
        res = await sandbox.process.exec("echo hi")
        assert res.result == "hi\n"
    assert deleted.called


async def test_async_list_and_files(api: respx.MockRouter) -> None:
    api.get("/apis/v1/sandboxes").respond(200, json={"items": [sandbox_json()], "next_cursor": ""})
    api.post(f"{SB}/toolbox/files/bulk-download").respond(
        200, content=bulk_download_tar([{"path": "/a", "member": "a"}], {"a": b"A"})
    )
    up = api.put(f"{SB}/toolbox/files/upload").respond(200, json={"path": "/x", "size": 1})
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        sandboxes = [s async for s in cx.list()]
        assert len(sandboxes) == 1
        got = await sandboxes[0].fs.download_files([FileDownloadRequest(source="/a")])
        assert got[0].result == b"A"
        await sandboxes[0].fs.upload_file(b"x", "/x")
    assert up.calls.last.request.content == b"x"


async def test_async_exec_not_retried(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    route = api.post(f"{SB}/toolbox/process/execute").respond(503, json=error_json("internal_error", "busy"))
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        sandbox = await cx.get(SB.rsplit("/", 1)[-1])
        with pytest.raises(ConvoxServerError):
            await sandbox.process.exec("x")
    assert route.call_count == 1


async def test_async_concurrent_execs_share_one_client(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    route = api.post(f"{SB}/toolbox/process/execute").mock(
        side_effect=lambda req: httpx.Response(
            200,
            content=ndjson(
                {"type": "output", "data": json.loads(req.content)["command"]},
                {"type": "exit", "exit_code": 0},
            ),
        )
    )
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        sandbox = await cx.get(SB.rsplit("/", 1)[-1])
        results = await asyncio.gather(*(sandbox.process.exec(f"cmd{i}") for i in range(10)))
    assert sorted(r.result for r in results) == sorted(f"cmd{i}" for i in range(10))
    assert route.call_count == 10
