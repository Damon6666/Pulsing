"""A model-free demo of the three team presets on one board.

    python demo.py --mode directed
    python demo.py --mode emergent
    python demo.py --mode hybrid

Each worker is a coroutine, not a model: it opens or claims work, finishes it with
evidence, and the script asserts the same invariants for every preset.
"""

from __future__ import annotations

import argparse
import asyncio

import pulsing as pul
from pulsing.board import Board, BoardClient, board_name


async def run(mode: str = "directed", workers: int = 4, per_worker: int = 2) -> dict:
    await pul.init()
    try:
        await Board.spawn(board="demo", name=board_name("demo"))
        director = await BoardClient.connect("director", "demo")
        total = workers * per_worker
        if mode in ("directed", "hybrid"):
            if mode == "hybrid":
                await director.open("milestone", "ship the demo")
            for index in range(total):
                name = (
                    f"milestone/task-{index}" if mode == "hybrid" else f"task-{index}"
                )
                await director.open(name, f"demo task {index}")

        async def work(identity: str) -> None:
            client = await BoardClient.connect(identity, "demo")
            if mode == "emergent":
                for index in range(per_worker):
                    await client.open(f"{identity}-{index}", f"work for {identity}")
            for _ in range(total * 2):
                open_tasks = (await client.tasks(state="open"))["items"]
                open_tasks = [
                    task for task in open_tasks if task["task"] != "milestone"
                ]
                if not open_tasks:
                    return
                task = open_tasks[0]["task"]
                try:
                    claim = await client.claim(task, ttl_seconds=60)
                except Exception:
                    continue
                await client.finish(
                    task, claim["token"], evidence=f"{identity}: checked the demo"
                )

        await asyncio.gather(*(work(f"worker{index}") for index in range(workers)))
        counts = (await director.tasks())["counts"]
        print(f"{mode}: {counts}")
        assert counts["completed"] == total, counts
        assert counts["claimed"] == 0, counts
        if mode == "hybrid":
            milestone = await director.status("milestone")
            assert milestone["state"] == "open", milestone
        return counts
    finally:
        await pul.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode", choices=("directed", "emergent", "hybrid"), default="directed"
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--per-worker", type=int, default=2)
    args = parser.parse_args()
    asyncio.run(run(args.mode, args.workers, args.per_worker))


if __name__ == "__main__":
    main()
