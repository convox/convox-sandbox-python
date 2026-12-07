from __future__ import annotations

import io
import json
import logging
import tarfile

import httpx
import pytest
import respx
from convox_sandbox import (
    CodeRunParams,
    Convox,
    ConvoxAPIError,
    ConvoxAuthError,
    ConvoxConfig,
    ConvoxConflictError,
    ConvoxConnectionError,
    ConvoxNotFoundError,
    ConvoxRateLimitError,
    ConvoxServerError,
    ConvoxTimeoutError,
    ConvoxValidationError,
    CreateSandboxFromImageParams,
    CreateSandboxFromSnapshotParams,
    FileDownloadRequest,
    FileUpload,
    Resources,
    SandboxState,
)
from convox_sandbox._retry import MAX_DELAY, in_progress_backoff

from .conftest import (
    API,
    SB,
    SID,
    bulk_download_tar,
    conform,
    error_json,
    file_info_json,
    ndjson,
    sandbox_json,
)


@pytest.fixture
def cx() -> Convox:
    return Convox(deploy_key="secret-key", api_url=API)


# --- configuration ---------------------------------------------------------------------------------


def test_missing_key_fails_before_any_request() -> None:
    with pytest.raises(ConvoxAuthError) as exc:
        Convox()
    assert exc.value.code == "missing_deploy_key"
    assert exc.value.status_code is None


def test_config_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONVOX_DEPLOY_KEY", "env-key")
    monkeypatch.setenv("CONVOX_API_URL", "https://env.test/")
    monkeypatch.setenv("CONVOX_TARGET", "env-target")
    assert Convox()._config.api_url == "https://env.test"
    assert Convox()._config.target == "env-target"
    cfg = ConvoxConfig(deploy_key="cfg-key", api_url="https://cfg.test", target="cfg-target")
    c = Convox(cfg, target="arg-target")
    assert c._config.deploy_key.get_secret_value() == "cfg-key"
    assert c._config.api_url == "https://cfg.test"
    assert c._config.target == "arg-target"


def test_key_never_rendered() -> None:
    cfg = ConvoxConfig(deploy_key="super-secret")
    assert "super-secret" not in repr(cfg)
    assert "super-secret" not in repr(Convox(cfg))


def test_config_rejects_unknown_fields() -> None:
    with pytest.raises(ValueError, match="api_key"):
        ConvoxConfig(api_key="x")  # type: ignore[call-arg]


def test_headers_and_user_agent(api: respx.MockRouter) -> None:
    route = api.get("/apis/v1/targets").respond(json={"items": []})
    Convox(ConvoxConfig(deploy_key="k", api_url=API, source="langchain-convox/0.1.0")).list_targets()
    req = route.calls.last.request
    assert req.headers["X-Deploy-Token"] == "k"
    assert req.headers["User-Agent"].startswith("convox-sandbox-python/")
    assert req.headers["User-Agent"].endswith("(langchain-convox/0.1.0)")


def test_token_never_logged(api: respx.MockRouter, cx: Convox, caplog: pytest.LogCaptureFixture) -> None:
    api.get("/apis/v1/targets").respond(json={"items": []})
    with caplog.at_level(logging.DEBUG):
        cx.list_targets()
    assert "secret-key" not in caplog.text


# --- lifecycle ---------------------------------------------------------------------------------------


def test_quick_start(api: respx.MockRouter, cx: Convox) -> None:
    create = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json("creating"))
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json("creating")),
            httpx.Response(200, json=sandbox_json()),
        ]
    )
    api.post(f"{SB}/toolbox/process/execute").respond(
        200, content=ndjson({"type": "output", "data": "Hello, World!\n"}, {"type": "exit", "exit_code": 0})
    )
    deleted = api.delete(SB).respond(200, json=sandbox_json("destroyed"))

    sandbox = cx.create()
    assert sandbox.state is SandboxState.STARTED
    assert create.calls.last.request.headers["Idempotency-Key"]
    assert json.loads(create.calls.last.request.content) == {}
    assert sandbox.process.exec("echo 'Hello, World!'").result == "Hello, World!\n"
    sandbox.delete()
    assert deleted.called
    assert sandbox.state is SandboxState.DESTROYED


