from __future__ import annotations

import asyncio
import concurrent.futures
import secrets
import threading
import time

import httpx
import pytest
from convox_sandbox import (
    AsyncConvox,
    CodeRunParams,
    Convox,
    ConvoxAuthError,
    ConvoxConfig,
    ConvoxNotFoundError,
    ConvoxValidationError,
    CreateSandboxFromImageParams,
    CreateSandboxFromSnapshotParams,
    CreateWarmPoolParams,
    FileDownloadRequest,
    FileUpload,
    Image,
    PtySize,
    Sandbox,
    SandboxState,
    SessionExecuteRequest,
    SnapshotState,
)

from .conftest import home

pytestmark = pytest.mark.integration


def test_quick_start(cx: Convox) -> None:
    sandbox = cx.create()
    assert sandbox.process.exec("echo 'Hello, World!'").result == "Hello, World!\n"
    sandbox.delete()
    with pytest.raises(ConvoxNotFoundError):
        cx.get(sandbox.id)


def test_roleless_key_is_refused(live: dict[str, str]) -> None:
    if not live["roleless_key"]:
        pytest.skip("no roleless key provided")
    with (
        pytest.raises(ConvoxAuthError) as exc,
        Convox(deploy_key=live["roleless_key"], api_url=live["url"]) as cx,
    ):
        cx.create()
    assert exc.value.code == "roleless_deploy_key"


def test_exec_timeout_keeps_partial_output(sandbox: Sandbox) -> None:
    res = sandbox.process.exec("echo started; sleep 30", timeout=2)
    assert res.exit_code == 124
    assert res.timed_out
    assert res.result == "started\n"


def test_large_stdout_is_not_truncated(sandbox: Sandbox) -> None:
    res = sandbox.process.exec("head -c 512000 /dev/zero | tr '\\0' a", timeout=60)
    assert res.exit_code == 0
    assert len(res.result) == 512000
    assert not res.truncated


def test_binary_round_trip(sandbox: Sandbox) -> None:
    path = f"{home(sandbox)}/bytes.bin"
    data = bytes(range(256))
    sandbox.fs.upload_file(data, path)
    assert sandbox.fs.download_file(path) == data
    assert sandbox.process.exec(f"wc -c < {path}").result.strip() == "256"


def test_bulk_files_report_per_file(sandbox: Sandbox) -> None:
    root = home(sandbox)
    results = sandbox.fs.upload_files(
        [
            FileUpload(source=b"one", destination=f"{root}/bulk/a dir/one.txt"),
            FileUpload(source=b"two", destination=f"{root}/bulk/ünï.txt"),
            FileUpload(source=b"x", destination="relative.txt"),
        ]
    )
    assert [r.error for r in results] == [None, None, "invalid_path"]

    got = sandbox.fs.download_files(
        [
            FileDownloadRequest(source=f"{root}/bulk/a dir/one.txt"),
            FileDownloadRequest(source=f"{root}/bulk/missing"),
            FileDownloadRequest(source=f"{root}/bulk"),
            FileDownloadRequest(source=f"{root}/bulk/ünï.txt"),
        ]
    )
    assert [(g.result, g.error) for g in got] == [
        (b"one", None),
        (None, "file_not_found"),
        (None, "is_directory"),
        (b"two", None),
    ]


def test_file_operations(sandbox: Sandbox) -> None:
    root = home(sandbox)
    sandbox.fs.create_folder(f"{root}/proj/src", "0755")
    sandbox.fs.upload_file(b"x = 'needle'\n", f"{root}/proj/src/a.py")
    assert [f.name for f in sandbox.fs.list_files(f"{root}/proj/src")] == ["a.py"]
    assert sandbox.fs.get_file_info(f"{root}/proj/src/a.py").size == 13
    assert sandbox.fs.find_files(f"{root}/proj", "needle")[0].line == 1
    assert sandbox.fs.search_files(f"{root}/proj", "*.py").files == [f"{root}/proj/src/a.py"]
    assert sandbox.fs.replace_in_files([f"{root}/proj/src/a.py"], "needle", "hay")[0].success
    assert sandbox.fs.download_file(f"{root}/proj/src/a.py") == b"x = 'hay'\n"
    sandbox.fs.move_files(f"{root}/proj/src/a.py", f"{root}/proj/b.py")
    sandbox.fs.set_file_permissions(f"{root}/proj/b.py", mode="0600")
    assert sandbox.fs.get_file_info(f"{root}/proj/b.py").permissions == "0600"
    sandbox.fs.delete_file(f"{root}/proj", recursive=True)
    with pytest.raises(ConvoxNotFoundError):
        sandbox.fs.get_file_info(f"{root}/proj")


