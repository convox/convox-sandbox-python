"""The ``convox-sandbox`` command."""

from __future__ import annotations

import argparse
import sys
from importlib.metadata import version


def main(argv: list[str] | None = None) -> int:
    """Run a subcommand and return its exit status."""
    parser = argparse.ArgumentParser(prog="convox-sandbox", description="Convox sandboxes for AI agents.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('convox-sandbox')}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("mcp", help="serve sandboxes to an MCP client over stdio")
    args = parser.parse_args(argv)

    if args.command == "mcp":
        try:
            from convox_sandbox.mcp_server import run  # noqa: PLC0415 - imports the optional extra

            run()
        except ImportError as exc:
            sys.stderr.write(f"{exc}\n")
            return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
