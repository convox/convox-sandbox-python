from __future__ import annotations

import json
from typing import Any

import pytest
import respx
from convox_sandbox import (
    AsyncConvox,
    Convox,
    ConvoxNotFoundError,
    ConvoxTimeoutError,
    ConvoxValidationError,
    PtySize,
    _ws,
)
from convox_sandbox._config import resolve_config
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from .conftest import API, SB, SID, error_json, sandbox_json

PTY = f"{SB}/toolbox/process/pty"


def pty_json(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "term",
        "cwd": "/home/convox",
        "cols": 80,
        "rows": 24,
        "created_at": "2026-11-06T10:00:00Z",
        "active": True,
        "exit_code": None,
    }
    data.update(over)
    return data


class FakeSocket:
    """Plays scripted frames; a frame that is an exception is raised from recv."""

    def __init__(self, frames: list[Any]) -> None:
        self.frames = list(frames)
        self.sent: list[bytes] = []
        self.closed = False
        self.path = ""

    def send(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, timeout: float | None = None) -> bytes | str:
        if not self.frames:
            raise _ws.Closed
        frame = self.frames.pop(0)
        if isinstance(frame, Exception):
            raise frame
        return frame

    def close(self) -> None:
        self.closed = True


class AsyncFakeSocket(FakeSocket):
    async def send(self, data: bytes) -> None:  # type: ignore[override]
        FakeSocket.send(self, data)

    async def recv(self, timeout: float | None = None) -> bytes | str:  # type: ignore[override]
        return FakeSocket.recv(self, timeout)

    async def close(self) -> None:  # type: ignore[override]
        FakeSocket.close(self)


@pytest.fixture
def cx() -> Convox:
    return Convox(deploy_key="secret-key", api_url=API)


def patch_ws(monkeypatch: pytest.MonkeyPatch, sock: FakeSocket, *, is_async: bool = False) -> None:
    def connect(cls: type, config: Any, path: str) -> FakeSocket:
        sock.path = path
        return sock

    async def aconnect(cls: type, config: Any, path: str) -> FakeSocket:
        return connect(cls, config, path)

    if is_async:
        monkeypatch.setattr(_ws.AsyncWebSocket, "connect", classmethod(aconnect))
    else:
        monkeypatch.setattr(_ws.WebSocket, "connect", classmethod(connect))


def test_create_send_wait_and_exit_code(
    api: respx.MockRouter, cx: Convox, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    created = api.post(PTY).respond(201, json=pty_json())
    sock = FakeSocket([b"$ ", b"hello\n", json.dumps({"type": "exit", "exit_code": 3})])
    patch_ws(monkeypatch, sock)
    out: list[bytes] = []

    sandbox = cx.get(SID)
    handle = sandbox.process.create_pty_session(
        "term", on_data=out.append, cwd="/tmp", envs={"A": "1"}, pty_size=PtySize(cols=100, rows=40)
    )
    handle.send_input("echo hello\n")
    result = handle.wait()

    assert json.loads(created.calls.last.request.content) == {
        "id": "term",
        "cols": 100,
        "rows": 40,
        "cwd": "/tmp",
        "envs": {"A": "1"},
    }
    assert sock.path == f"/apis/v1/sandboxes/{SID}/toolbox/process/pty/term/connect"
    assert sock.sent == [b"echo hello\n"]
    assert b"".join(out) == b"$ hello\n"
    assert result.exit_code == 3
    assert result.error is None
    assert not handle.is_connected()


def test_read_returns_none_at_end_and_reports_dropped_connections(
    api: respx.MockRouter, cx: Convox, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    sock = FakeSocket([b"partial", "not json", json.dumps({"type": "other"})])
    patch_ws(monkeypatch, sock)

    handle = cx.get(SID).process.connect_pty_session("term")
    assert handle.read() == b"partial"
    assert handle.read() is None
    assert handle.exit_code is None
    assert handle.error == "the connection closed before the terminal exited"


def test_read_timeout(api: respx.MockRouter, cx: Convox, monkeypatch: pytest.MonkeyPatch) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    patch_ws(monkeypatch, FakeSocket([ConvoxTimeoutError("no terminal output within 1s")]))
    handle = cx.get(SID).process.connect_pty_session("term")
    with pytest.raises(ConvoxTimeoutError):
        handle.read(timeout=1)


def test_resize_kill_list_and_info(
    api: respx.MockRouter, cx: Convox, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    sock = FakeSocket([])
    patch_ws(monkeypatch, sock)
    resized = api.post(f"{PTY}/term/resize").respond(200, json=pty_json(cols=120, rows=30))
    killed = api.delete(f"{PTY}/term").respond(200, json={"id": "term"})
    api.get(PTY).respond(200, json=[pty_json(), pty_json(id="old", active=False, exit_code=0)])
    api.get(f"{PTY}/term").respond(200, json=pty_json())

    sandbox = cx.get(SID)
    with sandbox.process.connect_pty_session("term") as handle:
        info = handle.resize(PtySize(cols=120, rows=30))
        assert (info.cols, info.rows) == (120, 30)
        assert json.loads(resized.calls.last.request.content) == {"cols": 120, "rows": 30}
        handle.kill()
    assert killed.called
    assert sock.closed, "leaving the context disconnects"

    sessions = sandbox.process.list_pty_sessions()
    assert [s.id for s in sessions] == ["term", "old"]
    assert sessions[1].exit_code == 0
    assert sandbox.process.get_pty_session_info("term").active is True


def test_pty_needs_the_agent(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.post(PTY).respond(400, json=error_json("requires_sandbox_agent", "needs the agent"))
    with pytest.raises(ConvoxValidationError) as exc:
        cx.get(SID).process.create_pty_session("term")
    assert exc.value.code == "requires_sandbox_agent"


def test_pty_size_is_validated() -> None:
    with pytest.raises(ValueError, match="greater than or equal to 1"):
        PtySize(cols=0)


async def test_async_pty_with_async_callback(api: respx.MockRouter, monkeypatch: pytest.MonkeyPatch) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.post(PTY).respond(201, json=pty_json())
    sock = AsyncFakeSocket([b"one", b"two", json.dumps({"type": "exit", "exit_code": 0})])
    patch_ws(monkeypatch, sock, is_async=True)
    out: list[bytes] = []

    async def on_data(data: bytes) -> None:
        out.append(data)

    async with AsyncConvox(deploy_key="secret-key", api_url=API) as cx:
        sandbox = await cx.get(SID)
        async with await sandbox.process.create_pty_session("term", on_data=on_data) as handle:
            await handle.send_input(b"\x03")
            result = await handle.wait()
    assert out == [b"one", b"two"]
    assert sock.sent == [b"\x03"]
    assert result.exit_code == 0


def test_websocket_url_and_handshake_errors() -> None:
    config = resolve_config(None, deploy_key="k", api_url="https://console.example.com/")
    assert _ws.websocket_url(config, "/apis/v1/x") == "wss://console.example.com/apis/v1/x"
    config = resolve_config(None, deploy_key="k", api_url="http://127.0.0.1:9")
    assert _ws.websocket_url(config, "/p") == "ws://127.0.0.1:9/p"

    body = json.dumps(error_json("pty_not_found", "pty term not found")).encode()
    err = _ws._handshake_error(InvalidStatus(Response(404, "Not Found", Headers(), body)))
    assert isinstance(err, ConvoxNotFoundError)
    assert err.code == "pty_not_found"

    err = _ws._handshake_error(InvalidStatus(Response(502, "Bad Gateway", Headers(), b"<html>")))
    assert err.status_code == 502
    assert "502" in str(err)
