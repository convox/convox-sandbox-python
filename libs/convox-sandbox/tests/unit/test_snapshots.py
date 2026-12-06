from __future__ import annotations

import gzip
import io
import json
import tarfile
from pathlib import Path
from typing import Any

import pytest
import respx
from convox_sandbox import (
    AsyncConvox,
    Convox,
    ConvoxAPIError,
    CreateSandboxFromImageParams,
    CreateSnapshotParams,
    Image,
    SnapshotState,
)
from convox_sandbox._image import SANDBOXD_IMAGE

from .conftest import API, SB, SID, conform, sandbox_json

SNAPS = "/apis/v1/snapshots"


def snapshot_json(name: str = "py", state: str = "active", **over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "5c1b2a6e-0f1d-4a8e-9c3b-7e2d1f0a9b8c",
        "name": name,
        "kind": "image",
        "state": state,
        "builtin": False,
        "agent": True,
        "size": 10,
        "targets": [],
    }
    data.update(over)
    return conform("Snapshot", data)


def untar(data: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data))) as tf:
        return {m.name: tf.extractfile(m).read() for m in tf.getmembers() if m.isfile()}  # type: ignore[union-attr]


def test_image_dockerfile() -> None:
    image = (
        Image.debian_slim("3.12")
        .pip_install("pandas", ["numpy"], index_url="https://pypi.example/simple")
        .run_commands("echo hi", ["ls", "-la"])
        .env({"MODE": "fast mode"})
        .workdir("/home/convox")
        .entrypoint(["python"])
        .cmd(["-V"])
    )
    lines = image.dockerfile().splitlines()
    assert lines[0] == "FROM python:3.12-slim-bookworm"
    assert (
        "RUN python -m pip install --no-cache-dir --index-url https://pypi.example/simple numpy pandas"
        in lines
    )
    assert 'RUN ["ls", "-la"]' in lines
    assert 'ENV MODE="fast mode"' in lines
    assert 'WORKDIR "/home/convox"' in lines
    assert lines[-3:] == [
        'ENTRYPOINT ["python"]',
        'CMD ["-V"]',
        f"COPY --from={SANDBOXD_IMAGE} /sandboxd /opt/convox/bin/sandboxd",
    ]
    assert image.pip_install() is image

    with pytest.raises(ValueError, match="python_version"):
        Image.debian_slim("2.7")
    with pytest.raises(ValueError, match="invalid environment variable"):
        Image.base("x:1").env({"1BAD": "v"})
    with pytest.raises(ValueError, match="start an Image"):
        Image().dockerfile()


def test_image_context_is_reproducible(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("print(1)\n", newline="\n")
    (tmp_path / "app" / "pkg").mkdir()
    (tmp_path / "app" / "pkg" / "util.py").write_text("x = 1\n", newline="\n")
    (tmp_path / "req.txt").write_text("numpy\n", newline="\n")
    (tmp_path / "run.sh").write_text("#!/bin/sh\n", newline="\n")
    (tmp_path / "run.sh").chmod(0o755)

    def build() -> Image:
        return (
            Image.base("python:3.12-slim")
            .pip_install_from_requirements(tmp_path / "req.txt")
            .add_local_dir(tmp_path / "app", "/srv/app")
            .add_local_file(tmp_path / "run.sh", "/usr/local/bin/run")
        )

    image = build()
    assert image.context() == build().context(), "the same image always gives the same archive"
    assert image.snapshot_name() == build().snapshot_name()
    assert image.snapshot_name().startswith("img-")

    files = untar(image.context())
    assert files["Dockerfile"] == image.dockerfile().encode()
    assert files[".convox-context/0/req.txt"] == b"numpy\n"
    assert files[".convox-context/1/app/pkg/util.py"] == b"x = 1\n"
    df = image.dockerfile()
    assert "COPY .convox-context/0/req.txt /opt/convox/build/requirements-0.txt" in df
    assert 'COPY .convox-context/1/app/ "/srv/app"' in df
    assert 'COPY .convox-context/2/run.sh "/usr/local/bin/run"' in df
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(image.context()))) as tf:
        assert tf.getmember(".convox-context/2/run.sh").mode == 0o755

    before = image.snapshot_name()
    (tmp_path / "app" / "main.py").write_text("print(2)\n", newline="\n")
    assert build().snapshot_name() != before, "changing a copied file changes the snapshot"

    with pytest.raises(FileNotFoundError):
        Image.base("x:1").add_local_file(tmp_path / "missing", "/x")
    with pytest.raises(NotADirectoryError):
        Image.base("x:1").add_local_dir(tmp_path / "req.txt", "/x")


