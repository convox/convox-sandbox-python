"""Convox Sandboxes: isolated Linux sandboxes for AI agents, on Convox Cloud machines and your own racks.

Example:
    >>> from convox_sandbox import Convox
    >>> cx = Convox()  # CONVOX_DEPLOY_KEY, CONVOX_API_URL and CONVOX_TARGET from the environment
    >>> sandbox = cx.create()
    >>> print(sandbox.process.exec("echo 'Hello, World!'").result)
    >>> sandbox.delete()

"""

import logging

from convox_sandbox import network
from convox_sandbox._async.client import AsyncConvox
from convox_sandbox._async.fs import AsyncFileSystem
from convox_sandbox._async.git import AsyncGit
from convox_sandbox._async.process import AsyncProcess
from convox_sandbox._async.pty import AsyncPtyHandle
from convox_sandbox._async.sandbox import AsyncSandbox
from convox_sandbox._async.secret import AsyncSecretService
from convox_sandbox._async.snapshot import AsyncSnapshotService
from convox_sandbox._async.warm_pool import AsyncWarmPoolService
from convox_sandbox._async.webhook import AsyncWebhookService
from convox_sandbox._config import ConvoxConfig, __version__
from convox_sandbox._errors import (
    ConvoxAPIError,
    ConvoxAuthError,
    ConvoxConflictError,
    ConvoxConnectionError,
    ConvoxError,
    ConvoxNotFoundError,
    ConvoxRateLimitError,
    ConvoxServerError,
    ConvoxTimeoutError,
    ConvoxValidationError,
)
from convox_sandbox._image import Image
from convox_sandbox._models import (
    CodeRunParams,
    CreateSandboxFromImageParams,
    CreateSandboxFromSnapshotParams,
    CreateSnapshotParams,
    CreateWarmPoolParams,
    ExecuteResponse,
    ExecutionArtifacts,
    FileDownloadRequest,
    FileDownloadResponse,
    FileInfo,
    FileStatus,
    FileUpload,
    FileUploadResult,
    GitCommitResponse,
    GitStatus,
    ListBranchResponse,
    Match,
    PortPreviewUrl,
    PtyResult,
    PtySessionInfo,
    PtySize,
    ReplaceResult,
    Resources,
    SandboxInfo,
    SandboxMetrics,
    SandboxState,
    SearchFilesResponse,
    SecretInfo,
    Session,
    SessionCommand,
    SessionExecuteRequest,
    SessionExecuteResponse,
    SignedPortPreviewUrl,
    SnapshotInfo,
    SnapshotState,
    SnapshotTarget,
    SshAccess,
    SshAccessValidation,
    Target,
    TargetResources,
    TargetUsage,
    Usage,
    UsageTotals,
    WarmPoolInfo,
    WebhookDelivery,
    WebhookEvent,
    WebhookInfo,
)
from convox_sandbox._sync.client import Convox
from convox_sandbox._sync.fs import FileSystem
from convox_sandbox._sync.git import Git
from convox_sandbox._sync.process import Process
from convox_sandbox._sync.pty import PtyHandle
from convox_sandbox._sync.sandbox import Sandbox
from convox_sandbox._sync.secret import SecretService
from convox_sandbox._sync.snapshot import SnapshotService
from convox_sandbox._sync.warm_pool import WarmPoolService
from convox_sandbox._sync.webhook import WebhookService

logging.getLogger("convox_sandbox").addHandler(logging.NullHandler())

__all__ = [
    "AsyncConvox",
    "AsyncFileSystem",
    "AsyncGit",
    "AsyncProcess",
    "AsyncPtyHandle",
    "AsyncSandbox",
    "AsyncSecretService",
    "AsyncSnapshotService",
    "AsyncWarmPoolService",
    "AsyncWebhookService",
    "CodeRunParams",
    "Convox",
    "ConvoxAPIError",
    "ConvoxAuthError",
    "ConvoxConfig",
    "ConvoxConflictError",
    "ConvoxConnectionError",
    "ConvoxError",
    "ConvoxNotFoundError",
    "ConvoxRateLimitError",
    "ConvoxServerError",
    "ConvoxTimeoutError",
    "ConvoxValidationError",
    "CreateSandboxFromImageParams",
    "CreateSandboxFromSnapshotParams",
    "CreateSnapshotParams",
    "CreateWarmPoolParams",
    "ExecuteResponse",
    "ExecutionArtifacts",
    "FileDownloadRequest",
    "FileDownloadResponse",
    "FileInfo",
    "FileStatus",
    "FileSystem",
    "FileUpload",
    "FileUploadResult",
    "Git",
    "GitCommitResponse",
    "GitStatus",
    "Image",
    "ListBranchResponse",
    "Match",
    "PortPreviewUrl",
    "Process",
    "PtyHandle",
    "PtyResult",
    "PtySessionInfo",
    "PtySize",
    "ReplaceResult",
    "Resources",
    "Sandbox",
    "SandboxInfo",
    "SandboxMetrics",
    "SandboxState",
    "SearchFilesResponse",
    "SecretInfo",
    "SecretService",
    "Session",
    "SessionCommand",
    "SessionExecuteRequest",
    "SessionExecuteResponse",
    "SignedPortPreviewUrl",
    "SnapshotInfo",
    "SnapshotService",
    "SnapshotState",
    "SnapshotTarget",
    "SshAccess",
    "SshAccessValidation",
    "Target",
    "TargetResources",
    "TargetUsage",
    "Usage",
    "UsageTotals",
    "WarmPoolInfo",
    "WarmPoolService",
    "WebhookDelivery",
    "WebhookEvent",
    "WebhookInfo",
    "WebhookService",
    "__version__",
    "network",
]
