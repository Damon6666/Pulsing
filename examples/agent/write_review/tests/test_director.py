"""The director's flow, with scripted workers on real Pulsing mailboxes. No model, no Codex.

From the repository root: ``python -m pytest examples/agent/write_review -q``
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import pathlib
import sys
import types

import pytest

pytest.importorskip("pulsing.mailbox")

import pulsing as pul  # noqa: E402
from pulsing.mailbox import MailboxClient  # noqa: E402

from write_review import (
    __main__,
    acceptance,
    config,
    director,
    dry_run,
    issues,
    prompts,
    run_state,
)
from write_review import sessions as sessions_module  # noqa: E402
from write_review.checklist import BUILTIN_ITEMS, sanitize_items  # noqa: E402
from write_review.ledger import Ledger  # noqa: E402
from write_review.mail import TeamMail  # noqa: E402
from write_review.sessions import (  # noqa: E402
    EMPTY,
    RUST_LOG,
    SERVER,
    CodexSessions,
    ScriptedSessions,
    search_path,
)
from write_review.worktree import export_diff, prepare  # noqa: E402

ITEMS = [{"name": "logic", "focus": "logic"}, {"name": "edge", "focus": "edge"}]
FABRICATED = "```diff\ndiff --git a/x.py b/x.py\n@@ -450,7 +450,8 @@\n-old\n+new\n```"


def server_overrides(sessions, role, *, read_only=False):
    """The `-c` settings of one session's command line, as Codex applies them."""
    cmd = sessions.command(role, "PROMPT", read_only=read_only)
    return [cmd[i + 1] for i, part in enumerate(cmd) if part == "-c"]


def cfg(**over):
    base = config.load(
        None,
        max_rounds=2,
        writer_timeout_secs=1.0,
        reviewer_timeout_secs=0.4,
        settle_secs=0.05,
        poll_secs=0.02,
    )
    base.update(over)
    return base


def source(tmp_path):
    """A tiny repository for the writer to change."""
    src = tmp_path / "source"
    src.mkdir()
    (src / "x.py").write_text("a = 1\n", encoding="utf-8")
    return src


def change(worktree, text):
    (pathlib.Path(worktree) / "x.py").write_text(text, encoding="utf-8")


def acting_writer(handle):
    """The writer changes x.py (differently every round) and says it is done."""
    change(handle.worktree, f"a = {handle.nth + 1}\n")
    return "done"


def all_say(reply):
    """A team whose writer changes x.py and whose reviewers all answer `reply`."""

    def script(handle):
        return acting_writer(handle) if handle.role == "writer" else reply

    return script


@pytest.fixture
async def team(tmp_path):
    await pul.init()
    mail = await TeamMail.start(tmp_path)
    yield mail
    await pul.shutdown()


async def drive(
    mail,
    tmp_path,
    script,
    items=ITEMS,
    sessions=None,
    run_dir=None,
    task_dir=None,
    acceptance_runner=None,
    board=None,
    **over,
):
    worktree = prepare(source(tmp_path), tmp_path / "worktree")
    sessions = sessions or ScriptedSessions(worktree, script, board=board)
    ledger = Ledger(tmp_path / "run")
    res = await director.run_team(
        mail,
        sessions,
        cfg(**over),
        "TASK",
        worktree,
        ledger,
        items,
        run_dir=run_dir or (tmp_path / "run"),
        task_dir=task_dir,
        acceptance_runner=acceptance_runner,
    )
    assert not any(s.running for s in sessions.all), "every session must be stopped"
    assert res["workers_stopped"] is True
    return res, ledger, worktree


async def letters_to(role):
    """The bodies of the letters a role received, oldest first."""
    client = await MailboxClient.connect(role)
    page = await client.inbox(limit=100)
    items = sorted(page["items"], key=lambda item: item["created_at"])
    return [(await client.read(item["id"]))["body"] for item in items]


def events(ledger):
    return [
        json.loads(line)
        for line in ledger.path.read_text(encoding="utf-8").splitlines()
    ]


def mail_indices(ledger, to):
    """Positions in the ledger of the letters mailed to `to`."""
    return [
        i for i, e in enumerate(events(ledger)) if e["ev"] == "mail" and e["to"] == to
    ]


