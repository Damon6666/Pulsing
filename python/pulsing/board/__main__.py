"""Expose one registered identity's team board over MCP stdio."""

from __future__ import annotations

import argparse
import os


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    mcp = commands.add_parser("mcp", help="bind MCP stdio tools to one board identity")
    mcp.add_argument("--identity", required=True)
    mcp.add_argument("--board", default="team", help="board name (default: team)")
    mcp.add_argument("--seed", action="append", default=[])
    mcp.add_argument(
        "--managed",
        action="store_true",
        help="spawn a local board if the seed does not have one",
    )
    mcp.add_argument(
        "--state-dir",
        "--runtime-dir",
        dest="state_dir",
        help="where a managed board keeps its journal",
    )
    mcp.add_argument(
        "--addr",
        default="127.0.0.1:0",
        help="local actor address; use a reachable private IP for multi-machine use",
    )
    args = parser.parse_args()

    try:
        from .mcp import run
    except ModuleNotFoundError as exc:
        if exc.name == "mcp":
            parser.error("MCP support requires: pip install 'pulsing[board]'")
        raise

    if not args.seed and not args.managed and not os.environ.get("SEED"):
        parser.error("mcp requires --seed, --managed, or SEED")
    run(
        args.identity,
        args.seed,
        args.addr,
        board=args.board,
        managed=args.managed,
        state_dir=args.state_dir,
    )


if __name__ == "__main__":
    main()
