"""Running commands and code in a sandbox."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import TypeAdapter

from convox_sandbox._async.pty import AsyncPtyHandle
from convox_sandbox._errors import ConvoxConnectionError, ConvoxServerError
from convox_sandbox._models import (
    CodeRunParams,
    ExecuteResponse,
    ExecutionArtifacts,
    PtySessionInfo,
    PtySize,
    Session,
    SessionCommand,
    SessionExecuteRequest,
    SessionExecuteResponse,
)
from convox_sandbox._ws import AsyncWebSocket

if TYPE_CHECKING:
    from collections.abc import Callable

    from convox_sandbox._async._http import AsyncHttp

DEFAULT_EXEC_TIMEOUT = 10
"""Seconds ``exec`` waits when no timeout is given (Daytona's documented default); 0 means no limit."""

HEARTBEAT_READ_TIMEOUT = 60.0

_sessions = TypeAdapter(list[Session])
_ptys = TypeAdapter(list[PtySessionInfo])


class AsyncProcess:
    """Runs commands in one sandbox. Commands are never retried: a retry could run them twice."""

    def __init__(self, http: AsyncHttp, sandbox_id: str, language: str = "python") -> None:
        """Bind to a sandbox."""
        self._http = http
        self._path = f"/apis/v1/sandboxes/{quote(sandbox_id, safe='')}/toolbox/process"
        self._language = language

    async def exec(
        self,
        command: str,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout: int | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> ExecuteResponse:
        """Run a shell command and wait for it to finish.

        stdout and stderr are merged into ``result``. A non-zero exit code is returned, not raised.

        Args:
            command: The command, run by ``/bin/sh -c``.
            cwd: The working directory; the image's workdir when unset.
            env: Extra environment variables for this command.
            timeout: Seconds before the command is killed and ``exit_code`` 124 returned with the partial
                output. ``None`` uses 10 seconds; 0 means no limit.
            on_output: Called with each chunk of output as it arrives.

        Returns:
            The exit code and output.

        """
        body: dict[str, Any] = {"command": command}
        if cwd is not None:
            body["cwd"] = cwd
        if env:
            body["env"] = env
        body["timeout"] = DEFAULT_EXEC_TIMEOUT if timeout is None else timeout
        return await self._run(f"{self._path}/execute", body, on_output)

    async def code_run(
        self,
        code: str,
        params: CodeRunParams | None = None,
        timeout: int | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> ExecuteResponse:
        """Run a snippet with the sandbox's language interpreter (``python3`` or ``node``).

        Args:
            code: The source to run.
            params: ``argv`` and ``env`` for the run.
            timeout: Seconds before it is killed; ``None`` uses 10 seconds and 0 means no limit.
            on_output: Called with each chunk of output as it arrives.

        Returns:
            The exit code and output, with the output also in ``artifacts.stdout``.

        """
        language = "javascript" if self._language in ("javascript", "typescript") else "python"
        body: dict[str, Any] = {"code": code, "language": language}
        if params is not None:
            if params.argv:
                body["argv"] = params.argv
            if params.env:
                body["env"] = params.env
        body["timeout"] = DEFAULT_EXEC_TIMEOUT if timeout is None else timeout
        res = await self._run(f"{self._path}/code-run", body, on_output)
        return res.model_copy(update={"artifacts": ExecutionArtifacts(stdout=res.result)})

    async def _run(
        self, path: str, body: dict[str, Any], on_output: Callable[[str], None] | None
    ) -> ExecuteResponse:
        chunks: list[str] = []
        async with self._http.stream(
            "POST",
            path,
            json=body,
            headers={"Accept": "application/x-ndjson"},
            read_timeout=max(HEARTBEAT_READ_TIMEOUT, self._http.config.request_timeout),
        ) as response:
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                event = json.loads(line)
                kind = event.get("type")
                if kind == "output":
                    data = str(event.get("data", ""))
                    chunks.append(data)
                    if on_output is not None:
                        on_output(data)
                elif kind == "exit":
                    return ExecuteResponse(
                        exit_code=int(event.get("exit_code", 0)),
                        result="".join(chunks),
                        truncated=bool(event.get("truncated", False)),
                        timed_out=bool(event.get("timed_out", False)),
                    )
                elif kind == "error":
                    err = event.get("error") or {}
                    raise ConvoxServerError(
                        str(err.get("message", "command failed")),
                        status_code=response.status_code,
                        code=str(err.get("code", "exec_failed")),
                        request_id=err.get("request_id"),
                    )
        raise ConvoxConnectionError("the command's output stream ended before it reported an exit code")

    def _session(self, session_id: str, *rest: str) -> str:
        path = f"{self._path}/session/{quote(session_id, safe='')}"
        for part in rest:
            path += f"/{quote(part, safe='')}"
        return path

    async def create_session(self, session_id: str) -> None:
        """Create a session. Commands in a session share a working directory and exported variables.

        Sessions need the sandbox agent, which runs in Convox built-in sandbox images.
        """
        await self._http.request("POST", f"{self._path}/session", json={"session_id": session_id})

    async def get_session(self, session_id: str) -> Session:
        """Describe a session and its commands."""
        response = await self._http.request("GET", self._session(session_id), retry=True)
        return Session.model_validate(response.json())

    async def list_sessions(self) -> list[Session]:
        """List the sandbox's sessions."""
        response = await self._http.request("GET", f"{self._path}/session", retry=True)
        return _sessions.validate_python(response.json())

    async def delete_session(self, session_id: str) -> None:
        """Delete a session, killing its running commands."""
        await self._http.request("DELETE", self._session(session_id), retry=True)

    async def execute_session_command(
        self, session_id: str, req: SessionExecuteRequest, timeout: int | None = None
    ) -> SessionExecuteResponse:
        """Run a command in a session.

        Args:
            session_id: The session.
            req: The command, and whether to return without waiting for it.
            timeout: Seconds before a waited-for command is killed; ``None`` or 0 means no limit.

        Returns:
            ``cmd_id`` always; ``exit_code`` and ``output`` once the command finished.

        """
        body: dict[str, Any] = {"command": req.command, "run_async": req.run_async}
        if timeout:
            body["timeout"] = timeout
        read_timeout = None if req.run_async else HEARTBEAT_READ_TIMEOUT + (timeout or 24 * 3600)
        async with self._http.stream(
            "POST", self._session(session_id, "exec"), json=body, read_timeout=read_timeout
        ) as response:
            data = await response.aread()
        return SessionExecuteResponse.model_validate_json(data)

    async def get_session_command(self, session_id: str, command_id: str) -> SessionCommand:
        """Describe a session command; ``exit_code`` is ``None`` while it runs."""
        response = await self._http.request(
            "GET", self._session(session_id, "command", command_id), retry=True
        )
        return SessionCommand.model_validate(response.json())

    async def get_session_command_logs(self, session_id: str, command_id: str) -> str:
        """Return a session command's output so far (merged stdout and stderr, the last 10 MiB)."""
        response = await self._http.request(
            "GET", self._session(session_id, "command", command_id, "logs"), retry=True
        )
        return response.text

    async def follow_session_command_logs(
        self, session_id: str, command_id: str, on_logs: Callable[[str], None]
    ) -> None:
        """Stream a session command's output to ``on_logs`` until the command exits."""
        async with self._http.stream(
            "GET",
            self._session(session_id, "command", command_id, "logs"),
            params={"follow": "true"},
            read_timeout=24 * 3600,
        ) as response:
            async for chunk in response.aiter_text():
                if chunk:
                    on_logs(chunk)

    async def send_session_command_input(self, session_id: str, command_id: str, data: str) -> None:
        """Write ``data`` to a running session command's stdin."""
        await self._http.request(
            "POST", self._session(session_id, "command", command_id, "input"), json={"data": data}
        )

    def _pty(self, session_id: str, *rest: str) -> str:
        path = f"{self._path}/pty/{quote(session_id, safe='')}"
        for part in rest:
            path += f"/{part}"
        return path

    async def create_pty_session(
        self,
        id: str,  # noqa: A002
        on_data: Callable[[bytes], Any] | None = None,
        cwd: str | None = None,
        envs: dict[str, str] | None = None,
        pty_size: PtySize | None = None,
    ) -> AsyncPtyHandle:
        """Start a terminal running the login shell and connect to it.

        Terminals need the sandbox agent, which runs in Convox built-in sandbox images.

        Args:
            id: A name for the terminal, unique among the sandbox's running terminals.
            on_data: Called with each piece of output while :meth:`AsyncPtyHandle.wait` runs.
            cwd: The starting directory; the image's workdir when unset.
            envs: Extra environment variables.
            pty_size: The starting size; 80x24 when unset.

        """
        size = pty_size or PtySize()
        body: dict[str, Any] = {"id": id, "cols": size.cols, "rows": size.rows}
        if cwd:
            body["cwd"] = cwd
        if envs:
            body["envs"] = envs
        await self._http.request("POST", f"{self._path}/pty", json=body)
        return await self.connect_pty_session(id, on_data)

    async def connect_pty_session(
        self, session_id: str, on_data: Callable[[bytes], Any] | None = None
    ) -> AsyncPtyHandle:
        """Connect to a running terminal. Its recent output is replayed first."""
        ws = await AsyncWebSocket.connect(self._http.config, self._pty(session_id, "connect"))
        return AsyncPtyHandle(self, session_id, ws, on_data)

    async def resize_pty_session(self, session_id: str, pty_size: PtySize) -> PtySessionInfo:
        """Change a terminal's size."""
        response = await self._http.request(
            "POST", self._pty(session_id, "resize"), json={"cols": pty_size.cols, "rows": pty_size.rows}
        )
        return PtySessionInfo.model_validate(response.json())

    async def kill_pty_session(self, session_id: str) -> None:
        """End a terminal and its processes."""
        await self._http.request("DELETE", self._pty(session_id), retry=True)

    async def list_pty_sessions(self) -> list[PtySessionInfo]:
        """List the sandbox's terminals, running and recently exited."""
        response = await self._http.request("GET", f"{self._path}/pty", retry=True)
        return _ptys.validate_python(response.json())

    async def get_pty_session_info(self, session_id: str) -> PtySessionInfo:
        """Describe a terminal."""
        response = await self._http.request("GET", self._pty(session_id), retry=True)
        return PtySessionInfo.model_validate(response.json())
