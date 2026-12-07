"""Tasks, leases and the record: without a node for the pure parts, with one for the client."""

from __future__ import annotations

import json
import time

import pytest

import pulsing as pul
from pulsing.board import Board, BoardClient, board_name
from pulsing.exceptions import PulsingActorError


def board(tmp_path, name="team"):
    return Board(name, state_dir=str(tmp_path / "board"))


def test_claim_and_finish_are_recorded(tmp_path):
    b = board(tmp_path)
    b.open("fix-merge", "make merge_intervals order-independent", by="director")
    claim = b.claim("fix-merge", by="worker1")
    assert claim["state"] == "claimed"
    assert claim["owner"] == "worker1"
    assert claim["attempt"] == 1
    assert claim["token"]
    with pytest.raises(ValueError, match="already claimed"):
        b.claim("fix-merge", by="worker2")
    finished = b.finish(
        "fix-merge", claim["token"], evidence="pytest -q: 7 passed", detail="merge.py"
    )
    assert finished["state"] == "completed"
    assert finished["evidence"] == "pytest -q: 7 passed"
    assert [e["kind"] for e in b.entries()["items"]] == ["OPEN", "CLAIM", "FINISH"]


def test_a_token_is_the_only_way_to_touch_a_claim(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    claim = b.claim("t", by="worker1")
    with pytest.raises(ValueError, match="does not match"):
        b.finish("t", "not-the-token")
    with pytest.raises(ValueError, match="does not match"):
        b.renew("t", "not-the-token")
    with pytest.raises(ValueError, match="does not match"):
        b.release("t", "not-the-token")
    b.release("t", claim["token"])
    assert b.status("t")["state"] == "open"
    assert b.claim("t", by="worker2")["attempt"] == 2


def test_force_release_recovers_a_claim_whose_session_is_gone(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    old = b.claim("t", by="writer", ttl_seconds=3600)
    released = b.force_release("t")
    assert released["state"] == "open"
    assert released["owner"] is None
    with pytest.raises(ValueError, match="task is open"):
        b.finish("t", old["token"])
    new = b.claim("t", by="writer", ttl_seconds=60)
    assert new["attempt"] == 2
    b.finish("t", new["token"], evidence="done")
    assert [e["kind"] for e in b.entries()["items"]] == [
        "OPEN",
        "CLAIM",
        "RELEASE",
        "CLAIM",
        "FINISH",
    ]
    assert b.entries(kinds="RELEASE")["items"][0]["text"] == "forced"


def test_an_expired_lease_returns_the_task(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    first = b.claim("t", by="worker1", ttl_seconds=1)
    time.sleep(1.1)
    assert b.status("t")["state"] == "open"
    with pytest.raises(ValueError, match="task is open"):
        b.finish("t", first["token"])
    second = b.claim("t", by="worker2", ttl_seconds=60)
    assert second["attempt"] == 2
    assert [e["kind"] for e in b.entries(kinds="EXPIRE")["items"]] == ["EXPIRE"]
    assert b.entries(kinds="EXPIRE")["items"][0]["by"] == "worker1"


def test_renew_keeps_a_lease_alive(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it")
    claim = b.claim("t", by="worker1", ttl_seconds=1)
    b.renew("t", claim["token"], ttl_seconds=60)
    time.sleep(1.1)
    assert b.status("t")["state"] == "claimed"
    assert b.finish("t", claim["token"], evidence="pytest -q: 7 passed")["state"] == (
        "completed"
    )


def test_finish_accepts_an_artifact_without_prose(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    claim = b.claim("t", by="worker1")
    done = b.finish(
        "t",
        claim["token"],
        artifacts=[
            {"kind": "test", "ref": "pytest -q", "command": "pytest -q", "exit": 0}
        ],
    )
    assert done["evidence"] == ""
    assert done["artifacts"] == [
        {"kind": "test", "ref": "pytest -q", "command": "pytest -q", "exit": 0}
    ]
    assert b.entries(kinds="FINISH")["items"][0]["artifacts"][0]["exit"] == 0


def test_a_completed_task_needs_something_to_check(tmp_path):
    b = board(tmp_path)
    b.open("done", "do it", by="director")
    b.open("failed", "do it", by="director")
    done = b.claim("done", by="worker1")
    failed = b.claim("failed", by="worker2")
    with pytest.raises(ValueError, match="needs evidence or an artifact"):
        b.finish("done", done["token"])
    with pytest.raises(ValueError, match="needs evidence or an artifact"):
        b.finish("done", done["token"], evidence="tbd")
    assert b.finish("failed", failed["token"], outcome="failed")["state"] == "failed"


@pytest.mark.parametrize(
    "artifact",
    [
        {"kind": "nope", "ref": "x"},
        {"kind": "file", "ref": "merge.py"},
        {"kind": "patch", "ref": "patch.diff", "sha256": "abc"},
        {"kind": "test", "ref": "pytest", "command": "pytest"},
        {"kind": "test", "ref": "pytest", "command": "pytest", "exit": "0"},
        {"kind": "review", "ref": "review_logic", "verdict": "ok"},
        {"kind": "url", "ref": ""},
        {"kind": "url", "ref": "https://example.com", "extra": 1},
        {"kind": "url", "ref": "x", "exit": 0},
    ],
)
def test_bad_artifacts_are_refused(tmp_path, artifact):
    b = board(tmp_path)
    b.open("t", "do it")
    claim = b.claim("t", by="worker1")
    with pytest.raises(ValueError):
        b.finish("t", claim["token"], artifacts=[artifact])


def test_a_patch_note_can_carry_an_artifact(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    note = b.note(
        "PATCH",
        "merged intervals now sort first",
        by="worker1",
        task="t",
        artifacts=[
            {"kind": "test", "ref": "pytest -q", "command": "pytest -q", "exit": 0}
        ],
    )
    assert note["artifacts"][0]["exit"] == 0
    with pytest.raises(ValueError, match="needs evidence"):
        b.note("PATCH", "done", by="worker1")


def test_artifacts_are_copied_out_and_back(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it")
    claim = b.claim("t", by="worker1")
    done = b.finish(
        "t",
        claim["token"],
        artifacts=[{"kind": "commit", "ref": "a" * 40}],
    )
    done["artifacts"][0]["ref"] = "changed"
    assert b.status("t")["artifacts"][0]["ref"] == "a" * 40
    view = b.entries(kinds="FINISH")
    view["items"][0]["artifacts"][0]["ref"] = "changed"
    assert b.entries(kinds="FINISH")["items"][0]["artifacts"][0]["ref"] == "a" * 40


def test_notes_are_typed_and_patches_need_evidence(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    b.note("FACT", "the parser drops empty lines", by="worker1", task="t")
    b.note("FAIL", "sorting alone does not fix the order", by="worker1")
    with pytest.raises(ValueError, match="needs evidence"):
        b.note("PATCH", "fixed it", by="worker1")
    with pytest.raises(ValueError, match="needs evidence"):
        b.note("PATCH", "fixed it", by="worker1", evidence="tbd")
    b.note(
        "PATCH",
        "merged intervals now sort first",
        by="worker1",
        evidence="pytest -q: 7 passed",
        task="t",
    )
    with pytest.raises(ValueError, match="at most 300 bytes"):
        b.note("FACT", "x" * 301, by="worker1")
    with pytest.raises(ValueError, match="unknown entry kinds"):
        b.entries(kinds="MAYBE")
    assert [e["kind"] for e in b.entries(kinds="FACT,FAIL")["items"]] == [
        "FACT",
        "FAIL",
    ]


def test_opening_again_is_idempotent_and_briefs_cannot_change(tmp_path):
    b = board(tmp_path)
    first = b.open("t", "do it", by="director")
    assert b.open("t", "do it", by="director")["created_at"] == first["created_at"]
    with pytest.raises(ValueError, match="different brief"):
        b.open("t", "something else", by="director")
    with pytest.raises(ValueError, match="not found"):
        b.claim("missing", by="worker1")


def test_the_board_comes_back_from_its_journal(tmp_path):
    b = board(tmp_path)
    b.open("done", "first", by="director")
    claim = b.claim("done", by="worker1")
    b.finish("done", claim["token"], evidence="pytest -q: 7 passed")
    b.open("live", "second", by="director")
    held = b.claim("live", by="worker2", ttl_seconds=600)

    again = board(tmp_path)
    assert again.status("done")["state"] == "completed"
    assert again.status("live")["state"] == "claimed"
    # the claim token survived, so the worker that held it can still finish
    assert again.finish("live", held["token"], evidence="ok")["state"] == "completed"
    assert [e["kind"] for e in again.entries()["items"]] == [
        "OPEN",
        "CLAIM",
        "FINISH",
        "OPEN",
        "CLAIM",
        "FINISH",
    ]


def test_artifacts_survive_the_journal(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it")
    claim = b.claim("t", by="worker1")
    b.finish(
        "t",
        claim["token"],
        evidence="pytest -q: 7 passed",
        artifacts=[{"kind": "file", "ref": "merge.py", "sha256": "b" * 64}],
    )
    again = board(tmp_path)
    assert again.status("t")["artifacts"][0]["sha256"] == "b" * 64
    assert again.entries(kinds="FINISH")["items"][0]["artifacts"][0]["ref"] == (
        "merge.py"
    )


def test_an_old_journal_without_artifacts_still_recovers(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    path = tmp_path / "board" / "team.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    task = json.loads(lines[0])
    open_entry = json.loads(lines[1])
    del task["task"]["artifacts"]
    del open_entry["entry"]["artifacts"]
    path.write_text(
        "\n".join([json.dumps(task), json.dumps(open_entry)]) + "\n",
        encoding="utf-8",
    )
    again = board(tmp_path)
    assert again.status("t")["artifacts"] == []
    assert again.entries()["items"][0]["artifacts"] == []


def test_a_half_written_last_line_is_dropped(tmp_path):
    b = board(tmp_path)
    b.open("t", "do it", by="director")
    path = tmp_path / "board" / "team.jsonl"
    with path.open("a", encoding="utf-8") as sink:
        sink.write('{"version": 1, "entry": {"seq": ')
    again = board(tmp_path)
    assert again.status("t")["state"] == "open"


def test_damage_in_the_middle_is_reported(tmp_path):
    b = board(tmp_path)
    b.open("t1", "one", by="director")
    b.open("t2", "two", by="director")
    path = tmp_path / "board" / "team.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([lines[0], "{oops"] + lines[1:]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="damaged"):
        board(tmp_path)


@pytest.mark.asyncio
async def test_two_clients_through_the_actor(tmp_path):
    await pul.init()
    await Board.spawn(
        board="team", state_dir=str(tmp_path / "board"), name=board_name("team")
    )
    one = await BoardClient.connect("worker1")
    two = await BoardClient.connect("worker2")
    await one.open("t", "fix the merge")
    claim = await one.claim("t", ttl_seconds=60)
    with pytest.raises(PulsingActorError, match="already claimed"):
        await two.claim("t")
    await one.finish(
        "t",
        claim["token"],
        evidence="pytest -q: 7 passed",
        artifacts=[
            {"kind": "test", "ref": "pytest -q", "command": "pytest -q", "exit": 0}
        ],
    )
    assert (await two.tasks())["counts"]["completed"] == 1
    assert (await two.status("t"))["owner"] == "worker1"
    assert (await two.status("t"))["artifacts"][0]["exit"] == 0
    await pul.shutdown()