def test_code_run(sandbox: Sandbox) -> None:
    res = sandbox.process.code_run(
        "import sys, os; print(sys.argv[1:], os.environ['X'])",
        params=CodeRunParams(argv=["a b"], env={"X": "1"}),
    )
    assert res.exit_code == 0
    assert res.artifacts is not None
    assert res.artifacts.stdout == "['a b'] 1\n"


def test_stop_and_start_keep_the_workspace(cx: Convox) -> None:
    with cx.create(CreateSandboxFromSnapshotParams(labels={"suite": "integration"}), timeout=180) as sandbox:
        path = f"{home(sandbox)}/keep.txt"
        sandbox.fs.upload_file(b"persist me", path)
        sandbox.stop(timeout=180)
        assert sandbox.state is SandboxState.STOPPED
        sandbox.start(timeout=180)
        assert sandbox.state is SandboxState.STARTED
        assert sandbox.fs.download_file(f"{home(sandbox)}/keep.txt") == b"persist me"
        assert any(s.id == sandbox.id for s in cx.list(labels={"suite": "integration"}))


def test_concurrent_exec_from_threads(sandbox: Sandbox) -> None:
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda i: sandbox.process.exec(f"echo {i}"), range(10)))
    assert sorted(r.result.strip() for r in results) == [str(i) for i in range(10)]


async def test_async_client(config: ConvoxConfig) -> None:
    async with AsyncConvox(config) as cx, await cx.create(timeout=180) as sandbox:
        results = await asyncio.gather(*(sandbox.process.exec(f"echo {i}") for i in range(5)))
        assert sorted(r.result.strip() for r in results) == [str(i) for i in range(5)]
        root = (await sandbox.process.exec('printf %s "$HOME"')).result
        await sandbox.fs.upload_file(bytes(range(256)), f"{root}/a.bin")
        assert await sandbox.fs.download_file(f"{root}/a.bin") == bytes(range(256))


def _needs_agent(sandbox: Sandbox) -> None:
    try:
        sandbox.process.create_session("probe")
    except ConvoxValidationError as exc:
        if exc.code == "requires_sandbox_agent":
            pytest.skip("target has no sandbox agent")
        raise
    sandbox.process.delete_session("probe")


def test_sessions_keep_state(sandbox: Sandbox) -> None:
    _needs_agent(sandbox)
    root = home(sandbox)
    sandbox.process.create_session("work")
    sandbox.process.execute_session_command(
        "work", SessionExecuteRequest(command=f"mkdir -p {root}/w && cd {root}/w && export TOKEN='a b'")
    )
    res = sandbox.process.execute_session_command(
        "work", SessionExecuteRequest(command='pwd; printf %s "$TOKEN"')
    )
    assert res.exit_code == 0
    assert res.output == f"{root}/w\na b"
    assert (
        sandbox.process.execute_session_command("work", SessionExecuteRequest(command="exit 7")).exit_code
        == 7
    )
    sandbox.process.delete_session("work")


def test_session_async_follow_and_input(sandbox: Sandbox) -> None:
    _needs_agent(sandbox)
    sandbox.process.create_session("chat")
    started = sandbox.process.execute_session_command(
        "chat", SessionExecuteRequest(command="echo ready; read name; echo hello $name", run_async=True)
    )
    assert started.exit_code is None
    chunks: list[str] = []
    follower = threading.Thread(
        target=sandbox.process.follow_session_command_logs, args=("chat", started.cmd_id, chunks.append)
    )
    follower.start()
    time.sleep(0.5)
    sandbox.process.send_session_command_input("chat", started.cmd_id, "convox\n")
    follower.join(timeout=30)
    assert "".join(chunks) == "ready\nhello convox\n"
    assert sandbox.process.get_session_command("chat", started.cmd_id).exit_code == 0
    sandbox.process.delete_session("chat")


