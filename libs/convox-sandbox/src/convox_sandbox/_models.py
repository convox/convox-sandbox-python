"""Request and response models.

Responses ignore unknown fields so a newer server never breaks an older client. Requests forbid them so a
misspelled parameter fails before it is sent.
"""

from __future__ import annotations

import os
from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from convox_sandbox._image import Image


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SandboxState(str, Enum):
    """A sandbox's lifecycle state. Values the client does not know decode to ``UNKNOWN``."""

    CREATING = "creating"
    STARTED = "started"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ARCHIVING = "archiving"
    ARCHIVED = "archived"
    DESTROYED = "destroyed"
    ERROR = "error"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, _value: object) -> SandboxState:
        return cls.UNKNOWN


class Resources(_Request):
    """Sandbox resources. CPU is in vCPU; memory and disk in GiB. Unset values use 1 / 1 / 3.

    The target sets the maximum: 4 / 8 / 10 unless a rack admin raises it, or up to a Cloud machine's
    own size. ``Target.max_resources`` from ``list_targets()`` shows it; the server refuses anything larger.
    """

    cpu: int | None = Field(default=None, ge=1)
    memory: int | None = Field(default=None, ge=1)
    disk: int | None = Field(default=None, ge=1)
    gpu: int | None = Field(default=None, ge=0, le=8)


class _CreateSandboxBaseParams(_Request):
    name: str | None = None
    target: str | None = None
    language: Literal["python", "javascript", "typescript"] | None = None
    env_vars: dict[str, str] | None = None
    labels: dict[str, str] | None = None
    public: bool | None = None
    auto_stop_interval: int | None = Field(default=None, ge=0)
    auto_archive_interval: int | None = Field(default=None, ge=0)
    auto_delete_interval: int | None = Field(default=None, ge=-1)
    ephemeral: bool | None = None
    ttl_minutes: int | None = Field(default=None, ge=0)
    network_block_all: bool | None = None
    network_allow_list: str | None = None
    otel_endpoint_override: str | None = None
    secrets: list[str] | None = None
    domain_allow_list: list[str] | None = None


class CreateSandboxFromImageParams(_CreateSandboxBaseParams):
    """Create a sandbox from a container image.

    Attributes:
        image: A pinned tag or digest (``latest``, ``stable`` and ``lts`` are rejected), or an :class:`Image`.
            An ``Image`` is built on the target the first time, cached as a snapshot, and reused after that.
        resources: CPU, memory and disk. Defaults to 1 vCPU, 1 GiB and 3 GiB.

    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    image: str | Image
    resources: Resources | None = None


class CreateSandboxFromSnapshotParams(_CreateSandboxBaseParams):
    """Create a sandbox from a snapshot. With no snapshot, the default image is used.

    Attributes:
        snapshot: A snapshot name or id, built-in (``convox-python``, ``convox-universal``, …) or your own.
        resources: CPU, memory and disk. Defaults to 1 vCPU, 1 GiB and 3 GiB. A warm pool serves the create
            only when its resources match exactly.

    """

    snapshot: str | None = None
    resources: Resources | None = None


CreateSandboxParams = CreateSandboxFromImageParams | CreateSandboxFromSnapshotParams


class SandboxInfo(_Response):
    """A sandbox as the API reports it."""

    id: str
    name: str
    state: SandboxState
    desired_state: str = ""
    target: str
    target_kind: str
    image: str = ""
    snapshot: str | None = None
    runtime_class: str | None = None
    cpu: int
    memory: int
    disk: int
    gpu: int = 0
    labels: dict[str, str] = Field(default_factory=dict)
    public: bool = False
    auto_stop_interval: int = 0
    auto_archive_interval: int = 0
    auto_delete_interval: int = -1
    ttl_minutes: int = 0
    error_reason: str | None = None
    recoverable: bool = False
    volume: bool = False
    network_block_all: bool = False
    network_allow_list: str | None = None
    otel_endpoint_override: str | None = None
    secrets: list[str] = Field(default_factory=list)
    domain_allow_list: list[str] = Field(default_factory=list)
    created_at: datetime
    last_activity_at: datetime


class TargetResources(_Response):
    """The largest sandbox a target accepts: vCPU, and GiB of memory and disk."""

    cpu: int
    memory: int
    disk: int


class Target(_Response):
    """A cloud machine or rack sandboxes can run on."""

    id: str
    kind: str
    name: str
    enabled: bool
    default: bool
    isolation: str
    runtime_class: str | None = None
    max_concurrent: int = 0
    max_resources: TargetResources | None = None


class UsageTotals(_Response):
    """Recorded sandbox pod time, weighted by resources: 2 vCPU for an hour is 7200 ``cpu_seconds``."""

    sandboxes: int
    cpu_seconds: int
    memory_gib_seconds: int
    disk_gib_seconds: int


class TargetUsage(UsageTotals):
    """Usage on one cloud machine or rack."""

    target: str
    target_kind: str


class Usage(UsageTotals):
    """The organization's sandbox usage in a window. Usage is recorded, not priced."""

    from_: datetime = Field(alias="from")
    to: datetime
    by_target: list[TargetUsage] = Field(default_factory=list)


