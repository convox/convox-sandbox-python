from __future__ import annotations

import json

import pytest
import respx
from convox_sandbox import AsyncConvox, Convox

from .conftest import API, SB, SID, sandbox_json


@pytest.fixture
def cx() -> Convox:
    return Convox(deploy_key="secret-key", api_url=API)


ACCESS = {
    "token": "a" * 32,
    "sandbox_id": SID,
    "expires_at": "2026-11-06T11:00:00Z",
    "user": "convox",
    "proxy": f"convox sandbox proxy {SID} --token {'a' * 32} --api-url {API}",
    "command": f'ssh -o ProxyCommand="..." convox@{SID}',
}


def test_create_validate_revoke(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    created = api.post(f"{SB}/ssh-access").respond(200, json={**ACCESS, "private_key": "-----BEGIN"})
    api.get(f"{SB}/ssh-access/{'a' * 32}").respond(
        200, json={"valid": True, "expires_at": "2026-11-06T11:00:00Z"}
    )
    revoked = api.delete(f"{SB}/ssh-access/{'a' * 32}").respond(200, json={"token": "a" * 32})
    sandbox = cx.get(SID)

    access = sandbox.create_ssh_access(30)
    assert json.loads(created.calls.last.request.content) == {"expires_in_minutes": 30}
    assert access.private_key == "-----BEGIN"
    assert access.user == "convox"

    sandbox.create_ssh_access(public_key="ssh-ed25519 AAAA me")
    assert json.loads(created.calls.last.request.content) == {"public_key": "ssh-ed25519 AAAA me"}

    assert sandbox.validate_ssh_access(access.token).valid is True
    sandbox.revoke_ssh_access(access.token)
    assert revoked.called


async def test_async_ssh(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.get(f"{SB}/ssh-access/x").respond(200, json={"valid": False})
    async with AsyncConvox(deploy_key="secret-key", api_url=API) as cx:
        sandbox = await cx.get(SID)
        assert (await sandbox.validate_ssh_access("x")).valid is False


def test_ssh_access_repr_hides_secrets() -> None:
    from convox_sandbox import SshAccess  # noqa: PLC0415

    access = SshAccess(
        token="tok-secret",  # noqa: S106 - a fake token
        sandbox_id="s",
        expires_at="2026-01-01T00:00:00Z",
        private_key="KEY",
        command="X=tok-secret ssh",
    )  # type: ignore[arg-type]
    assert "tok-secret" not in repr(access)
    assert "KEY" not in repr(access)
