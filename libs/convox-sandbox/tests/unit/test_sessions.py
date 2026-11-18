from __future__ import annotations

import json

import pytest
import respx
from convox_sandbox import AsyncConvox, Convox, ConvoxValidationError, SessionExecuteRequest

from .conftest import API, SB, SID, conform, error_json, sandbox_json

SESS = f"{SB}/toolbox/process/session"


def session_json(commands: list[dict[str, object]] | None = None) -> dict[str, object]:
    return conform(
        "Session", {"session_id": "s1", "created_at": "2026-11-06T10:00:00Z", "commands": commands or []}
    )


@pytest.fixture
def sandbox(api: respx.MockRouter):  # type: ignore[no-untyped-def]
    api.get(SB).respond(200, json=sandbox_json())
    return Convox(deploy_key="k", api_url=API).get(SID)


def test_session_lifecycle(api: respx.MockRouter, sandbox) -> None:  # type: ignore[no-untyped-def]
    create = api.post(SESS).respond(201, json=session_json())
    sandbox.process.create_session("s1")
    assert json.loads(create.calls.last.request.content) == {"session_id": "s1"}

    api.get(SESS).respond(200, json=[session_json()])
    assert [s.session_id for s in sandbox.process.list_sessions()] == ["s1"]

    cmd = conform("SessionCommand", {"id": "c1", "command": "ls", "exit_code": None})
    api.get(f"{SESS}/s1").respond(200, json=session_json([cmd]))
    assert sandbox.process.get_session("s1").commands[0].exit_code is None

    deleted = api.delete(f"{SESS}/s1").respond(200, json={"session_id": "s1"})
    sandbox.process.delete_session("s1")
    assert deleted.called


def test_session_commands(api: respx.MockRouter, sandbox) -> None:  # type: ignore[no-untyped-def]
    run = api.post(f"{SESS}/s1/exec").respond(
        200, json=conform("SessionExecuteResponse", {"cmd_id": "c1", "exit_code": 0, "output": "hi\n"})
    )
    res = sandbox.process.execute_session_command("s1", SessionExecuteRequest(command="echo hi"), timeout=30)
    assert (res.cmd_id, res.exit_code, res.output) == ("c1", 0, "hi\n")
    body = json.loads(run.calls.last.request.content)
    assert body == {"command": "echo hi", "run_async": False, "timeout": 30}
    conform("SessionExecuteRequest", body)

    api.post(f"{SESS}/s1/exec").respond(200, json={"cmd_id": "c2"})
    started = sandbox.process.execute_session_command(
        "s1", SessionExecuteRequest(command="sleep 9", run_async=True)
    )
    assert (started.cmd_id, started.exit_code) == ("c2", None)

    api.get(f"{SESS}/s1/command/c2").respond(200, json={"id": "c2", "command": "sleep 9", "exit_code": None})
    assert sandbox.process.get_session_command("s1", "c2").exit_code is None

    api.get(f"{SESS}/s1/command/c2/logs").respond(200, text="partial")
    assert sandbox.process.get_session_command_logs("s1", "c2") == "partial"

    follow = api.get(f"{SESS}/s1/command/c2/logs").respond(200, text="a\nb\n")
    chunks: list[str] = []
    sandbox.process.follow_session_command_logs("s1", "c2", chunks.append)
    assert "".join(chunks) == "a\nb\n"
    assert follow.calls.last.request.url.params["follow"] == "true"

    inp = api.post(f"{SESS}/s1/command/c2/input").respond(200, json={"cmd_id": "c2"})
    sandbox.process.send_session_command_input("s1", "c2", "yes\n")
    assert json.loads(inp.calls.last.request.content) == {"data": "yes\n"}


def test_sessions_need_the_agent(api: respx.MockRouter, sandbox) -> None:  # type: ignore[no-untyped-def]
    api.post(SESS).respond(400, json=error_json("requires_sandbox_agent", "this needs the sandbox agent"))
    with pytest.raises(ConvoxValidationError) as exc:
        sandbox.process.create_session("s1")
    assert exc.value.code == "requires_sandbox_agent"


def test_session_create_is_not_retried(api: respx.MockRouter, sandbox) -> None:  # type: ignore[no-untyped-def]
    route = api.post(SESS).respond(503, json=error_json("internal_error", "busy"))
    with pytest.raises(Exception):  # noqa: B017
        sandbox.process.create_session("s1")
    assert route.call_count == 1


async def test_async_sessions(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.post(SESS).respond(201, json=session_json())
    api.post(f"{SESS}/s1/exec").respond(200, json={"cmd_id": "c1", "exit_code": 0, "output": "x"})
    api.get(f"{SESS}/s1/command/c1/logs").respond(200, text="x")
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        sb = await cx.get(SID)
        await sb.process.create_session("s1")
        res = await sb.process.execute_session_command("s1", SessionExecuteRequest(command="printf x"))
        assert res.output == "x"
        got: list[str] = []
        await sb.process.follow_session_command_logs("s1", "c1", got.append)
        assert got == ["x"]
