from __future__ import annotations

import pytest
import respx
from convox_sandbox import AsyncConvox, Convox, ConvoxNotFoundError

from .conftest import API, SB, SID, error_json, sandbox_json


@pytest.fixture
def cx() -> Convox:
    return Convox(deploy_key="secret-key", api_url=API)


def test_preview_links(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.get(f"{SB}/ports/3000/preview-url").respond(
        200, json={"url": f"https://3000-{SID}.preview.convox.cloud", "token": "t" * 40, "port": 3000}
    )
    signed = api.post(f"{SB}/ports/3000/signed-preview-url").respond(
        200,
        json={
            "url": "https://3000-" + "a" * 32 + ".preview.convox.cloud",
            "token": "a" * 32,
            "port": 3000,
            "expires_at": "2026-11-06T10:05:00Z",
        },
    )
    expired = api.delete(f"{SB}/ports/3000/signed-preview-url/{'a' * 32}").respond(
        200, json={"token": "a" * 32, "port": 3000}
    )
    sandbox = cx.get(SID)

    link = sandbox.get_preview_link(3000)
    assert link.url.startswith("https://3000-")
    assert link.token == "t" * 40

    url = sandbox.create_signed_preview_url(3000, expires_in_seconds=300)
    assert signed.calls.last.request.url.params["expires_in_seconds"] == "300"
    assert url.token == "a" * 32
    assert url.expires_at.year == 2026

    sandbox.create_signed_preview_url(3000)
    assert "expires_in_seconds" not in signed.calls.last.request.url.params

    sandbox.expire_signed_preview_url(3000, url.token)
    assert expired.called


def test_preview_disabled(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.get(f"{SB}/ports/3000/preview-url").respond(404, json=error_json("preview_disabled", "off"))
    with pytest.raises(ConvoxNotFoundError) as exc:
        cx.get(SID).get_preview_link(3000)
    assert exc.value.code == "preview_disabled"


async def test_async_preview(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.get(f"{SB}/ports/8080/preview-url").respond(200, json={"url": "u", "token": "t", "port": 8080})
    async with AsyncConvox(deploy_key="secret-key", api_url=API) as cx:
        sandbox = await cx.get(SID)
        assert (await sandbox.get_preview_link(8080)).token == "t"  # noqa: S105 - a fake token
