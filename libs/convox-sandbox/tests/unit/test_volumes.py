from __future__ import annotations

import httpx
import pytest
import respx
from convox_sandbox import AsyncConvox, Convox, SandboxState

from .conftest import API, SB, SID, sandbox_json


@pytest.fixture
def cx() -> Convox:
    return Convox(deploy_key="secret-key", api_url=API)


def test_archive_waits_until_archived(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json("stopped", volume=True)),
            httpx.Response(200, json=sandbox_json("archiving", volume=True)),
            httpx.Response(200, json=sandbox_json("archived", volume=True)),
        ]
    )
    sandbox = cx.get(SID)
    assert sandbox.volume is True
    route = api.post(f"{SB}/archive").respond(202, json=sandbox_json("archiving", volume=True))

    sandbox.archive()

    assert sandbox.state is SandboxState.ARCHIVED
    assert route.calls.last.request.headers["Idempotency-Key"]


def test_archive_without_volume_returns_at_once(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json("stopped"))
    sandbox = cx.get(SID)
    api.post(f"{SB}/archive").respond(202, json=sandbox_json("stopped"))

    sandbox.archive()

    assert sandbox.state is SandboxState.STOPPED
    assert sandbox.volume is False


def test_stop_and_start_accept_archived(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json("archived", volume=True))
    sandbox = cx.get(SID)
    api.post(f"{SB}/stop").respond(202, json=sandbox_json("archived", volume=True))
    sandbox.stop()
    assert sandbox.state is SandboxState.ARCHIVED

    api.post(f"{SB}/start").respond(202, json=sandbox_json("creating", volume=True))
    api.get(SB).respond(200, json=sandbox_json(volume=True))
    sandbox.start()
    assert sandbox.state is SandboxState.STARTED


def test_volume_defaults_false_for_older_servers(api: respx.MockRouter, cx: Convox) -> None:
    data = sandbox_json()
    data.pop("volume", None)
    api.get(SB).respond(200, json=data)
    sandbox = cx.get(SID)
    assert sandbox.volume is False
    assert sandbox.auto_archive_interval == 10080


async def test_async_archive(api: respx.MockRouter) -> None:
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json("stopped", volume=True)),
            httpx.Response(200, json=sandbox_json("archived", volume=True)),
        ]
    )
    api.post(f"{SB}/archive").respond(202, json=sandbox_json("archiving", volume=True))
    async with AsyncConvox(deploy_key="secret-key", api_url=API) as cx:
        sandbox = await cx.get(SID)
        await sandbox.archive()
        assert sandbox.state is SandboxState.ARCHIVED