class TestFlow:
    @pytest.mark.asyncio
    async def test_clean_in_one_round(self, team, tmp_path):
        res, _, worktree = await drive(team, tmp_path, all_say("CLEAN"))
        assert (res["verdict"], res["rounds"], res["patches"]) == ("clean", 1, 1)
        assert res["round_log"][0]["verdicts"] == {
            "review_logic": "CLEAN",
            "review_edge": "CLEAN",
        }
        diff = export_diff(worktree)
        sha = hashlib.sha256(diff.encode()).hexdigest()[:16]
        assert await letters_to("review_logic") == [
            prompts.review_letter(diff, 1, sha)
        ]
        assert await letters_to("writer") == ["TASK"], "no send-back on a clean round"

    @pytest.mark.asyncio
    async def test_the_writer_gets_the_test_command(self, team, tmp_path):
        res, _, _ = await drive(
            team, tmp_path, all_say("CLEAN"), test_command="pytest -q"
        )
        assert res["verdict"] == "clean"
        letter = (await letters_to("writer"))[0]
        assert letter.startswith("TASK")
        assert "# Test command" in letter
        assert "pytest -q" in letter

    @pytest.mark.asyncio
    async def test_reviewers_see_the_working_tree_not_the_reply(self, team, tmp_path):
        def script(handle):
            if handle.role == "writer":
                change(handle.worktree, "a = 2\n")
                return FABRICATED  # describes a change it never made
            return "CLEAN"

        res, _, worktree = await drive(team, tmp_path, script)
        letter = (await letters_to("review_logic"))[0]
        diff = export_diff(worktree)
        sha = hashlib.sha256(diff.encode()).hexdigest()[:16]
        assert "git diff HEAD" in letter, "the reviewer reads the tree itself"
        assert sha in letter, "the letter carries the change's identity"
        assert "x.py" in letter, "the summary names the changed file"
        assert "450" not in letter, "the model's transcription never reaches a reviewer"
        assert res["verdict"] == "clean"

    @pytest.mark.asyncio
    async def test_reply_without_a_change_gets_one_reminder(self, team, tmp_path):
        def script(handle):
            if handle.role == "writer":
                if handle.nth == 1:
                    return "done"  # says it is finished, but nothing was changed
                change(handle.worktree, "a = 2\n")
                return "done"
            return "CLEAN"

        res, ledger, _ = await drive(team, tmp_path, script)
        assert (res["verdict"], res["reminders"], res["patches"]) == ("clean", 1, 1)
        assert await letters_to("writer") == ["TASK", prompts.REMINDER_NO_CHANGE]
        reminder, review = (
            mail_indices(ledger, "writer")[1],
            mail_indices(ledger, "review_logic")[0],
        )
        assert reminder < review, "no review before a real change exists"

    @pytest.mark.asyncio
    async def test_no_change_ever_never_becomes_a_round(self, team, tmp_path):
        res, _, _ = await drive(team, tmp_path, lambda handle: "done")
        assert (res["verdict"], res["patches"], res["reminders"]) == ("no_patch", 0, 2)
        assert await letters_to("review_logic") == []
        assert await letters_to("review_edge") == []

    @pytest.mark.asyncio
    async def test_sendback_after_all_reviews_then_clean(self, team, tmp_path):
        def script(handle):
            if handle.role == "review_logic":
                if handle.nth == 1:
                    return "NEEDS_FIX\nx.py: the condition is inverted"
                return "CLEAN"
            if handle.role == "review_edge":
                return (0.2, "CLEAN")  # the slow one of the round
            return acting_writer(handle)

        res, ledger, worktree = await drive(team, tmp_path, script)
        assert (res["verdict"], res["rounds"], res["patches"]) == ("clean", 2, 2)
        to_writer = await letters_to("writer")
        assert len(to_writer) == 2
        assert "1 of the reviews below say NEEDS_FIX" in to_writer[1]
        assert "NEEDS_FIX\nx.py: the condition is inverted" in to_writer[1]
        assert "## review_edge (CLEAN)" in to_writer[1]
        sendback = mail_indices(ledger, "writer")[1]
        replies_before = [e for e in ledger.events[:sendback] if e[0] == "inbound"]
        assert (
            len(replies_before) == 3
        ), "send-back only after the writer and both reviewers answered"
        assert ledger.events[-1][1] == "end"
        first, second = await letters_to("review_logic")
        assert first.startswith("Review round 1.") and "git diff HEAD" in first
        diff = export_diff(worktree)
        sha = hashlib.sha256(diff.encode()).hexdigest()[:16]
        assert second == prompts.review_letter(diff, 2, sha)
        assert "x.py" in second, "the summary names the changed file"

    @pytest.mark.asyncio
    async def test_last_reply_of_a_reviewer_wins(self, team, tmp_path):
        async def script(handle):
            if handle.role == "review_logic":  # answers, then revises
                await handle.reply("CLEAN")
                await asyncio.sleep(0.02)
                await handle.reply("NEEDS_FIX\nx.py: changed my mind")
                return
            if handle.role == "writer":
                change(handle.worktree, "a = 2\n")
                await handle.reply("done")
                return
            return "CLEAN"  # a coroutine script may answer the plain way too

        res, _, _ = await drive(team, tmp_path, script)
        assert res["round_log"][0]["verdicts"] == {
            "review_logic": "NEEDS_FIX",
            "review_edge": "CLEAN",
        }
        assert "changed my mind" in (await letters_to("writer"))[1]

    @pytest.mark.asyncio
    async def test_after_a_reply_the_worker_gets_time_to_finish_its_letter(
        self, team, tmp_path
    ):
        """Replying is one model turn and finishing the letter is the next. The session
        goes on until the letter is done, and its last state is recorded."""

        async def script(handle):
            if handle.role == "writer":
                change(handle.worktree, "a = 2\n")
            await handle.reply("done" if handle.role == "writer" else "CLEAN")
            await asyncio.sleep(0.15)
            await handle.finish()

        res, _, _ = await drive(team, tmp_path, script, settle_secs=1.0)
        assert res["verdict"] == "clean"
        assert {s["role"]: s["letter"] for s in res["sessions"]} == {
            "writer": "completed",
            "review_logic": "completed",
            "review_edge": "completed",
        }

    @pytest.mark.asyncio
    async def test_a_worker_that_never_finishes_its_letter_is_stopped_at_the_cap(
        self, team, tmp_path
    ):
        """The wait for `mail_finish` is bounded: the round goes on, and the letter's
        state is recorded as it was left."""

        async def script(handle):
            if handle.role == "writer":
                return acting_writer(handle)
            await handle.reply("CLEAN")
            await asyncio.sleep(30)

        res, _, _ = await drive(
            team, tmp_path, script, settle_secs=0.3, reviewer_timeout_secs=2.0
        )
        assert res["verdict"] == "clean"
        reviewers = [s for s in res["sessions"] if s["role"] != "writer"]
        assert [s["letter"] for s in reviewers] == ["processing", "processing"]
        assert [s["outcome"] for s in reviewers] == ["replied", "replied"]
        assert min(s["seconds"] for s in reviewers) >= 0.3

    @pytest.mark.asyncio
    async def test_max_rounds(self, team, tmp_path):
        res, _, _ = await drive(
            team, tmp_path, all_say("NEEDS_FIX\nx.py: still not good")
        )
        assert (res["verdict"], res["rounds"]) == ("needs_fix_unresolved", 2)
        assert len(await letters_to("review_logic")) == 2, "one review per round"
        assert len(await letters_to("writer")) == 2, "no send-back after the last round"

    @pytest.mark.asyncio
    async def test_straggler_does_not_block(self, team, tmp_path):
        def script(handle):
            if handle.role == "review_edge":
                return None  # never answers
            if handle.role == "writer":
                return acting_writer(handle)
            return "NEEDS_FIX\nx.py"

        res, _, _ = await drive(team, tmp_path, script)
        assert res["stragglers"] == ["review_edge", "review_edge"], "once per round"
        assert res["round_log"][0]["no_reply"] == ["review_edge"]
        assert "## review_edge\n(no reply)" in (await letters_to("writer"))[1]
        assert res["wall_s"] < 4.0
        seconds = {s["role"]: s["seconds"] for s in res["sessions"]}
        assert (
            seconds["review_logic"] < 0.35 < seconds["review_edge"]
        ), "each session's own duration, not the round's"

    @pytest.mark.asyncio
    async def test_session_without_a_reply_gets_reminders_then_no_patch(
        self, team, tmp_path
    ):
        res, _, _ = await drive(team, tmp_path, lambda handle: EMPTY)
        assert (res["verdict"], res["writer_state"], res["reminders"]) == (
            "no_patch",
            "empty_session",
            2,
        )
        to_writer = await letters_to("writer")
        assert [body[:8] for body in to_writer[1:]] == ["Finish n", "Finish n"], (
            "a writer that ended without a reply is told to finish, not reminded"
        )
        assert await letters_to("review_logic") == [], "nobody reviews a non-change"

    @pytest.mark.asyncio
    async def test_empty_session_then_a_change(self, team, tmp_path):
        def script(handle):
            if handle.role == "writer":
                return EMPTY if handle.nth == 1 else acting_writer(handle)
            return "CLEAN"

        res, _, _ = await drive(team, tmp_path, script)
        assert (res["verdict"], res["reminders"], res["patches"]) == ("clean", 1, 1)

    @pytest.mark.asyncio
    async def test_writer_timeout(self, team, tmp_path):
        res, _, _ = await drive(team, tmp_path, lambda handle: None)
        assert (res["verdict"], res["writer_state"]) == ("no_patch", "timeout")
        assert res["wall_s"] < 3.0

    @pytest.mark.asyncio
    async def test_a_writer_that_crashes_gets_the_reminders_too(self, team, tmp_path):
        """The exit code decides nothing. Codex exits with 1 after a finished turn that
        also reported a warning, so a session that ends with an error and one that ends
        quietly get the same next step; the exit code is kept for the record."""

        def script(handle):
            if handle.role == "writer":
                raise RuntimeError("model endpoint unreachable")
            return "CLEAN"

        res, _, _ = await drive(team, tmp_path, script)
        assert (res["verdict"], res["writer_state"], res["reminders"]) == (
            "no_patch",
            "empty_session",
            2,
        )
        assert [s["exit_code"] for s in res["sessions"]] == [1, 1, 1]

    @pytest.mark.asyncio
    async def test_dead_reviewer_is_not_awaited(self, team, tmp_path):
        """A reviewer whose session dies right after the fan-out is reported at once:
        the round does not sit out the reviewer timeout for it."""

        def script(handle):
            if handle.role == "review_edge":
                raise RuntimeError("exit on start")
            return acting_writer(handle) if handle.role == "writer" else "CLEAN"

        res, _, _ = await drive(team, tmp_path, script, reviewer_timeout_secs=5.0)
        assert res["wall_s"] < 3.0
        assert (res["verdict"], res["round_log"][0]["no_reply"]) == (
            "clean",
            ["review_edge"],
        )

    @pytest.mark.asyncio
    async def test_codex_missing_is_a_team_failure(self, team, tmp_path):
        sessions = CodexSessions(
            cfg(codex="/no/such/codex"), team.seed, tmp_path / "run", tmp_path / "wt"
        )
        res, _, _ = await drive(team, tmp_path, None, sessions=sessions)
        assert res["verdict"] == "team_failed"
        assert "could not be started" in res["error"]
        assert res["rounds"] == 1 and res["sessions"] == []

    @pytest.mark.asyncio
    async def test_too_few_reviews(self, team, tmp_path):
        def script(handle):
            if handle.role == "review_edge":
                return None
            if handle.role == "writer":
                return acting_writer(handle)
            return "NEEDS_FIX\nx.py"

        res, _, _ = await drive(team, tmp_path, script, min_reviews=2)
        assert res["verdict"] == "no_reviews"
        assert await letters_to("writer") == ["TASK"]

    @pytest.mark.asyncio
    async def test_an_advisory_review_lets_acceptance_decide(self, team, tmp_path):
        """With review_required = false a silent reviewer does not void the round: the
        missing review is recorded and the acceptance run is the arbiter."""

        def script(handle):
            if handle.role == "review_edge":
                return None
            if handle.role == "writer":
                return acting_writer(handle)
            return "CLEAN"

        runner = acceptance_script(acceptance_result(passed=3))[0]
        res, _, _ = await drive(
            team,
            tmp_path,
            script,
            min_reviews=2,
            review_required=False,
            acceptance_runner=runner,
        )
        assert res["verdict"] == "clean"
        entry = res["round_log"][0]
        assert entry["review_missing"] is True
        assert res["acceptance"]["passed"] == 3

    @pytest.mark.asyncio
    async def test_unclear_verdicts_do_not_trigger_sendback(self, team, tmp_path):
        res, _, _ = await drive(team, tmp_path, all_say("looks good to me"))
        assert res["verdict"] == "unclear"
        assert await letters_to("writer") == ["TASK"]

    @pytest.mark.asyncio
    async def test_builtin_checklist_gives_one_reviewer_per_check(self, team, tmp_path):
        res, _, _ = await drive(team, tmp_path, all_say("CLEAN"), items=BUILTIN_ITEMS)
        assert (res["verdict"], len(res["round_log"][0]["verdicts"])) == ("clean", 8)
        assert len(await letters_to("review_regression")) == 1
        roles = {role["identity"]: role for role in await team.client.roles()}
        assert roles["writer"]["kind"] == "worker"
        assert roles["review_regression"]["kind"] == "reviewer"
        assert (
            roles["writer"]["parent"]
            == roles["review_regression"]["parent"]
            == "director"
        )

    @pytest.mark.asyncio
    async def test_ledger_records_what_happened(self, team, tmp_path):
        def script(handle):
            if handle.role.startswith("review_") and handle.nth == 1:
                return "NEEDS_FIX\nx.py"
            return acting_writer(handle) if handle.role == "writer" else "CLEAN"

        _, ledger, _ = await drive(team, tmp_path, script)
        log = events(ledger)
        ops = [e["op"] for e in log if e["ev"] == "op"]
        assert ops[0] == "team" and ops[-1] == "end"
        assert ops[1:4] == ["fanout", "sendback", "fanout"]
        mails = [e for e in log if e["ev"] == "mail"]
        assert [m["to"] for m in mails[:3]] == ["writer", "review_logic", "review_edge"]
        assert all(isinstance(m["delivery_ms"], (int, float)) for m in mails)
        times = [e["t"] for e in log]
        assert times == sorted(times)
        inbound = [e for e in log if e["ev"] == "inbound"]
        assert {e["from"] for e in inbound} == {"writer", "review_logic", "review_edge"}


