"""The exceptions the SDK raises.

Only transport and platform failures raise. A command that exits non-zero is a normal return value.
"""

from __future__ import annotations

from typing import Any


class ConvoxError(Exception):
    """Base class for every error this SDK raises."""


class ConvoxAPIError(ConvoxError):
    """The sandbox API returned an error. The server's message is kept verbatim.

    Attributes:
        status_code: The HTTP status, or ``None`` for an error raised before any request.
        code: The API's stable error code, such as ``sandbox_not_found``.
        message: The server's message.
        request_id: The API request id, useful when contacting support.

    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str = "error",
        request_id: str | None = None,
    ) -> None:
        """Create an API error."""
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.request_id = request_id

    def __str__(self) -> str:
        """Render the message with its code and request id."""
        parts = [self.message, f"code={self.code}"]
        if self.status_code is not None:
            parts.append(f"status={self.status_code}")
        if self.request_id:
            parts.append(f"request_id={self.request_id}")
        return " ".join([parts[0], f"({', '.join(parts[1:])})"])


class ConvoxAuthError(ConvoxAPIError):
    """The deploy key is missing, invalid, expired, roleless, or lacks permission (401/403)."""

    def __init__(self, message: str, **kwargs: Any) -> None:  # noqa: ANN401
        """Create an authentication error."""
        kwargs.setdefault("code", "unauthorized")
        super().__init__(message, **kwargs)


class ConvoxNotFoundError(ConvoxAPIError):
    """The sandbox, target or file does not exist (404)."""


class ConvoxConflictError(ConvoxAPIError):
    """The request conflicts with the sandbox's state or a limit (409)."""


class ConvoxValidationError(ConvoxAPIError):
    """The request was invalid (400, 413, 422)."""


class ConvoxRateLimitError(ConvoxAPIError):
    """Too many requests (429).

    Attributes:
        retry_after: Seconds the server asked the client to wait, when given.

    """

    def __init__(self, message: str, *, retry_after: float | None = None, **kwargs: Any) -> None:  # noqa: ANN401
        """Create a rate-limit error."""
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class ConvoxServerError(ConvoxAPIError):
    """The platform failed (5xx)."""


class ConvoxConnectionError(ConvoxError):
    """The API could not be reached."""


class ConvoxTimeoutError(ConvoxError):
    """A request or an operation such as waiting for a sandbox to start took too long."""


_STATUS_ERRORS: dict[int, type[ConvoxAPIError]] = {
    400: ConvoxValidationError,
    401: ConvoxAuthError,
    403: ConvoxAuthError,
    404: ConvoxNotFoundError,
    409: ConvoxConflictError,
    413: ConvoxValidationError,
    422: ConvoxValidationError,
}


def error_for_status(
    status: int,
    message: str,
    code: str,
    request_id: str | None,
    retry_after: float | None = None,
) -> ConvoxAPIError:
    """Map an HTTP status and API error code to the matching exception."""
    kwargs: dict[str, Any] = {"status_code": status, "code": code, "request_id": request_id}
    if status == 429:  # noqa: PLR2004
        return ConvoxRateLimitError(message, retry_after=retry_after, **kwargs)
    if status >= 500:  # noqa: PLR2004
        return ConvoxServerError(message, **kwargs)
    return _STATUS_ERRORS.get(status, ConvoxAPIError)(message, **kwargs)