def test_create_sends_params_and_default_target(api: respx.MockRouter) -> None:
    create = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json())
    cx = Convox(deploy_key="k", api_url=API, target="m-1")
    cx.create(
        CreateSandboxFromImageParams(
            image="python:3.12-slim-bookworm",
            name="agent",
            resources=Resources(cpu=2, memory=4),
            labels={"a": "b"},
        )
    )
    body = json.loads(create.calls.last.request.content)
    assert body == {
        "image": "python:3.12-slim-bookworm",
        "name": "agent",
        "resources": {"cpu": 2, "memory": 4},
        "labels": {"a": "b"},
        "target": "m-1",
    }
    conform("CreateSandboxRequest", body)


def test_create_params_fail_fast() -> None:
    with pytest.raises(ValueError, match="imag"):
        CreateSandboxFromImageParams(imag="x")  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="greater than or equal to 1"):
        Resources(cpu=0)
    assert Resources(cpu=16, memory=64, disk=100).cpu == 16, "the target, not the client, sets the maximum"


def test_create_retry_reuses_idempotency_key(api: respx.MockRouter, cx: Convox) -> None:
    create = api.post("/apis/v1/sandboxes").mock(
        side_effect=[
            httpx.Response(503, text="upstream connect error"),
            httpx.Response(201, json=sandbox_json()),
        ]
    )
    cx.create()
    keys = {c.request.headers["Idempotency-Key"] for c in create.calls}
    assert create.call_count == 2
    assert len(keys) == 1, "a retry must not create a second sandbox"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (503, "target_unavailable"),
        (503, "network_limits_unavailable"),
        (502, "agent_failed"),
        (502, "snapshot_failed"),
        (503, "some_code_added_later"),
    ],
)
def test_a_failure_the_console_names_is_not_sent_again(
    api: respx.MockRouter, cx: Convox, status: int, code: str
) -> None:
    create = api.post("/apis/v1/sandboxes").respond(status, json=error_json(code, "not this time"))
    with pytest.raises(ConvoxAPIError) as exc:
        cx.create()
    assert exc.value.code == code
    assert create.call_count == 1, (
        "a second attempt fails the same way, or trips over what the first left behind"
    )


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, json=error_json("agent_unavailable", "starting")),
        httpx.Response(429, json=error_json("rate_limited", "slow down")),
        httpx.Response(502, text="<html>bad gateway</html>"),
        httpx.Response(504, json=["not", "an", "envelope"]),
        httpx.Response(503, json={"error": "a string, not an object"}),
    ],
)
def test_a_passing_failure_is_sent_again(api: respx.MockRouter, cx: Convox, response: httpx.Response) -> None:
    get = api.get(SB).mock(side_effect=[response, httpx.Response(200, json=sandbox_json())])
    assert cx.get(SID).id == SID
    assert get.call_count == 2


def test_an_in_progress_first_attempt_gets_a_longer_wait_than_a_passing_failure() -> None:
    assert [in_progress_backoff(n) for n in (1, 2, 3, 4)] == [2.0, 4.0, 8.0, MAX_DELAY]


def test_start_retries_a_volume_still_being_released(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json("stopped")),
            httpx.Response(200, json=sandbox_json()),
        ]
    )
    start = api.post(f"{SB}/start").mock(
        side_effect=[
            httpx.Response(
                503, json=error_json("volume_busy", "retry shortly"), headers={"Retry-After": "5"}
            ),
            httpx.Response(202, json=sandbox_json("creating")),
        ]
    )
    cx.get(SID).start()
    assert start.call_count == 2


