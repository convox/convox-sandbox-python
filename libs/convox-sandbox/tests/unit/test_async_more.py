from __future__ import annotations

import io
import json
import tarfile

import httpx
import pytest
import respx
from convox_sandbox import (
    AsyncConvox,
    AsyncSandbox,
    CodeRunParams,
    ConvoxAPIError,
    ConvoxConnectionError,
    ConvoxNotFoundError,
    ConvoxTimeoutError,
    CreateSandboxFromSnapshotParams,
    FileUpload,
    SandboxState,
)

from .conftest import API, SB, SID, conform, error_json, file_info_json, ndjson, sandbox_json


@pytest.fixture
async def acx():  # type: ignore[no-untyped-def]
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        yield cx


async def started(api: respx.MockRouter, acx: AsyncConvox) -> AsyncSandbox:
    api.get(SB).respond(200, json=sandbox_json())
    return await acx.get(SID)


async def test_async_lifecycle_and_properties(api: respx.MockRouter, acx: AsyncConvox) -> None:
    sb = await started(api, acx)
    assert (sb.name, sb.target, sb.cpu, sb.memory, sb.disk, sb.labels) == ("agent", "m-1", 1, 1, 3, {})
    assert sb.image.endswith("python-3.12-0.1.0")
    assert sb.created_at.year == 2026
    assert sb.error_reason is None
    assert "agent" in repr(sb)
    assert sb.info.runtime_class == "gvisor"

    api.post(f"{SB}/stop").respond(202, json=sandbox_json("stopping"))
    api.get(SB).mock(side_effect=[httpx.Response(200, json=sandbox_json("stopped"))])
    await sb.stop()
    assert sb.state is SandboxState.STOPPED

    api.post(f"{SB}/start").respond(202, json=sandbox_json("creating"))
    api.get(SB).respond(200, json=sandbox_json())
    await sb.start()
    await sb.wait_for_sandbox_start()
    assert sb.state is SandboxState.STARTED

    api.put(f"{SB}/labels").respond(200, json=sandbox_json(labels={"k": "v"}))
    assert await sb.set_labels({"k": "v"}) == {"k": "v"}
    api.put(f"{SB}/autostop").respond(200, json=sandbox_json(auto_stop_interval=5))
    await sb.set_autostop_interval(5)
    assert sb.auto_stop_interval == 5
    api.put(f"{SB}/autodelete").respond(200, json=sandbox_json(auto_delete_interval=60))
    await sb.set_auto_delete_interval(60)
    assert sb.auto_delete_interval == 60

    api.delete(SB).respond(200, json=sandbox_json("destroyed"))
    await sb.delete()
    with pytest.raises(ConvoxAPIError, match="was deleted"):
        await sb.wait_for_sandbox_start()
    api.get(SB).respond(200, json=sandbox_json("stopped"))
    await sb.wait_for_sandbox_stop()

    api.get("/apis/v1/targets").respond(200, json={"items": []})
    assert await acx.list_targets() == []
    assert "api.test" in repr(acx)


async def test_async_create_wait_failures(api: respx.MockRouter, acx: AsyncConvox) -> None:
    api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json("creating"))
    api.get(SB).respond(200, json=sandbox_json("creating"))
    with pytest.raises(ConvoxTimeoutError):
        await acx.create(timeout=0.01)
    api.get(SB).respond(200, json=sandbox_json("error", error_reason="no capacity"))
    with pytest.raises(ConvoxAPIError, match="no capacity"):
        await acx.create(timeout=0)


async def test_async_process(api: respx.MockRouter, acx: AsyncConvox) -> None:
    sb = await started(api, acx)
    seen: list[str] = []
    ex = api.post(f"{SB}/toolbox/process/execute").respond(
        200,
        content=ndjson(
            {"type": "heartbeat"}, {"type": "output", "data": "o"}, {"type": "exit", "exit_code": 2}
        ),
    )
    res = await sb.process.exec("x", cwd="/w", env={"A": "1"}, timeout=0, on_output=seen.append)
    assert (res.exit_code, res.result, seen) == (2, "o", ["o"])
    assert json.loads(ex.calls.last.request.content) == {
        "command": "x",
        "cwd": "/w",
        "env": {"A": "1"},
        "timeout": 0,
    }

    cr = api.post(f"{SB}/toolbox/process/code-run").respond(
        200, content=ndjson({"type": "output", "data": "3"}, {"type": "exit", "exit_code": 0})
    )
    res = await sb.process.code_run("print(3)", params=CodeRunParams(argv=["a"], env={"E": "1"}))
    assert res.artifacts is not None
    assert res.artifacts.stdout == "3"
    assert json.loads(cr.calls.last.request.content)["timeout"] == 10

    api.post(f"{SB}/toolbox/process/execute").respond(
        200,
        content=ndjson(
            {"type": "error", "error": {"code": "exec_failed", "message": "gone", "request_id": "r"}}
        ),
    )
    with pytest.raises(ConvoxAPIError, match="gone"):
        await sb.process.exec("x")
    api.post(f"{SB}/toolbox/process/execute").respond(200, content=b"\n")
    with pytest.raises(ConvoxConnectionError):
        await sb.process.exec("x")


