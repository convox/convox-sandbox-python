from __future__ import annotations

import json
from typing import Any

import pytest
import respx
from convox_sandbox import AsyncConvox, ConvoxConfig
from convox_sandbox._cli import main

from .conftest import API, SB, SID, file_info_json, ndjson, sandbox_json

pytest.importorskip("mcp")

from convox_sandbox.mcp_server import create_server
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent


async def call(server: Any, tool: str, args: dict[str, Any]) -> Any:
    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(tool, args)
    assert not result.isError, result.content
    if result.structuredContent is not None:
        content = result.structuredContent
        return content.get("result", content)
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


@pytest.fixture
async def acx() -> AsyncConvox:
    return AsyncConvox(deploy_key="k", api_url=API, target="m-1")


async def test_lists_tools(acx: AsyncConvox) -> None:
    async with create_connected_server_and_client_session(
        create_server(client=acx, all_sandboxes=True)
    ) as session:
        names = {t.name for t in (await session.list_tools()).tools}
    assert {
        "create_sandbox",
        "execute_command",
        "code_run",
        "read_file",
        "write_file",
        "delete_sandbox",
    } <= names


async def test_create_exec_and_files(api: respx.MockRouter, acx: AsyncConvox) -> None:
    create = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json(labels={"agent": "mcp"}))
    api.get(SB).respond(200, json=sandbox_json())
    exec_route = api.post(f"{SB}/toolbox/process/execute").respond(
        200,
        content=ndjson({"type": "output", "data": "hi\n"}, {"type": "exit", "exit_code": 0}),
        headers={"Content-Type": "application/x-ndjson"},
    )
    upload = api.put(f"{SB}/toolbox/files/upload").respond(200, json={})
    api.get(f"{SB}/toolbox/files/download").respond(200, content=b"hello")
    api.get(f"{SB}/toolbox/files").respond(200, json=[file_info_json("/tmp/a.txt")])
    server = create_server(client=acx, all_sandboxes=True)

    created = await call(server, "create_sandbox", {"labels": {"agent": "mcp"}})
    assert created["id"] == SID
    assert json.loads(create.calls.last.request.content)["labels"] == {"agent": "mcp"}

    out = await call(server, "execute_command", {"sandbox_id": SID, "command": "echo hi"})
    assert out == {"exit_code": 0, "output": "hi\n", "timed_out": False}
    assert json.loads(exec_route.calls.last.request.content)["command"] == "echo hi"

    assert "wrote 5 bytes" in await call(
        server, "write_file", {"sandbox_id": SID, "path": "/tmp/a", "content": "hello"}
    )
    assert upload.calls.last.request.url.params["path"] == "/tmp/a"
    assert await call(server, "read_file", {"sandbox_id": SID, "path": "/tmp/a"}) == "hello"
    listed = await call(server, "list_files", {"sandbox_id": SID, "path": "/tmp"})
    assert listed[0]["name"] == "a.txt"


async def test_errors_reach_the_client(api: respx.MockRouter, acx: AsyncConvox) -> None:
    api.get(SB).respond(
        404, json={"error": {"code": "sandbox_not_found", "message": "nope", "request_id": "r"}}
    )
    async with create_connected_server_and_client_session(
        create_server(client=acx, all_sandboxes=True)
    ) as session:
        result = await session.call_tool("get_sandbox", {"sandbox_id": SID})
    assert result.isError
    assert "nope" in str(result.content)


def test_cli_requires_a_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main([])
    assert "mcp" in capsys.readouterr().err


async def test_lifecycle_tools(api: respx.MockRouter, acx: AsyncConvox) -> None:
    import httpx  # noqa: PLC0415

    api.get("/apis/v1/sandboxes").respond(200, json={"items": [sandbox_json()], "next_cursor": ""})
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json("stopped")),
            httpx.Response(200, json=sandbox_json("started")),
            httpx.Response(200, json=sandbox_json()),
            httpx.Response(200, json=sandbox_json("stopped")),
            httpx.Response(200, json=sandbox_json()),
        ]
    )
    api.post(f"{SB}/start").respond(202, json=sandbox_json("started"))
    api.post(f"{SB}/stop").respond(202, json=sandbox_json("stopped"))
    api.delete(SB).respond(200, json=sandbox_json("destroyed"))
    server = create_server(client=acx, all_sandboxes=True)

    listed = await call(server, "list_sandboxes", {})
    assert [s["id"] for s in listed] == [SID]
    assert (await call(server, "start_sandbox", {"sandbox_id": SID}))["state"] == "started"
    assert (await call(server, "stop_sandbox", {"sandbox_id": SID}))["state"] == "stopped"
    assert (await call(server, "delete_sandbox", {"sandbox_id": SID}))["state"] == "destroyed"