def test_create_waits_for_its_own_first_attempt(api: respx.MockRouter, cx: Convox) -> None:
    create = api.post("/apis/v1/sandboxes").mock(
        side_effect=[
            httpx.Response(409, json=error_json("idempotency_in_progress", "still running")),
            httpx.Response(201, json=sandbox_json()),
        ]
    )
    cx.create()
    keys = {c.request.headers["Idempotency-Key"] for c in create.calls}
    assert create.call_count == 2
    assert len(keys) == 1, "the same key is what returns the first attempt's result"


def test_other_conflicts_are_not_retried(api: respx.MockRouter, cx: Convox) -> None:
    create = api.post("/apis/v1/sandboxes").respond(409, json=error_json("sandbox_name_taken", "taken"))
    with pytest.raises(ConvoxAPIError):
        cx.create()
    assert create.call_count == 1


def test_create_timeout_and_error_state(api: respx.MockRouter, cx: Convox) -> None:
    api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json("creating"))
    api.get(SB).respond(200, json=sandbox_json("creating"))
    with pytest.raises(ConvoxTimeoutError, match="still exists"):
        cx.create(timeout=0.01)

    api.get(SB).respond(200, json=sandbox_json("error", error_reason="image pull failed"))
    with pytest.raises(ConvoxAPIError, match="image pull failed") as exc:
        cx.create()
    assert exc.value.code == "sandbox_error"


def test_get_list_and_targets(api: respx.MockRouter, cx: Convox) -> None:
    api.get("/apis/v1/sandboxes/agent").respond(200, json=sandbox_json())
    assert cx.get("agent").id == SID

    page = api.get("/apis/v1/sandboxes").mock(
        side_effect=[
            httpx.Response(
                200, json=conform("SandboxList", {"items": [sandbox_json(name="a")], "next_cursor": "1"})
            ),
            httpx.Response(
                200, json=conform("SandboxList", {"items": [sandbox_json(name="b")], "next_cursor": ""})
            ),
        ]
    )
    assert [s.name for s in cx.list(labels={"team": "ml"})] == ["a", "b"]
    assert page.calls[0].request.url.params["labels"] == '{"team": "ml"}'
    assert page.calls[1].request.url.params["cursor"] == "1"

    target = conform(
        "Target",
        {
            "id": "m-1",
            "kind": "machine",
            "name": "dev",
            "enabled": True,
            "default": False,
            "isolation": "hardened",
            "runtime_class": "gvisor",
            "max_concurrent": 0,
            "max_resources": {"cpu": 8, "memory": 16, "disk": 10},
        },
    )
    older = {k: v for k, v in target.items() if k != "max_resources"}
    open_network = conform(
        "Target", {**target, "id": "r-1", "kind": "rack", "isolation": "none", "runtime_class": ""}
    )
    api.get("/apis/v1/targets").respond(200, json={"items": [target, older, open_network]})
    targets = cx.list_targets()
    assert targets[0].isolation == "hardened"
    assert targets[2].isolation == "none", "a rack without network isolation says so"
    assert targets[0].max_resources is not None
    assert targets[0].max_resources.cpu == 8
    assert targets[1].max_resources is None, "older consoles don't send max_resources"


def test_create_from_snapshot_sends_resources(api: respx.MockRouter, cx: Convox) -> None:
    route = api.post("/apis/v1/sandboxes").respond(201, json=sandbox_json())
    cx.create(
        CreateSandboxFromSnapshotParams(snapshot="convox-universal", resources=Resources(cpu=2, memory=4)),
        timeout=0,
    )
    body = json.loads(route.calls[0].request.content)
    assert body["snapshot"] == "convox-universal"
    assert body["resources"] == {"cpu": 2, "memory": 4}


