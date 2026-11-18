"""Convox Sandboxes as a Deep Agents sandbox backend."""

from __future__ import annotations

from typing import TYPE_CHECKING

from convox_sandbox import Convox, ConvoxConfig, FileDownloadRequest, FileUpload
from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse, FileUploadResponse
from deepagents.backends.sandbox import BaseSandbox

from langchain_convox._version import __version__

if TYPE_CHECKING:
    import convox_sandbox

DEFAULT_TIMEOUT = 30 * 60
"""Seconds ``execute`` allows a command when the agent gives no timeout, as langchain-daytona does."""

TIMEOUT_EXIT_CODE = 124


def create_client(config: ConvoxConfig | None = None) -> Convox:
    """Build a ``Convox`` client that identifies this integration in its User-Agent."""
    cfg = config or ConvoxConfig()
    if cfg.source is None:
        cfg = cfg.model_copy(update={"source": f"langchain-convox/{__version__}"})
    return Convox(cfg)


class ConvoxSandbox(BaseSandbox):
    """A Deep Agents backend that runs the agent's commands and file tools in a Convox sandbox.

    Every file tool ``BaseSandbox`` provides runs through ``execute``; uploads and downloads use the sandbox's
    bulk file API. Command failures are returned as exit codes; platform failures (auth, network, a deleted
    sandbox) raise ``convox_sandbox.ConvoxError``.

    Example:
        >>> from deepagents import create_deep_agent
        >>> from langchain_convox import ConvoxSandbox, create_client
        >>> with create_client().create() as sb:
        ...     agent = create_deep_agent(model=model, backend=ConvoxSandbox(sandbox=sb))

    """

    def __init__(self, *, sandbox: convox_sandbox.Sandbox, timeout: int = DEFAULT_TIMEOUT) -> None:
        """Wrap an existing sandbox.

        Args:
            sandbox: A started sandbox from ``Convox.create`` or ``Convox.get``.
            timeout: Seconds a command may run when ``execute`` gets no timeout; 0 means no limit.

        """
        self._sandbox = sandbox
        self._default_timeout = timeout

    @property
    def id(self) -> str:
        """The Convox sandbox id."""
        return self._sandbox.id

    @property
    def sandbox(self) -> convox_sandbox.Sandbox:
        """The wrapped Convox sandbox."""
        return self._sandbox

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        """Run a shell command with stdout and stderr merged.

        A command that exceeds its timeout returns exit code 124 with the output it produced so far.

        Args:
            command: The command, run by ``/bin/sh -c``.
            timeout: Seconds before the command is killed. ``None`` uses the backend default; 0 is no limit.

        """
        effective = self._default_timeout if timeout is None else timeout
        res = self._sandbox.process.exec(command, timeout=effective)
        if res.timed_out:
            output = f"Command timed out after {effective} seconds"
            if res.result:
                output = f"{output}\n{res.result}"
            return ExecuteResponse(output=output, exit_code=TIMEOUT_EXIT_CODE, truncated=res.truncated)
        return ExecuteResponse(output=res.result, exit_code=res.exit_code, truncated=res.truncated)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        """Write files, creating parent directories. Per-file failures are returned in input order."""
        responses: list[FileUploadResponse | None] = []
        uploads: list[FileUpload] = []
        for path, content in files:
            if not path.startswith("/"):
                responses.append(FileUploadResponse(path=path, error="invalid_path"))
                continue
            responses.append(None)
            uploads.append(FileUpload(source=content, destination=path))

        results = iter(self._sandbox.fs.upload_files(uploads) if uploads else [])
        out: list[FileUploadResponse] = []
        for (path, _), response in zip(files, responses, strict=True):
            if response is not None:
                out.append(response)
                continue
            result = next(results, None)
            out.append(FileUploadResponse(path=path, error=result.error if result else "permission_denied"))
        return out

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        """Read files. Per-file failures are returned in input order."""
        responses: list[FileDownloadResponse | None] = []
        requests: list[FileDownloadRequest] = []
        for path in paths:
            if not path.startswith("/"):
                responses.append(FileDownloadResponse(path=path, content=None, error="invalid_path"))
                continue
            responses.append(None)
            requests.append(FileDownloadRequest(source=path))

        results = iter(self._sandbox.fs.download_files(requests) if requests else [])
        out: list[FileDownloadResponse] = []
        for path, response in zip(paths, responses, strict=True):
            if response is not None:
                out.append(response)
                continue
            result = next(results, None)
            if result is None or result.error is not None or not isinstance(result.result, bytes):
                error = result.error if result is not None and result.error else "file_not_found"
                out.append(FileDownloadResponse(path=path, content=None, error=error))
            else:
                out.append(FileDownloadResponse(path=path, content=result.result, error=None))
        return out
