"""The team protocol's invariants under the three presets.

Directed: the director opens the tasks and workers race to claim them.
Emergent: workers open their own tasks and claim them.
Hybrid: a skeleton is pre-opened and the leaves are claimed.

All three use the same board: one winner per task, evidence required to finish,
claims survive a board restart.
"""

from __future__ import annotations

import asyncio

import pytest

import pulsing as pul
from pulsing.board import Board, BoardClient, board_name


async def open_board(tmp_path, name="team"):
    await pul.init()
    await Board.spawn(
        board=name, state_dir=str(tmp_path / "board"), name=board_name(name)
    )


async def clients(count, board="team"):
    return [await BoardClient.connect(f"worker{i}", board) for i in range(count)]


async def try_claim(client, task, ttl_seconds=60):
    try:
        return await client.claim(task, ttl_seconds)
    except Exception:
        return None


@pytest.mark.asyncio
async def test_directed_workers_race_for_each_task(tmp_path):
    await open_board(tmp_path)
    try:
        director = await BoardClient.connect("director")
        tasks = [f"directed-{i}" for i in range(5)]
        for task in tasks:
            await director.open(task, f"do {task}")
        workers = await clients(8)
        claims = await asyncio.gather(
            *(
                asyncio.gather(*(try_claim(worker, task) for task in tasks))
                for worker in workers
            )
        )
        winners = [claim for row in claims for claim in row if claim is not None]
        assert len(winners) == len(tasks), "one winner per task, no double claim"
        for claim in winners:
            await claim_client(workers, claim).finish(
                claim["task"], claim["token"], evidence="pytest -q: 7 passed"
            )
        counts = (await director.tasks())["counts"]
        assert counts["completed"] == len(tasks)
        assert counts["claimed"] == 0
    finally:
        await pul.shutdown()


def claim_client(workers, claim):
    return next(worker for worker in workers if worker.by == claim["owner"])


@pytest.mark.asyncio
async def test_emergent_workers_open_their_own_tasks(tmp_path):
    await open_board(tmp_path)
    try:
        workers = await clients(6)
        opened = await asyncio.gather(
            *(
                worker.open(f"emergent-{worker.by}", f"work for {worker.by}")
                for worker in workers
            )
        )
        assert len(opened) == 6
        # Opening the same task with the same brief is a no-op.
        again = await workers[0].open("emergent-worker0", "work for worker0")
        assert again["created_at"] == opened[0]["created_at"]
        claims = await asyncio.gather(
            *(
                worker.claim(f"emergent-{worker.by}", ttl_seconds=60)
                for worker in workers
            )
        )
        for worker, claim in zip(workers, claims):
            await worker.finish(
                claim["task"], claim["token"], evidence="reviewed the change"
            )
        counts = (await workers[0].tasks())["counts"]
        assert counts["completed"] == 6
    finally:
        await pul.shutdown()


@pytest.mark.asyncio
async def test_hybrid_skeleton_and_leaves_use_the_same_claims(tmp_path):
    await open_board(tmp_path)
    try:
        director = await BoardClient.connect("director")
        await director.open("milestone", "ship concat support")
        await director.open("milestone/concat", "merge missing variables")
        await director.open("milestone/tests", "cover the new concat path")
        workers = await clients(2)
        leaves = ["milestone/concat", "milestone/tests"]
        claims = await asyncio.gather(
            *(
                worker.claim(task, ttl_seconds=60)
                for worker, task in zip(workers, leaves)
            )
        )
        for worker, claim in zip(workers, claims):
            await worker.finish(
                claim["task"],
                claim["token"],
                evidence="pytest -q: 7 passed",
            )
        statuses = {task: (await director.status(task))["state"] for task in leaves}
        assert statuses == {task: "completed" for task in leaves}
        # The skeleton is not a dependency engine: it stays where the director left it.
        assert (await director.status("milestone"))["state"] == "open"
    finally:
        await pul.shutdown()