def _needs_snapshots(cx: Convox) -> None:
    try:
        cx.snapshot.list()
    except ConvoxNotFoundError:
        pytest.skip("snapshots are not enabled on this console")


def test_image_builds_once_and_is_reused(cx: Convox) -> None:
    _needs_snapshots(cx)
    image = Image.debian_slim("3.12").pip_install("numpy").env({"RUN_ID": secrets.token_hex(4)})
    name = image.snapshot_name()
    logs: list[str] = []
    first = cx.create(
        CreateSandboxFromImageParams(image=image), timeout=900, on_snapshot_create_logs=logs.append
    )
    try:
        snap = cx.snapshot.get(name)
        assert snap.state is SnapshotState.ACTIVE
        assert len(snap.targets) == 1
        built = snap.targets[0]
        second = cx.create(CreateSandboxFromImageParams(image=image), timeout=300)
        try:
            again = cx.snapshot.get(name)
            assert [t.build_id for t in again.targets] == [built.build_id], (
                "the second sandbox skips the build"
            )
            assert first.image == second.image == built.image
            assert first.snapshot == second.snapshot == snap.id
            assert logs, "build output reached on_snapshot_create_logs"
        finally:
            second.delete()
    finally:
        first.delete()
        cx.snapshot.delete(name)


def test_filesystem_snapshot_round_trip(cx: Convox, sandbox: Sandbox) -> None:
    _needs_snapshots(cx)
    root = home(sandbox)
    assert (
        sandbox.process.exec(f"mkdir -p {root}/work && echo runtime-data > {root}/work/note.txt").exit_code
        == 0
    )
    name = f"ws-{secrets.token_hex(4)}"
    snap = sandbox.snapshot_fs(name)
    try:
        assert snap.kind == "fs"
        assert snap.state is SnapshotState.ACTIVE
        with cx.create(CreateSandboxFromSnapshotParams(snapshot=name), timeout=300) as clone:
            assert clone.process.exec('cat "$HOME/work/note.txt"').result == "runtime-data\n"
    finally:
        cx.snapshot.delete(name)


def test_warm_pool_serves_creates_and_refills(cx: Convox) -> None:
    try:
        pool = cx.warm_pools.create(CreateWarmPoolParams(snapshot="convox-python", min=2))
    except ConvoxNotFoundError:
        pytest.skip("warm pools are not enabled on this console")
    sandboxes: list[Sandbox] = []

    def wait_until_warm(what: str) -> None:
        # Each fill gets its own time: a refill can wait on a new node while the cluster scales up.
        deadline = time.monotonic() + 600
        while cx.warm_pools.get(pool.id).warm < 2:
            assert time.monotonic() < deadline, f"the pool never {what}"
            time.sleep(0.5)

    try:
        wait_until_warm("filled")
        for i in range(3):
            started = time.monotonic()
            sb = cx.create(
                CreateSandboxFromSnapshotParams(
                    snapshot="convox-python", name=f"warm-{secrets.token_hex(3)}-{i}"
                )
            )
            took = time.monotonic() - started
            sandboxes.append(sb)
            assert sb.state is SandboxState.STARTED
            assert took < 1.5, f"create {i} took {took:.2f}s"
            assert sb.process.exec("echo ok").result == "ok\n"
            wait_until_warm("refilled")
    finally:
        for sb in sandboxes:
            sb.delete()
        cx.warm_pools.delete(pool.id)


def test_volume_stop_start_and_archive(cx: Convox) -> None:
    with cx.create(timeout=180) as sandbox:
        if not sandbox.volume:
            pytest.skip("this console does not give sandboxes persistent volumes")
        path = f"{home(sandbox)}/volume.txt"
        sandbox.fs.upload_file(b"on the volume", path)

        sandbox.stop(timeout=180)
        assert sandbox.state is SandboxState.STOPPED
        sandbox.start(timeout=180)
        assert sandbox.fs.download_file(f"{home(sandbox)}/volume.txt") == b"on the volume"

        sandbox.stop(timeout=180)
        sandbox.archive(timeout=300)
        assert sandbox.state is SandboxState.ARCHIVED
        sandbox.start(timeout=300)
        assert sandbox.state is SandboxState.STARTED
        assert sandbox.fs.download_file(f"{home(sandbox)}/volume.txt") == b"on the volume"


