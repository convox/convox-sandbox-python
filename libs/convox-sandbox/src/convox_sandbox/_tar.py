"""Tar encoding for bulk uploads and decoding for bulk downloads. No network I/O."""

from __future__ import annotations

import io
import json
import os
import tarfile
import tempfile
from pathlib import Path
from typing import IO, TYPE_CHECKING

from convox_sandbox._errors import ConvoxError

if TYPE_CHECKING:
    from convox_sandbox._models import FileUpload

MANIFEST = ".convox/manifest.json"
SPOOL_IN_MEMORY = 32 << 20


def build_upload_tar(files: list[FileUpload]) -> IO[bytes]:
    """Write ``files`` to a tar whose member names are the absolute sandbox paths.

    The archive spills to disk past 32 MiB. The caller closes the returned file.
    """
    spool: IO[bytes] = tempfile.SpooledTemporaryFile(max_size=SPOOL_IN_MEMORY)  # noqa: SIM115
    with tarfile.open(fileobj=spool, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for f in files:
            info = tarfile.TarInfo(name=f.destination)
            info.mode = int(f.mode, 8) if f.mode else 0o644
            if isinstance(f.source, bytes):
                info.size = len(f.source)
                tf.addfile(info, io.BytesIO(f.source))
            else:
                path = Path(os.fspath(f.source))
                info.size = path.stat().st_size
                with path.open("rb") as fh:
                    tf.addfile(info, fh)
    spool.seek(0)
    return spool


def read_local(path: str | os.PathLike[str]) -> bytes:
    """Read a local file. Local file I/O is synchronous in both clients."""
    return Path(os.fspath(path)).read_bytes()


def write_local(path: str | os.PathLike[str], data: bytes) -> str:
    """Write a local file, creating its directory, and return the path written."""
    dest = Path(os.fspath(path))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return str(dest)


def read_download_tar(data: IO[bytes]) -> tuple[list[dict[str, str]], dict[str, bytes]]:
    """Read a bulk-download tar: the manifest (first member) and every file by member name."""
    with tarfile.open(fileobj=data, mode="r:") as tf:
        entries = tf.getmembers()
        if not entries or entries[0].name != MANIFEST:
            raise ConvoxError("bulk download response did not start with its manifest")
        manifest_file = tf.extractfile(entries[0])
        if manifest_file is None:
            raise ConvoxError("bulk download manifest is empty")
        manifest: list[dict[str, str]] = json.loads(manifest_file.read())
        members: dict[str, bytes] = {}
        links: dict[str, str] = {}
        for member in entries[1:]:
            if member.islnk():
                links[member.name] = member.linkname
                continue
            if not member.isfile():
                continue
            fh = tf.extractfile(member)
            if fh is not None:
                members[member.name] = fh.read()
        for name, target in links.items():
            if target in members:
                members[name] = members[target]
    return manifest, members
