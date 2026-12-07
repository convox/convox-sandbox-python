"""An MCP server that gives any MCP client sandboxes to run code in.

Install the extra and run it over stdio::

    pip install 'convox-sandbox[mcp]'
    CONVOX_DEPLOY_KEY=... convox-sandbox mcp

Configuration comes from the usual environment variables (``CONVOX_DEPLOY_KEY``, ``CONVOX_API_URL``,
``CONVOX_TARGET``).
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Literal

from convox_sandbox._async.client import AsyncConvox
from convox_sandbox._models import (
    CodeRunParams,
    CreateSandboxFromImageParams,
    CreateSandboxFromSnapshotParams,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mcp.server.fastmcp import FastMCP

    from convox_sandbox._async.sandbox import AsyncSandbox
    from convox_sandbox._config import ConvoxConfig

INSTRUCTIONS = (
    "Convox sandboxes are isolated Linux machines for running code. Create one with create_sandbox, run "
    "commands with execute_command or code_run, move files with write_file and read_file, and delete the "
    "sandbox when you are done. Sandboxes stop on their own after 15 idle minutes."
)
MAX_READ_BYTES = 1 << 20
ALL_SANDBOXES_ENV = "CONVOX_SANDBOX_MCP_ALL"


def _summary(sandbox: Any) -> dict[str, Any]:  # noqa: ANN401 - sync and async sandboxes share these fields
    return {
        "id": sandbox.id,
        "name": sandbox.name,
        "state": str(sandbox.state.value),
        "target": sandbox.info.target,
        "image": sandbox.info.image,
        "labels": sandbox.info.labels,
    }


class _Tools:
    """The server's tools, sharing one client made on first use."""

    def __init__(
        self, config: ConvoxConfig | None, client: AsyncConvox | None, *, all_sandboxes: bool
    ) -> None:
        self._config = config
        self._client = client
        self._made: AsyncConvox | None = None
        self._all = all_sandboxes
        self._own: set[str] = set()

    async def _get(self, sandbox_id: str) -> AsyncSandbox:
        sandbox = await self._cx().get(sandbox_id)
        if not self._all and sandbox.id not in self._own:
            msg = (
                f"sandbox {sandbox_id} was not created by this MCP server; it only manages its own sandboxes "
                f"unless {ALL_SANDBOXES_ENV}=1 is set"
            )
            raise PermissionError(msg)
        return sandbox

    def _cx(self) -> AsyncConvox:
        if self._client is None:
            self._client = self._made = AsyncConvox(self._config)
        return self._client

    async def close(self) -> None:
        """Close the client this server made. One passed in stays open for its owner."""
        if self._made is not None:
            await self._made.close()
            self._client = self._made = None

    async def create_sandbox(  # noqa: PLR0917 - MCP tools take keyword arguments
        self,
        name: str | None = None,
        image: str | None = None,
        snapshot: str | None = None,
        language: Literal["python", "javascript", "typescript"] | None = None,
        labels: dict[str, str] | None = None,
        auto_stop_interval: int | None = None,
    ) -> dict[str, Any]:
        """Create a sandbox and wait until it is started.

        Pass an image (a pinned tag) or a snapshot name, or neither for the default Python image.
        auto_stop_interval is in idle minutes; 0 never stops it.
        """
        params: CreateSandboxFromImageParams | CreateSandboxFromSnapshotParams
        if image:
            params = CreateSandboxFromImageParams(
                image=image,
                name=name,
                language=language,
                labels=labels,
                auto_stop_interval=auto_stop_interval,
            )
        else:
            params = CreateSandboxFromSnapshotParams(
                snapshot=snapshot,
                name=name,
                language=language,
                labels=labels,
                auto_stop_interval=auto_stop_interval,
            )
        sandbox = await self._cx().create(params)
        self._own.add(sandbox.id)
        return _summary(sandbox)

    async def list_sandboxes(self, labels: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """List sandboxes, optionally only those carrying every one of the given labels."""
        return [_summary(s) async for s in self._cx().list(labels) if self._all or s.id in self._own]

    async def get_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        """Return a sandbox's state, by id or name."""
        return _summary(await self._get(sandbox_id))

    async def start_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        """Start a stopped or archived sandbox and wait until it is started."""
        sandbox = await self._get(sandbox_id)
        await sandbox.start()
        return _summary(sandbox)

    async def stop_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        """Stop a sandbox. Its files are kept."""
        sandbox = await self._get(sandbox_id)
        await sandbox.stop()
        return _summary(sandbox)

    async def delete_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        """Delete a sandbox and its files."""
        sandbox = await self._get(sandbox_id)
        await sandbox.delete()
        return _summary(sandbox)

    async def execute_command(
        self, sandbox_id: str, command: str, cwd: str | None = None, timeout: int = 300
    ) -> dict[str, Any]:
        """Run a shell command and return its exit code and combined output. timeout is in seconds."""
        sandbox = await self._get(sandbox_id)
        res = await sandbox.process.exec(command, cwd=cwd, timeout=timeout)
        return {"exit_code": res.exit_code, "output": res.result, "timed_out": res.timed_out}

    async def code_run(
        self, sandbox_id: str, code: str, argv: list[str] | None = None, timeout: int = 300
    ) -> dict[str, Any]:
        """Run a code snippet with the sandbox's interpreter (python3, or node for JavaScript sandboxes)."""
        sandbox = await self._get(sandbox_id)
        params = CodeRunParams(argv=argv) if argv else None
        res = await sandbox.process.code_run(code, params, timeout=timeout)
        return {"exit_code": res.exit_code, "output": res.result, "timed_out": res.timed_out}

    async def write_file(self, sandbox_id: str, path: str, content: str) -> str:
        """Write a UTF-8 text file, creating parent directories."""
        sandbox = await self._get(sandbox_id)
        await sandbox.fs.upload_file(content.encode(), path)
        return f"wrote {len(content.encode())} bytes to {path}"

    async def read_file(self, sandbox_id: str, path: str) -> str:
        """Read a text file, up to 1 MiB. Invalid UTF-8 is replaced."""
        sandbox = await self._get(sandbox_id)
        data = await sandbox.fs.download_file(path) or b""
        text = data[:MAX_READ_BYTES].decode(errors="replace")
        if len(data) > MAX_READ_BYTES:
            text += f"\n[truncated: the file is {len(data)} bytes]"
        return text

    async def list_files(self, sandbox_id: str, path: str = ".") -> list[dict[str, Any]]:
        """List a directory's entries."""
        sandbox = await self._get(sandbox_id)
        return [
            {"name": f.name, "path": f.path, "is_dir": f.is_dir, "size": f.size}
            for f in await sandbox.fs.list_files(path)
        ]

    async def get_preview_link(self, sandbox_id: str, port: int) -> dict[str, Any]:
        """Return the URL that reaches a port in the sandbox, and the token to send with it."""
        sandbox = await self._get(sandbox_id)
        link = await sandbox.get_preview_link(port)
        return link.model_dump(mode="json")


TOOLS = (
    "create_sandbox",
    "list_sandboxes",
    "get_sandbox",
    "start_sandbox",
    "stop_sandbox",
    "delete_sandbox",
    "execute_command",
    "code_run",
    "write_file",
    "read_file",
    "list_files",
    "get_preview_link",
)


def create_server(
    config: ConvoxConfig | None = None,
    client: AsyncConvox | None = None,
    *,
    all_sandboxes: bool | None = None,
) -> FastMCP:
    """Build the server. ``client`` is for tests; by default one is made from ``config`` on first use.

    The tools act only on sandboxes this server created, so a prompt that reaches the model cannot stop,
    read or delete the organization's other sandboxes. ``all_sandboxes=True`` (or
    ``CONVOX_SANDBOX_MCP_ALL=1``) lifts that.
    """
    if all_sandboxes is None:
        all_sandboxes = os.environ.get(ALL_SANDBOXES_ENV) == "1"
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: PLC0415 - the extra is optional
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        msg = "the MCP server needs the extra: pip install 'convox-sandbox[mcp]'"
        raise ImportError(msg) from exc

    tools = _Tools(config, client, all_sandboxes=all_sandboxes)

    @asynccontextmanager
    async def lifespan(_server: FastMCP) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await tools.close()

    server = FastMCP("convox-sandbox", instructions=INSTRUCTIONS, lifespan=lifespan)
    for name in TOOLS:
        server.add_tool(getattr(tools, name), name=name)
    return server


def run(config: ConvoxConfig | None = None) -> None:
    """Serve over stdio until the client disconnects."""
    create_server(config).run(transport="stdio")
