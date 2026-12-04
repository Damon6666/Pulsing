"""The board MCP adapter: one identity, the same board, no second source of truth."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("mcp")

from pulsing.board import Board, BoardClient, board_name  # noqa: E402
from pulsing.board import mcp  # noqa: E402


class FakeBoard:
    def __init__(self):
        self.by = "worker1"
        self.calls = []

    async def open(self, task, brief=""):
        self.calls.append(("open", task, brief))
        return {"task": task, "brief": brief, "state": "open"}

    async def claim(self, task, ttl_seconds=3600):
        self.calls.append(("claim", task, ttl_seconds))
        return {"task": task, "state": "claimed", "token": "tok"}

    async def renew(self, task, token, ttl_seconds=3600):
        self.calls.append(("renew", task, token, ttl_seconds))
        return {"task": task, "state": "claimed"}

    async def release(self, task, token):
        self.calls.append(("release", task, token))
        return {"task": task, "state": "open"}

    async def finish(
        self, task, token, outcome="completed", evidence="", detail="", artifacts=None
    ):
        self.calls.append(("finish", task, token, outcome, evidence, detail, artifacts))
        return {"task": task, "state": outcome, "artifacts": artifacts or []}

    async def note(self, kind, text, evidence="", task="", detail="", artifacts=None):
        self.calls.append(("note", kind, text, evidence, task, detail, artifacts))
        return {"kind": kind, "text": text}

    async def tasks(self, state=None, limit=100):
        return {
            "items": [],
            "counts": {"open": 0, "claimed": 0, "completed": 0, "failed": 0},
            "total": 0,
        }

    async def status(self, task):
        return {"task": task}

    async def entries(self, since=0, limit=200, kinds=None):
        return {"items": [], "last_seq": since, "total": 0}


def payload(result):
    return json.loads(result[0].text)


@pytest.mark.asyncio
async def test_the_adapter_exposes_the_whole_board():
    fake = FakeBoard()

    async def provider(_ctx):
        return fake

    server = mcp.create_server("worker1", ["127.0.0.1:1"], client_provider=provider)
    async with server.settings.lifespan(server):
        tools = {tool.name: tool for tool in await server.list_tools()}
        assert {
            "board_open",
            "board_claim",
            "board_renew",
            "board_release",
            "board_finish",
            "board_note",
            "board_tasks",
            "board_status",
            "board_entries",
        } <= set(tools)
        assert "artifacts" in tools["board_finish"].inputSchema["properties"]
        assert "artifacts" not in tools["board_finish"].inputSchema.get("required", [])
        assert "artifacts" in tools["board_note"].inputSchema["properties"]


@pytest.mark.asyncio
async def test_calls_are_bound_to_one_identity_and_pass_artifacts_through():
    fake = FakeBoard()

    async def provider(_ctx):
        return fake

    server = mcp.create_server("worker1", ["127.0.0.1:1"], client_provider=provider)
    async with server.settings.lifespan(server):
        opened = payload(
            await server.call_tool("board_open", {"task": "fix", "brief": "do it"})
        )
        assert opened["task"] == "fix"
        claimed = payload(
            await server.call_tool("board_claim", {"task": "fix", "ttl_seconds": 60})
        )
        assert claimed["token"] == "tok"
        await server.call_tool(
            "board_finish",
            {
                "task": "fix",
                "token": claimed["token"],
                "evidence": "pytest -q: 7 passed",
                "artifacts": [
                    {
                        "kind": "test",
                        "ref": "pytest -q",
                        "command": "pytest -q",
                        "exit": 0,
                    }
                ],
            },
        )
        assert fake.calls[0] == ("open", "fix", "do it")
        assert fake.calls[1] == ("claim", "fix", 60)
        finish = fake.calls[-1]
        assert finish[0] == "finish" and finish[6][0]["exit"] == 0
        await server.call_tool(
            "board_note", {"kind": "FACT", "text": "the parser drops empty lines"}
        )
        assert fake.calls[-1][0] == "note"


@pytest.mark.asyncio
async def test_a_real_board_client_through_the_adapter(tmp_path):
    import pulsing as pul

    await pul.init()
    try:
        await Board.spawn(
            board="team",
            state_dir=str(tmp_path / "board"),
            name=board_name("team"),
        )
        client = await BoardClient.connect("worker1")

        async def provider(_ctx):
            return client

        server = mcp.create_server("worker1", [], client_provider=provider)
        async with server.settings.lifespan(server):
            await server.call_tool("board_open", {"task": "t", "brief": "do it"})
            claimed = payload(
                await server.call_tool("board_claim", {"task": "t", "ttl_seconds": 60})
            )
            finished = payload(
                await server.call_tool(
                    "board_finish",
                    {
                        "task": "t",
                        "token": claimed["token"],
                        "evidence": "pytest -q: 7 passed",
                    },
                )
            )
        assert finished["state"] == "completed"
        assert (await client.status("t"))["owner"] == "worker1"
    finally:
        await pul.shutdown()
