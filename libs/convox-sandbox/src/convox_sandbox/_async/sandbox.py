"""A sandbox handle."""

from __future__ import annotations

import contextlib
import uuid
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from convox_sandbox._async.fs import AsyncFileSystem
from convox_sandbox._async.git import AsyncGit
from convox_sandbox._async.process import AsyncProcess
from convox_sandbox._errors import ConvoxNotFoundError
from convox_sandbox._models import (
    PortPreviewUrl,
    SandboxInfo,
    SandboxMetrics,
    SandboxState,
    SignedPortPreviewUrl,
    SnapshotInfo,
    SshAccess,
    SshAccessValidation,
)

if TYPE_CHECKING:
    from datetime import datetime
    from types import TracebackType

    from convox_sandbox._async.client import AsyncConvox


class AsyncSandbox:
    """One sandbox. As a context manager it deletes the sandbox on exit.

    Attributes:
        process: Run commands and code.
        fs: Read and write files.
        git: Clone, commit, push and pull repositories.

    """

    def __init__(self, client: AsyncConvox, info: SandboxInfo, language: str = "python") -> None:
        """Wrap sandbox data returned by the API."""
        self._client = client
        self._info = info
        self._language = language
        self.process = AsyncProcess(client._http, info.id, language)
        self.fs = AsyncFileSystem(client._http, info.id)
        self.git = AsyncGit(client._http, info.id)

    def __repr__(self) -> str:
        """Show the id, name and state."""
        return f"AsyncSandbox(id={self.id!r}, name={self.name!r}, state={self.state.value!r})"

    @property
    def info(self) -> SandboxInfo:
        """The data last read from the API."""
        return self._info

    @property
    def id(self) -> str:
        """The sandbox id."""
        return self._info.id

    @property
    def name(self) -> str:
        """The sandbox name, unique within the organization."""
        return self._info.name

    @property
    def state(self) -> SandboxState:
        """The state as of the last refresh."""
        return self._info.state

    @property
    def target(self) -> str:
        """The cloud machine or rack the sandbox runs on."""
        return self._info.target

    @property
    def labels(self) -> dict[str, str]:
        """The sandbox labels."""
        return dict(self._info.labels)

    @property
    def cpu(self) -> int:
        """VCPU."""
        return self._info.cpu

    @property
    def memory(self) -> int:
        """Memory in GiB."""
        return self._info.memory

    @property
    def disk(self) -> int:
        """Disk in GiB."""
        return self._info.disk

    @property
    def snapshot(self) -> str | None:
        """The id of the snapshot the sandbox was made from."""
        return self._info.snapshot

    @property
    def image(self) -> str:
        """The image the sandbox runs."""
        return self._info.image

    @property
    def auto_stop_interval(self) -> int:
        """Minutes of inactivity before the sandbox stops; 0 when disabled."""
        return self._info.auto_stop_interval

    @property
    def auto_delete_interval(self) -> int:
        """Minutes stopped before deletion; -1 when disabled, 0 to delete on stop."""
        return self._info.auto_delete_interval

    @property
    def volume(self) -> bool:
        """Whether the home directory lives on a persistent volume that survives stop and start."""
        return self._info.volume

    @property
    def auto_archive_interval(self) -> int:
        """Minutes stopped before a sandbox with a volume is archived; 0 when disabled."""
        return self._info.auto_archive_interval

    @property
    def error_reason(self) -> str | None:
        """Why the sandbox is in the error state."""
        return self._info.error_reason

    @property
    def created_at(self) -> datetime:
        """When the sandbox was created."""
        return self._info.created_at

    @property
    def _url(self) -> str:
        return f"/apis/v1/sandboxes/{quote(self.id, safe='')}"

    def _update(self, data: Any) -> None:  # noqa: ANN401
        self._info = SandboxInfo.model_validate(data)

    async def refresh_data(self) -> None:
        """Re-read the sandbox from the API."""
        response = await self._client._http.request("GET", self._url, retry=True)
        self._update(response.json())

    async def start(self, timeout: float = 60) -> None:
        """Start a stopped sandbox and wait until it is started. ``timeout=0`` waits without limit."""
        await self._client.start(self, timeout=timeout)

    async def stop(self, timeout: float = 60) -> None:
        """Stop the sandbox and wait until it is stopped.

        A sandbox with a persistent volume keeps its home directory on the volume; one without archives it.
        """
        await self._client.stop(self, timeout=timeout)

    async def archive(self, timeout: float = 600) -> None:
        """Move a stopped sandbox's home directory to object storage and wait until it is archived.

        An archived sandbox holds no volume. :meth:`start` restores it, which takes longer than starting a
        stopped one. A sandbox without a persistent volume is already archived while stopped, so this returns
        at once. ``timeout=0`` waits without limit.
        """
        await self._client.archive(self, timeout=timeout)

    async def delete(self, timeout: float = 60) -> None:
        """Delete the sandbox."""
        await self._client.delete(self, timeout=timeout)

    async def wait_for_sandbox_start(self, timeout: float = 60) -> None:
        """Wait until the sandbox is started."""
        await self._client._wait(self, {SandboxState.STARTED}, timeout)

    async def wait_for_sandbox_stop(self, timeout: float = 60) -> None:
        """Wait until the sandbox is stopped."""
        await self._client._wait(
            self, {SandboxState.STOPPED, SandboxState.ARCHIVED, SandboxState.DESTROYED}, timeout
        )

    async def get_metrics(self) -> SandboxMetrics:
        """Return CPU, memory and disk use, sampled over 200 ms.

        Metrics need the sandbox agent, which runs in Convox built-in sandbox images.
        """
        response = await self._client._http.request("GET", f"{self._url}/toolbox/metrics", retry=True)
        return SandboxMetrics.model_validate(response.json())

    async def get_preview_link(self, port: int) -> PortPreviewUrl:
        """Return the URL that reaches ``port`` in the sandbox, and the token to send with it.

        Requests need the ``X-Convox-Preview-Token: <token>`` header unless the sandbox is public.
        Preview URLs need the sandbox agent, which runs in Convox built-in sandbox images.
        """
        response = await self._client._http.request(
            "GET", f"{self._url}/ports/{int(port)}/preview-url", retry=True
        )
        return PortPreviewUrl.model_validate(response.json())

    async def create_signed_preview_url(
        self, port: int, expires_in_seconds: int | None = None
    ) -> SignedPortPreviewUrl:
        """Return a URL that reaches ``port`` without a header.

        It works for ``expires_in_seconds`` (60 by default, a day at most) or until it is revoked.
        """
        params = {"expires_in_seconds": str(expires_in_seconds)} if expires_in_seconds else None
        response = await self._client._http.request(
            "POST", f"{self._url}/ports/{int(port)}/signed-preview-url", params=params
        )
        return SignedPortPreviewUrl.model_validate(response.json())

    async def expire_signed_preview_url(self, port: int, token: str) -> None:
        """Revoke a signed preview URL at once."""
        await self._client._http.request(
            "DELETE", f"{self._url}/ports/{int(port)}/signed-preview-url/{quote(token, safe='')}", retry=True
        )

    async def create_ssh_access(
        self, expires_in_minutes: int | None = None, public_key: str | None = None
    ) -> SshAccess:
        """Allow SSH into the sandbox for ``expires_in_minutes`` (60 by default, a day at most).

        Without ``public_key`` a key pair is generated and its private key returned in ``private_key``. The
        ``convox sandbox ssh`` and ``convox sandbox ssh-config`` CLI commands do all of this for you.
        """
        body: dict[str, Any] = {}
        if expires_in_minutes:
            body["expires_in_minutes"] = expires_in_minutes
        if public_key:
            body["public_key"] = public_key
        response = await self._client._http.request("POST", f"{self._url}/ssh-access", json=body)
        return SshAccess.model_validate(response.json())

    async def validate_ssh_access(self, token: str) -> SshAccessValidation:
        """Report whether an SSH access token still opens the sandbox."""
        response = await self._client._http.request(
            "GET", f"{self._url}/ssh-access/{quote(token, safe='')}", retry=True
        )
        return SshAccessValidation.model_validate(response.json())

    async def revoke_ssh_access(self, token: str) -> None:
        """Revoke an SSH access token. Sessions already open stay open until they end."""
        await self._client._http.request(
            "DELETE", f"{self._url}/ssh-access/{quote(token, safe='')}", retry=True
        )

    async def set_labels(self, labels: dict[str, str]) -> dict[str, str]:
        """Replace the sandbox labels and return them."""
        response = await self._client._http.request(
            "PUT", f"{self._url}/labels", json={"labels": labels}, retry=True
        )
        self._update(response.json())
        return self.labels

    async def set_autostop_interval(self, interval: int) -> None:
        """Set minutes of inactivity before the sandbox stops; 0 disables auto-stop."""
        response = await self._client._http.request(
            "PUT", f"{self._url}/autostop", json={"interval": interval}, retry=True
        )
        self._update(response.json())

    async def set_auto_delete_interval(self, interval: int) -> None:
        """Set minutes stopped before deletion; -1 disables it and 0 deletes on stop."""
        response = await self._client._http.request(
            "PUT", f"{self._url}/autodelete", json={"interval": interval}, retry=True
        )
        self._update(response.json())

    async def snapshot_fs(self, name: str) -> SnapshotInfo:
        """Save the sandbox's home directory as a snapshot.

        New sandboxes from the snapshot start with these files, on the image this sandbox runs. Files outside
        ``$HOME``, such as system packages, are not saved; build those into an :class:`Image`.

        Example:
            >>> await sandbox.snapshot_fs("trained-model")
            >>> clone = await cx.create(CreateSandboxFromSnapshotParams(snapshot="trained-model"))

        """
        response = await self._client._http.request(
            "POST",
            f"{self._url}/snapshot",
            json={"name": name},
            headers={"Idempotency-Key": str(uuid.uuid4())},
            retry=True,
        )
        return SnapshotInfo.model_validate(response.json())

    async def __aenter__(self) -> AsyncSandbox:
        """Use the sandbox; it is deleted on exit."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Delete the sandbox, ignoring one that is already gone."""
        with contextlib.suppress(ConvoxNotFoundError):
            await self.delete()