class TestCrossProcess:
    @pytest.mark.asyncio
    async def test_a_worker_reaches_its_mailbox_through_the_mcp_server(
        self, team, tmp_path
    ):
        """The path a Codex worker takes: a separate process running the mailbox MCP
        server on stdio, joined through the seed, bound to one identity."""
        pytest.importorskip("mcp")
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def call(mcp, name, arguments):
            response = await mcp.call_tool(name, arguments)
            if response.structuredContent is not None:
                return response.structuredContent["result"]
            return json.loads(response.content[0].text)

        sessions = CodexSessions(cfg(), team.seed, tmp_path / "run", tmp_path / "wt")
        await team.create_roles(ITEMS)
        letter = await team.send("writer", "task", "Add two numbers", "thread-1")
        command = sessions.server_command("writer")
        # Codex starts the MCP server without this process's PYTHONPATH, so it is started
        # here from a bare environment plus what the session's command line names
        env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
        prefix = f"mcp_servers.{SERVER}.env."
        for override in server_overrides(sessions, "writer"):
            if override.startswith(prefix):
                key, value = override[len(prefix) :].split("=", 1)
                env[key] = json.loads(value)
        assert pathlib.Path(pul.__file__).resolve().parent.parent in [
            pathlib.Path(d) for d in env["PYTHONPATH"].split(os.pathsep)
        ]
        server = StdioServerParameters(command=command[0], args=command[1:], env=env)
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as mcp:
                await mcp.initialize()
                listing = await call(mcp, "mail_list", {})
                assert letter["id"] in [item["id"] for item in listing["items"]]
                body = await call(mcp, "mail_read", {"message_id": letter["id"]})
                assert body["body"] == "Add two numbers"
                claim = await call(mcp, "mail_claim", {"message_id": letter["id"]})
                await call(
                    mcp,
                    "mail_reply",
                    {"message_id": letter["id"], "body": "22", "idempotency_key": "k1"},
                )
                await call(
                    mcp,
                    "mail_finish",
                    {
                        "message_id": letter["id"],
                        "claim_token": claim["claim_token"],
                        "outcome": "completed",
                        "result": "22",
                    },
                )
        replies = await team.replies("writer", "thread-1")
        assert [r["body"] for r in replies] == ["22"]
        assert (await team.client.status("writer", letter["id"]))[
            "state"
        ] == "completed"