def test_create_over_target_maximum_is_refused_by_server(api: respx.MockRouter, cx: Convox) -> None:
    api.post("/apis/v1/sandboxes").respond(
        400, json=error_json("invalid_resources", "cpu must be between 1 and 4")
    )
    with pytest.raises(ConvoxValidationError) as exc:
        cx.create(CreateSandboxFromImageParams(image="img:1", resources=Resources(cpu=8)))
    assert exc.value.code == "invalid_resources"


def test_stop_start_and_settings(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json()),
            httpx.Response(200, json=sandbox_json("stopped")),
        ]
    )
    sandbox = cx.get(SID)
    api.post(f"{SB}/stop").respond(202, json=sandbox_json("stopping"))
    sandbox.stop()
    assert sandbox.state is SandboxState.STOPPED

    api.post(f"{SB}/start").respond(202, json=sandbox_json("creating"))
    api.get(SB).respond(200, json=sandbox_json())
    sandbox.start()
    assert sandbox.state is SandboxState.STARTED

    labels = api.put(f"{SB}/labels").respond(200, json=sandbox_json(labels={"x": "y"}))
    assert sandbox.set_labels({"x": "y"}) == {"x": "y"}
    assert json.loads(labels.calls.last.request.content) == {"labels": {"x": "y"}}
    api.put(f"{SB}/autostop").respond(200, json=sandbox_json(auto_stop_interval=0))
    sandbox.set_autostop_interval(0)
    assert sandbox.auto_stop_interval == 0
    api.put(f"{SB}/autodelete").respond(200, json=sandbox_json(auto_delete_interval=0))
    sandbox.set_auto_delete_interval(0)
    assert sandbox.auto_delete_interval == 0


def test_context_manager_deletes(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    deleted = api.delete(SB).respond(404, json=error_json("sandbox_not_found", "gone"))
    with cx.get(SID) as sandbox:
        assert sandbox.id == SID
    assert deleted.called, "the sandbox is deleted on exit, and an already-gone one is fine"


def test_unknown_state_and_fields_are_tolerated(api: respx.MockRouter, cx: Convox) -> None:
    data = sandbox_json()
    data["state"] = "hibernating"
    data["brand_new_field"] = 1
    api.get(SB).respond(200, json=data)
    assert cx.get(SID).state is SandboxState.UNKNOWN


# --- errors -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "cls"),
    [
        (401, "unauthorized", ConvoxAuthError),
        (403, "roleless_deploy_key", ConvoxAuthError),
        (404, "sandbox_not_found", ConvoxNotFoundError),
        (409, "concurrency_limit", ConvoxConflictError),
        (400, "invalid_image", ConvoxValidationError),
        (422, "image_missing_tools", ConvoxValidationError),
        (500, "internal_error", ConvoxServerError),
    ],
)
def test_error_mapping(
    api: respx.MockRouter, cx: Convox, status: int, code: str, cls: type[Exception]
) -> None:
    api.get("/apis/v1/sandboxes/x").respond(status, json=error_json(code, f"server says {code}", "req-42"))
    with pytest.raises(cls) as exc:
        cx.get("x")
    err = exc.value
    assert isinstance(err, ConvoxAPIError)
    assert (err.status_code, err.code, err.message, err.request_id) == (
        status,
        code,
        f"server says {code}",
        "req-42",
    )


def test_rate_limit_retries_then_raises(api: respx.MockRouter, cx: Convox) -> None:
    route = api.get("/apis/v1/sandboxes/x").respond(
        429, json=error_json("rate_limited", "slow down"), headers={"Retry-After": "7"}
    )
    with pytest.raises(ConvoxRateLimitError) as exc:
        cx.get("x")
    assert exc.value.retry_after == 7
    assert route.call_count == 3, "max_retries=2 means three attempts"


def test_connection_errors(api: respx.MockRouter, cx: Convox) -> None:
    api.get("/apis/v1/sandboxes/x").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ConvoxConnectionError):
        cx.get("x")
    api.get("/apis/v1/sandboxes/y").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ConvoxTimeoutError):
        cx.get("y")


# --- process ------------------------------------------------------------------------------------------


