"""Declarative sandbox images: a fluent builder that writes a Dockerfile and its build context.

Nothing is built on your machine. The context is uploaded and the target's rack builds it; the result is
cached as a snapshot named after the context's hash, so the same ``Image`` builds once per target.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import shlex
import sys
import tarfile
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

SANDBOXD_IMAGE = os.environ.get("CONVOX_SANDBOXD_IMAGE", "public.ecr.aws/convox/sandbox:sandboxd-0.1.0")
"""The image ``sandboxd`` is copied from. Override with ``CONVOX_SANDBOXD_IMAGE``."""

SANDBOXD_PATH = "/opt/convox/bin/sandboxd"
SUPPORTED_PYTHON = ("3.10", "3.11", "3.12", "3.13")
_CONTEXT_DIR = ".convox-context"
_BUILD_DIR = "/opt/convox/build"
_COPY_MIN_ARGS = 2


def _quote_json(values: list[str]) -> str:
    return json.dumps(values)


def _default_python() -> str:
    current = f"{sys.version_info.major}.{sys.version_info.minor}"
    return current if current in SUPPORTED_PYTHON else "3.12"


@dataclass(frozen=True)
class _ContextFile:
    source: Path
    archive: str


@dataclass(frozen=True)
class Image:
    """A sandbox image described in Python. Each method returns a new ``Image``.

    Start from :meth:`debian_slim`, :meth:`base` or :meth:`from_dockerfile`. Every image gets ``sandboxd``,
    the sandbox agent, as a final layer, so sandboxes from it get the fast toolbox and sessions.

    A sandbox replaces ``CMD`` with its own command (``sandboxd init``). An ``ENTRYPOINT`` still runs and
    receives that command as arguments, so a base whose entrypoint doesn't end in ``exec "$@"`` needs
    ``.entrypoint([])`` to clear it.

    For a toolchain the built-in images lack, start from that language's official image:
    ``Image.base("rust:1-bookworm")``. The build runs once per target and is reused after that.

    Example:
        >>> image = (
        ...     Image.debian_slim("3.12")
        ...     .pip_install("numpy", "pandas")
        ...     .run_commands("mkdir -p /home/convox/data")
        ...     .env({"MPLBACKEND": "Agg"})
        ...     .workdir("/home/convox")
        ... )
        >>> print(image.dockerfile())

    """

    _lines: tuple[str, ...] = ()
    _files: tuple[_ContextFile, ...] = field(default=())

    @classmethod
    def base(cls, image: str) -> Image:
        """Start from any image. It needs ``/bin/sh``, and ``tar`` for stop and restart to keep files."""
        if not image or any(c.isspace() for c in image):
            msg = f"invalid image reference {image!r}"
            raise ValueError(msg)
        return cls((f"FROM {image}",))

    @classmethod
    def debian_slim(cls, python_version: str | None = None) -> Image:
        """Start from Debian slim with Python, pip, git and curl.

        Args:
            python_version: ``"3.10"`` to ``"3.13"``. Defaults to the running interpreter's, or 3.12.

        """
        version = python_version or _default_python()
        if version not in SUPPORTED_PYTHON:
            msg = f"python_version must be one of {', '.join(SUPPORTED_PYTHON)}"
            raise ValueError(msg)
        return cls.base(f"python:{version}-slim-bookworm").run_commands(
            "apt-get update && apt-get install -y --no-install-recommends git curl procps "
            "&& rm -rf /var/lib/apt/lists/*",
            "python -m pip install --no-cache-dir --upgrade pip",
        )

    @classmethod
    def from_dockerfile(cls, path: str | os.PathLike[str]) -> Image:
        """Start from a Dockerfile, uploading the local files its ``COPY`` and ``ADD`` lines name."""
        dockerfile = Path(path)
        text = dockerfile.read_text()
        root = dockerfile.parent
        files: list[_ContextFile] = []
        for raw in text.splitlines():
            parts = shlex.split(raw, comments=True) if raw.strip() else []
            if not parts or parts[0].upper() not in ("COPY", "ADD"):
                continue
            args = [p for p in parts[1:] if not p.startswith("--")]
            if any(p.startswith("--from") for p in parts[1:]) or len(args) < _COPY_MIN_ARGS:
                continue
            for src in args[:-1]:
                if "://" in src:
                    continue
                for match in sorted(root.glob(src)) or [root / src]:
                    files.extend(_walk(match, match.relative_to(root).as_posix()))
        return cls(tuple(text.rstrip("\n").splitlines()), tuple(files))

    def _add(self, *lines: str) -> Image:
        return replace(self, _lines=self._lines + lines)

    def pip_install(
        self,
        *packages: str | list[str],
        find_links: list[str] | None = None,
        index_url: str | None = None,
        extra_index_urls: list[str] | None = None,
        pre: bool = False,
        extra_options: str = "",
    ) -> Image:
        """Install Python packages with pip."""
        names: list[str] = []
        for p in packages:
            names.extend([p] if isinstance(p, str) else p)
        if not names:
            return self
        line = _pip(
            sorted(names),
            find_links=find_links,
            index_url=index_url,
            extra_index_urls=extra_index_urls,
            pre=pre,
            extra_options=extra_options,
        )
        return self._add(line)

    def pip_install_from_requirements(
        self,
        requirements_txt: str | os.PathLike[str],
        *,
        find_links: list[str] | None = None,
        index_url: str | None = None,
        extra_index_urls: list[str] | None = None,
        pre: bool = False,
        extra_options: str = "",
    ) -> Image:
        """Install the packages a local requirements file lists."""
        src = Path(requirements_txt)
        if not src.is_file():
            msg = f"{src} is not a file"
            raise FileNotFoundError(msg)
        archive = self._archive_name(src)
        dest = f"{_BUILD_DIR}/requirements-{self._step()}.txt"
        line = _pip(
            ["-r", dest],
            find_links=find_links,
            index_url=index_url,
            extra_index_urls=extra_index_urls,
            pre=pre,
            extra_options=extra_options,
        )
        return self._add_files([_ContextFile(src, archive)], f"COPY {archive} {dest}", line)

    def _add_files(self, files: list[_ContextFile], *lines: str) -> Image:
        return replace(self, _files=(*self._files, *files), _lines=(*self._lines, *lines))

    def run_commands(self, *commands: str | list[str]) -> Image:
        """Run shell commands, or exec-form argument lists, while building."""
        return self._add(*[f"RUN {c}" if isinstance(c, str) else f"RUN {_quote_json(c)}" for c in commands])

    def env(self, env_vars: dict[str, str]) -> Image:
        """Set environment variables in the image."""
        for k in env_vars:
            if not k or not (k[0].isalpha() or k[0] == "_") or not all(c.isalnum() or c == "_" for c in k):
                msg = f"invalid environment variable name {k!r}"
                raise ValueError(msg)
        return self._add(*[f"ENV {k}={json.dumps(v)}" for k, v in sorted(env_vars.items())])

    def workdir(self, path: str) -> Image:
        """Set the working directory for later instructions."""
        return self._add(f"WORKDIR {json.dumps(path)}")

    def entrypoint(self, entrypoint_commands: list[str]) -> Image:
        """Set the ENTRYPOINT, which wraps the sandbox command. ``[]`` clears the base image's."""
        return self._add(f"ENTRYPOINT {_quote_json(entrypoint_commands)}")

    def cmd(self, cmd: list[str]) -> Image:
        """Record a CMD. Sandboxes replace it with their own command; see the class notes."""
        return self._add(f"CMD {_quote_json(cmd)}")

    def add_local_file(self, local_path: str | os.PathLike[str], remote_path: str) -> Image:
        """Copy a local file into the image at ``remote_path``."""
        src = Path(local_path)
        if not src.is_file():
            msg = f"{src} is not a file"
            raise FileNotFoundError(msg)
        archive = self._archive_name(src)
        return self._add_files([_ContextFile(src, archive)], f"COPY {archive} {json.dumps(remote_path)}")

    def add_local_dir(self, local_path: str | os.PathLike[str], remote_path: str) -> Image:
        """Copy a local directory's contents into the image at ``remote_path``."""
        src = Path(local_path)
        if not src.is_dir():
            msg = f"{src} is not a directory"
            raise NotADirectoryError(msg)
        archive = self._archive_name(src)
        return self._add_files(_walk(src, archive), f"COPY {archive}/ {json.dumps(remote_path)}")

    def _step(self) -> int:
        return len({f.archive.split("/")[1] for f in self._files if f.archive.startswith(_CONTEXT_DIR + "/")})

    def _archive_name(self, src: Path) -> str:
        return f"{_CONTEXT_DIR}/{self._step()}/{src.name}"

    def dockerfile(self) -> str:
        """Return the Dockerfile the target builds, including the ``sandboxd`` layer."""
        if not self._lines or not any(line.upper().startswith("FROM ") for line in self._lines):
            msg = "start an Image with Image.base, Image.debian_slim or Image.from_dockerfile"
            raise ValueError(msg)
        lines = [*self._lines, f"COPY --from={SANDBOXD_IMAGE} /sandboxd {SANDBOXD_PATH}"]
        return "\n".join(lines) + "\n"

    def context(self) -> bytes:
        """Return the gzipped tar build context: the Dockerfile and every local file the image copies.

        Archives are reproducible: the same image and files always give the same bytes.
        """
        entries: dict[str, tuple[bytes, int]] = {"Dockerfile": (self.dockerfile().encode(), 0o644)}
        for f in self._files:
            entries[f.archive] = (f.source.read_bytes(), 0o755 if os.access(f.source, os.X_OK) else 0o644)
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
            for name in sorted(entries):
                data, mode = entries[name]
                info = tarfile.TarInfo(name)
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = mode
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    def content_hash(self) -> str:
        """Return the SHA-256 of the build context."""
        return hashlib.sha256(self.context()).hexdigest()

    def snapshot_name(self) -> str:
        """Return the snapshot name the image is cached under."""
        return f"img-{self.content_hash()[:20]}"

    def __str__(self) -> str:
        """Return the Dockerfile."""
        return self.dockerfile()


def _walk(src: Path, archive: str) -> list[_ContextFile]:
    if src.is_file():
        return [_ContextFile(src, archive)]
    if not src.exists():
        msg = f"{src} does not exist"
        raise FileNotFoundError(msg)
    return [
        _ContextFile(p, str(PurePosixPath(archive) / p.relative_to(src).as_posix()))
        for p in sorted(src.rglob("*"))
        if p.is_file() and not p.is_symlink()
    ]


def _pip(
    args: list[str],
    *,
    find_links: list[str] | None,
    index_url: str | None,
    extra_index_urls: list[str] | None,
    pre: bool,
    extra_options: str,
) -> str:
    cmd = ["python", "-m", "pip", "install", "--no-cache-dir"]
    for link in find_links or []:
        cmd += ["--find-links", link]
    if index_url:
        cmd += ["--index-url", index_url]
    for url in extra_index_urls or []:
        cmd += ["--extra-index-url", url]
    if pre:
        cmd.append("--pre")
    line = "RUN " + shlex.join(cmd + args)
    return f"{line} {extra_options.strip()}" if extra_options.strip() else line