async def test_code_run_preview_and_image(api: respx.MockRouter, acx: AsyncConvox) -> None:
    create = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json())
    api.get(SB).respond(200, json=sandbox_json())
    run = api.post(f"{SB}/toolbox/process/code-run").respond(
        200,
        content=ndjson({"type": "output", "data": "2\n"}, {"type": "exit", "exit_code": 0}),
        headers={"Content-Type": "application/x-ndjson"},
    )
    api.get(f"{SB}/ports/3000/preview-url").respond(
        200, json={"sandbox_id": SID, "port": 3000, "url": "https://3000-x.preview.test", "token": "t"}
    )
    api.get(f"{SB}/toolbox/files/download").respond(200, content=b"x" * ((1 << 20) + 3))
    server = create_server(client=acx, all_sandboxes=True)

    await call(server, "create_sandbox", {"image": "python:3.12-slim-bookworm", "name": "img"})
    assert json.loads(create.calls.last.request.content)["image"] == "python:3.12-slim-bookworm"
    out = await call(server, "code_run", {"sandbox_id": SID, "code": "print(1+1)", "argv": ["a"]})
    assert out["output"] == "2\n"
    assert json.loads(run.calls.last.request.content)["argv"] == ["a"]
    link = await call(server, "get_preview_link", {"sandbox_id": SID, "port": 3000})
    assert link["url"] == "https://3000-x.preview.test"
    text = await call(server, "read_file", {"sandbox_id": SID, "path": "/big"})
    assert text.endswith(f"[truncated: the file is {(1 << 20) + 3} bytes]")


def test_cli_mcp_runs_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    import convox_sandbox.mcp_server as mod  # noqa: PLC0415

    ran: list[bool] = []
    monkeypatch.setattr(mod, "run", lambda: ran.append(True))
    assert main(["mcp"]) == 0
    assert ran == [True]


async def test_tools_only_touch_their_own_sandboxes(api: respx.MockRouter, acx: AsyncConvox) -> None:
    other = "0d1e2f3a-4b5c-4d6e-8f70-8192a3b4c5d6"
    api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json())
    api.get(SB).respond(200, json=sandbox_json())
    api.get(f"/apis/v1/sandboxes/{other}").respond(200, json=sandbox_json(id=other))
    api.get("/apis/v1/sandboxes").respond(
        200, json={"items": [sandbox_json(), sandbox_json(id=other)], "next_cursor": ""}
    )
    delete = api.delete(f"/apis/v1/sandboxes/{other}").respond(200, json=sandbox_json("destroyed", id=other))
    server = create_server(client=acx)
    async with create_connected_server_and_client_session(server) as session:
        refused = await session.call_tool("delete_sandbox", {"sandbox_id": other})
        assert refused.isError
        assert "not created by this MCP server" in str(refused.content)
        assert not delete.called
        await session.call_tool("create_sandbox", {})
        listed = await session.call_tool("list_sandboxes", {})
    ids = [s["id"] for s in listed.structuredContent["result"]]  # type: ignore[index]
    assert ids == [SID]


async def test_server_closes_the_client_it_made_and_no_other(
    api: respx.MockRouter, acx: AsyncConvox, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json())
    api.get(SB).respond(200, json=sandbox_json())
    closed: list[AsyncConvox] = []
    close = AsyncConvox.close

    async def record(self: AsyncConvox) -> None:
        closed.append(self)
        await close(self)

    monkeypatch.setattr(AsyncConvox, "close", record)

    await call(create_server(client=acx, all_sandboxes=True), "create_sandbox", {})
    assert closed == []

    config = ConvoxConfig(deploy_key="k", api_url=API, target="m-1")
    await call(create_server(config, all_sandboxes=True), "create_sandbox", {})
    assert len(closed) == 1
    assert closed[0] is not acx