def started(api: respx.MockRouter, cx: Convox):  # type: ignore[no-untyped-def]
    api.get(SB).respond(200, json=sandbox_json())
    return cx.get(SID)


def test_exec_streams_and_returns_data(api: respx.MockRouter, cx: Convox) -> None:
    sandbox = started(api, cx)
    route = api.post(f"{SB}/toolbox/process/execute").respond(
        200,
        content=ndjson(
            {"type": "output", "data": "a"},
            {"type": "heartbeat"},
            {"type": "output", "data": "b"},
            {"type": "exit", "exit_code": 3, "timed_out": False, "truncated": False},
        ),
    )
    seen: list[str] = []
    res = sandbox.process.exec("false", cwd="/tmp", env={"A": "1"}, on_output=seen.append)
    assert (res.exit_code, res.result, res.timed_out) == (3, "ab", False)
    assert seen == ["a", "b"]
    req = route.calls.last.request
    assert req.headers["Accept"] == "application/x-ndjson"
    body = json.loads(req.content)
    assert body == {"command": "false", "cwd": "/tmp", "env": {"A": "1"}, "timeout": 10}
    conform("ExecuteRequest", body)

    sandbox.process.exec("sleep 100", timeout=0)
    assert json.loads(route.calls.last.request.content)["timeout"] == 0


def test_exec_timeout_and_truncation(api: respx.MockRouter, cx: Convox) -> None:
    sandbox = started(api, cx)
    api.post(f"{SB}/toolbox/process/execute").respond(
        200,
        content=ndjson(
            {"type": "output", "data": "partial"},
            {"type": "exit", "exit_code": 124, "timed_out": True, "truncated": True},
        ),
    )
    res = sandbox.process.exec("sleep 9", timeout=1)
    assert (res.exit_code, res.result, res.timed_out, res.truncated) == (124, "partial", True, True)


def test_exec_is_never_retried(api: respx.MockRouter, cx: Convox) -> None:
    sandbox = started(api, cx)
    route = api.post(f"{SB}/toolbox/process/execute").respond(503, json=error_json("internal_error", "busy"))
    with pytest.raises(ConvoxServerError):
        sandbox.process.exec("rm -rf build && make")
    assert route.call_count == 1, "a retried command could run twice"


def test_exec_stream_errors(api: respx.MockRouter, cx: Convox) -> None:
    sandbox = started(api, cx)
    api.post(f"{SB}/toolbox/process/execute").respond(
        200,
        content=ndjson(
            {"type": "error", "error": {"code": "exec_failed", "message": "pod went away", "request_id": "r"}}
        ),
    )
    with pytest.raises(ConvoxServerError, match="pod went away"):
        sandbox.process.exec("x")
    api.post(f"{SB}/toolbox/process/execute").respond(200, content=ndjson({"type": "output", "data": "x"}))
    with pytest.raises(ConvoxConnectionError, match="before it reported an exit code"):
        sandbox.process.exec("x")


def test_code_run(api: respx.MockRouter, cx: Convox) -> None:
    sandbox = started(api, cx)
    route = api.post(f"{SB}/toolbox/process/code-run").respond(
        200, content=ndjson({"type": "output", "data": "42\n"}, {"type": "exit", "exit_code": 0})
    )
    res = sandbox.process.code_run("print(42)", params=CodeRunParams(argv=["a"], env={"B": "2"}), timeout=5)
    assert res.artifacts is not None
    assert res.artifacts.stdout == "42\n"
    body = json.loads(route.calls.last.request.content)
    assert body == {"code": "print(42)", "language": "python", "argv": ["a"], "env": {"B": "2"}, "timeout": 5}
    conform("CodeRunRequest", body)


# --- file system --------------------------------------------------------------------------------------