def test_image_from_dockerfile(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("a\n", newline="\n")
    (tmp_path / "requirements.txt").write_text("rich\n", newline="\n")
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12-slim AS base\n"
        "COPY --chown=1000 requirements.txt /tmp/\n"
        "COPY src /app/src\n"
        "COPY --from=base /etc/hosts /tmp/hosts\n"
        "ADD https://example.com/x.tgz /tmp/\n",
        newline="\n",
    )
    image = Image.from_dockerfile(tmp_path / "Dockerfile")
    files = untar(image.context())
    assert set(files) == {"Dockerfile", "requirements.txt", "src/a.py"}
    assert image.dockerfile().startswith("FROM python:3.12-slim AS base\n")
    assert image.dockerfile().endswith(f"COPY --from={SANDBOXD_IMAGE} /sandboxd /opt/convox/bin/sandboxd\n")


def test_snapshot_from_registry_image(api: respx.MockRouter) -> None:
    route = api.post(SNAPS).respond(201, json=snapshot_json("reg", image="python:3.12"))
    snap = Convox(deploy_key="k", api_url=API).snapshot.create(
        CreateSnapshotParams(name="reg", image="python:3.12")
    )
    assert snap.state is SnapshotState.ACTIVE
    assert json.loads(route.calls.last.request.content) == {"name": "reg", "image": "python:3.12"}

    api.get(SNAPS).respond(
        200, json={"items": [snapshot_json("convox-python", builtin=True), snapshot_json("reg")]}
    )
    assert [s.name for s in Convox(deploy_key="k", api_url=API).snapshot.list()] == ["convox-python", "reg"]

    deleted = api.delete(f"{SNAPS}/reg").respond(200, json=snapshot_json("reg"))
    Convox(deploy_key="k", api_url=API).snapshot.delete("reg")
    assert deleted.called


def test_create_from_image_builds_once(api: respx.MockRouter) -> None:
    image = Image.debian_slim("3.12").pip_install("numpy")
    name = image.snapshot_name()

    api.get(f"{SNAPS}/{name}").mock(
        side_effect=[
            respx.MockResponse(
                404, json={"error": {"code": "snapshot_not_found", "message": "x", "request_id": "r"}}
            ),
            respx.MockResponse(200, json=snapshot_json(name, "building")),
            respx.MockResponse(200, json=snapshot_json(name, "active")),
        ]
    )
    build = api.post(f"{SNAPS}/build").respond(201, json=snapshot_json(name, "building"))
    api.get(f"{SNAPS}/{name}/logs").respond(200, text="Step 1/3 : FROM python\nBuild complete\n")
    create = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json("creating", snapshot="5c1b"))
    api.get(SB).respond(200, json=sandbox_json())

    logs: list[str] = []
    cx = Convox(deploy_key="k", api_url=API, target="m-1")
    sandbox = cx.create(
        CreateSandboxFromImageParams(image=image, env_vars={"A": "1"}), on_snapshot_create_logs=logs.append
    )
    assert sandbox.id == SID

    req = build.calls.last.request
    assert dict(req.url.params) == {"name": name, "agent": "true", "target": "m-1"}
    assert req.headers["content-type"] == "application/gzip"
    assert untar(req.content)["Dockerfile"] == image.dockerfile().encode()
    assert "Build complete" in "".join(logs)
    body = json.loads(create.calls.last.request.content)
    assert body == {"snapshot": name, "target": "m-1", "env_vars": {"A": "1"}}
    conform("CreateSandboxRequest", body)

    api.get(f"{SNAPS}/{name}").respond(200, json=snapshot_json(name))
    cx.create(CreateSandboxFromImageParams(image=image))
    assert build.call_count == 1, "an active snapshot skips the build"