class TestUnits:
    def test_search_path(self):
        """What the mailbox server is given: this process's import directories, each
        once, without the current directory or anything that is not there."""
        dirs = search_path()
        assert pathlib.Path(pul.__file__).resolve().parent.parent in [
            pathlib.Path(d) for d in dirs
        ]
        assert len(dirs) == len(set(dirs))
        assert all(
            pathlib.Path(d).is_absolute() and pathlib.Path(d).is_dir() for d in dirs
        )

    def test_classify(self):
        assert prompts.classify("CLEAN") == "CLEAN"
        assert prompts.classify("CLEAN\nthis is not NEEDS_FIX") == "CLEAN", (
            "the verdict is the first line, not a substring of the explanation"
        )
        assert prompts.classify("NEEDS_FIX: x is wrong") == "NEEDS_FIX"
        assert prompts.classify("**CLEAN**\nreviewed") == "CLEAN"
        assert prompts.classify("looks good") == "unclear"
        assert prompts.classify("review\nNEEDS_FIX") == "unclear"
        assert prompts.classify(None) == "unclear"

    def test_writer_prompt_names_the_edit_tool(self):
        assert "apply_patch" in prompts.WRITER
        assert "mx_replace" in prompts.WRITER, "the known non-tool is named as a non-tool"
        assert "no upstream patch" in prompts.WRITER
        assert "mail_finish" in prompts.WRITER

    def test_a_long_task_is_bounded_in_the_board_brief(self):
        assert director._brief("short") == "short"
        long = "x" * 5000
        assert len(director._brief(long).encode("utf-8")) == 4000
        multibyte = "问" * 2000  # 6000 bytes; truncation must not split a character
        assert len(director._brief(multibyte).encode("utf-8")) <= 4000

    def test_a_large_diff_is_bounded_for_the_review_letter(self):
        """A mailbox message is capped at 65536 bytes; a whole library implemented from
        stubs exceeds it, so the review letter carries a truncated diff and points the
        reviewers at the working tree for the rest."""
        assert director._bounded_diff("small change") == "small change"
        big = "x" * 70000
        out = director._bounded_diff(big)
        assert len(out.encode("utf-8")) < 65536
        assert "truncated" in out
        multibyte = "问" * 30000  # 90000 bytes; no character may be split
        out = director._bounded_diff(multibyte)
        assert len(out.encode("utf-8")) < 65536
        assert "truncated" in out

    def test_review_letter_drops_only_the_final_newline(self):
        letter = prompts.review_letter("diff --git a/x b/x\n@@ -1 +1 @@\n-a\n+b\n ", 2)
        assert letter.startswith("Review round 2.")
        assert letter.endswith("+b\n \n```"), "a blank context line is part of the hunk"

    def test_sendback_letter_is_verbatim(self):
        letter = prompts.sendback_letter(
            1, {"review_logic": "NEEDS_FIX\nx.py: inverted", "review_edge": None}
        )
        assert "1 of the reviews below say NEEDS_FIX" in letter
        assert "NEEDS_FIX\nx.py: inverted" in letter
        assert "## review_logic (NEEDS_FIX)" in letter
        assert "## review_edge\n(no reply)" in letter

    def test_config_defaults_and_validation(self, tmp_path):
        base = config.load(None)
        assert (base["max_rounds"], base["model"], base["items"]) == (3, "", "builtin")
        assert (base["run_budget_secs"], base["max_letters"]) == (0.0, 0)
        assert (base["plan_required"], base["acceptance_required"]) == (False, False)
        assert base["mode"] == "directed"
        assert [item["name"] for item in config.items_of(base)] == [
            "relevance",
            "tests",
            "scope",
            "logic",
            "edge",
            "api",
            "deps",
            "regression",
        ]
        path = tmp_path / "team.toml"
        path.write_text('[team]\nmax_rounds = 5\nmodel = "m"\n', encoding="utf-8")
        assert (config.load(path)["max_rounds"], config.load(path)["model"]) == (5, "m")
        assert config.load(path, model="other")["model"] == "other"
        assert config.load(path, model=None)["model"] == "m"
        timeouts = config.load(path, reviewer_timeout_secs=0.4, max_rounds="7")
        assert (
            timeouts["reviewer_timeout_secs"] == 0.4
        ), "a fraction of a second is kept"
        assert timeouts["max_rounds"] == 7
        for text in (
            "[team]\nbogus = 1\n",
            "[team]\nmin_reviews = 99\n",
            "[team]\naddr = 'not an address'\n",
            "[team]\nmax_rounds = 0\n",
            "[team]\nwriter_timeout_secs = 0\n",
            "[team]\nrun_budget_secs = -1\n",
            "[team]\nplan_min_chars = 0\n",
            "[team]\nplan_required = 'yes'\n",
            "[team]\nmode = 'bogus'\n",
        ):
            path.write_text(text, encoding="utf-8")
            with pytest.raises(ValueError):
                config.load(path)

    def test_checks_from_a_file(self, tmp_path):
        checks = tmp_path / "checks.toml"
        checks.write_text(
            '[[items]]\nname = "Security"\nfocus = " Injection "\n', encoding="utf-8"
        )
        config_path = tmp_path / "team.toml"
        config_path.write_text('[team]\nitems = "checks.toml"\n', encoding="utf-8")
        assert config.items_of(config.load(config_path)) == [
            {"name": "security", "focus": "Injection"}
        ]

    def test_sanitize_items(self):
        items = sanitize_items(
            [
                {"name": "Edge Cases!", "focus": " edges "},
                {"name": "edge_cases", "focus": "y"},
            ],
            10,
        )
        assert [item["name"] for item in items] == ["edge_cases", "edge_cases_2"]
        with pytest.raises(ValueError):
            sanitize_items([{"name": "x", "focus": ""}], 10)
        with pytest.raises(ValueError):
            sanitize_items(BUILTIN_ITEMS, 3)

    def test_working_tree_copy_and_export(self, tmp_path):
        src = source(tmp_path)
        (src / "__pycache__").mkdir()
        (src / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\x00")
        worktree = prepare(src, tmp_path / "worktree")
        assert not (worktree / "__pycache__").exists(), "caches are not copied"
        assert export_diff(worktree) == "", "a fresh copy holds no change"
        assert not (src / ".git").exists(), "the source is never touched"
        change(worktree, "a = 2\n")
        (worktree / "y.py").write_text("b = 1\n", encoding="utf-8")
        (worktree / "__pycache__").mkdir()
        (worktree / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\x00")
        diff = export_diff(worktree)
        assert "-a = 1" in diff and "+a = 2" in diff
        assert "+++ b/y.py" in diff, "new files are part of the change"
        assert "pyc" not in diff, "caches the tests leave behind are not"

    def test_session_logging(self, tmp_path, monkeypatch):
        """A session's log gets what the mailbox server prints, unless the user has
        set RUST_LOG."""
        sessions = CodexSessions(cfg(), "127.0.0.1:4100", tmp_path, tmp_path)
        monkeypatch.delenv("RUST_LOG", raising=False)
        assert sessions.session_env()["RUST_LOG"] == RUST_LOG
        assert sessions.session_env()["PATH"] == os.environ["PATH"]
        monkeypatch.setenv("RUST_LOG", "debug")
        assert sessions.session_env()["RUST_LOG"] == "debug"

    def test_codex_command_binds_one_identity_for_one_call(self, tmp_path):
        sessions = CodexSessions(cfg(model="m"), "127.0.0.1:4100", tmp_path, tmp_path)
        cmd = sessions.command("review_logic", "PROMPT", read_only=True)
        assert cmd[:6] == [
            "codex",
            "exec",
            "--json",
            "--ephemeral",
            "--sandbox",
            "read-only",
        ]
        assert cmd[-3:] == ["-m", "m", "PROMPT"]
        overrides = server_overrides(sessions, "review_logic", read_only=True)
        assert "mcp_servers.pulsing-mailbox.required=true" in overrides
        # nobody can approve a tool call in a one-shot session
        assert (
            'mcp_servers.pulsing-mailbox.default_tools_approval_mode="approve"'
            in overrides
        )
        assert f"mcp_servers.{SERVER}.command={json.dumps(sys.executable)}" in overrides
        # the server process imports pulsing from where this process does
        named = next(
            o
            for o in overrides
            if o.startswith(f"mcp_servers.{SERVER}.env.PYTHONPATH=")
        )
        dirs = [
            pathlib.Path(d)
            for d in json.loads(named.split("=", 1)[1]).split(os.pathsep)
        ]
        assert pathlib.Path(pul.__file__).resolve().parent.parent in dirs
        assert set(server_overrides(sessions, "writer")) >= {named}
        args = next(o for o in overrides if o.startswith(f"mcp_servers.{SERVER}.args="))
        server = json.loads(args.split("=", 1)[1])
        assert server[:4] == ["-m", "pulsing.mailbox", "mcp", "--identity"]
        for flag, value in (
            ("--identity", "review_logic"),
            ("--seed", "127.0.0.1:4100"),
            ("--kind", "reviewer"),
        ):
            assert server[server.index(flag) + 1] == value
        writer = sessions.command("writer", "PROMPT", read_only=False)
        assert writer[5] == "workspace-write"
        args = next(
            writer[i + 1]
            for i, part in enumerate(writer)
            if part == "-c" and f"mcp_servers.{SERVER}.args=" in writer[i + 1]
        )
        server = json.loads(args.split("=", 1)[1])
        assert server[server.index("--identity") + 1] == "writer"
        assert server[server.index("--kind") + 1] == "worker"
        plain = CodexSessions(cfg(), "127.0.0.1:4100", tmp_path, tmp_path).command(
            "writer", "PROMPT", read_only=False
        )
        assert "-m" not in plain, "no model named: whatever Codex is configured with"
        assert plain[-1] == "PROMPT"

    def test_a_plain_session_has_no_mcp_servers(self, tmp_path):
        sessions = CodexSessions(
            cfg(), "127.0.0.1:4100", tmp_path, tmp_path / "wt", plain=True
        )
        cmd = sessions.command("agent", "PROMPT", read_only=False)
        assert "mcp_servers" not in " ".join(cmd)
        assert cmd[-1] == "PROMPT"

    def test_sandbox_mounts_only_the_worktree_and_this_mailbox(self, tmp_path):
        sessions = CodexSessions(
            cfg(sandbox="bwrap", bwrap="/usr/bin/bwrap"),
            "127.0.0.1:4100",
            tmp_path,
            tmp_path / "wt",
        )
        cmd = sessions.command("writer", "PROMPT", read_only=False)
        assert cmd[0] == "/usr/bin/bwrap"
        assert "danger-full-access" in cmd
        assert str(tmp_path / "wt") in cmd and "/repo" in cmd
        assert "/opt/codex" in cmd
        at = cmd.index("/run/mail")
        assert cmd[at - 1] == str(tmp_path / "mail" / "writer"), (
            "only this worker's mailbox is mounted, not the whole mail tree"
        )
        joined = " ".join(cmd)
        assert "/opt/pulsing/0" in joined
        at = cmd.index("PYTHONPATH")
        assert cmd[at + 1].startswith("/opt/pulsing/0")
        wt = str(tmp_path / "wt")
        assert cmd[cmd.index(wt) - 1] == "--bind", "the writer may change the worktree"
        reviewer = sessions.command("review_logic", "PROMPT", read_only=True)
        assert reviewer[reviewer.index(wt) - 1] == "--ro-bind", (
            "a reviewer's worktree is read-only in the sandbox"
        )

    def test_sandbox_does_not_mount_the_runner_cwd(self, tmp_path, monkeypatch):
        cwd = tmp_path / "work"
        package = cwd / "board_dev"
        testlib = cwd / "testlib"
        for path in (package, testlib, cwd / "tasks"):
            path.mkdir(parents=True)
        monkeypatch.chdir(cwd)
        monkeypatch.setattr(
            sessions_module,
            "search_path",
            lambda: [str(cwd), str(package), str(testlib), "/usr/lib/python3.10"],
        )
        assert sessions_module.sandbox_dirs() == [str(package)]

    def test_a_run_gets_its_own_codex_home(self, tmp_path):
        template = tmp_path / "template"
        template.mkdir()
        (template / "config.toml").write_text('model = "m"\n', encoding="utf-8")
        (template / "installation_id").write_text("id", encoding="utf-8")
        (template / "skills").mkdir()
        (template / "skills" / "judge.md").write_text("exit early", encoding="utf-8")
        run_dir = tmp_path / "run"
        sessions = CodexSessions(
            cfg(codex_home_template=str(template)),
            "127.0.0.1:4100",
            run_dir,
            tmp_path / "wt",
        )
        home = run_dir / "codex-home"
        assert (home / "config.toml").read_text(encoding="utf-8") == 'model = "m"\n'
        assert (home / "installation_id").read_text(encoding="utf-8") == "id"
        assert not (home / "skills").exists(), "memories and skills are not copied"
        assert sessions.session_env()["HOME"] == str(home)
        assert sessions.session_env()["CODEX_HOME"] == str(home)

    def test_the_board_server_is_added_only_when_enabled(self, tmp_path):
        plain = CodexSessions(cfg(), "127.0.0.1:4100", tmp_path, tmp_path).command(
            "writer", "PROMPT", read_only=False
        )
        assert not any("pulsing-board" in part for part in plain)

        sessions = CodexSessions(
            cfg(board_tools=True),
            "127.0.0.1:4100",
            tmp_path,
            tmp_path,
            board="team",
        )
        overrides = server_overrides(sessions, "writer")
        assert "mcp_servers.pulsing-board.required=true" in overrides
        args = next(
            o for o in overrides if o.startswith("mcp_servers.pulsing-board.args=")
        )
        server = json.loads(args.split("=", 1)[1])
        assert server[:4] == ["-m", "pulsing.board", "mcp", "--identity"]
        assert server[server.index("--identity") + 1] == "writer"
        assert server[server.index("--board") + 1] == "team"
        assert server[server.index("--seed") + 1] == "127.0.0.1:4100"

    def test_dry_run_script_makes_the_partial_then_the_final_change(self, tmp_path):
        (tmp_path / "intervals").mkdir()
        handle = types.SimpleNamespace(role="writer", nth=1, worktree=tmp_path)
        path = tmp_path / "intervals" / "merge.py"
        dry_run.script(handle)
        first = path.read_text(encoding="utf-8")
        assert "sorted(intervals)" in first and "ValueError" not in first
        handle.nth = 2
        dry_run.script(handle)
        assert "raise ValueError" in path.read_text(encoding="utf-8")
        assert dry_run.script(
            types.SimpleNamespace(role="review_logic", nth=1)
        ).startswith("NEEDS_FIX")
        assert (
            dry_run.script(types.SimpleNamespace(role="review_logic", nth=2)) == "CLEAN"
        )


class TestAcceptancePatch:
    def test_the_last_agent_message_is_read_from_a_session_log(self, tmp_path):
        """A planner that writes the plan as its final message and never calls
        mail_reply leaves the text in the log; the director parses that instead of
        losing the round. The last message wins, and non-JSON lines are ignored."""
        log = tmp_path / "plan.log"
        log.write_text(
            '{"type":"thread.started","thread_id":"t"}\n'
            "not json at all\n"
            '{"type":"item.completed","item":{"type":"agent_message","text":"first"}}\n'
            '{"type":"item.completed","item":{"type":"command_execution"}}\n'
            '{"type":"item.completed","item":{"type":"agent_message","text":"the plan"}}\n',
            encoding="utf-8",
        )
        assert sessions_module.last_agent_text(log) == "the plan"
        assert sessions_module.last_agent_text(tmp_path / "missing.log") == ""

    def test_the_hidden_test_patch_is_applied_and_reverted(self, tmp_path):
        worktree = prepare(source(tmp_path), tmp_path / "worktree")
        patch = tmp_path / "test.patch"
        patch.write_text(
            "diff --git a/hidden_test.py b/hidden_test.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/hidden_test.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def test_ok():\n"
            "+    assert True\n",
            encoding="utf-8",
        )
        assert acceptance._apply_test_patch(worktree, patch) is True
        assert (worktree / "hidden_test.py").exists()
        acceptance._revert_test_patch(worktree, patch)
        assert not (worktree / "hidden_test.py").exists()

    def test_a_writer_edit_to_a_patched_file_does_not_stop_the_patch(self, tmp_path):
        """The hidden tests own the test files the patch names: an edit a writer made
        there is discarded before the patch is applied, so the patch always applies and
        the writer is never judged against tests it rewrote."""
        src = source(tmp_path)
        (src / "tests").mkdir()
        (src / "tests" / "test_x.py").write_text("v = 1\n", encoding="utf-8")
        worktree = prepare(src, tmp_path / "worktree")
        (worktree / "tests" / "test_x.py").write_text("v = 999\n", encoding="utf-8")
        patch = tmp_path / "test.patch"
        patch.write_text(
            "diff --git a/tests/test_x.py b/tests/test_x.py\n"
            "--- a/tests/test_x.py\n"
            "+++ b/tests/test_x.py\n"
            "@@ -1 +1 @@\n"
            "-v = 1\n"
            "+v = 2\n",
            encoding="utf-8",
        )
        assert acceptance._apply_test_patch(worktree, patch) is True
        assert (worktree / "tests" / "test_x.py").read_text(encoding="utf-8") == "v = 2\n"
        acceptance._revert_test_patch(worktree, patch)
        assert (worktree / "tests" / "test_x.py").read_text(encoding="utf-8") == "v = 1\n"

    @pytest.mark.asyncio
    async def test_acceptance_does_not_inherit_the_runner_pythonpath(
        self, tmp_path, monkeypatch
    ):
        """The task venv must see the worktree, not the harness's pytest plugins."""
        worktree = prepare(source(tmp_path), tmp_path / "worktree")
        monkeypatch.setenv("PYTHONPATH", "/harness/testlib")
        seen = {}

        class Proc:
            returncode = 0

            async def communicate(self):
                return b"1 passed in 0.01s", b""

        async def fake_exec(*argv, cwd=None, env=None, **kwargs):
            seen["env"] = env
            return Proc()

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        result = await acceptance.run(
            None, worktree, {"acceptance_command": "true"}, timeout=5
        )
        assert result["passed"] == 1
        assert seen["env"]["PYTHONPATH"] == str(worktree)
        assert "/harness/testlib" not in seen["env"]["PYTHONPATH"]

    @pytest.mark.asyncio
    async def test_acceptance_can_run_in_a_networkless_sandbox(
        self, tmp_path, monkeypatch
    ):
        worktree = prepare(source(tmp_path), tmp_path / "worktree")
        venv = tmp_path / "venv"
        venv.mkdir()
        seen = {}

        class Proc:
            returncode = 0

            async def communicate(self):
                return b"1 passed in 0.01s", b""

        async def fake_exec(*argv, cwd=None, env=None, **kwargs):
            seen["argv"] = argv
            return Proc()

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        result = await acceptance.run(
            None,
            worktree,
            {
                "acceptance_command": "python -m pytest",
                "acceptance_command_sandbox": "/opt/venv/bin/python -m pytest",
                "acceptance_sandbox": "bwrap",
                "bwrap": "bwrap",
                "sandbox_venv": str(venv),
            },
            timeout=5,
        )
        argv = seen["argv"]
        assert argv[0] == "bwrap"
        assert "--unshare-net" in argv
        assert str(worktree.resolve()) in argv
        assert "/opt/venv" in argv
        assert result["command"] == "/opt/venv/bin/python -m pytest"
        assert result["passed"] == 1


class TestBoardTools:
    @pytest.mark.asyncio
    async def test_the_director_hosts_a_board_when_enabled(self, tmp_path):
        pytest.importorskip("pulsing.board")
        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            assert mail.board is not None
            await mail.board.open("t", "do it")
            assert (await mail.board.status("t"))["state"] == "open"
        finally:
            await pul.shutdown()

    @pytest.mark.asyncio
    async def test_a_round_opens_one_board_task_per_role(self, tmp_path):
        pytest.importorskip("pulsing.board")
        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            res, _, _ = await drive(mail, tmp_path, all_say("CLEAN"), board_required=True)
        finally:
            await pul.shutdown()
        assert res["verdict"] == "board_missing"
        entry = res["round_log"][0]
        assert entry["writer_board"]["state"] == "open"
        assert "boards" not in entry, "no review starts after the writer gate fails"

    @pytest.mark.asyncio
    async def test_board_aware_workers_finish_the_round_clean(self, tmp_path):
        pytest.importorskip("pulsing.board")

        async def script(handle):
            if handle.role == "writer":
                change(handle.worktree, "a = 2\n")
                claim = await handle.board.claim("round1-writer")
                await handle.board.finish(
                    "round1-writer", claim["token"], evidence="pytest -q: 7 passed"
                )
                return "done"
            task = f"round1-{handle.role}"
            claim = await handle.board.claim(task)
            await handle.board.finish(task, claim["token"], evidence="reviewed")
            return "CLEAN"

        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            res, _, _ = await drive(mail, tmp_path, script, board="team", board_required=True)
        finally:
            await pul.shutdown()
        assert res["verdict"] == "clean"
        entry = res["round_log"][0]
        assert entry["writer_board"]["state"] == "completed"
        assert {role: item["state"] for role, item in entry["boards"].items()} == {
            "review_logic": "completed",
            "review_edge": "completed",
        }

    @pytest.mark.asyncio
    async def test_a_reviewer_that_does_not_finish_is_a_straggler(self, tmp_path):
        pytest.importorskip("pulsing.board")

        async def script(handle):
            if handle.role == "writer":
                change(handle.worktree, "a = 2\n")
                claim = await handle.board.claim("round1-writer")
                await handle.board.finish(
                    "round1-writer", claim["token"], evidence="pytest -q: 7 passed"
                )
                return "done"
            task = f"round1-{handle.role}"
            claim = await handle.board.claim(task)
            if handle.role == "review_edge":
                return "CLEAN"  # replies, but never finishes the board task
            await handle.board.finish(task, claim["token"], evidence="reviewed")
            return "CLEAN"

        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            res, _, _ = await drive(mail, tmp_path, script, board="team", board_required=True)
        finally:
            await pul.shutdown()
        assert (
            res["verdict"] == "clean"
        ), "one straggler does not throw away the reviews"
        entry = res["round_log"][0]
        assert entry["board_missing"] == ["review_edge"]
        assert entry["verdicts"] == {"review_logic": "CLEAN"}
        assert entry["no_reply"] == ["review_edge"]

    @pytest.mark.asyncio
    async def test_a_straggler_that_found_a_defect_still_blocks(self, tmp_path):
        """A reviewer that did not finish its board task and sent CLEAN is dropped. The
        same reviewer sending NEEDS_FIX is kept: a missing board entry must not hide a
        defect and turn the round clean."""
        pytest.importorskip("pulsing.board")

        async def script(handle):
            if handle.role == "writer":
                change(handle.worktree, f"a = {handle.nth + 1}\n")
                task = f"round{handle.nth}-writer"
                claim = await handle.board.claim(task)
                await handle.board.finish(task, claim["token"], evidence="changed")
                return "done"
            task = f"round{handle.nth}-{handle.role}"
            claim = await handle.board.claim(task)
            if handle.role == "review_edge" and handle.nth == 1:
                return "NEEDS_FIX: a is wrong"  # no board_finish on purpose
            await handle.board.finish(task, claim["token"], evidence="reviewed")
            return "CLEAN"

        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            res, _, _ = await drive(mail, tmp_path, script, board="team", board_required=True)
        finally:
            await pul.shutdown()
        assert res["rounds"] == 2, "the unrecorded NEEDS_FIX sends the change back"
        first = res["round_log"][0]
        assert first["board_missing"] == ["review_edge"]
        assert first["verdicts"] == {
            "review_logic": "CLEAN",
            "review_edge": "NEEDS_FIX",
        }
        assert first["no_reply"] == [], "the negative verdict is a reply"
        assert res["verdict"] == "clean"

    @pytest.mark.asyncio
    async def test_an_open_board_task_is_a_record_not_a_block(self, tmp_path):
        """By default the board is advisory: a team that never touches it still gets a
        judged round from its diff, its replies and the checks. The states are kept."""
        pytest.importorskip("pulsing.board")

        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            res, _, _ = await drive(mail, tmp_path, all_say("CLEAN"), board="team")
        finally:
            await pul.shutdown()
        assert res["verdict"] == "clean"
        entry = res["round_log"][0]
        assert entry["writer_board"]["state"] == "open"
        assert entry["board_missing"] == ["review_logic", "review_edge"]
        assert entry["verdicts"] == {
            "review_logic": "CLEAN",
            "review_edge": "CLEAN",
        }, "an open board task does not throw away a reviewer's reply"

    @pytest.mark.asyncio
    async def test_open_writer_boards_are_logged_for_every_part(self, tmp_path):
        """The decomposed path records one board state per part and keeps going."""
        pytest.importorskip("pulsing.board")
        task = tmp_path / "task"
        task.mkdir()
        (task / "split.json").write_text(
            json.dumps(
                {
                    "subtasks": [
                        {"name": "w0", "files": ["x.py"], "brief": "change x"},
                        {"name": "w1", "files": ["y.py"], "brief": "nothing"},
                    ]
                }
            ),
            encoding="utf-8",
        )

        def script(handle):
            if handle.role == "w0":
                change(handle.worktree, "a = 2\n")
            return "done" if handle.role.startswith("w") else "CLEAN"

        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            res, _, _ = await drive(
                mail, tmp_path, script, task_dir=task, writers=2, board="team"
            )
        finally:
            await pul.shutdown()
        assert res["verdict"] == "clean"
        entry = res["round_log"][0]
        assert entry["writers_board_open"] == ["w0", "w1"]
        assert {name: item["state"] for name, item in entry["writers_board"].items()} == {
            "w0": "open",
            "w1": "open",
        }

    @pytest.mark.asyncio
    async def test_a_reminder_can_reclaim_a_dead_writers_board_task(self, tmp_path):
        """The first writer claims the board task and ends without a reply. Its token is
        gone with the session; before the reminder the director must return the task to
        the open list, or the reminder writer can never finish it."""
        pytest.importorskip("pulsing.board")

        async def script(handle):
            if handle.role == "writer":
                if handle.nth == 1:
                    await handle.board.claim("round1-writer")
                    return EMPTY
                claim = await handle.board.claim("round1-writer")
                change(handle.worktree, "a = 2\n")
                await handle.board.finish(
                    "round1-writer", claim["token"], evidence="done"
                )
                return "done"
            task = f"round1-{handle.role}"
            claim = await handle.board.claim(task)
            await handle.board.finish(task, claim["token"], evidence="reviewed")
            return "CLEAN"

        await pul.init()
        try:
            mail = await TeamMail.start(tmp_path, board="team")
            res, _, _ = await drive(mail, tmp_path, script, board="team", board_required=True)
            state = await mail.board.status("round1-writer")
        finally:
            await pul.shutdown()
        assert res["verdict"] == "clean"
        assert res["reminders"] == 1
        assert state["state"] == "completed"
        assert state["attempt"] == 2


class TestDryRun:
    @pytest.mark.asyncio
    async def test_the_bundled_task_without_a_model(self, tmp_path):
        """The whole command, with scripted workers: two rounds, then the acceptance
        tests pass on the change the team leaves behind."""
        bundled = __main__.TASK / "repo" / "intervals" / "merge.py"
        before = bundled.read_text(encoding="utf-8")
        args = argparse.Namespace(
            task=None,
            repo=None,
            task_file=None,
            config=None,
            out=str(tmp_path / "out"),
            model=None,
            addr=None,
            check=True,
            dry_run=True,
        )
        res = await __main__.run(args)
        assert (res["verdict"], res["rounds"], res["patches"]) == ("clean", 2, 2)
        first, second = res["round_log"]
        assert len(first["verdicts"]) == 8
        assert sum(1 for v in first["verdicts"].values() if v == "NEEDS_FIX") == 2
        assert all(v == "CLEAN" for v in second["verdicts"].values())
        assert (res["acceptance"]["passed"], res["acceptance"]["failed"]) == (7, 0)
        run_dir = pathlib.Path(res["run_dir"])
        assert (run_dir / "result.json").exists()
        assert not (run_dir / "plan.md").exists(), "planning is off by default"
        assert res["budget"]["letters"] > 0
        assert (
            (run_dir / "patch.diff")
            .read_text(encoding="utf-8")
            .startswith("diff --git")
        )
        left = run_dir / "worktree" / "intervals" / "merge.py"
        assert "raise ValueError" in left.read_text(encoding="utf-8")
        assert (
            bundled.read_text(encoding="utf-8") == before
        ), "the task is never changed"

    @pytest.mark.asyncio
    async def test_the_planning_gate_without_a_model(self, tmp_path):
        """The same command with plan_required: a scripted planner writes plan.md, the
        writer gets it, and the gate is visible in the ledger."""
        plan_toml = tmp_path / "plan.toml"
        plan_toml.write_text(
            "[team]\nplan_required = true\nplan_min_chars = 100\n", encoding="utf-8"
        )
        args = argparse.Namespace(
            task=None,
            repo=None,
            task_file=None,
            config=str(plan_toml),
            out=str(tmp_path / "out"),
            model=None,
            addr=None,
            check=True,
            dry_run=True,
        )
        res = await __main__.run(args)
        assert res["verdict"] == "clean"
        assert res["plan"]["chars"] >= 100
        run_dir = pathlib.Path(res["run_dir"])
        plan = (run_dir / "plan.md").read_text(encoding="utf-8")
        assert res["plan"]["sha"] == hashlib.sha256(plan.encode()).hexdigest()[:16]
        assert plan.strip() == dry_run.PLAN.strip()
        assert res["acceptance"]["passed"] == 7


class TestResume:
    @pytest.mark.asyncio
    async def test_a_run_continues_after_the_director_dies(self, tmp_path):
        """Kill the director while the reviewers hold their letters, then start a new one on
        the same run directory: the mailboxes come back from their journal and the run
        finishes, without a second copy of a letter that had already been delivered. A
        letter the dead worker had claimed stays processing until its lease would run out;
        the resumed run sends the successor that finishes the round, so each reviewer has
        at most the superseded letter plus the one that was answered."""

        def script(handle):
            if handle.role == "writer":
                (pathlib.Path(handle.worktree) / "intervals" / "merge.py").write_text(
                    dry_run.FINAL, encoding="utf-8"
                )
                return "done"
            return (0.25, "CLEAN")

        items = [{"name": "logic", "focus": "logic"}, {"name": "edge", "focus": "edge"}]
        await pul.init()
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        worktree = run_dir / "worktree"
        prepare(__main__.TASK / "repo", worktree)
        state_path = run_dir / "state.json"
        mail = await TeamMail.start(run_dir)
        if not mail.durable:
            await pul.shutdown()
            pytest.skip("this pulsing build has no durable mailboxes")
        ledger = Ledger(run_dir)
        running = asyncio.create_task(
            director.run_team(
                mail,
                ScriptedSessions(worktree, script),
                cfg(max_rounds=1),
                "TASK",
                worktree,
                ledger,
                items,
                resume=None,
                state_path=state_path,
                mode="dry",
                log=lambda *_: None,
            )
        )
        for _ in range(500):
            if any(event[1] == "fanout" for event in ledger.events):
                break
            await asyncio.sleep(0.02)
        assert any(
            event[1] == "fanout" for event in ledger.events
        ), "the run never reached the review"
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        await (
            pul.shutdown()
        )  # the process dies: the mailboxes are gone, their journals remain

        await pul.init()  # the next process
        mail = await TeamMail.start(run_dir)
        assert mail.durable
        res = await director.run_team(
            mail,
            ScriptedSessions(worktree, script),
            cfg(max_rounds=1),
            "TASK",
            worktree,
            Ledger(run_dir),
            items,
            resume=run_state.read(state_path),
            state_path=state_path,
            mode="dry",
            log=lambda *_: None,
        )
        assert res["verdict"] == "clean"
        assert res["rounds"] == 1
        assert run_state.read(state_path)["phase"] == "done"
        for item in items:
            client = await MailboxClient.connect(f"review_{item['name']}")
            page = await client.inbox(limit=100)
            assert page["counts"]["completed"] >= 1
            assert page["counts"]["unread"] == 0
            assert len(page["items"]) <= 2
        await pul.shutdown()


PLAN = "1. Read x.py and change a.\n2. Verify the new value.\n" * 4


def acceptance_result(
    exit_code=0, passed=7, failed=0, errors=0, timed_out=False, tail="ok"
):
    return {
        "command": "pytest -q",
        "passed": passed,
        "failed": failed,
        "errors": errors,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "seconds": 0.1,
        "output_sha": "0" * 16,
        "output_tail": tail,
    }


def acceptance_script(*results, feedback=None):
    """A fake acceptance runner: each acceptance call takes the next result, the last
    one repeats. A call with a command of the caller's own (the writer's visible checks)
    takes the next of `feedback` (a result, or a list of them) and does not use up an
    acceptance result."""
    calls = {"n": 0, "feedback": 0, "commands": []}
    sequence = feedback if isinstance(feedback, list) else [feedback]

    async def runner(
        task_dir, worktree, cfg, *, timeout=None, command=None, command_sandbox=None
    ):
        if command:
            calls["commands"].append(command)
            result = sequence[min(calls["feedback"], len(sequence) - 1)]
            calls["feedback"] += 1
            return None if result is None else dict(result)
        result = results[min(calls["n"], len(results) - 1)]
        calls["n"] += 1
        return None if result is None else dict(result)

    return runner, calls


class TestPlanGate:
    @pytest.mark.asyncio
    async def test_a_plan_is_written_before_the_writer_starts(self, team, tmp_path):
        def script(handle):
            if handle.role == "planner":
                return PLAN
            if handle.role == "writer":
                change(handle.worktree, "a = 2\n")
                return "done"
            return "CLEAN"

        res, ledger, _ = await drive(
            team, tmp_path, script, plan_required=True, plan_min_chars=100
        )
        assert (res["verdict"], res["plan"]["chars"]) == ("clean", len(PLAN.strip()))
        artifact = (tmp_path / "run" / "plan.md").read_text(encoding="utf-8")
        assert artifact == PLAN.strip() + "\n"
        assert res["plan"]["sha"] == hashlib.sha256(artifact.encode()).hexdigest()[:16]
        assert await letters_to("writer") == [
            prompts.writer_letter("TASK", PLAN.strip())
        ]
        assert await letters_to("planner") == [prompts.plan_letter("TASK")]
        ops = [e["op"] for e in events(ledger) if e["ev"] == "op"]
        assert ops[:3] == ["team", "plan", "fanout"]

    @pytest.mark.asyncio
    async def test_no_plan_means_no_writer(self, team, tmp_path):
        def script(handle):
            return EMPTY if handle.role == "planner" else "CLEAN"

        res, ledger, _ = await drive(
            team, tmp_path, script, plan_required=True, plan_min_chars=10
        )
        assert res["verdict"] == "plan_missing"
        assert await letters_to("writer") == []
        assert [e for e in events(ledger) if e.get("op") == "plan_missing"]


class TestBudget:
    @pytest.mark.asyncio
    async def test_the_wall_clock_budget_stops_the_run(self, team, tmp_path):
        def script(handle):
            if handle.role == "writer":
                return (0.5, acting_writer(handle))
            return "CLEAN"

        res, ledger, _ = await drive(
            team,
            tmp_path,
            script,
            run_budget_secs=0.2,
            writer_timeout_secs=5.0,
        )
        assert res["verdict"] == "budget_exhausted"
        assert res["wall_s"] < 1.5
        assert res["budget"]["letters"] >= 1
        assert any(e.get("op") == "budget_exhausted" for e in events(ledger))

    @pytest.mark.asyncio
    async def test_the_letter_budget_stops_before_the_next_letter(self, team, tmp_path):
        res, _, _ = await drive(team, tmp_path, all_say("CLEAN"), max_letters=1)
        assert res["verdict"] == "budget_exhausted"
        assert res["budget"]["letters"] == 1
        assert await letters_to("writer") == ["TASK"]
        assert await letters_to("review_logic") == []


class TestAcceptanceGate:
    @pytest.mark.asyncio
    async def test_a_clean_round_needs_the_acceptance_command(self, team, tmp_path):
        runner, calls = acceptance_script(acceptance_result())
        res, ledger, _ = await drive(
            team, tmp_path, all_say("CLEAN"), acceptance_runner=runner
        )
        assert res["verdict"] == "clean"
        assert calls["n"] == 1
        assert res["acceptance"]["passed"] == 7
        assert res["round_log"][0]["acceptance"]["exit_code"] == 0
        assert any(e.get("op") == "acceptance" for e in events(ledger))

    @pytest.mark.asyncio
    async def test_a_failed_acceptance_shows_the_writer_its_own_checks(
        self, team, tmp_path
    ):
        failed = acceptance_result(
            exit_code=1, passed=6, failed=1, tail="FAILED test_hidden.py::test_secret"
        )
        visible = acceptance_result(
            exit_code=0, passed=3, failed=0, tail="3 passed, 1 skipped"
        )
        runner, calls = acceptance_script(failed, acceptance_result(), feedback=visible)
        res, ledger, _ = await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=runner,
            max_rounds=2,
            test_command="pytest -q tests",
        )
        assert (res["verdict"], res["rounds"]) == ("clean", 2)
        assert calls["n"] == 2, "the verdict is taken twice; the feedback is not one"
        assert calls["commands"] and set(calls["commands"]) == {"pytest -q tests"}
        writer = await letters_to("writer")
        assert len(writer) == 2
        assert "Acceptance check (round 1) exited 1" in writer[1]
        assert "3 passed, 1 skipped" in writer[1]
        assert "test_secret" not in writer[1], "the acceptance output stays with the coordinator"
        assert any(e.get("op") == "feedback" for e in events(ledger))

    @pytest.mark.asyncio
    async def test_the_feedback_command_is_what_the_writer_sees(self, team, tmp_path):
        failed = acceptance_result(exit_code=1, failed=1, tail="hidden")
        runner, calls = acceptance_script(
            failed, acceptance_result(), feedback=acceptance_result(tail="2 passed")
        )
        _, _, _ = await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=runner,
            max_rounds=2,
            test_command="pytest -q tests",
            feedback_command="python -m mypy src",
        )
        assert calls["commands"] and set(calls["commands"]) == {"python -m mypy src"}

    @pytest.mark.asyncio
    async def test_without_a_visible_check_the_failure_is_named_alone(
        self, team, tmp_path
    ):
        failed = acceptance_result(exit_code=1, failed=1, tail="hidden assert 1 == 2")
        runner, calls = acceptance_script(failed, acceptance_result())
        await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=runner,
            max_rounds=2,
        )
        assert calls["commands"] == [], "no command the writer could run itself"
        writer = await letters_to("writer")
        assert "Acceptance check (round 1) exited 1" in writer[1]
        assert "assert 1 == 2" not in writer[1]

    @pytest.mark.asyncio
    async def test_a_failing_visible_check_goes_back_without_reviewers(
        self, team, tmp_path
    ):
        bad = acceptance_result(
            exit_code=1, failed=2, tail="FAILED tests/test_visible.py::test_a"
        )
        runner, calls = acceptance_script(
            acceptance_result(), feedback=[bad, acceptance_result()]
        )
        res, ledger, _ = await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=runner,
            max_rounds=2,
            test_command="pytest -q tests",
        )
        assert (res["verdict"], res["rounds"]) == ("clean", 2)
        assert res["round_log"][0]["check"]["exit_code"] == 1
        assert "verdicts" not in res["round_log"][0], "no reviewer saw a failing change"
        assert res["round_log"][1]["check"]["exit_code"] == 0
        assert res["round_log"][1]["verdicts"], "the passing change was reviewed"
        writer = await letters_to("writer")
        assert "FAILED tests/test_visible.py::test_a" in writer[1]
        assert any(e.get("op") == "check" for e in events(ledger))
        assert any(e.get("reason") == "visible checks" for e in events(ledger))

    @pytest.mark.asyncio
    async def test_a_visible_check_that_keeps_failing_is_the_verdict(
        self, team, tmp_path
    ):
        bad = acceptance_result(exit_code=1, failed=2, tail="FAILED tests/test_visible.py")
        runner, calls = acceptance_script(acceptance_result(), feedback=bad)
        res, _, _ = await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=runner,
            max_rounds=2,
            test_command="pytest -q tests",
        )
        assert res["verdict"] == "check_failed"
        assert calls["n"] == 0, "the acceptance check was never the verdict"
        assert all("verdicts" not in entry for entry in res["round_log"])

    @pytest.mark.asyncio
    async def test_a_passing_visible_check_lets_the_reviewers_run(self, team, tmp_path):
        runner, calls = acceptance_script(
            acceptance_result(), feedback=acceptance_result(exit_code=0)
        )
        res, _, _ = await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=runner,
            test_command="pytest -q tests",
        )
        assert (res["verdict"], res["rounds"]) == ("clean", 1)
        assert res["round_log"][0]["check"]["exit_code"] == 0
        assert res["round_log"][0]["verdicts"]

    @pytest.mark.asyncio
    async def test_a_failed_acceptance_after_the_last_round_is_the_verdict(
        self, team, tmp_path
    ):
        failed = acceptance_result(exit_code=1, failed=1, tail="still failing")
        runner, calls = acceptance_script(failed)
        res, _, _ = await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=runner,
            max_rounds=2,
        )
        assert (res["verdict"], res["rounds"], calls["n"]) == (
            "acceptance_failed",
            2,
            2,
        )

    @pytest.mark.asyncio
    async def test_acceptance_required_without_a_check_is_a_failure(
        self, team, tmp_path
    ):
        async def nothing(task_dir, worktree, cfg, *, timeout=None):
            return None

        res, _, _ = await drive(
            team,
            tmp_path,
            all_say("CLEAN"),
            acceptance_runner=nothing,
            acceptance_required=True,
        )
        assert res["verdict"] == "acceptance_missing"