def test_upload_and_download_file(api: respx.MockRouter, cx: Convox, tmp_path) -> None:  # type: ignore[no-untyped-def]
    sandbox = started(api, cx)
    up = api.put(f"{SB}/toolbox/files/upload").respond(200, json={"path": "/home/convox/f.bin", "size": 3})
    sandbox.fs.upload_file(b"\x00\x01\xff", "/home/convox/f.bin", mode="0600")
    req = up.calls.last.request
    assert req.content == b"\x00\x01\xff"
    assert req.url.params["path"] == "/home/convox/f.bin"
    assert req.url.params["mode"] == "0600"

    local = tmp_path / "in.txt"
    local.write_bytes(b"from disk")
    sandbox.fs.upload_file(str(local), "/home/convox/in.txt")
    assert up.calls.last.request.content == b"from disk"

    api.get(f"{SB}/toolbox/files/download").respond(200, content=bytes(range(256)))
    assert sandbox.fs.download_file("/home/convox/f.bin") == bytes(range(256))
    out = tmp_path / "out" / "f.bin"
    assert sandbox.fs.download_file("/home/convox/f.bin", out) is None
    assert out.read_bytes() == bytes(range(256))

    api.get(f"{SB}/toolbox/files/download").respond(404, json=error_json("file_not_found", "no such file"))
    with pytest.raises(ConvoxNotFoundError) as exc:
        sandbox.fs.download_file("/nope")
    assert exc.value.code == "file_not_found"


def test_upload_files_sends_tar_and_returns_results(api: respx.MockRouter, cx: Convox, tmp_path) -> None:  # type: ignore[no-untyped-def]
    sandbox = started(api, cx)
    results = [
        {"path": "/a/one.txt"},
        {"path": "/ro/x", "error": "permission_denied"},
        {"path": "/b/two.bin"},
    ]
    for r in results:
        conform("UploadResult", r)
    route = api.post(f"{SB}/toolbox/files/bulk-upload").respond(200, json={"results": results})
    local = tmp_path / "two.bin"
    local.write_bytes(b"22")

    got = sandbox.fs.upload_files(
        [
            FileUpload(source=b"1", destination="/a/one.txt"),
            FileUpload(source=b"x", destination="/ro/x", mode="0600"),
            FileUpload(source=local, destination="/b/two.bin"),
        ]
    )
    assert [(r.path, r.error) for r in got] == [
        ("/a/one.txt", None),
        ("/ro/x", "permission_denied"),
        ("/b/two.bin", None),
    ]

    req = route.calls.last.request
    assert req.headers["Content-Type"] == "application/x-tar"
    with tarfile.open(fileobj=io.BytesIO(req.content)) as tf:
        members = {m.name: (m.mode, tf.extractfile(m).read()) for m in tf}  # type: ignore[union-attr]
    assert members == {"/a/one.txt": (0o644, b"1"), "/ro/x": (0o600, b"x"), "/b/two.bin": (0o644, b"22")}


def test_download_files_reads_manifest(api: respx.MockRouter, cx: Convox, tmp_path) -> None:  # type: ignore[no-untyped-def]
    sandbox = started(api, cx)
    tar = bulk_download_tar(
        [
            {"path": "/a.txt", "member": "a.txt"},
            {"path": "/missing", "error": "file_not_found"},
            {"path": "/b.bin", "member": "b.bin"},
        ],
        {"a.txt": b"alpha", "b.bin": b"\x00beta"},
    )
    route = api.post(f"{SB}/toolbox/files/bulk-download").respond(
        200, content=tar, headers={"Content-Type": "application/x-tar"}
    )
    dest = tmp_path / "x" / "b.bin"
    got = sandbox.fs.download_files(
        [
            FileDownloadRequest(source="/a.txt"),
            FileDownloadRequest(source="/missing"),
            FileDownloadRequest(source="/b.bin", destination=dest),
        ]
    )
    assert json.loads(route.calls.last.request.content) == {"paths": ["/a.txt", "/missing", "/b.bin"]}
    assert (got[0].result, got[0].error) == (b"alpha", None)
    assert (got[1].result, got[1].error) == (None, "file_not_found")
    assert got[2].result == str(dest)
    assert dest.read_bytes() == b"\x00beta"