class ExecutionArtifacts(_Response):
    """Outputs of a command besides its exit code."""

    stdout: str = ""
    charts: list[dict[str, object]] = Field(default_factory=list)


class ExecuteResponse(_Response):
    """The result of a command. A non-zero ``exit_code`` is data, not an error.

    Attributes:
        exit_code: The command's exit status; 124 when it timed out.
        result: stdout and stderr, interleaved as the command wrote them.
        truncated: The output passed the 10 MiB cap and was cut.
        timed_out: The command hit its timeout; ``result`` holds the partial output.

    """

    exit_code: int
    result: str
    truncated: bool = False
    timed_out: bool = False
    artifacts: ExecutionArtifacts | None = None


class CodeRunParams(_Request):
    """Arguments and environment for ``process.code_run``."""

    argv: list[str] | None = None
    env: dict[str, str] | None = None


class FileInfo(_Response):
    """A file-system entry."""

    name: str
    path: str
    is_dir: bool
    is_symlink: bool = False
    size: int
    mod_time: datetime
    permissions: str
    owner: str
    group: str


class Match(_Response):
    """One line found by ``fs.find_files``."""

    file: str
    line: int
    content: str


class SearchFilesResponse(_Response):
    """Paths found by ``fs.search_files``."""

    files: list[str]


class ReplaceResult(_Response):
    """The outcome for one file of ``fs.replace_in_files``."""

    file: str
    success: bool
    error: str | None = None


FileErrorCode = Literal["file_not_found", "permission_denied", "is_directory", "invalid_path"]


class FileUpload(BaseModel):
    """One file for ``fs.upload_files``.

    Attributes:
        source: The file's bytes, or a local file path to read.
        destination: The absolute path in the sandbox.
        mode: Octal permissions such as ``"0644"``; the default is 0644.

    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    source: bytes | str | os.PathLike[str]
    destination: str
    mode: str | None = Field(default=None, pattern=r"^[0-7]{3,4}$")


class FileUploadResult(_Response):
    """The outcome for one file of ``fs.upload_files``. ``error`` is ``None`` on success."""

    path: str
    error: FileErrorCode | str | None = None


class FileDownloadRequest(BaseModel):
    """One file for ``fs.download_files``.

    Attributes:
        source: The absolute path in the sandbox.
        destination: A local path to write to. When unset, the bytes are returned in memory.

    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    source: str
    destination: str | os.PathLike[str] | None = None


class FileDownloadResponse(BaseModel):
    """The outcome for one file of ``fs.download_files``, in request order.

    Attributes:
        source: The requested sandbox path.
        result: The bytes, or the local path written, or ``None`` on error.
        error: An error code such as ``file_not_found``, or ``None`` on success.

    """

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    source: str
    result: bytes | str | None = None
    error: FileErrorCode | str | None = None


