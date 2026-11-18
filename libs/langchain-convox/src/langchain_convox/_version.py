"""Package version."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("langchain-convox")
except PackageNotFoundError:  # pragma: no cover - only when running from a source tree
    __version__ = "0.0.0"
