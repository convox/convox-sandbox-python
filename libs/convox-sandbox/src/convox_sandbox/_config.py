"""Client configuration and its resolution from arguments and the environment."""

from __future__ import annotations

import os
import platform
import sys
from importlib.metadata import PackageNotFoundError, version

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from convox_sandbox._errors import ConvoxAuthError

DEFAULT_API_URL = "https://console.convox.com"
ENV_DEPLOY_KEY = "CONVOX_DEPLOY_KEY"
ENV_API_URL = "CONVOX_API_URL"
ENV_TARGET = "CONVOX_TARGET"


def _package_version() -> str:
    try:
        return version("convox-sandbox")
    except PackageNotFoundError:  # pragma: no cover - only when running from a source tree
        return "0.0.0"


__version__ = _package_version()


class ConvoxConfig(BaseModel):
    """Settings for a Convox sandbox client.

    Every field left unset falls back to the environment (``CONVOX_DEPLOY_KEY``, ``CONVOX_API_URL``,
    ``CONVOX_TARGET``) and then to the defaults.

    Attributes:
        deploy_key: A Convox deploy key whose role grants sandbox access. Redacted in ``repr`` and logs.
        api_url: The Convox Console URL.
        target: The cloud machine or rack sandboxes run on when a create call names none.
        request_timeout: Seconds allowed for each HTTP request.
        max_retries: Retries for idempotent requests after transient failures.
        source: Identifies an integration in the User-Agent, e.g. ``"langchain-convox/0.1.0"``.

    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    deploy_key: SecretStr | None = None
    api_url: str | None = None
    target: str | None = None
    request_timeout: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=10)
    source: str | None = None

    @field_validator("api_url")
    @classmethod
    def _strip_slash(cls, v: str | None) -> str | None:
        return v.rstrip("/") if v else v


class ResolvedConfig(BaseModel):
    """A configuration with every value settled. Internal."""

    model_config = ConfigDict(frozen=True)

    deploy_key: SecretStr
    api_url: str
    target: str | None
    request_timeout: float
    max_retries: int
    source: str | None

    @property
    def user_agent(self) -> str:
        """The User-Agent sent with every request."""
        ua = (
            f"convox-sandbox-python/{__version__} "
            f"python/{sys.version_info.major}.{sys.version_info.minor} {platform.system().lower()}"
        )
        if self.source:
            ua += f" ({self.source})"
        return ua


def resolve_config(
    config: ConvoxConfig | None,
    *,
    deploy_key: str | None = None,
    api_url: str | None = None,
    target: str | None = None,
) -> ResolvedConfig:
    """Resolve arguments, then ``config``, then the environment, then defaults.

    Raises:
        ConvoxAuthError: No deploy key was found anywhere. Raised before any network call.

    """
    cfg = config or ConvoxConfig()
    key = (
        deploy_key
        or (cfg.deploy_key.get_secret_value() if cfg.deploy_key else None)
        or os.environ.get(ENV_DEPLOY_KEY)
    )
    if not key:
        raise ConvoxAuthError(
            "missing deploy key: pass deploy_key, set ConvoxConfig(deploy_key=...), or set "
            f"{ENV_DEPLOY_KEY} to a Convox deploy key with sandbox access",
            code="missing_deploy_key",
        )
    url = api_url or cfg.api_url or os.environ.get(ENV_API_URL) or DEFAULT_API_URL
    return ResolvedConfig(
        deploy_key=SecretStr(key),
        api_url=url.rstrip("/"),
        target=target or cfg.target or os.environ.get(ENV_TARGET) or None,
        request_timeout=cfg.request_timeout,
        max_retries=cfg.max_retries,
        source=cfg.source,
    )