class SessionExecuteRequest(_Request):
    """A command for ``process.execute_session_command``.

    Attributes:
        command: The command, run by ``/bin/sh``. The session's working directory and exported variables carry
            over between commands.
        run_async: Return immediately with ``cmd_id`` instead of waiting for the command.

    """

    command: str
    run_async: bool = False


class SessionExecuteResponse(_Response):
    """The result of a session command. ``exit_code`` and ``output`` are ``None`` for async commands."""

    cmd_id: str
    exit_code: int | None = None
    output: str | None = None


class SessionCommand(_Response):
    """A command run in a session. ``exit_code`` is ``None`` while it runs."""

    id: str
    command: str
    exit_code: int | None = None


class Session(_Response):
    """A session: a working directory and environment shared by the commands run in it."""

    session_id: str
    created_at: datetime
    commands: list[SessionCommand] = Field(default_factory=list)


class FileStatus(_Response):
    """One file in ``git.status``: its staging and worktree states, such as ``Modified`` or ``Untracked``.

    ``extra`` holds the original name of a renamed file.
    """

    name: str
    staging: str
    worktree: str
    extra: str = ""


class GitStatus(_Response):
    """A repository's branch and changed files."""

    current_branch: str
    ahead: int = 0
    behind: int = 0
    branch_published: bool = False
    file_status: list[FileStatus] = Field(default_factory=list)


class GitCommitResponse(_Response):
    """The commit ``git.commit`` made."""

    sha: str


class ListBranchResponse(_Response):
    """A repository's local branches."""

    branches: list[str] = Field(default_factory=list)


class PortPreviewUrl(_Response):
    """A port's preview URL.

    Send ``token`` in the ``X-Convox-Preview-Token`` header; public sandboxes need none.
    """

    url: str
    token: str
    port: int = 0


class SignedPortPreviewUrl(_Response):
    """A preview URL that needs no header, until ``expires_at`` or until it is revoked."""

    url: str
    token: str
    port: int = 0
    expires_at: datetime


class SshAccess(_Response):
    """SSH access to a sandbox.

    ``command`` opens a shell when the key is loaded in your ssh agent or passed with ``-i``; ``proxy`` is the
    ssh ProxyCommand on its own. ``private_key`` is set only when the server generated the key pair, and is
    returned only this once.
    """

    token: str = Field(repr=False)
    sandbox_id: str
    expires_at: datetime
    user: str = "convox"
    proxy: str = ""
    command: str = Field(default="", repr=False)
    private_key: str | None = Field(default=None, repr=False)


class SshAccessValidation(_Response):
    """Whether an SSH access token still opens its sandbox."""

    valid: bool
    expires_at: datetime | None = None


class PtySize(_Request):
    """A terminal's size in character cells."""

    rows: int = Field(default=24, ge=1, le=1000)
    cols: int = Field(default=80, ge=1, le=1000)


class PtySessionInfo(_Response):
    """A terminal. ``exit_code`` is ``None`` while it runs."""

    id: str
    cwd: str = ""
    cols: int
    rows: int
    created_at: datetime
    active: bool
    exit_code: int | None = None


class PtyResult(_Response):
    """How a terminal ended: its exit code, or why the connection ended without one."""

    exit_code: int | None = None
    error: str | None = None


class SnapshotState(str, Enum):
    """A snapshot's state. Values the client does not know decode to ``UNKNOWN``."""

    BUILDING = "building"
    ACTIVE = "active"
    ERROR = "error"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, _value: object) -> SnapshotState:
        return cls.UNKNOWN


class SnapshotTarget(_Response):
    """One target's copy of a built snapshot. Rack registries are not shared; each target builds its own."""

    target: str
    target_kind: str
    state: SnapshotState
    build_id: str | None = None
    image: str | None = None
    error: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None