def test_pty_round_trip(sandbox: Sandbox) -> None:
    _needs_agent(sandbox)
    out: list[bytes] = []
    handle = sandbox.process.create_pty_session("it", on_data=out.append, pty_size=PtySize(cols=90, rows=30))
    assert sandbox.process.get_pty_session_info("it").active
    handle.send_input("stty size; echo pty-$((6*7)); exit 7\n")
    result = handle.wait(timeout=30)
    text = b"".join(out).decode(errors="replace")
    assert "30 90" in text
    assert "pty-42" in text
    assert result.exit_code == 7
    assert not sandbox.process.get_pty_session_info("it").active
    sandbox.process.kill_pty_session("it")


def test_git_clone_commit_push(sandbox: Sandbox, tmp_path_factory: pytest.TempPathFactory) -> None:
    _needs_agent(sandbox)
    root = home(sandbox)
    origin = f"{root}/origin.git"
    sandbox.process.exec(
        f"git init -q --bare -b main {origin} && git clone -q {origin} {root}/seed && cd {root}/seed && "
        "git -c user.name=t -c user.email=t@x commit -q --allow-empty -m first && git push -q origin main"
    )
    sandbox.git.clone(f"file://{origin}", "work")
    sandbox.fs.upload_file(b"print(1)\n", f"{root}/work/a.py")
    status = sandbox.git.status("work")
    assert status.current_branch == "main"
    assert [(f.name, f.worktree) for f in status.file_status] == [("a.py", "Untracked")]
    sandbox.git.add("work", ["a.py"])
    sha = sandbox.git.commit("work", "add a.py", "Agent", "agent@example.com").sha
    assert sandbox.git.status("work").ahead == 1
    sandbox.git.push("work")
    assert sandbox.process.exec(f"git -C {origin} rev-parse main").result.strip() == sha
    sandbox.git.create_branch("work", "feature")
    sandbox.git.checkout_branch("work", "feature")
    assert "feature" in sandbox.git.branches("work").branches
    assert sandbox.git.status("work").current_branch == "feature"


def test_preview_url_serves_a_port(live: dict[str, str], sandbox: Sandbox) -> None:
    if not live.get("preview_addr"):
        pytest.skip("only the devserver exposes its preview listener")
    _needs_agent(sandbox)
    port = 20000 + secrets.randbelow(20000)
    sandbox.fs.upload_file(b"preview works", f"{home(sandbox)}/www/index.html")
    session = "web"
    sandbox.process.create_session(session)
    sandbox.process.execute_session_command(
        session,
        SessionExecuteRequest(command=f"cd ~/www && exec python3 -m http.server {port}", run_async=True),
    )
    link = sandbox.get_preview_link(port)
    host = httpx.URL(link.url).host
    base = f"http://{live['preview_addr']}/index.html"

    deadline = time.monotonic() + 15
    while True:
        res = httpx.get(base, headers={"Host": host, "X-Convox-Preview-Token": link.token})
        if res.status_code == 200 or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    assert res.status_code == 200, res.text
    assert res.text == "preview works"
    assert httpx.get(base, headers={"Host": host}).status_code == 401

    signed = sandbox.create_signed_preview_url(port, expires_in_seconds=120)
    signed_host = httpx.URL(signed.url).host
    assert httpx.get(base, headers={"Host": signed_host}).status_code == 200
    sandbox.expire_signed_preview_url(port, signed.token)
    assert httpx.get(base, headers={"Host": signed_host}).status_code == 404
    sandbox.process.delete_session(session)