def test_the_plan_artifact_is_checked_against_its_hash(tmp_path):
    path = tmp_path / "plan.md"
    path.write_text("a plan\n", encoding="utf-8")
    plan = {"sha": hashlib.sha256(b"a plan\n").hexdigest()[:16], "path": "plan.md"}
    assert director._plan_text(tmp_path, plan) == "a plan\n"
    path.write_text("changed\n", encoding="utf-8")
    with pytest.raises(director.WorkerFailed, match="changed"):
        director._plan_text(tmp_path, plan)


class TestDecomposedWriters:
    """A team whose writer phase is one writer per part of the task's split."""

    def _task(self, tmp_path, parts):
        task = tmp_path / "task"
        task.mkdir()
        (task / "split.json").write_text(
            json.dumps({"subtasks": parts}), encoding="utf-8"
        )
        return task

    @pytest.mark.asyncio
    async def test_a_decomposed_team_has_one_writer_per_part(self, team, tmp_path):
        task = self._task(
            tmp_path,
            [
                {"name": "w0", "files": ["x.py"], "brief": "change x"},
                {"name": "w1", "files": ["y.py"], "brief": "nothing to do"},
            ],
        )
        seen = []

        def script(handle):
            seen.append(handle.role)
            if handle.role == "w0":
                change(handle.worktree, "a = 2\n")
                return "done"
            if handle.role == "w1":
                return "done"
            return "CLEAN"

        res, ledger, worktree = await drive(
            team, tmp_path, script, task_dir=task, writers=2
        )
        assert res["verdict"] == "clean"
        assert res["writers"] == ["w0", "w1"]
        assert sorted(res["round_log"][0]["writers"]) == ["w0", "w1"]
        assert sorted(role for role in seen if role in ("w0", "w1")) == [
            "w0",
            "w1",
        ], "both writers were started, each on its own letter"
        letters = await letters_to("w0")
        assert len(letters) == 1 and "# Your files" in letters[0]
        assert "- x.py" in letters[0] and "change x" in letters[0]

    @pytest.mark.asyncio
    async def test_a_test_file_in_a_part_is_a_check_not_an_owned_file(self, team, tmp_path):
        """A planner may name a test file; the writer is told to run it, never to edit it,
        because the acceptance harness patches that file itself."""
        task = self._task(
            tmp_path,
            [
                {
                    "name": "w0",
                    "files": ["x.py", "tests/test_x.py"],
                    "brief": "change x",
                },
                {"name": "w1", "files": ["y.py"], "brief": "nothing"},
            ],
        )

        def script(handle):
            if handle.role == "w0":
                change(handle.worktree, "a = 2\n")
            return "done" if handle.role.startswith("w") else "CLEAN"

        await drive(team, tmp_path, script, task_dir=task, writers=2)
        letters = await letters_to("w0")
        letter = letters[0]
        assert "# Tests to run (do not edit them)" in letter
        assert "- tests/test_x.py" in letter
        owned = letter.split("# Tests to run")[0]
        assert "- x.py" in owned
        assert "test_x.py" not in owned

    @pytest.mark.asyncio
    async def test_a_decomposed_team_needs_its_split(self, team, tmp_path):
        task = tmp_path / "task"
        task.mkdir()
        with pytest.raises(ValueError, match="split.json"):
            await drive(team, tmp_path, all_say("CLEAN"), task_dir=task, writers=2)

    @pytest.mark.asyncio
    async def test_a_split_with_more_parts_than_writers_is_refused(self, team, tmp_path):
        task = self._task(
            tmp_path,
            [
                {"name": "w0", "files": ["x.py"]},
                {"name": "w1", "files": ["y.py"]},
                {"name": "w2", "files": ["z.py"]},
            ],
        )
        with pytest.raises(ValueError, match="3 parts"):
            await drive(team, tmp_path, all_say("CLEAN"), task_dir=task, writers=2)