class SnapshotInfo(_Response):
    """A snapshot: a built-in or registry image, an image built from an :class:`Image`, or a sandbox's files.

    Attributes:
        kind: ``image``, or ``fs`` for a snapshot of a sandbox's home directory.
        target: Where the build context or archive is stored.
        targets: Each target's build of an image snapshot.

    """

    id: str
    name: str
    kind: str
    state: SnapshotState
    error_reason: str | None = None
    image: str | None = None
    builtin: bool = False
    agent: bool = False
    size: int = 0
    context_hash: str | None = None
    dockerfile: str | None = None
    source_sandbox: str | None = None
    target: str | None = None
    target_kind: str | None = None
    targets: list[SnapshotTarget] = Field(default_factory=list)
    created_at: datetime | None = None


class CreateSnapshotParams(_Request):
    """Create a snapshot from a registry image or an :class:`Image`.

    Attributes:
        name: 1-63 letters, digits, ``.``, ``_`` or ``-``. Names starting with ``convox-`` are reserved.
        image: A pinned registry image, registered without a build, or an ``Image`` to build.
        target: Where to build an ``Image`` first; other targets build it when a sandbox there first uses it.

    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    name: str
    image: str | Image
    target: str | None = None


class CreateWarmPoolParams(_Request):
    """Keep sandboxes started on a target so creates that match return at once.

    A create claims a warm sandbox only when its target, snapshot and resources equal the pool's and it
    passes no ``env_vars``.

    Attributes:
        target: Defaults like :meth:`Convox.create`.
        snapshot: An image snapshot name or id; unset keeps the default image warm.
        resources: Must equal the creates you want served. Defaults to 1 vCPU, 1 GiB and 3 GiB.
        min: Sandboxes kept warm.
        max: The most kept, warm or starting. Defaults to ``min``.
        max_age_minutes: Unclaimed sandboxes older than this are replaced. Defaults to a day.

    """

    target: str | None = None
    snapshot: str | None = None
    resources: Resources | None = None
    min: int = Field(ge=0)
    max: int | None = Field(default=None, ge=1)
    max_age_minutes: int | None = Field(default=None, ge=10)


class WarmPoolInfo(_Response):
    """A warm pool and how many of its sandboxes are ready (``warm``) or starting (``warming``)."""

    id: str
    target: str
    target_kind: str
    snapshot: str = ""
    cpu: int
    memory: int
    disk: int
    gpu: int = 0
    min: int
    max: int
    max_age_minutes: int
    warm: int = 0
    warming: int = 0
    last_error: str | None = None
    created_at: datetime | None = None


WebhookEvent = Literal[
    "sandbox.created",
    "sandbox.state.updated",
    "snapshot.created",
    "snapshot.state.updated",
    "snapshot.removed",
]


class WebhookInfo(_Response):
    """An endpoint that receives sandbox and snapshot events.

    ``secret`` is set only on the value :meth:`AsyncWebhookService.create` returns; store it to verify
    deliveries with :func:`convox_sandbox.webhooks.verify_signature`.
    """

    id: str
    url: str
    description: str = ""
    events: list[str] = Field(default_factory=list)
    enabled: bool = True
    secret: str | None = None
    created_at: datetime
    updated_at: datetime


class WebhookDelivery(_Response):
    """One event sent, or still to be sent, to a webhook."""

    id: str
    webhook_id: str
    event_id: str
    event_type: str
    state: Literal["pending", "delivered", "failed"]
    attempts: int
    last_status: int
    last_error: str = ""
    next_attempt_at: datetime | None = None
    payload: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class SandboxMetrics(_Response):
    """A sandbox's resource use. Utilizations are percentages of the limit; sizes are bytes.

    In OpenTelemetry terms the fields are ``convox.sandbox.cpu.utilization``, ``convox.sandbox.memory.usage``
    and so on.
    """

    timestamp: datetime
    cpu_utilization: float
    cpu_limit: float
    memory_usage: int
    memory_limit: int
    memory_utilization: float
    disk_usage: int
    disk_limit: int
    disk_utilization: float
    disk_approximate: bool = False


class SecretInfo(_Response):
    """A secret sandboxes can use without seeing it. The value is never returned."""

    name: str
    hosts: list[str]
    created_at: datetime
    updated_at: datetime
