from __future__ import annotations

import io
import tarfile

import httpx
import pytest
from convox_sandbox import ConvoxAPIError, ConvoxError, ConvoxRateLimitError
from convox_sandbox._async._http import raise_for_error
from convox_sandbox._retry import MAX_DELAY, backoff, parse_retry_after
from convox_sandbox._tar import read_download_tar


def test_backoff_has_full_jitter_and_a_cap() -> None:
    for attempt in range(1, 10):
        delay = backoff(attempt)
        assert 0 <= delay <= MAX_DELAY
    assert backoff(1, retry_after=3) == 3
    assert backoff(1, retry_after=600) == 60, "a server cannot park the client for long"


def test_parse_retry_after() -> None:
    assert parse_retry_after("7") == 7
    assert parse_retry_after(None) is None
    assert parse_retry_after("Wed, 21 Oct 2026 07:28:00 GMT") is None
    assert parse_retry_after("-1") == 0


def test_raise_for_error_without_envelope() -> None:
    raise_for_error(httpx.Response(200))
    with pytest.raises(ConvoxAPIError) as exc:
        raise_for_error(
            httpx.Response(502, text="bad gateway from the load balancer", headers={"X-Request-Id": "lb-1"})
        )
    assert exc.value.message == "bad gateway from the load balancer"
    assert exc.value.request_id == "lb-1"
    assert "status=502" in str(exc.value)

    with pytest.raises(ConvoxRateLimitError) as rl:
        raise_for_error(
            httpx.Response(
                429,
                json={"error": {"code": "rate_limited", "message": "slow", "request_id": "r"}},
                headers={"Retry-After": "2"},
            )
        )
    assert rl.value.retry_after == 2

    with pytest.raises(ConvoxAPIError) as other:
        raise_for_error(httpx.Response(418, json={"unexpected": True}))
    assert type(other.value) is ConvoxAPIError


def _tar(members: dict[str, bytes], links: dict[str, str] | None = None) -> io.BytesIO:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.LNKTYPE
            info.linkname = target
            tf.addfile(info)
    buf.seek(0)
    return buf


def test_download_tar_requires_manifest_first() -> None:
    with pytest.raises(ConvoxError, match="manifest"):
        read_download_tar(_tar({"a": b"1"}))


def test_download_tar_resolves_hard_links() -> None:
    manifest = b'[{"path": "/a", "member": "a"}, {"path": "/l", "member": "l"}]'
    got_manifest, members = read_download_tar(
        _tar({".convox/manifest.json": manifest, "a": b"same"}, {"l": "a"})
    )
    assert len(got_manifest) == 2
    assert members["l"] == b"same", "a hard-linked member reads as its target's content"
