from __future__ import annotations

import io
import json
import tarfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import convox_sandbox._async._http as async_http
import convox_sandbox._async.client as async_client
import convox_sandbox._async.snapshot as async_snapshot
import convox_sandbox._sync._http as sync_http
import convox_sandbox._sync.client as sync_client
import convox_sandbox._sync.snapshot as sync_snapshot
import jsonschema
import pytest
import respx
import yaml
from referencing import Registry
from referencing.jsonschema import DRAFT202012

API = "https://api.test"
SPEC_PATH = Path(__file__).resolve().parents[4] / "spec" / "sandboxes.v1.yaml"
SPEC: dict[str, Any] = yaml.safe_load(SPEC_PATH.read_text())
_REGISTRY = Registry().with_resource("urn:spec", DRAFT202012.create_resource(SPEC))


def conform(schema: str, data: Any) -> Any:
    """Fail the test unless data matches #/components/schemas/<schema> in the vendored server contract."""
    validator = jsonschema.Draft202012Validator(
        {"$ref": f"urn:spec#/components/schemas/{schema}"}, registry=_REGISTRY
    )
    errors = sorted(validator.iter_errors(data), key=str)
    assert not errors, f"fixture violates {schema}: {[e.message for e in errors]}"
    return data


def sandbox_json(state: str = "started", **over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "8b1f0c8e-2a6e-4f7d-9d2b-0d9a2f1c3e4a",
        "name": "agent",
        "state": state,
        "desired_state": "started",
        "target": "m-1",
        "target_kind": "machine",
        "image": "public.ecr.aws/convox/sandbox:python-3.12-0.1.0",
        "runtime_class": "gvisor",
        "cpu": 1,
        "memory": 1,
        "disk": 3,
        "gpu": 0,
        "labels": {},
        "public": False,
        "auto_stop_interval": 15,
        "auto_archive_interval": 10080,
        "auto_delete_interval": -1,
        "ttl_minutes": 0,
        "recoverable": False,
        "created_at": "2026-11-06T10:00:00Z",
        "last_activity_at": "2026-11-06T10:00:00Z",
    }
    data.update(over)
    return conform("Sandbox", data)


SID = sandbox_json()["id"]
SB = f"/apis/v1/sandboxes/{SID}"


def error_json(code: str, message: str, request_id: str = "req-1") -> dict[str, Any]:
    return conform("Error", {"error": {"code": code, "message": message, "request_id": request_id}})


def ndjson(*events: dict[str, Any]) -> bytes:
    for ev in events:
        conform("ExecuteEvent", ev)
    return b"".join(json.dumps(e).encode() + b"\n" for e in events)


def file_info_json(path: str, **over: Any) -> dict[str, Any]:
    data = {
        "name": path.rsplit("/", 1)[-1],
        "path": path,
        "is_dir": False,
        "is_symlink": False,
        "size": 5,
        "mod_time": "2026-11-06T10:00:00Z",
        "permissions": "0644",
        "owner": "convox",
        "group": "convox",
    }
    data.update(over)
    return conform("FileInfo", data)


def bulk_download_tar(manifest: list[dict[str, str]], files: dict[str, bytes]) -> bytes:
    for entry in manifest:
        conform("ManifestEntry", entry)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = json.dumps(manifest).encode()
        info = tarfile.TarInfo(".convox/manifest.json")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _no_env_and_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("CONVOX_DEPLOY_KEY", "CONVOX_API_URL", "CONVOX_TARGET"):
        monkeypatch.delenv(var, raising=False)
    for mod in (sync_http, async_http):
        monkeypatch.setattr(mod, "backoff", lambda attempt, retry_after=None: 0)
    for mod in (sync_client, async_client, sync_snapshot, async_snapshot):
        monkeypatch.setattr(mod, "POLL_MIN", 0)
        monkeypatch.setattr(mod, "POLL_MAX", 0)


@pytest.fixture
def api() -> Iterator[respx.MockRouter]:
    with respx.mock(base_url=API, assert_all_called=False) as router:
        yield router