async def test_async_javascript_sandbox_runs_node(api: respx.MockRouter, acx: AsyncConvox) -> None:
    api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json())
    sb = await acx.create(CreateSandboxFromSnapshotParams(language="typescript"))
    cr = api.post(f"{SB}/toolbox/process/code-run").respond(
        200, content=ndjson({"type": "exit", "exit_code": 0})
    )
    await sb.process.code_run("console.log(1)")
    assert json.loads(cr.calls.last.request.content)["language"] == "javascript"


async def test_async_files(api: respx.MockRouter, acx: AsyncConvox, tmp_path) -> None:  # type: ignore[no-untyped-def]
    sb = await started(api, acx)
    up = api.post(f"{SB}/toolbox/files/bulk-upload").respond(200, json={"results": [{"path": "/a"}]})
    assert [r.path for r in await sb.fs.upload_files([FileUpload(source=b"1", destination="/a")])] == ["/a"]
    assert await sb.fs.upload_files([]) == []
    assert await sb.fs.download_files([]) == []
    with tarfile.open(fileobj=io.BytesIO(up.calls.last.request.content)) as tf:
        assert tf.getnames() == ["/a"]

    api.get(f"{SB}/toolbox/files/download").respond(200, content=b"data")
    assert await sb.fs.download_file("/a") == b"data"
    out = tmp_path / "f"
    assert await sb.fs.download_file("/a", out) is None
    assert out.read_bytes() == b"data"
    api.get(f"{SB}/toolbox/files/download").respond(404, json=error_json("file_not_found", "missing"))
    with pytest.raises(ConvoxNotFoundError):
        await sb.fs.download_file("/missing")

    api.get(f"{SB}/toolbox/files").respond(200, json=[file_info_json("/a")])
    assert (await sb.fs.list_files("/"))[0].name == "a"
    api.get(f"{SB}/toolbox/files/info").respond(200, json=file_info_json("/a"))
    assert (await sb.fs.get_file_info("/a")).size == 5
    api.get(f"{SB}/toolbox/files/find").respond(
        200, json=[conform("Match", {"file": "/a", "line": 1, "content": "x"})]
    )
    assert (await sb.fs.find_files("/", "x"))[0].file == "/a"
    api.get(f"{SB}/toolbox/files/search").respond(200, json={"files": ["/a"]})
    assert (await sb.fs.search_files("/", "*")).files == ["/a"]
    api.post(f"{SB}/toolbox/files/folder").respond(200, json={"path": "/d"})
    await sb.fs.create_folder("/d")
    api.delete(f"{SB}/toolbox/files").respond(200, json={"path": "/d"})
    await sb.fs.delete_file("/d")
    api.post(f"{SB}/toolbox/files/move").respond(200, json={"source": "/a", "destination": "/b"})
    await sb.fs.move_files("/a", "/b")
    api.post(f"{SB}/toolbox/files/permissions").respond(200, json={"path": "/b"})
    await sb.fs.set_file_permissions("/b", group="convox")
    api.post(f"{SB}/toolbox/files/replace").respond(200, json=[{"file": "/b", "success": True}])
    assert (await sb.fs.replace_in_files(["/b"], "a", "b"))[0].success


async def test_async_transport_errors(api: respx.MockRouter, acx: AsyncConvox) -> None:
    api.get("/apis/v1/sandboxes/x").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ConvoxConnectionError):
        await acx.get("x")
    api.get("/apis/v1/sandboxes/y").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ConvoxTimeoutError):
        await acx.get("y")
    sb = await started(api, acx)
    api.post(f"{SB}/toolbox/process/execute").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ConvoxConnectionError):
        await sb.process.exec("x")
    api.post(f"{SB}/toolbox/process/execute").mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(ConvoxTimeoutError):
        await sb.process.exec("x")


async def test_async_context_manager_ignores_gone(api: respx.MockRouter, acx: AsyncConvox) -> None:
    sb = await started(api, acx)
    api.delete(SB).respond(404, json=error_json("sandbox_not_found", "gone"))
    async with sb:
        pass
