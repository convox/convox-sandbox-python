"""The sandbox file system."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from pydantic import TypeAdapter

from convox_sandbox._errors import ConvoxAPIError
from convox_sandbox._models import (
    FileDownloadRequest,
    FileDownloadResponse,
    FileInfo,
    FileUpload,
    FileUploadResult,
    Match,
    ReplaceResult,
    SearchFilesResponse,
)
from convox_sandbox._tar import build_upload_tar, read_download_tar, read_local, write_local

if TYPE_CHECKING:
    import os

    from convox_sandbox._async._http import AsyncHttp

_file_infos = TypeAdapter(list[FileInfo])
_matches = TypeAdapter(list[Match])
_replace_results = TypeAdapter(list[ReplaceResult])
_upload_results = TypeAdapter(list[FileUploadResult])


class AsyncFileSystem:
    """Reads and writes files in one sandbox. Paths are POSIX paths inside the sandbox."""

    def __init__(self, http: AsyncHttp, sandbox_id: str) -> None:
        """Bind to a sandbox."""
        self._http = http
        self._path = f"/apis/v1/sandboxes/{quote(sandbox_id, safe='')}/toolbox/files"

    async def upload_file(
        self, file: bytes | str | os.PathLike[str], remote_path: str, *, mode: str | None = None
    ) -> None:
        """Write a file, creating parent directories.

        Args:
            file: The contents as bytes, or a local file path to read.
            remote_path: The sandbox path to write.
            mode: Octal permissions such as ``"0644"``.

        """
        data = file if isinstance(file, bytes) else read_local(file)
        params: dict[str, Any] = {"path": remote_path}
        if mode:
            params["mode"] = mode
        await self._http.request(
            "PUT",
            f"{self._path}/upload",
            params=params,
            content=data,
            headers={"Content-Type": "application/octet-stream"},
            retry=True,
        )

    async def upload_files(self, files: list[FileUpload]) -> list[FileUploadResult]:
        """Write several files in one request.

        Per-file failures are returned, never raised, in input order.

        Returns:
            One result per file; ``error`` is ``None`` when it was written.

        """
        if not files:
            return []
        spool = build_upload_tar(files)
        try:
            body = spool.read()
        finally:
            spool.close()
        response = await self._http.request(
            "POST",
            f"{self._path}/bulk-upload",
            content=body,
            headers={"Content-Type": "application/x-tar"},
            retry=True,
        )
        return _upload_results.validate_python(response.json()["results"])

    async def download_file(
        self, remote_path: str, local_path: str | os.PathLike[str] | None = None
    ) -> bytes | None:
        """Read a file.

        Args:
            remote_path: The sandbox path to read.
            local_path: When given, the file is written there and ``None`` is returned.

        Returns:
            The file's bytes, unless ``local_path`` was given.

        """
        buf = io.BytesIO()
        async with self._http.stream(
            "GET", f"{self._path}/download", params={"path": remote_path}
        ) as response:
            async for chunk in response.aiter_bytes():
                buf.write(chunk)
        if local_path is not None:
            write_local(local_path, buf.getvalue())
            return None
        return buf.getvalue()

    async def download_files(self, files: list[FileDownloadRequest]) -> list[FileDownloadResponse]:
        """Read several files in one request.

        Per-file failures are returned, never raised, in input order.

        Returns:
            One response per request: the bytes (or the local path written), or an error code.

        """
        if not files:
            return []
        response = await self._http.request(
            "POST", f"{self._path}/bulk-download", json={"paths": [f.source for f in files]}, retry=True
        )
        manifest, members = read_download_tar(io.BytesIO(response.content))
        out: list[FileDownloadResponse] = []
        if len(manifest) != len(files):
            msg = f"bulk download returned {len(manifest)} entries for {len(files)} files"
            raise ConvoxAPIError(msg)
        for req, entry in zip(files, manifest, strict=True):
            if entry.get("error"):
                out.append(FileDownloadResponse(source=req.source, error=entry["error"]))
                continue
            data = members.get(entry.get("member", ""), b"")
            if req.destination is not None:
                out.append(FileDownloadResponse(source=req.source, result=write_local(req.destination, data)))
            else:
                out.append(FileDownloadResponse(source=req.source, result=data))
        return out

    async def list_files(self, path: str) -> list[FileInfo]:
        """List a directory's entries."""
        response = await self._http.request("GET", self._path, params={"path": path}, retry=True)
        return _file_infos.validate_python(response.json())

    async def get_file_info(self, path: str) -> FileInfo:
        """Describe one file or directory."""
        response = await self._http.request("GET", f"{self._path}/info", params={"path": path}, retry=True)
        return FileInfo.model_validate(response.json())

    async def create_folder(self, path: str, mode: str | None = None) -> None:
        """Create a directory and any missing parents."""
        body: dict[str, Any] = {"path": path}
        if mode:
            body["mode"] = mode
        await self._http.request("POST", f"{self._path}/folder", json=body, retry=True)

    async def delete_file(self, path: str, recursive: bool = False) -> None:
        """Delete a file, or a directory. A non-empty directory needs ``recursive=True``."""
        params: dict[str, Any] = {"path": path}
        if recursive:
            params["recursive"] = "true"
        await self._http.request("DELETE", self._path, params=params, retry=True)

    async def move_files(self, source: str, destination: str) -> None:
        """Move or rename a file or directory."""
        await self._http.request(
            "POST", f"{self._path}/move", json={"source": source, "destination": destination}
        )

    async def set_file_permissions(
        self, path: str, mode: str | None = None, owner: str | None = None, group: str | None = None
    ) -> None:
        """Change a file's mode and ownership."""
        body: dict[str, Any] = {"path": path}
        body.update({k: v for k, v in (("mode", mode), ("owner", owner), ("group", group)) if v})
        await self._http.request("POST", f"{self._path}/permissions", json=body, retry=True)

    async def find_files(self, path: str, pattern: str) -> list[Match]:
        """Find lines matching ``pattern`` (a grep pattern) in files under ``path``."""
        response = await self._http.request(
            "GET", f"{self._path}/find", params={"path": path, "pattern": pattern}, retry=True
        )
        return _matches.validate_python(response.json())

    async def search_files(self, path: str, pattern: str) -> SearchFilesResponse:
        """Find files under ``path`` whose name matches the glob ``pattern``."""
        response = await self._http.request(
            "GET", f"{self._path}/search", params={"path": path, "pattern": pattern}, retry=True
        )
        return SearchFilesResponse.model_validate(response.json())

    async def replace_in_files(self, files: list[str], pattern: str, new_value: str) -> list[ReplaceResult]:
        """Replace every literal occurrence of ``pattern`` with ``new_value`` in each file."""
        response = await self._http.request(
            "POST",
            f"{self._path}/replace",
            json={"files": files, "pattern": pattern, "new_value": new_value},
        )
        return _replace_results.validate_python(response.json())
