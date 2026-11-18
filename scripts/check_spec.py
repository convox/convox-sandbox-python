"""Fail when the vendored API contract differs from console3's.

uv run python scripts/check_spec.py ../console3/api/openapi/sandboxes.v1.yaml
"""

from __future__ import annotations

import difflib
import sys
from pathlib import Path

VENDORED = Path(__file__).resolve().parent.parent / "spec" / "sandboxes.v1.yaml"


def main() -> int:
    """Compare the vendored spec with the given source of truth."""
    if len(sys.argv) != 2:  # noqa: PLR2004
        print("usage: check_spec.py <path to console3/api/openapi/sandboxes.v1.yaml>")
        return 2
    source = Path(sys.argv[1]).read_text()
    vendored = VENDORED.read_text()
    if source == vendored:
        print("spec/sandboxes.v1.yaml matches console3")
        return 0
    sys.stdout.writelines(
        difflib.unified_diff(
            vendored.splitlines(keepends=True), source.splitlines(keepends=True), "vendored", "console3"
        )
    )
    print("\nspec/sandboxes.v1.yaml is out of date: copy it from console3 and update the SDK and its tests")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