def test_directory_and_search_operations(api: respx.MockRouter, cx: Convox) -> None:
    sandbox = started(api, cx)
    api.get(f"{SB}/toolbox/files").respond(
        200, json=[file_info_json("/home/convox/a.py"), file_info_json("/home/convox/d", is_dir=True)]
    )
    entries = sandbox.fs.list_files("/home/convox")
    assert [(e.name, e.is_dir) for e in entries] == [("a.py", False), ("d", True)]

    api.get(f"{SB}/toolbox/files/info").respond(200, json=file_info_json("/home/convox/a.py"))
    assert sandbox.fs.get_file_info("/home/convox/a.py").permissions == "0644"

    api.get(f"{SB}/toolbox/files/find").respond(
        200, json=[conform("Match", {"file": "/a.py", "line": 2, "content": "x = 1"})]
    )
    assert sandbox.fs.find_files("/", "x =")[0].line == 2
    api.get(f"{SB}/toolbox/files/search").respond(200, json={"files": ["/a.py"]})
    assert sandbox.fs.search_files("/", "*.py").files == ["/a.py"]

    folder = api.post(f"{SB}/toolbox/files/folder").respond(200, json={"path": "/d"})
    sandbox.fs.create_folder("/d", "0755")
    assert json.loads(folder.calls.last.request.content) == {"path": "/d", "mode": "0755"}

    delete = api.delete(f"{SB}/toolbox/files").respond(200, json={"path": "/d"})
    sandbox.fs.delete_file("/d", recursive=True)
    assert delete.calls.last.request.url.params["recursive"] == "true"

    move = api.post(f"{SB}/toolbox/files/move").respond(200, json={"source": "/a", "destination": "/b"})
    sandbox.fs.move_files("/a", "/b")
    assert json.loads(move.calls.last.request.content) == {"source": "/a", "destination": "/b"}

    perms = api.post(f"{SB}/toolbox/files/permissions").respond(200, json={"path": "/b"})
    sandbox.fs.set_file_permissions("/b", mode="0600", owner="convox")
    assert json.loads(perms.calls.last.request.content) == {"path": "/b", "mode": "0600", "owner": "convox"}

    replace = api.post(f"{SB}/toolbox/files/replace").respond(
        200,
        json=[
            conform("ReplaceResult", {"file": "/b", "success": True}),
            conform("ReplaceResult", {"file": "/c", "success": False, "error": "no such file"}),
        ],
    )
    res = sandbox.fs.replace_in_files(["/b", "/c"], "old", "new")
    assert [r.success for r in res] == [True, False]
    assert json.loads(replace.calls.last.request.content) == {
        "files": ["/b", "/c"],
        "pattern": "old",
        "new_value": "new",
    }


def test_ids_are_url_escaped(api: respx.MockRouter, cx: Convox) -> None:
    route = api.get("/apis/v1/sandboxes/a%2Fb").respond(200, json=sandbox_json())
    cx.get("a/b")
    assert route.called


def test_stop_of_an_ephemeral_sandbox_ends_destroyed(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).mock(
        side_effect=[
            httpx.Response(200, json=sandbox_json(auto_delete_interval=0)),
            httpx.Response(404, json=error_json("sandbox_not_found", "gone")),
            httpx.Response(404, json=error_json("sandbox_not_found", "gone")),
        ]
    )
    sandbox = cx.get(SID)
    api.post(f"{SB}/stop").respond(202, json=sandbox_json("stopping", auto_delete_interval=0))
    sandbox.stop()
    assert sandbox.state is SandboxState.DESTROYED

    api.post(f"{SB}/start").respond(202, json=sandbox_json("creating"))
    with pytest.raises(ConvoxNotFoundError):
        sandbox.start()
