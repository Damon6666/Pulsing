"""The director's mailbox and board when the team runs on RivetKit actors (``runtime = "rivet"``).

What ``mail.TeamMail`` is for a Pulsing team -- the same methods the director calls, the same records
-- with the letters in one RivetKit mailbox actor per role and the board in one RivetKit board actor,
reached through the bridge of the node. The workers are the same Codex sessions with the same prompts;
their MCP servers (pulsing.board.rivet_mcp) talk to the same actors.
"""
from __future__ import annotations

import os
import pathlib
import time
import uuid

from pulsing.board.rivet_client import RivetBoardClient, RivetMailClient, call

from .checklist import review_name

DIRECTOR = "director"
PLANNER = "planner"
WRITER = "writer"
PAGE = 100  # the largest page the inbox listing returns
DONE = ("completed", "failed")  # the two states a letter never leaves


async def wait_ready(seconds: float = 60.0) -> None:
    """Wait until the bridge answers and a call goes through to an actor."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            call("directory", ["__health__"], "roles")
            return
        except (ConnectionError, OSError):
            if time.monotonic() >= deadline:
                raise ConnectionError("the RivetKit node is not answering at %s" % os.environ.get("RIVET_ENDPOINT"))
            await _sleep(0.5)


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


class RivetMail:
    def __init__(self, run, board=None):
        self.run = run
        self.client = RivetMailClient(DIRECTOR, run)
        self.board = RivetBoardClient(board, DIRECTOR, run) if board else None
        self.ledger = None  # set by the director for the run in progress
        self.budget = None  # set by the director; every letter is counted against it
        self.durable = True  # the letters are in the mailbox actors' databases

    @classmethod
    async def start(cls, run_dir, board=None, endpoint=None, run=None):
        """Open the director's mailbox for one run. `run` is the key of the run's actors (its directory's
        name); `endpoint` names the bridge of the RivetKit node (RIVET_ENDPOINT)."""
        run = run or pathlib.Path(run_dir).name
        if endpoint:
            os.environ["RIVET_ENDPOINT"] = endpoint
        os.environ["RIVET_RUN"] = run
        if board:
            # the board actor mirrors its journal where the Pulsing board writes it
            root = pathlib.Path(run_dir) / "board"
            root.mkdir(parents=True, exist_ok=True)
            os.environ["RIVET_BOARD_JOURNAL"] = str(root / f"{board}.jsonl")
        await wait_ready()
        mail = cls(run, board)
        await mail.client.create_role(DIRECTOR, "router")
        return mail

    @property
    def seed(self):
        """What the sessions hand to the workers' servers as the name of the run's actors."""
        return self.run

    async def create_roles(self, items, plan=False, writers=None):
        """A mailbox for every writer (one unless the team is decomposed), the planner when there is a
        planning gate, and one per review check, the director being their parent."""
        for role in writers or [WRITER]:
            await self.client.create_role(role, "worker")
        if plan:
            await self.client.create_role(PLANNER, "worker")
        for item in items:
            await self.client.create_role(review_name(item), "reviewer")

    async def send(self, to, subject, body, thread_id, key=None):
        """Mail one letter and return its record; with `key`, sending the same letter again returns the
        original instead of a second one."""
        if self.budget is not None:
            self.budget.spend_letter()
        t0 = time.monotonic()
        message = await self.client.send(to, subject, body, key or uuid.uuid4().hex, thread_id)
        if self.ledger:
            self.ledger.mail(to, body, (time.monotonic() - t0) * 1000, subject=subject)
        return message

    async def state(self, role, message_id):
        """The state of one letter in `role`'s mailbox: unread, read, processing, or done."""
        return (await self.client.status(role, message_id))["state"]

    async def lease(self, role, message_id):
        """When the claim on a processing letter runs out (wall-clock seconds)."""
        return (await self.client.status(role, message_id)).get("lease_until")

    async def replies(self, role, thread_id=None, since=0.0):
        """The letters `role` sent to the director, oldest first, with bodies. Only those of one
        thread, and those delivered at or after `since` (wall-clock seconds)."""
        found, offset = [], 0
        while True:
            page = await self.client.inbox(limit=PAGE, offset=offset)
            for item in page["items"]:
                if item["sender"] != role or item["created_at"] < since:
                    continue
                if thread_id is not None and item["thread_id"] != thread_id:
                    continue
                found.append(await self.client.read(item["id"]))
            if page.get("next_offset") is None:
                break
            offset = page["next_offset"]
        found.sort(key=lambda letter: letter["created_at"])
        return found

    async def replies_to(self, role, letter_id, thread_id=None):
        """The replies addressed to one letter, oldest first (a worker may answer the same letter twice;
        the last one counts)."""
        found = await self.replies(role, thread_id, since=0.0)
        return [letter for letter in found if letter.get("in_reply_to") == letter_id]

    async def latest_reply(self, role, thread_id=None, since=0.0):
        letters = await self.replies(role, thread_id, since)
        return letters[-1] if letters else None