PLANNED = """How it divides: x.py and y.py, one writer each.

```json
{"items": [
  {"name": "Left", "intent": "change x", "files": ["x.py"],
   "done": "x is two", "check": "python -m pytest -q"},
  {"name": "right", "intent": "leave y alone", "files": ["y.py"],
   "done": "y is unchanged", "check": "python -m pytest -q"}
]}
```
"""


class TestPlannerIssues:
    """The decomposition the model writes: the planner answers with a note and a JSON
    block, code validates it, and the writers get one item each."""

    def test_a_valid_plan_becomes_items(self, tmp_path):
        note, items = issues.parse_issues(PLANNED, tmp_path, 2)
        assert note.startswith("How it divides") and "json" not in note
        assert [item["name"] for item in items] == ["left", "right"]
        assert items[0]["files"] == ["x.py"] and items[0]["done"] == "x is two"
        assert items[1]["check"] == "python -m pytest -q"

    @pytest.mark.parametrize(
        "text, reason",
        [
            ("", "returned nothing"),
            ("just prose, no block", "no JSON block"),
            ('```json\n{"items": []}\n```', "0 items"),
            (
                '```json\n{"items": [{"name": "", "files": ["x.py"], '
                '"done": "d", "check": "c"}]}\n```',
                "no name of its own",
            ),
            (
                '```json\n{"items": [{"name": "a", "files": [], '
                '"done": "d", "check": "c"}]}\n```',
                "names no files",
            ),
            (
                '```json\n{"items": [{"name": "a", "files": ["../outside.py"], '
                '"done": "d", "check": "c"}]}\n```',
                "not in the repository",
            ),
            (
                '```json\n{"items": [{"name": "a", "files": ["x.py"], '
                '"done": "d", "check": "  "}]}\n```',
                "no visible check",
            ),
            (
                '```json\n{"items": [{"name": "a", "files": ["x.py"], '
                '"done": "d", "check": "c"}, {"name": "b", "files": ["y.py"], '
                '"done": "d", "check": "c"}]}\n```',
                "2 items",
            ),
        ],
    )
    def test_a_plan_the_code_refuses(self, tmp_path, text, reason):
        (tmp_path / "x.py").write_text("a = 1\n", encoding="utf-8")
        with pytest.raises(ValueError, match=reason):
            issues.parse_issues(text, tmp_path, 1)

    @pytest.mark.asyncio
    async def test_the_planner_writes_the_write_review_split(self, team, tmp_path):
        seen = []

        def script(handle):
            seen.append(handle.role)
            if handle.role == "planner":
                return PLANNED
            if handle.role == "left":
                change(handle.worktree, "a = 2\n")
                return "done"
            if handle.role == "right":
                return "done"
            return "CLEAN"

        res, ledger, _ = await drive(
            team,
            tmp_path,
            script,
            plan_required=True,
            decompose="plan",
            writers=2,
        )
        assert res["verdict"] == "clean"
        assert [item["name"] for item in res["issues"]] == ["left", "right"]
        assert res["plan"]["items"] == 2 and res["writers"] == ["left", "right"]
        on_disk = json.loads(
            (tmp_path / "run" / "plan" / "issues.json").read_text(encoding="utf-8")
        )
        assert [item["name"] for item in on_disk["items"]] == ["left", "right"]
        letter = (await letters_to("left"))[0]
        assert "- x.py" in letter and "# Done when" in letter
        assert "# The check that proves it" in letter
        assert "How it divides" in letter, "the note is shared with every writer"
        assert sorted(role for role in seen if role in ("left", "right")) == [
            "left",
            "right",
        ]
        assert any(e.get("op") == "plan" for e in events(ledger))

    @pytest.mark.asyncio
    async def test_an_empty_planner_gets_one_reminder_session(self, team, tmp_path):
        """A planner that ends without a reply is started once more with the task and a
        reminder in its letter; the second answer is the plan."""

        def script(handle):
            if handle.role == "planner":
                return EMPTY if handle.nth == 1 else PLANNED
            if handle.role == "left":
                change(handle.worktree, "a = 2\n")
                return "done"
            if handle.role == "right":
                return "done"
            return "CLEAN"

        res, _, _ = await drive(
            team, tmp_path, script, plan_required=True, decompose="plan", writers=2
        )
        assert res["verdict"] == "clean"
        assert [item["name"] for item in res["issues"]] == ["left", "right"]
        planner = await letters_to("planner")
        assert len(planner) == 2
        assert "ended without a reply" in planner[1]
        assert "TASK" in planner[1], "the reminder carries the task it must plan"

    @pytest.mark.asyncio
    async def test_two_empty_planners_are_plan_missing(self, team, tmp_path):
        def script(handle):
            return EMPTY if handle.role == "planner" else "CLEAN"

        res, _, _ = await drive(
            team, tmp_path, script, plan_required=True, decompose="plan", writers=2
        )
        assert res["verdict"] == "plan_missing"
        assert "returned nothing" in res["error"]
        assert len(await letters_to("planner")) == 2

    @pytest.mark.asyncio
    async def test_a_refused_plan_starts_no_writer(self, team, tmp_path):
        res, _, _ = await drive(
            team,
            tmp_path,
            all_say("no plan here"),
            plan_required=True,
            decompose="plan",
            writers=2,
        )
        assert res["verdict"] == "plan_missing"
        assert "no JSON block" in res["error"]
        assert res["round_log"] == [] and res["writers"] == ["writer"]

    def test_the_plan_mode_needs_the_gate_and_more_than_one_writer(self):
        with pytest.raises(ValueError, match="planning gate"):
            config.load(None, decompose="plan", writers=2)
        with pytest.raises(ValueError, match="more than one writer"):
            config.load(None, decompose="plan", writers=1, plan_required=True)