def test_network_allow_list(cx: Convox) -> None:
    try:
        sandbox = cx.create(CreateSandboxFromSnapshotParams(network_allow_list="8.8.8.0/24"), timeout=180)
    except ConvoxValidationError as exc:
        if exc.code == "network_limits_unavailable":
            pytest.skip("network limits are off on this console")
        raise
    with sandbox:
        assert sandbox.info.network_allow_list == "8.8.8.0/24"
        assert cx.get(sandbox.id).info.network_allow_list == "8.8.8.0/24"


def test_usage_records_runs(cx: Convox, sandbox: Sandbox) -> None:
    sandbox.process.exec("true")
    usage = cx.get_usage()
    assert usage.sandboxes >= 1
    assert any(t.target == sandbox.info.target for t in usage.by_target)


def test_metrics(sandbox: Sandbox) -> None:
    _needs_agent(sandbox)
    m = sandbox.get_metrics()
    assert m.cpu_limit > 0
    assert m.memory_limit > 0
    assert m.disk_limit > 0


def test_webhooks_deliver_signed_events(live: dict[str, str], cx: Convox) -> None:
    if "preview_addr" not in live:
        pytest.skip("the devserver accepts loopback webhook URLs; a live console does not")
    import http.server  # noqa: PLC0415

    from convox_sandbox.webhooks import verify_signature  # noqa: PLC0415

    received: list[tuple[bytes, str]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((body, self.headers["X-Convox-Signature"]))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hook = cx.webhooks.create(
        f"http://127.0.0.1:{server.server_port}/hook", events=["sandbox.created", "sandbox.state.updated"]
    )
    try:
        assert hook.secret
        with cx.create(timeout=180) as sandbox:
            sandbox_id = sandbox.id
        deadline = time.monotonic() + 15
        events: list[dict[str, object]] = []
        while time.monotonic() < deadline:
            events = [verify_signature(body, sig, hook.secret) for body, sig in received]
            states = {e["data"].get("state") for e in events if e["data"].get("id") == sandbox_id}  # type: ignore[union-attr]
            if "destroyed" in states:
                break
            time.sleep(0.2)
        types = [e["type"] for e in events]
        assert "sandbox.created" in types
        assert "sandbox.state.updated" in types
        assert all(d.state == "delivered" for d in cx.webhooks.deliveries(hook.id))
    finally:
        cx.webhooks.delete(hook.id)
        server.shutdown()
        server.server_close()


async def test_mcp_server_runs_commands(config: ConvoxConfig) -> None:
    pytest.importorskip("mcp")
    from convox_sandbox.mcp_server import create_server  # noqa: PLC0415
    from mcp.shared.memory import create_connected_server_and_client_session  # noqa: PLC0415

    async with create_connected_server_and_client_session(create_server(config)) as session:
        created = await session.call_tool("create_sandbox", {"labels": {"via": "mcp"}})
        assert not created.isError, created.content
        sid = created.structuredContent["id"]  # type: ignore[index]
        try:
            out = await session.call_tool("execute_command", {"sandbox_id": sid, "command": "echo from-mcp"})
            assert out.structuredContent["output"] == "from-mcp\n"  # type: ignore[index]
        finally:
            await session.call_tool("delete_sandbox", {"sandbox_id": sid})


def test_secret_never_enters_the_sandbox(cx: Convox) -> None:
    name = f"IT_SECRET_{secrets.token_hex(4).upper()}"
    try:
        cx.secrets.create(name, "integration-secret-value", hosts=["api.example.com"])
    except ConvoxNotFoundError:
        pytest.skip("secrets are off on this console")
    try:
        try:
            sandbox = cx.create(CreateSandboxFromSnapshotParams(secrets=[name]), timeout=180)
        except ConvoxValidationError as exc:
            if exc.code == "requires_sandbox_agent":
                pytest.skip("target has no sandbox agent")
            raise
        with sandbox:
            assert sandbox.info.secrets == [name]
            seen = sandbox.process.exec(f'printf %s "${name}"').result
            assert seen.startswith("convox-secret-"), seen
            assert "integration-secret-value" not in sandbox.process.exec("env").result
            assert sandbox.process.exec('printf %s "$HTTPS_PROXY"').result.startswith("http://127.0.0.1:")
        assert [s.name for s in cx.secrets.list() if s.name == name] == [name]
    finally:
        cx.secrets.delete(name)