def test_create_from_image_follows_a_target_build(api: respx.MockRouter) -> None:
    image = Image.base("python:3.12-slim")
    name = image.snapshot_name()
    api.get(f"{SNAPS}/{name}").respond(200, json=snapshot_json(name))
    api.post("/apis/v1/sandboxes").respond(
        201, json=sandbox_json("creating", image="", snapshot="5c1b", target="m-2")
    )
    logs_route = api.get(f"{SNAPS}/5c1b/logs").respond(200, text="building on m-2\n")
    api.get(SB).respond(200, json=sandbox_json())
    logs: list[str] = []
    Convox(deploy_key="k", api_url=API).create(
        CreateSandboxFromImageParams(image=image), on_snapshot_create_logs=logs.append
    )
    assert logs == ["building on m-2\n"]
    assert dict(logs_route.calls.last.request.url.params) == {"target": "m-2"}


def test_failed_snapshot_raises(api: respx.MockRouter) -> None:
    image = Image.base("python:3.12-slim").run_commands("exit 1")
    name = image.snapshot_name()
    api.get(f"{SNAPS}/{name}").respond(
        200, json=snapshot_json(name, "error", error_reason="RUN exit 1 failed")
    )
    with pytest.raises(ConvoxAPIError, match="RUN exit 1 failed") as err:
        Convox(deploy_key="k", api_url=API).create(CreateSandboxFromImageParams(image=image))
    assert err.value.code == "snapshot_failed"


def test_concurrent_build_reuses_the_other_snapshot(api: respx.MockRouter) -> None:
    image = Image.base("python:3.12-slim")
    name = image.snapshot_name()
    api.get(f"{SNAPS}/{name}").mock(
        side_effect=[
            respx.MockResponse(
                404, json={"error": {"code": "snapshot_not_found", "message": "x", "request_id": "r"}}
            ),
            respx.MockResponse(200, json=snapshot_json(name)),
        ]
    )
    api.post(f"{SNAPS}/build").respond(
        409, json={"error": {"code": "snapshot_name_taken", "message": "taken", "request_id": "r"}}
    )
    api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json())
    Convox(deploy_key="k", api_url=API).create(CreateSandboxFromImageParams(image=image))


async def test_async_snapshot_fs(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    route = api.post(f"{SB}/snapshot").respond(201, json=snapshot_json("ws", kind="fs", source_sandbox=SID))
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        sandbox = await cx.get(SID)
        snap = await sandbox.snapshot_fs("ws")
    assert snap.kind == "fs"
    assert snap.source_sandbox == SID
    assert json.loads(route.calls.last.request.content) == {"name": "ws"}
    assert route.calls.last.request.headers["idempotency-key"]


async def test_async_snapshot_create_waits_and_streams(api: respx.MockRouter) -> None:
    api.post(f"{SNAPS}/build").respond(201, json=snapshot_json("mine", "building"))
    api.get(f"{SNAPS}/mine/logs").respond(200, text="log line\n")
    api.get(f"{SNAPS}/mine").mock(
        side_effect=[
            respx.MockResponse(200, json=snapshot_json("mine", "building")),
            respx.MockResponse(200, json=snapshot_json("mine", "active")),
        ]
    )
    logs: list[str] = []
    async with AsyncConvox(deploy_key="k", api_url=API) as cx:
        snap = await cx.snapshot.create(
            CreateSnapshotParams(name="mine", image=Image.base("python:3.12-slim")), on_logs=logs.append
        )
    assert snap.state is SnapshotState.ACTIVE
    assert logs == ["log line\n"]
