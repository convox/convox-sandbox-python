"""Live backend for the standard tests: a real deployment, or the console3 devserver.

CONVOX_DEPLOY_KEY=... CONVOX_API_URL=... CONVOX_TARGET=... uv run pytest -m integration
CONVOX_SANDBOX_DEVSERVER=../../../console3 uv run pytest -m integration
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
from convox_sandbox import Convox, ConvoxConfig

from langchain_convox import create_client


@pytest.fixture(autouse=True)
def _sockets(socket_enabled: Any) -> None:
    """The standard tests talk to a live API."""


@pytest.fixture(scope="session")
def convox_client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Convox]:
    if os.environ.get("CONVOX_DEPLOY_KEY"):
        if not os.environ.get("CONVOX_API_URL"):
            pytest.skip("set CONVOX_API_URL with CONVOX_DEPLOY_KEY; the suite has no default API URL")
        with create_client(ConvoxConfig(request_timeout=60)) as client:
            yield client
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
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, text=True, env=env)
    assert proc.stdout is not None
    try:
        line = proc.stdout.readline()
        while line and not line.startswith("{"):
            line = proc.stdout.readline()
        # The devserver logs every request to stdout; keep draining it so a full pipe never blocks the server.
        threading.Thread(target=proc.stdout.read, daemon=True).start()
        if not line:
            pytest.fail("sandbox-devserver exited before it was ready")
        info = json.loads(line)
        cfg = ConvoxConfig(deploy_key=info["deploy_key"], api_url=info["url"], request_timeout=60)
        with create_client(cfg) as client:
            yield client
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


# deepagents 0.7.x and langchain-tests 1.1.9 (the latest of each) disagree on two behaviours that
# live entirely in BaseSandbox, which this backend does not override: glob returns absolute paths
# (deepagents does this on purpose so permission deny rules cannot be bypassed) and write overwrites
# an existing file. Every BaseSandbox backend fails these tests with this pair. Non-strict, so they
# report XPASS once upstream reconciles them and can be removed.
_GLOB = "glob returns absolute paths in deepagents 0.7.x; the test expects names"
UPSTREAM_DRIFT = {
    "test_glob": _GLOB,
    "test_glob_basic_pattern": _GLOB,
    "test_glob_with_directories": _GLOB,
    "test_glob_hidden_files_explicitly": _GLOB,
    "test_glob_with_character_class": _GLOB,
    "test_glob_with_question_mark": _GLOB,
    "test_write_existing_file_fails": "BaseSandbox.write overwrites existing files in deepagents 0.7.x",
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        reason = UPSTREAM_DRIFT.get(item.name)
        if reason and "TestConvoxSandboxStandard" in item.nodeid:
            item.add_marker(pytest.mark.xfail(reason=f"upstream drift: {reason}", strict=False))
