"""Integration tests run against a live sandbox API.

Either point them at a real deployment:

    CONVOX_DEPLOY_KEY=... CONVOX_API_URL=... CONVOX_TARGET=... uv run pytest -m integration

or at the console3 local devserver, which serves the real handlers with local processes as sandboxes:

    CONVOX_SANDBOX_DEVSERVER=../console3 uv run pytest -m integration

CONVOX_SANDBOX_AGENT=<sandboxd binary> serves the toolbox through the agent; CONVOX_SANDBOX_VOLUMES=1 gives
sandboxes persistent volumes.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from convox_sandbox import AsyncConvox, Convox, ConvoxConfig, Sandbox


@pytest.fixture(autouse=True)
def _sockets(socket_enabled: Any) -> None:
    """Integration tests talk to a real server."""


@pytest.fixture(scope="session")
def live(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, str]]:
    if os.environ.get("CONVOX_DEPLOY_KEY"):
        if not os.environ.get("CONVOX_API_URL"):
            pytest.skip("set CONVOX_API_URL with CONVOX_DEPLOY_KEY; the suite has no default API URL")
        yield {
            "url": os.environ["CONVOX_API_URL"],
            "deploy_key": os.environ["CONVOX_DEPLOY_KEY"],
            "roleless_key": os.environ.get("CONVOX_ROLELESS_KEY", ""),
            "target": os.environ.get("CONVOX_TARGET", ""),
        }
        return

    console = os.environ.get("CONVOX_SANDBOX_DEVSERVER")
    if not console:
        pytest.skip("set CONVOX_DEPLOY_KEY, or CONVOX_SANDBOX_DEVSERVER to a console3 checkout")
    binary = tmp_path_factory.mktemp("devserver") / "sandbox-devserver"
    subprocess.run(
        ["go", "build", "-mod=vendor", "-o", str(binary), "./cmd/sandbox-devserver"],
        cwd=Path(console).resolve(),
        check=True,
    )
    env = {**os.environ, "SESSION_KEY": secrets.token_hex(16), "TEST": "true"}
    args = [str(binary)]
    if os.environ.get("CONVOX_SANDBOX_AGENT"):
        args += ["-agent", str(Path(os.environ["CONVOX_SANDBOX_AGENT"]).resolve())]
    if os.environ.get("CONVOX_SANDBOX_VOLUMES"):
        args += ["-volumes"]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, text=True, env=env)
    assert proc.stdout is not None
    try:
        line = proc.stdout.readline()
        while line and not line.startswith("{"):
            line = proc.stdout.readline()
        # The devserver logs every request to stdout; keep draining it so a full pipe never blocks the server.
        threading.Thread(target=proc.stdout.read, daemon=True).start()
        if not line:
            pytest.fail(f"sandbox-devserver exited with {proc.wait(timeout=10)} before it was ready")
        yield json.loads(line)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


@pytest.fixture
def config(live: dict[str, str]) -> ConvoxConfig:
    return ConvoxConfig(
        deploy_key=live["deploy_key"],
        api_url=live["url"],
        target=live["target"] or None,
        request_timeout=60,
        source="convox-sandbox-integration",
    )


@pytest.fixture
def cx(config: ConvoxConfig) -> Iterator[Convox]:
    with Convox(config) as client:
        yield client


@pytest.fixture
async def acx(config: ConvoxConfig):  # type: ignore[no-untyped-def]
    async with AsyncConvox(config) as client:
        yield client


@pytest.fixture
def sandbox(cx: Convox) -> Iterator[Sandbox]:
    with cx.create(timeout=180) as sb:
        yield sb


def home(sb: Sandbox) -> str:
    return sb.process.exec('printf %s "$HOME"').result
