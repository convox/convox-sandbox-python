from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest
from convox_sandbox import (
    ConvoxConfig,
    ConvoxNotFoundError,
    ExecuteResponse,
    FileDownloadResponse,
    FileUploadResult,
)
from deepagents.backends.protocol import FileDownloadResponse as DAResponse
from deepagents.backends.protocol import FileUploadResponse as DAUpload

from langchain_convox import ConvoxSandbox, create_client


@dataclass
class FakeProcess:
    result: ExecuteResponse = field(default_factory=lambda: ExecuteResponse(exit_code=0, result="ok\n"))
    calls: list[tuple[str, int | None]] = field(default_factory=list)
    error: Exception | None = None

    def exec(self, command: str, timeout: int | None = None) -> ExecuteResponse:
        self.calls.append((command, timeout))
        if self.error:
            raise self.error
        return self.result


@dataclass
class FakeFS:
    upload_results: list[FileUploadResult] = field(default_factory=list)
    download_results: list[FileDownloadResponse] = field(default_factory=list)
    uploads: list[Any] = field(default_factory=list)
    downloads: list[Any] = field(default_factory=list)

    def upload_files(self, files: list[Any]) -> list[FileUploadResult]:
        self.uploads.append(files)
        return self.upload_results

    def download_files(self, files: list[Any]) -> list[FileDownloadResponse]:
        self.downloads.append(files)
        return self.download_results


@dataclass
class FakeSandbox:
    id: str = "sb-1"
    process: FakeProcess = field(default_factory=FakeProcess)
    fs: FakeFS = field(default_factory=FakeFS)


def backend(fake: FakeSandbox, **kw: Any) -> ConvoxSandbox:
    return ConvoxSandbox(sandbox=fake, **kw)  # type: ignore[arg-type]


def test_execute_maps_result_and_default_timeout() -> None:
    fake = FakeSandbox()
    fake.process.result = ExecuteResponse(exit_code=3, result="out\nerr\n", truncated=True)
    res = backend(fake).execute("make")
    assert (res.output, res.exit_code, res.truncated) == ("out\nerr\n", 3, True)
    assert fake.process.calls == [("make", 1800)]
    assert backend(fake).id == "sb-1"


def test_execute_timeout_overrides() -> None:
    fake = FakeSandbox()
    backend(fake, timeout=60).execute("a")
    backend(fake).execute("b", timeout=0)
    assert fake.process.calls == [("a", 60), ("b", 0)]


def test_execute_timeout_keeps_partial_output() -> None:
    fake = FakeSandbox()
    fake.process.result = ExecuteResponse(exit_code=124, result="started\n", timed_out=True)
    res = backend(fake).execute("sleep 99", timeout=5)
    assert res.exit_code == 124
    assert res.output == "Command timed out after 5 seconds\nstarted\n"


def test_platform_errors_propagate() -> None:
    fake = FakeSandbox()
    fake.process.error = ConvoxNotFoundError("sandbox gone", status_code=404, code="sandbox_not_found")
    with pytest.raises(ConvoxNotFoundError):
        backend(fake).execute("ls")


def test_upload_files_order_and_relative_paths() -> None:
    fake = FakeSandbox()
    fake.fs.upload_results = [
        FileUploadResult(path="/a"),
        FileUploadResult(path="/ro/b", error="permission_denied"),
    ]
    res = backend(fake).upload_files([("/a", b"1"), ("rel.txt", b"2"), ("/ro/b", b"3")])
    assert res == [
        DAUpload(path="/a", error=None),
        DAUpload(path="rel.txt", error="invalid_path"),
        DAUpload(path="/ro/b", error="permission_denied"),
    ]
    assert [f.destination for f in fake.fs.uploads[0]] == ["/a", "/ro/b"]


def test_relative_only_makes_no_request() -> None:
    fake = FakeSandbox()
    assert backend(fake).upload_files([("x", b"")]) == [DAUpload(path="x", error="invalid_path")]
    assert backend(fake).download_files(["x"]) == [DAResponse(path="x", content=None, error="invalid_path")]
    assert fake.fs.uploads == []
    assert fake.fs.downloads == []


def test_download_files_order_and_errors() -> None:
    fake = FakeSandbox()
    fake.fs.download_results = [
        FileDownloadResponse(source="/a", result=b"A"),
        FileDownloadResponse(source="/missing", error="file_not_found"),
        FileDownloadResponse(source="/dir", error="is_directory"),
    ]
    res = backend(fake).download_files(["/a", "rel", "/missing", "/dir"])
    assert res == [
        DAResponse(path="/a", content=b"A", error=None),
        DAResponse(path="rel", content=None, error="invalid_path"),
        DAResponse(path="/missing", content=None, error="file_not_found"),
        DAResponse(path="/dir", content=None, error="is_directory"),
    ]


def test_create_client_sets_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONVOX_DEPLOY_KEY", "k")
    client = create_client()
    assert "(langchain-convox/" in client._config.user_agent
    custom = create_client(ConvoxConfig(source="mine/1"))
    assert custom._config.user_agent.endswith("(mine/1)")


async def test_async_methods_use_the_sync_implementation() -> None:
    fake = FakeSandbox()
    res = await backend(fake).aexecute("echo hi")
    assert res.output == "ok\n"
