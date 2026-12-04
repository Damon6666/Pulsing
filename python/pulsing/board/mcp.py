"""Optional MCP adapter for the team board. It runs no agent loop."""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server.fastmcp import Context, FastMCP

import pulsing as pul
from pulsing.board import Board, BoardClient, board_name
from pulsing.exceptions import PulsingActorError


def protocol() -> str:
    return Path(__file__).with_name("SKILL.md").read_text(encoding="utf-8")


def _seeds_from_environment(seeds: list[str]) -> list[str]:
    if seeds:
        return list(seeds)
    configured = os.environ.get("SEED", "").strip()
    if not configured or configured == "1":
        return []
    return [seed.strip() for seed in configured.split(",") if seed.strip()]


async def _connect_or_spawn(
    identity: str,
    board: str,
    managed: bool,
    state_dir: str | None,
) -> BoardClient:
    try:
        return await BoardClient.connect(identity, board)
    except PulsingActorError:
        if not managed:
            raise
    await Board.spawn(board=board, state_dir=state_dir, name=board_name(board))
    return await BoardClient.connect(identity, board)


def create_server(
    identity: str,
    seeds: list[str],
    addr: str = "127.0.0.1:0",
    *,
    board: str = "team",
    managed: bool = False,
    state_dir: str | None = None,
    client_provider: Callable[[Context], Awaitable[BoardClient]] | None = None,
    protocol_text: str | None = None,
) -> FastMCP:
    peers = _seeds_from_environment(seeds)

    @asynccontextmanager
    async def lifespan(_server):
        if client_provider is not None:
            yield {}
            return
        await pul.init(addr=addr, seeds=peers)
        try:
            client = await _connect_or_spawn(identity, board, managed, state_dir)
            yield {"board": client}
        finally:
            await pul.shutdown()

    server = FastMCP(
        "pulsing-board",
        instructions=protocol_text
        or (
            f"You are connected to board {board!r} as {identity}. Read the "
            "board_collaboration prompt before claiming work. A claim token is the "
            "only way to renew or finish your claim."
        ),
        lifespan=lifespan,
    )

    async def bound(ctx: Context) -> BoardClient:
        if client_provider is not None:
            return await client_provider(ctx)
        return ctx.request_context.lifespan_context["board"]

    @server.tool()
    async def board_identity(ctx: Context) -> dict:
        """Return this worker's board identity and the runtime address."""
        client = await bound(ctx)
        return {
            "identity": client.by,
            "board": board,
            "addr": str(pul.get_system().addr),
        }

    @server.tool()
    async def board_open(task: str, ctx: Context, brief: str = "") -> dict:
        """Put a task on the board. Opening it again with the same brief is a no-op."""
        return await (await bound(ctx)).open(task, brief)

    @server.tool()
    async def board_claim(task: str, ctx: Context, ttl_seconds: int = 3600) -> dict:
        """Claim a task and keep the returned token; only it can renew or finish."""
        return await (await bound(ctx)).claim(task, ttl_seconds)

    @server.tool()
    async def board_renew(
        task: str, token: str, ctx: Context, ttl_seconds: int = 3600
    ) -> dict:
        """Extend a live claim before its lease runs out."""
        return await (await bound(ctx)).renew(task, token, ttl_seconds)

    @server.tool()
    async def board_release(task: str, token: str, ctx: Context) -> dict:
        """Give a claimed task back without finishing it."""
        return await (await bound(ctx)).release(task, token)

    @server.tool()
    async def board_finish(
        task: str,
        token: str,
        ctx: Context,
        outcome: str = "completed",
        evidence: str = "",
        detail: str = "",
        artifacts: list[dict] | None = None,
    ) -> dict:
        """Finish a live claim. A completed task needs evidence or an artifact."""
        return await (await bound(ctx)).finish(
            task, token, outcome, evidence, detail, artifacts
        )

    @server.tool()
    async def board_note(
        kind: str,
        text: str,
        ctx: Context,
        evidence: str = "",
        task: str = "",
        detail: str = "",
        artifacts: list[dict] | None = None,
    ) -> dict:
        """Write a typed note (FACT, FAIL, PATCH, NOTICE). PATCH needs evidence."""
        return await (await bound(ctx)).note(
            kind, text, evidence, task, detail, artifacts
        )

    @server.tool()
    async def board_tasks(
        ctx: Context, state: str | None = None, limit: int = 100
    ) -> dict:
        """List tasks and their states. Look here before claiming anything."""
        return await (await bound(ctx)).tasks(state, limit)

    @server.tool()
    async def board_status(task: str, ctx: Context) -> dict:
        """Return one task, its owner, lease and evidence."""
        return await (await bound(ctx)).status(task)

    @server.tool()
    async def board_entries(
        ctx: Context,
        since: int = 0,
        limit: int = 200,
        kinds: str | None = None,
    ) -> dict:
        """Read the record: claims, renewals, finishes, expiries and typed notes."""
        return await (await bound(ctx)).entries(since, limit, kinds)

    @server.resource("board://local/state")
    async def board_state() -> dict:
        """Current identity, board name and task counts."""
        ctx = server.get_context()
        client = await bound(ctx)
        snapshot = await client.tasks()
        return {
            "identity": client.by,
            "board": board,
            "addr": str(pul.get_system().addr),
            "counts": snapshot["counts"],
            "total": snapshot["total"],
        }

    @server.resource("board://local/protocol")
    def board_protocol() -> str:
        """The board collaboration protocol."""
        return protocol_text or protocol()

    @server.prompt()
    def board_collaboration() -> str:
        """Load the board protocol before claiming or finishing work."""
        return protocol_text or protocol()

    return server


def run(
    identity: str,
    seeds: list[str],
    addr: str = "127.0.0.1:0",
    *,
    board: str = "team",
    managed: bool = False,
    state_dir: str | None = None,
) -> None:
    # Rust tracing's console writer otherwise shares the JSON-RPC stdout stream.
    os.environ["PULSING_TRACING_CONSOLE"] = "0"
    create_server(
        identity,
        seeds,
        addr,
        board=board,
        managed=managed,
        state_dir=state_dir,
    ).run(transport="stdio")
