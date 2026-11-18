"""Interactive terminals."""

from __future__ import annotations

import inspect
import json
from typing import TYPE_CHECKING, Any

from convox_sandbox._models import PtyResult
from convox_sandbox._ws import Closed

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType

    from convox_sandbox._async.process import AsyncProcess
    from convox_sandbox._models import PtySessionInfo, PtySize
    from convox_sandbox._ws import AsyncWebSocket


class AsyncPtyHandle:
    """A connection to a terminal in the sandbox.

    Output reaches ``on_data`` while :meth:`wait` runs, or comes back from :meth:`read`. The terminal keeps
    running after :meth:`disconnect`; reconnect with ``process.connect_pty_session`` or end it with
    :meth:`kill`.
    """

    def __init__(
        self,
        process: AsyncProcess,
        session_id: str,
        ws: AsyncWebSocket,
        on_data: Callable[[bytes], Any] | None = None,
    ) -> None:
        """Wrap an open terminal connection."""
        self._process = process
        self._session_id = session_id
        self._ws = ws
        self._on_data = on_data
        self._connected = True
        self.exit_code: int | None = None
        self.error: str | None = None

    @property
    def session_id(self) -> str:
        """The terminal's id."""
        return self._session_id

    def is_connected(self) -> bool:
        """Whether the connection is open."""
        return self._connected

    async def send_input(self, data: str | bytes) -> None:
        """Type into the terminal."""
        await self._ws.send(data.encode() if isinstance(data, str) else data)

    async def resize(self, pty_size: PtySize) -> PtySessionInfo:
        """Change the terminal's size."""
        return await self._process.resize_pty_session(self._session_id, pty_size)

    async def kill(self) -> None:
        """End the terminal and its processes."""
        await self._process.kill_pty_session(self._session_id)

    async def read(self, timeout: float | None = None) -> bytes | None:
        """Return the next output, or ``None`` once the terminal has exited and the connection closed.

        Raises ConvoxTimeoutError when nothing arrives within ``timeout`` seconds.
        """
        while self._connected:
            try:
                frame = await self._ws.recv(timeout)
            except Closed:
                self._closed()
                return None
            if isinstance(frame, bytes):
                return frame
            self._control(frame)
        return None

    async def wait(self, timeout: float | None = None) -> PtyResult:
        """Deliver output to ``on_data`` until the terminal exits, then return its result.

        ``timeout`` bounds the wait for each piece of output, not the whole session.
        """
        while True:
            data = await self.read(timeout)
            if data is None:
                return PtyResult(exit_code=self.exit_code, error=self.error)
            if self._on_data is not None:
                result = self._on_data(data)
                if inspect.isawaitable(result):
                    await result

    async def disconnect(self) -> None:
        """Close the connection; the terminal keeps running."""
        if self._connected:
            self._connected = False
            await self._ws.close()

    def _control(self, frame: str) -> None:
        try:
            msg = json.loads(frame)
        except ValueError:
            return
        if isinstance(msg, dict) and msg.get("type") == "exit":
            code = msg.get("exit_code")
            self.exit_code = code if isinstance(code, int) and code >= 0 else None

    def _closed(self) -> None:
        self._connected = False
        if self.exit_code is None and self.error is None:
            self.error = "the connection closed before the terminal exited"

    async def __aenter__(self) -> AsyncPtyHandle:
        """Use the handle; the connection closes on exit."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Disconnect, leaving the terminal running."""
        await self.disconnect()
