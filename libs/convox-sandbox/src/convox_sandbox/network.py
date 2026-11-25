"""Host lists for ``domain_allow_list`` that let package managers work in a restricted sandbox.

Allow-listed traffic passes through the console, so large installs are slow. Prefer installing packages in an
:class:`~convox_sandbox.Image` (builds have open network access) and allow-listing only what the agent still
needs at run time.

Example:
    >>> from convox_sandbox import CreateSandboxFromSnapshotParams, network
    >>> params = CreateSandboxFromSnapshotParams(
    ...     snapshot="convox-python",
    ...     domain_allow_list=network.combine(network.PYPI, ["api.openai.com"]),
    ... )

A tool that needs a host missing from a list gets ``403`` from the egress proxy; add that host to the list.

"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

MAX_DOMAINS = 50
"""The most hosts one sandbox's ``domain_allow_list`` may hold."""

PYPI = ("pypi.org", "files.pythonhosted.org")
"""pip, uv and poetry against PyPI."""

NPM = ("registry.npmjs.org",)
"""npm and pnpm against the npm registry."""

YARN = ("registry.yarnpkg.com", "repo.yarnpkg.com")
"""Yarn's registry mirror and Yarn releases."""

GO = ("proxy.golang.org", "sum.golang.org")
"""Go modules through the default module proxy and checksum database."""

MAVEN = ("repo.maven.apache.org", "repo1.maven.org")
"""Maven Central, for Maven and Gradle."""

GRADLE = ("services.gradle.org", "downloads.gradle.org", "plugins.gradle.org", "plugins-artifacts.gradle.org")
"""Gradle distributions and the plugin portal. Combine with :data:`MAVEN` for dependencies."""

NUGET = ("api.nuget.org", "globalcdn.nuget.org")
"""dotnet restore against nuget.org."""

CRATES = ("crates.io", "index.crates.io", "static.crates.io")
"""cargo against crates.io."""

RUBYGEMS = ("rubygems.org", "index.rubygems.org")
"""gem and bundler against rubygems.org."""

PACKAGIST = ("repo.packagist.org", "packagist.org", "codeload.github.com")
"""composer against Packagist; most packages download from GitHub."""

HEX = ("hex.pm", "repo.hex.pm", "builds.hex.pm")
"""mix against Hex."""

PUB = ("pub.dev", "pub.dartlang.org")
"""dart pub against pub.dev."""

CRAN = ("cloud.r-project.org",)
"""``install.packages()`` against CRAN."""

DEBIAN = ("deb.debian.org", "security.debian.org")
"""apt-get in the built-in images (Debian bookworm)."""

GITHUB = (
    "github.com",
    "api.github.com",
    "codeload.github.com",
    "raw.githubusercontent.com",
    "objects.githubusercontent.com",
)
"""git clone over HTTPS, release downloads and raw files from GitHub."""


def combine(*lists: Iterable[str]) -> list[str]:
    """Merge host lists in order, without duplicates.

    Raises:
        ValueError: The result holds more than :data:`MAX_DOMAINS` hosts.

    """
    out: list[str] = []
    seen: set[str] = set()
    for hosts in lists:
        for host in hosts:
            h = host.strip().lower()
            if h and h not in seen:
                seen.add(h)
                out.append(h)
    if len(out) > MAX_DOMAINS:
        msg = f"{len(out)} hosts; a domain_allow_list holds at most {MAX_DOMAINS}"
        raise ValueError(msg)
    return out
