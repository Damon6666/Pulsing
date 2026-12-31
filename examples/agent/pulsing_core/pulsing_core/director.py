"""The director: code that drives the write-review team. The model only writes content.

Every "when" is decided here: when the change exists, when a review round is complete,
when to send the change back, when to stop. Each wait is a bounded wait on something that
happens (a reply in a mailbox, the end of a session, a timeout), so nothing polls a model
and nothing can deadlock. The model speaks in exactly one place: as the workers, it
writes the change and the reviews.

A run is resumable. The director writes a small checkpoint at every phase change, and
every letter is sent with a deterministic idempotency key: a resumed run either finds its
letters already delivered (and carries on) or sends them again without creating a second
copy. A letter a dead worker had claimed cannot be claimed again until its lease runs out,
so the resumed run sends the next attempt of that letter and leaves the old one in the
mailbox's records, named in the ledger, instead of pretending it never happened.

Three things are gates rather than suggestions: a plan has to exist before the writer
starts (when the team asks for it), the whole run has a wall-clock and letter budget, and
the final verdict is the acceptance command's exit code, not a reviewer's opinion.
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
import traceback
import uuid

from . import issues, prompts, run_state, skeleton, teamspace as _teamspace
from .budget import Budget, BudgetExhausted
from .checklist import review_name
from .mail import DONE, PLANNER, WRITER
from .sessions import last_agent_text
from .worktree import IGNORED, export_diff, git as tree_git


class WorkerFailed(RuntimeError):
    """A worker could not be started."""


def letter_key(thread_id, role, subject, after=""):
    """The idempotency key of one letter. Same run, role, subject and predecessor always
    give the same key, so a re-send after a crash returns the letter that already exists
    instead of adding a second one."""
    raw = f"{thread_id}|{role}|{subject}|{after}".encode()
    return hashlib.sha256(raw).hexdigest()[:40]


def board_task(round_no, role):
    """The board task a role works on in one round."""
    return f"round{round_no}-{role}"


def split_parts(task_dir, writers):
    """The parts of a decomposed team, from `<task>/split.json`: one writer per part,
    with the files it owns and, when the split has it, the brief of its part. None for
    a team of one writer, which needs no split; `writers` is the cap on parts."""
    if not writers or int(writers) <= 1:
        return None
    path = pathlib.Path(task_dir) / "split.json" if task_dir is not None else None
    if path is None or not path.is_file():
        raise ValueError("a decomposed team needs split.json in the task directory")
    data = json.loads(path.read_text(encoding="utf-8"))
    checked, names = [], set()
    for part in data.get("subtasks") or []:
        name, files = part.get("name"), part.get("files")
        if not isinstance(name, str) or not name or name in names or name == PLANNER:
            raise ValueError("a part of the split has no name of its own")
        if not isinstance(files, list) or not files or not all(
            isinstance(path, str) and path for path in files
        ):
            raise ValueError(f"part {name} has no files")
        if not isinstance(part.get("brief", ""), str):
            raise ValueError(f"the brief of part {name} is not text")
        names.add(name)
        checked.append(
            {"name": name, "files": list(files), "brief": part.get("brief", "")}
        )
    limit = int(writers)
    if not 1 <= len(checked) <= limit:
        raise ValueError(f"the split has {len(checked)} parts, not 1 to {limit}")
    return checked


BOARD_BRIEF_LIMIT = 4000  # the board's MAX_BRIEF, in bytes


EDIT_HINT = (
    "How to edit: use the edit tool of your sandbox, one definition per call: "
    "mx_replace <file> <Class>.<name> <<'EOF' ... EOF, where the text starts with the `def` line of "
    "the definition and holds its whole body. Shell commands cannot write the repository (python, sed, "
    "cp, mv and a heredoc fail with `Read-only file system`): a file written that way is not in the tree."
)


EVIDENCE_EXAMPLES = (
    "What a line of evidence has to be: the command calls that definition, so it would fail if the definition "
    "were wrong. Not accepted: `drop_table: import test -> tinydb imports` (nothing of this unit is called) or "
    "`drop_table: python3 test -> works`. Accepted: `drop_table: python3 /tmp/t_drop.py -> before ['a', 'b'] "
    "after ['b']` (that script makes two tables, calls `db.drop_table('a')` and prints `db.tables()`). Write "
    "small scripts under /tmp, run them from the repository root, and paste what each one printed; pass one of "
    "those commands as the test artifact. Try more than the plainest input: an empty table, a missing key, and "
    "for an argument that takes an iterable both a list and a generator."
)


EXECUTABLE_EVIDENCE = (
    "The board runs the command of every evidence line before it accepts the finish: a line is `name: the "
    "command -> exactly what the command printed` (the whole output, nothing added and no note of your own "
    "after it). A line that is not a command, a command that fails or prints something else, or a command "
    "that never calls its definition is refused, and the refusal says what the command printed."
)

EVIDENCE_DEPTH = (
    "Two examples for every definition, with different inputs (for an argument that takes a list: a list and a "
    "generator; an empty input; a missing key). The definition has to be used on an input: a line whose output "
    "only says what an object is called (`<function ...>`, `<... object at 0x...>`), or that only builds the "
    "thing and prints its name (`make: python3 -c \"print(make())\" -> <Thing object at 0x...>`), shows nothing "
    "and is refused. Accepted: `make: python3 -c \"print(make()(x))\" -> what it gives for x`."
)

LENIENT_ARTIFACTS = (
    "Handing in: you need not pass `artifacts` -- the board records the commands of your evidence lines as "
    "the test artifacts of the unit. Write the evidence as lines `name: the command -> what it printed`, the "
    "command run from the repository root. If you pass artifacts anyway, a small slip (a string for a list, a "
    "file without its sha256) is set right for you."
)


def _evidence_run(cfg):
    """What the board's server needs to run the commands of the evidence lines (`executable_evidence`,
    patch_ph14.py): {"timeout": the seconds per command, "budget": the seconds for one finish}, or None
    without the switch (the gate file then has no "run" and the gate is what it was)."""
    if not (cfg.get("executable_evidence") and cfg.get("evidence_gate")):
        return None
    return {"timeout": float(cfg["evidence_timeout_secs"]), "budget": float(cfg["evidence_budget_secs"]),
            "depth": bool(cfg.get("evidence_depth"))}      # `evidence_depth`, patch_ph15.py


def _artifact_run(cfg):
    """What the board's server needs to complete the artifacts of a finish (`lenient_artifacts`,
    patch_ph17.py): {"timeout": the seconds per command, "budget": the seconds for one finish}, or None
    without the switch (the gate file then has no "artifacts", and a hand-in is what it was)."""
    if not cfg.get("lenient_artifacts"):
        return None
    return {"timeout": float(cfg["evidence_timeout_secs"]), "budget": float(cfg["evidence_budget_secs"])}


def _definition_names(gate_path, worktree, units):
    """(`patch_ph31.py`) {file: [every definition of the file as it is before an edit: `name`, `Class.name`]} for the
    files of `units`. When the gate file exists already (a round that begins again), its list is kept: the tree may
    hold edits by then."""
    try:
        old = json.loads(pathlib.Path(gate_path).read_text(encoding="utf-8")).get("names")
        if isinstance(old, dict) and old:
            return old
    except (OSError, ValueError, AttributeError):
        pass
    names = {}
    for files in units.values():
        for rel in files:
            if rel in names:
                continue
            try:
                module = ast.parse((pathlib.Path(worktree) / rel).read_text(encoding="utf-8"))
            except (OSError, SyntaxError, ValueError):
                continue
            found = []

            def walk(body, prefix):
                for node in body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        found.append(prefix + node.name)
                        if isinstance(node, ast.ClassDef):
                            walk(node.body, prefix + node.name + ".")
            walk(module.body, "")
            names[rel] = sorted(found)
    return names


def _write_finish_gate(cfg, run_dir, task_dir, worktree, parts):
    """With `finish_gate`: the file the board's MCP server reads before it finishes a `unit:*`
    (its path goes into PULSING_FINISH_GATE): the tree and, per unit, the definitions the task
    stubbed in the files of that unit. The server refuses the finish while one of them is still a
    stub and answers with the list and EDIT_HINT. Returns the path; None without the switch or
    without a list of the task's stubs."""
    if not cfg.get("finish_gate") or not run_dir or task_dir is None:
        return None
    wanted = _stub_names(task_dir) or {}
    units = {}
    for part in parts:
        files = {str(rel): sorted(wanted[str(rel)]) for rel in part.get("files") or [] if wanted.get(str(rel))}
        if files:
            units["unit:" + str(part["name"])] = files
    if not units:
        return None
    path = pathlib.Path(run_dir) / "finish_gate.json"
    # `patch_ph31.py`: every definition the units' files hold before an edit; the board answers a hand-in after
    # which one of them is gone (x12n2, x12k2: a new `Query` class without `_generate_test`)
    names = _definition_names(path, worktree, units)
    path.write_text(json.dumps({"tree": str(worktree), "units": units, "hint": _edit_hint(cfg), "names": names,
                                "evidence": bool(cfg.get("evidence_gate")),
                                "arrow": bool(cfg.get("evidence_arrow")),
                                "examples": EVIDENCE_EXAMPLES if cfg.get("evidence_examples") else "",
                                "run": _evidence_run(cfg),
                                "artifacts": _artifact_run(cfg)},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    os.environ["PULSING_FINISH_GATE"] = str(path)
    return path


EDIT_HINT_TOOLS = (
    "How to edit: call the tool edit_replace, one definition per call: `path` is the file and `code` the "
    "whole new definition, from its `def` line to its last line with the indentation it has in the file; "
    "for a method that several classes define add `qual` = Class.name. Shell commands cannot write the "
    "repository (python, sed, cp, mv and a heredoc fail with `Read-only file system`): a file written that "
    "way is not in the tree."
)


def _edit_hint(cfg):
    """The way to edit a file, as the unit's brief and the finish gate's refusals state it: the
    tools with `edit_tools`, the helper commands otherwise (the text of the fifth batch)."""
    return EDIT_HINT_TOOLS if cfg.get("edit_tools") else EDIT_HINT


def _brief(text):
    """The board's copy of a task: a bounded summary. The full task stays in the letter;
    a long problem statement must not make the board reject the open."""
    raw = text.encode("utf-8")
    if len(raw) <= BOARD_BRIEF_LIMIT:
        return text
    return raw[:BOARD_BRIEF_LIMIT].decode("utf-8", "ignore")


def _write_plan(root, text):
    """Write the plan the gate accepted. The file, not the reply, is the artifact: its
    hash goes into the checkpoint and the ledger."""
    path = pathlib.Path(root) / "plan.md"
    temporary = path.with_suffix(".md.tmp")
    with temporary.open("w", encoding="utf-8") as sink:
        sink.write(text)
        sink.flush()
        os.fsync(sink.fileno())
    os.replace(temporary, path)
    return path, hashlib.sha256(text.encode()).hexdigest()[:16]


def _write_issues(root, items):
    """The plan's items as a file beside the note, so a reader and a resumed run find
    the very split the gate accepted."""
    folder = pathlib.Path(root) / "plan"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "issues.json"
    data = json.dumps({"items": items}, indent=1)
    temporary = path.with_suffix(".json.tmp")
    with temporary.open("w", encoding="utf-8") as sink:
        sink.write(data)
        sink.flush()
        os.fsync(sink.fileno())
    os.replace(temporary, path)
    return path, hashlib.sha256(data.encode()).hexdigest()[:16]


def _plan_text(root, plan):
    """The plan on disk, checked against the hash the checkpoint accepted."""
    path = pathlib.Path(root) / plan.get("path", "plan.md")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise WorkerFailed(f"the plan artifact is gone: {error}") from error
    if hashlib.sha256(text.encode()).hexdigest()[:16] != plan.get("sha"):
        raise WorkerFailed("the plan artifact changed since the gate accepted it")
    return text


def _budget_spent(budget):
    remaining = budget.remaining()
    return remaining is not None and remaining <= 0


def _capture_death(session):
    """Keep the evidence of a dead app-server (exit status, the turn's error, its log tail).
    Only sessions that can read their own log know how; the others just get recorded."""
    capture = getattr(session, "capture_death", None)
    if callable(capture):
        capture()


def _test_command_note(cfg):
    """The visible test command, appended to every letter the writer receives.

    The writer is a fresh session each time; without this it guesses at the project's
    environment (and may search the whole machine). Empty means no note, so the letter
    is unchanged for teams that do not set it."""
    command = (cfg.get("test_command") or "").strip()
    if not command:
        return ""
    return (
        "\n\n# Test command\n"
        "Run the project's tests with this command, in the working tree:\n\n"
        "```\n" + command + "\n```"
    )


def _feedback_command(cfg):
    """What the writer is shown after a failed acceptance: the checks it could have run
    itself. `feedback_command`, or the visible test command; the acceptance command is
    never the one shown, since its output may come from hidden tests."""
    return (cfg.get("feedback_command") or "").strip() or (
        cfg.get("test_command") or ""
    ).strip()


async def observe(
    mail, session, letter_id, thread_id, timeout, cfg, ledger, reply_to=None, done=None
):
    """Watch one session until it has done its part: replied to the director.

    Returns "replied", "empty" (the session ended without a reply) or "timeout" (stopped
    by the director). The exit code is recorded, not judged: Codex exits with 1 after a
    finished turn that also reported a warning, so it cannot tell a session that crashed
    from one that worked and never wrote back. Both get the same next step.

    A reply is not the end of the letter: the worker is told to finish it too, and that
    is one more model turn. So after a reply the session goes on until it has finished
    the letter or has ended, and at most `settle_secs`; a reply in that time replaces the
    first. Then the session is stopped, because a worker may keep talking after its work
    is done. Replies are matched to the letter they answer, so a resumed run sees the
    ones delivered before it started."""
    t0 = time.monotonic()
    seen, replied_at = set(), None
    halted = False  # `stop_when_done` (patch_ph12.py): the round's end, not a reply, ended this
    while True:
        for letter in await mail.replies(session.role, thread_id, since=0.0):
            if letter["id"] in seen:
                continue
            if reply_to is not None and letter.get("in_reply_to") != reply_to:
                continue
            seen.add(letter["id"])
            if ledger:
                ledger.inbound(session.role, letter["body"])
            if replied_at is None:
                replied_at = time.monotonic()
        if replied_at is None and done is not None and done.is_set():
            # `stop_when_done` (patch_ph12.py): the board is settled and the round is ending; the
            # session gets the settle time and no more
            replied_at, halted = time.monotonic(), True
        if replied_at is not None:
            state = await mail.state(session.role, letter_id)
            if state in DONE or time.monotonic() - replied_at >= cfg["settle_secs"]:
                await session.stop()
                session.letter_state = state
                return "halted" if halted else "replied"
        if not session.running:
            await session.stop()
            if seen:
                session.letter_state = await mail.state(session.role, letter_id)
                return "replied"
            return "empty"
        if time.monotonic() - t0 >= timeout:
            await session.stop()
            return "timeout"
        await asyncio.sleep(cfg["poll_secs"])


async def _start(sessions, role, prompt, read_only, tag):
    try:
        return await sessions.start(role, prompt, read_only=read_only, tag=tag)
    except OSError as e:
        raise WorkerFailed(f"{role} could not be started: {e}") from e


async def _ensure_letter(mail, role, subject, body, thread_id, previous):
    """The letter this phase needs, as (id, state). `previous` is the id from the
    checkpoint, if any.

    A letter that is done or still waiting for a worker is reused. A letter a dead worker
    had claimed (processing) cannot be claimed again until its lease runs out, so the next
    attempt is sent as a new letter — keyed by the one it replaces, so that repeating the
    resume does not grow a chain."""
    if previous:
        try:
            state = await mail.state(role, previous)
        except ValueError:  # the mailbox no longer has it
            state = None
        if state in ("unread", "read") or state in DONE:
            return previous, state
        key = letter_key(thread_id, role, subject, after=previous)
    else:
        key = letter_key(thread_id, role, subject)
    letter = await mail.send(role, subject, body, thread_id, key=key)
    if letter["state"] == "processing":
        # the key names a letter a dead worker had claimed: send its successor
        key = letter_key(thread_id, role, subject, after=letter["id"])
        letter = await mail.send(role, subject, body, thread_id, key=key)
    return letter["id"], letter["state"]


async def wait_patch(
    mail, sessions, cfg, worktree, first, thread_id, res, ledger, tag, round_no, budget
):
    """The change of this round, or None (cap reached, or the writer kept ending
    sessions without a change past max_reminders).

    The writer's reply is only the signal "this round is done". The change that is
    reviewed is `git diff HEAD` of the working tree, exported by code: a model may
    describe a diff it never applied, and a reviewer cannot tell fiction from a real
    change. A reply without a change gets one reminder, like a session that ends
    without a reply."""
    t_round = time.monotonic()
    subject, body = first
    n = 0
    previous = None
    while True:
        remaining = budget.timeout(
            cfg["writer_timeout_secs"] - (time.monotonic() - t_round)
        )
        if remaining <= 0:
            res["writer_state"] = "timeout"
            return None
        n += 1
        letter_id, state = await _ensure_letter(
            mail, WRITER, subject, body, thread_id, previous
        )
        if state in DONE:
            # The writer already answered this letter (before the crash, or earlier):
            # the worktree carries whatever it changed.
            diff = export_diff(worktree)
            if diff and diff.strip():
                res["writer_state"] = "patch"
                return diff
            res["writer_state"] = "no_change"
            subject, body = "reminder", prompts.REMINDER_NO_CHANGE
        else:
            session = await _start(
                sessions,
                WRITER,
                prompts.writer_prompt(letter_id=letter_id, body=body),
                False,
                f"{tag}-writer-{n}",
            )
            outcome = await observe(
                mail,
                session,
                letter_id,
                thread_id,
                remaining,
                cfg,
                ledger,
                reply_to=letter_id,
            )
            session.outcome = outcome
            res["sessions"].append(session.record())
            if outcome == "timeout" and _budget_spent(budget):
                raise BudgetExhausted("wall-clock budget is spent")
            if outcome == "replied":
                diff = export_diff(worktree)
                if diff and diff.strip():
                    res["writer_state"] = "patch"
                    return diff
                res["writer_state"] = "no_change"
                subject, body = "reminder", prompts.REMINDER_NO_CHANGE
            elif outcome == "empty":
                res["writer_state"] = "empty_session"
                if cfg.get("second_pass") and _change(worktree):
                    # what it left goes to the second pass, not to a reminder
                    return _change(worktree)
                subject, body = "reminder", prompts.REMINDER_EMPTY
            else:
                res["writer_state"] = outcome  # timeout
                # with a second pass on, what is in the tree -- or nothing at all
                # -- goes there: only a run that never changes anything is no patch
                return None
        if res["reminders"] >= cfg["max_reminders"]:
            return None
        if mail.board:
            # The previous writer session may have died holding the board task. Its
            # token died with it, so the reminder session could never finish; release
            # the claim before mailing the reminder.
            await mail.board.force_release(board_task(round_no, WRITER))
        res["reminders"] += 1
        ledger.op("reminder", to=WRITER, reason=res["writer_state"])
        # The reminder replaces the letter this loop waits on; its number keeps the
        # idempotency keys of successive reminders apart.
        subject = f"reminder {n}"
        previous = None


async def wait_writers(
    mail,
    sessions,
    cfg,
    worktree,
    letters,
    thread_id,
    res,
    ledger,
    tag,
    budget,
    timeouts=None,
    prompt_maker=None,
):
    """Every writer of a decomposed round, in parallel: each gets its letter, a session
    and its board task, and the round waits for all of them. The change that is reviewed
    is the working tree's diff, exported by code once they are done; a writer that ends
    without a reply leaves its files unwritten, and the round goes on without it."""
    states = {}

    async def one(role, letter):
        subject, body = letter
        # a scheduled round may give a unit less than the writer timeout
        remaining = budget.timeout((timeouts or {}).get(role, cfg["writer_timeout_secs"]))
        if remaining <= 0:
            states[role] = "timeout"
            return
        letter_id, state = await _ensure_letter(
            mail, role, subject, body, thread_id, None
        )
        if state in DONE:
            states[role] = "answered"
            return
        session = await _start(
            sessions,
            role,
            (prompt_maker or prompts.writer_prompt)(
                role, letter_id=letter_id, body=body
            ),
            False,
            f"{tag}-{role}",
        )
        outcome = await observe(
            mail,
            session,
            letter_id,
            thread_id,
            remaining,
            cfg,
            ledger,
            reply_to=letter_id,
        )
        session.outcome = outcome
        res["sessions"].append(session.record())
        states[role] = outcome
        ledger.op("writer", role=role, outcome=outcome, seconds=session.seconds)
        if outcome == "timeout" and _budget_spent(budget):
            raise BudgetExhausted("wall-clock budget is spent")

    await asyncio.gather(*(one(role, letter) for role, letter in letters.items()))
    diff = export_diff(worktree)
    return (diff if diff and diff.strip() else None), states


async def _task_letters(mail, task, plan, parts, round_no, res, cfg):
    """The letters of a round, one per writer: its files, its brief, its board task."""
    letters = {}
    for part in parts:
        role = part["name"]
        body = prompts.writer_letter(task, plan, part=part) + _test_command_note(cfg)
        if mail.board:
            name = board_task(round_no, role)
            await mail.board.open(name, _brief(task))
            body = prompts.board_note(name) + "\n\n" + body
        letters[role] = ["task", body]
    res["letters"] = letters
    return letters


def _fingerprint(parts):
    return hashlib.sha256(
        json.dumps([[p["name"], sorted(p.get("files") or [])] for p in parts]).encode()
    ).hexdigest()[:16]


def _schedule(worktree, parts, cfg, res):
    """The dependency schedule of this team's units, for `scheduled_writer_round`.

    It is built while the tree is still pristine (its stub counts are the gate's
    baseline) and kept in the state, so a resumed run follows the stages it started
    with even after writers have changed imports. None for a team that runs flat."""
    if not cfg.get("skeleton"):
        return None
    mark = _fingerprint(parts)
    kept = res.get("skeleton")
    if isinstance(kept, dict) and kept.get("fingerprint") == mark:
        return kept
    sched = skeleton.build(worktree, parts, stages=int(cfg["schedule_stages"]))
    res["skeleton"] = {
        "fingerprint": mark,
        "stages": sched["stages"],
        "layers": sched["layers"],
        "critical_path": sched["critical_path"],
        "units": [
            {
                key: unit[key]
                for key in ("name", "files", "deps", "stubs", "lines", "critical", "weight")
            }
            for unit in sched["units"]
        ],
    }
    return res["skeleton"]


def _stage_gate(worktree, stage_parts, units, cfg):
    """What the next stage may build on. Every file of a finished stage has to compile,
    and no unit may still hold more than `stub_rework_ratio` of the stubs it was
    given. Pure code: no session, and no bytecode written into the tree."""
    gate = {"compile_errors": {}, "stubs_left": {}, "rework": []}
    ratio = float(cfg["stub_rework_ratio"])
    for part in stage_parts:
        role = part["name"]
        errors, left = [], 0
        for rel in part.get("files") or []:
            path = pathlib.Path(worktree) / rel
            if not path.is_file():
                continue
            try:
                source = path.read_bytes()
                compile(source, rel, "exec")
                left += skeleton.stub_count(source)
            except (SyntaxError, ValueError) as exc:
                errors.append(f"{rel}: {exc}")
        gate["stubs_left"][role] = left
        if errors:
            gate["compile_errors"][role] = errors
        given = units.get(role, {}).get("stubs", 0)
        if errors or (given and left > ratio * given):
            gate["rework"].append(role)
    return gate


async def _rework_letters(mail, task, plan, parts, gate, round_no, attempt, cfg):
    """The letter of a unit the stage gate sent back: what the gate saw, then its brief
    again. Its board task for this attempt is opened with the letter."""
    letters = {}
    for part in parts:
        role = part["name"]
        found = []
        errors = gate["compile_errors"].get(role) or []
        if errors:
            found.append(
                "these files of yours do not compile:\n"
                + "\n".join(f"  {line}" for line in errors)
            )
        left = gate["stubs_left"].get(role, 0)
        if left:
            found.append(
                f"{left} function(s) in your files are still stubs "
                "(a bare pass, ..., or raise NotImplementedError)"
            )
        body = (
            "The stage gate sent your unit back: "
            + "; ".join(found)
            + ".\n\nFix that now: the units that build on your files start after "
            "this. Write the smallest edit first.\n\n"
            + prompts.writer_letter(task, plan, part=part)
            + _test_command_note(cfg)
        )
        if mail.board:
            name = f"round{round_no}-{role}-gate{attempt}"
            await mail.board.open(name, _brief(body))
            body = prompts.board_note(name) + "\n\n" + body
        letters[role] = [f"stage gate {attempt}", body]
    return letters


def _continuation_share(cfg, parts, res, count):
    """Seconds per continuing unit: what is left of the team's compute cap after every
    session so far, minus what the reviews still need. The cap is what the same number
    of independent writers may spend, so a continuation never buys the team compute the
    sampling baseline does not have."""
    cap = float(cfg.get("compute_cap_secs") or 0) or (
        float(cfg["writer_timeout_secs"]) * len(parts)
    )
    used = sum(float(s.get("seconds") or 0) for s in res.get("sessions") or [])
    left = cap - used - float(cfg.get("review_reserve_secs") or 0)
    if count <= 0 or left <= 0:
        return 0.0
    return min(float(cfg["writer_timeout_secs"]), left / count)


async def scheduled_writer_round(
    mail,
    sessions,
    cfg,
    worktree,
    task,
    plan,
    parts,
    sched,
    thread_id,
    res,
    ledger,
    tag,
    round_no,
    entry,
    budget,
    save=None,
):
    """The writers of a round in dependency stages.

    A stage's units start together, and the next stage starts when this one is done
    and has passed its gate: a unit is then written against code that exists, not
    against the stubs of a unit still in progress. A unit that ran out of time may
    continue in a fresh session on what the early units did not use of the team's
    budget, the critical path first.
    """
    by_name = {part["name"]: part for part in parts}
    units = {unit["name"]: unit for unit in sched["units"]}
    cap = float(cfg["writer_timeout_secs"])
    early = min(cap, float(cfg.get("early_stage_secs") or 0) or cap)
    log = entry.setdefault("stages", [])
    states = {}
    last = len(sched["stages"]) - 1
    for idx, names in enumerate(sched["stages"]):
        stage_parts = [by_name[name] for name in names if name in by_name]
        if not stage_parts:
            continue
        done = next((rec for rec in log if rec["layer"] == idx), None)
        if done is not None:
            states.update(done.get("states") or {})
            continue
        started = time.monotonic()
        limit = cap if idx == last else early
        letters = {}
        for part in stage_parts:
            subject, body = (res.get("letters") or {}).get(part["name"]) or ["task", ""]
            if cfg.get("layer_gate"):
                body += (
                    "\n\n# Stage gate\n"
                    "When you end, your files are compiled and their stubs are counted: "
                    "a file that does not compile, or a unit that still holds most of "
                    "its stubs, is sent back before the next stage starts."
                )
            letters[part["name"]] = [subject, body]
        _, stage_states = await wait_writers(
            mail,
            sessions,
            cfg,
            worktree,
            letters,
            thread_id,
            res,
            ledger,
            f"{tag}-s{idx}",
            budget,
            timeouts={role: limit for role in letters},
        )
        states.update(stage_states)
        rec = {
            "layer": idx,
            "parts": [part["name"] for part in stage_parts],
            "states": dict(stage_states),
            "limit": limit,
            "seconds": round(time.monotonic() - started, 1),
        }
        if cfg.get("layer_gate"):
            gate = _stage_gate(worktree, stage_parts, units, cfg)
            ledger.op(
                "stage_gate",
                stage=idx,
                rework=gate["rework"],
                compile_errors=gate["compile_errors"],
                stubs_left=gate["stubs_left"],
            )
            attempts = 0
            while gate["rework"] and attempts < int(cfg["gate_rework"]):
                attempts += 1
                back = [by_name[name] for name in gate["rework"] if name in by_name]
                letters = await _rework_letters(
                    mail, task, plan, back, gate, round_no, attempts, cfg
                )
                _, again = await wait_writers(
                    mail,
                    sessions,
                    cfg,
                    worktree,
                    letters,
                    thread_id,
                    res,
                    ledger,
                    f"{tag}-s{idx}-gate{attempts}",
                    budget,
                    timeouts={role: float(cfg["gate_rework_secs"]) for role in letters},
                )
                states.update(again)
                gate = _stage_gate(worktree, stage_parts, units, cfg)
                ledger.op(
                    "stage_gate",
                    stage=idx,
                    after="rework",
                    rework=gate["rework"],
                    compile_errors=gate["compile_errors"],
                    stubs_left=gate["stubs_left"],
                )
                rec["rework"] = {
                    "rounds": attempts,
                    "states": dict(again),
                    "seconds": round(time.monotonic() - started, 1) - rec["seconds"],
                }
            rec["gate"] = gate
        log.append(rec)
        if save:
            save()
    for attempt in range(1, int(cfg["continue_rounds"]) + 1):
        if attempt <= int(entry.get("continuations") or 0):
            continue
        late = [
            name
            for name, unit in sorted(
                units.items(),
                key=lambda kv: (
                    not kv[1].get("critical", False),
                    -float(kv[1].get("weight") or 0),
                ),
            )
            if states.get(name) == "timeout" and name in by_name
        ]
        # the critical path first: when the bank is too small for everyone, the units
        # at the end of the line are the ones dropped
        floor = float(cfg["continue_floor_secs"])
        while late and _continuation_share(cfg, parts, res, len(late)) < floor:
            late.pop()
        if not late:
            break
        share = _continuation_share(cfg, parts, res, len(late))
        started = time.monotonic()
        letters = {}
        for name in late:
            body = (
                f"Your previous session on this unit ran out of time; its changes "
                f"are in the working tree. You continue it in a fresh session, for "
                f"about {int(share)} seconds: read your files, compare them with "
                "the task, run what you can, and finish what is missing or wrong. "
                "A session that only reads is a wasted continuation.\n\n"
                + prompts.writer_letter(task, plan, part=by_name[name])
                + _test_command_note(cfg)
            )
            if mail.board:
                task_name = f"round{round_no}-{name}-cont{attempt}"
                await mail.board.open(task_name, _brief(body))
                body = prompts.board_note(task_name) + "\n\n" + body
            letters[name] = [f"continue {attempt}", body]
        _, more = await wait_writers(
            mail,
            sessions,
            cfg,
            worktree,
            letters,
            thread_id,
            res,
            ledger,
            f"{tag}-cont{attempt}",
            budget,
            timeouts={name: share for name in late},
        )
        states.update(more)
        entry["continuations"] = attempt
        entry.setdefault("continuation_log", []).append(
            {
                "attempt": attempt,
                "parts": list(late),
                "share": round(share, 1),
                "states": dict(more),
                "seconds": round(time.monotonic() - started, 1),
            }
        )
        if save:
            save()
    diff = export_diff(worktree)
    return (diff if diff and diff.strip() else None), states


async def _repair_letters(mail, body, parts, next_round, res):
    """The same send-back to every writer of a decomposed team, each fixing its own
    files; its board task for the next round is opened with the letter."""
    letters = {}
    for part in parts:
        role = part["name"]
        text = body
        if mail.board:
            name = board_task(next_round, role)
            await mail.board.open(name, _brief(body))
            text = prompts.board_note(name) + "\n\n" + text
        letters[role] = [f"send-back (round {next_round - 1})", text]
    res["letters"] = letters
    return letters


def _ending(outcome, touched=True, single=False):
    """How a first session ended, as its second letter says it. A writer whose files
    hold no change is told so, whatever that session did. A team of one writer gets
    the wording that has no team in it."""
    if outcome == "empty_session":
        outcome = "empty"
    if single:
        endings = prompts.SECOND_PASS_SINGLE
        answered = prompts.SECOND_PASS_SINGLE_ANSWERED
        answered_nothing = prompts.SECOND_PASS_SINGLE_ANSWERED_NOTHING
        nothing = prompts.SECOND_PASS_SINGLE_NOTHING
    else:
        endings = prompts.SECOND_PASS_ENDINGS
        answered = prompts.SECOND_PASS_ANSWERED
        answered_nothing = prompts.SECOND_PASS_ANSWERED_NOTHING
        nothing = prompts.SECOND_PASS_NOTHING
    if not touched:
        return nothing.get(outcome, answered_nothing)
    return endings.get(outcome, answered)


def _change(worktree):
    """The working tree's change, or None when there is none."""
    diff = export_diff(worktree)
    return diff if diff and diff.strip() else None


TREE_CHECK_SECS = 120.0  # a tree may hang at import; the check must not cost the pass


def _touched(worktree, files):
    """Whether a unit's files differ from the baseline, new files included (the
    whole tree when the unit names none); read through a temporary index, as the
    change itself is. True when that cannot be told, so that a letter never says
    a change is missing on a guess."""
    root = pathlib.Path(worktree)
    index = root / ".git" / "write-review-index"
    env = dict(os.environ, GIT_INDEX_FILE=str(index))
    try:
        if tree_git(root, "read-tree", "HEAD", env=env).returncode != 0:
            return True
        tree_git(root, "add", "-A", "--", *(files or []), env=env)
        return (
            tree_git(
                root,
                "diff",
                "--cached",
                "--quiet",
                "HEAD",
                "--",
                *(files or []),
                env=env,
            ).returncode
            != 0
        )
    finally:
        index.unlink(missing_ok=True)


def _snapshot(worktree, root):
    """The tree as the first pass left it, for the undo after the second pass.

    Taken once, and put in place whole: a run resumed in the second pass must not
    snapshot a tree that is half way through it, nor find half a copy. None without
    a run directory."""
    if root is None:
        return None
    keep = pathlib.Path(root) / "pass1"
    if keep.is_dir():
        return keep
    part = keep.with_name("pass1.part")
    shutil.rmtree(part, ignore_errors=True)
    shutil.copytree(worktree, part, ignore=shutil.ignore_patterns(*IGNORED))
    os.replace(part, keep)
    return keep


def _compiles(source, rel):
    try:
        compile(source, rel, "exec")
        return True
    except (SyntaxError, ValueError):
        return False


def _given(worktree):
    """The files the task gave: every file in HEAD."""
    out = tree_git(worktree, "ls-tree", "-r", "--name-only", "-z", "HEAD")
    if out.returncode != 0:
        return []
    return [rel for rel in out.stdout.split("\0") if rel]


def _task_version(worktree, rel):
    """The task's own text of a file, as bytes; None when git cannot give it."""
    try:
        out = subprocess.run(
            ["git", "-C", str(worktree), "show", f"HEAD:{rel}"],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


def _undo_breakage(worktree, keep, units):
    """What the second pass broke, put back.

    The files in question are those the task gave and those a unit was to write.
    Three things go back: a file that was in the tree after the first pass and is
    gone now; a Python file that compiled after the first pass and does not now
    (its text of after the first pass goes back); one that compiled as the task gave
    it and does not compile now, nor did after the first pass (the task's text goes
    back: a file that does not compile keeps all that imports it from loading).

    Nothing else is touched. A change that merely works worse is for the acceptance
    run to judge, and a file a session made and removed itself is its own business.
    Each entry names the unit whose files list the file, when one does. Returns what
    was put back, with the error in place of a restore that failed."""
    files = _given(worktree)
    for part in units:
        for rel in part.get("files") or []:
            if rel not in files:
                files.append(rel)

    def owner_of(rel):
        for part in units:
            if not part.get("files") or rel in part["files"]:  # none named: all
                return part["name"]
        return None

    undone = []
    for rel in files:
        before = keep / rel
        now = pathlib.Path(worktree) / rel
        entry = {"unit": owner_of(rel), "file": rel, "why": "could not be checked"}
        try:
            if not before.is_file():
                continue  # not in the tree after the first pass: nothing is lost
            was = before.read_bytes()
            if not now.is_file():
                back, why = was, "is gone"
            elif not rel.endswith(".py") or _compiles(now.read_bytes(), rel):
                continue
            elif _compiles(was, rel):
                back, why = was, "does not compile"
            else:
                back = _task_version(worktree, rel)
                if back is None or not _compiles(back, rel):
                    continue
                why = "does not compile, and did not after the first pass either"
            entry["why"] = why
            now.parent.mkdir(parents=True, exist_ok=True)
            if now.exists() and not now.is_file():
                raise OSError(f"{now} is not a file")
            now.write_bytes(back)
        except OSError as error:
            entry["error"] = str(error)
        undone.append(entry)
    return undone


async def _tree_check(task_dir, worktree, cfg, budget, acceptance_runner):
    """The visible check on the tree the first pass left: what any writer can run
    itself. The acceptance command is never the one shown."""
    visible = _feedback_command(cfg)
    if not visible or acceptance_runner is None:
        return None
    return await acceptance_runner(
        task_dir,
        worktree,
        cfg,
        timeout=budget.timeout(
            min(float(cfg["acceptance_timeout_secs"]), TREE_CHECK_SECS)
        ),
        command=visible,
        command_sandbox=cfg.get("feedback_command_sandbox") or "",
    )


async def second_pass(
    mail,
    sessions,
    cfg,
    task,
    worktree,
    task_dir,
    parts,
    first_letters,
    first,
    thread_id,
    res,
    ledger,
    tag,
    round_no,
    budget,
    acceptance_runner,
    entry,
    save=None,
    root=None,
):
    """One fresh session per unit on the integrated tree (config: second_pass).

    The first pass is written against stubs. A unit that finished early found the code
    it depends on missing and could not test its own (a command line interface with no
    library to import); a unit that ran out of time was cut off in the middle of its
    work; a reply that named a gap in a peer's file reached nobody who owns that file.
    This pass comes after all of that. Each unit gets its first letter again, behind
    how its first session ended, the visible check on the tree as it stands, and the
    replies of its peers that name its files.

    A letter is keyed by its subject, so a resumed run finds the letters of this pass
    where they were and starts a session only for one no worker ever finished. What
    was computed before the crash -- how the first sessions ended, the replies -- is
    kept in the round's entry. The tree as the first pass left it is kept under
    `root`; what the second pass then broke is put back. Returns the tree's
    change after the pass."""
    mode = cfg.get("second_pass") or ""
    roster = parts if parts else [{"name": WRITER, "files": []}]
    prior = entry.get("second_pass") or {}
    if prior.get("first"):
        first = prior["first"]
    if not parts and first.get(WRITER) == "patch":
        first = {WRITER: "replied"}  # the state says the tree changed; a session said so
    if not parts and first.get(WRITER) == "patch":
        first = {WRITER: "replied"}  # the state says the tree changed; a session said so
    record = {
        "mode": mode,
        "first": {part["name"]: first.get(part["name"]) for part in roster},
        "parts": [],
        "letters": {},
        "states": {},
    }
    unfinished = tuple(prompts.SECOND_PASS_ENDINGS) + ("empty_session",)
    wanted = [
        part
        for part in roster
        if mode == "all" or first.get(part["name"]) in unfinished
    ]
    if not wanted:
        entry["second_pass"] = record
        return _change(worktree)

    reports = prior.get("reports")
    if reports is None:
        reports = {}
        for part in roster:
            found = await mail.latest_reply(part["name"], thread_id)
            reports[part["name"]] = (found or {}).get("body") or ""
    record["reports"] = reports
    check = await _tree_check(task_dir, worktree, cfg, budget, acceptance_runner)
    if check is not None:
        record["check"] = {
            key: check.get(key)
            for key in ("command", "exit_code", "timed_out", "seconds", "output_sha")
        }
        ledger.op("tree_check", round=round_no, **record["check"])
    subject = f"second pass (round {round_no})"
    drafted = _change(worktree) is not None  # anything from the first pass at all
    letters = {}
    for part in wanted:
        role = part["name"]
        touched = _touched(worktree, part.get("files"))
        if parts:
            named = {
                other["name"]: reports.get(other["name"], "")
                for other in roster
                if other["name"] != role
                and prompts.mentions(
                    reports.get(other["name"]), part.get("files"), role
                )
            }
            body = prompts.second_pass_letter(
                first_letters.get(role),
                _ending(first.get(role), touched),
                named,
                check,
                seconds=cfg["second_pass_secs"],
                drafted=drafted,
            )
        else:
            body = prompts.second_pass_single(
                task + _test_command_note(cfg),
                _ending(first.get(WRITER), touched, single=True),
                check,
                seconds=cfg["second_pass_secs"],
            )
        if mail.board:
            name = f"round{round_no}-{role}-second"
            await mail.board.open(name, _brief(body))
            body = prompts.board_note(name) + "\n\n" + body
        letters[role] = [subject, body]
    keep = _snapshot(worktree, root)  # before any second session starts
    record["parts"] = list(letters)
    record["letters"] = letters
    entry["second_pass"] = record
    if save:
        save()
    started = time.monotonic()
    _, states = await wait_writers(
        mail,
        sessions,
        cfg,
        worktree,
        letters,
        thread_id,
        res,
        ledger,
        f"{tag}-second",
        budget,
        timeouts={role: float(cfg["second_pass_secs"]) for role in letters},
    )
    record["states"] = dict(states)
    record["seconds"] = round(time.monotonic() - started, 1)
    if keep is not None:
        record["undone"] = _undo_breakage(worktree, keep, roster)
        if record["undone"]:
            ledger.op("second_pass_undo", round=round_no, undone=record["undone"])
    ledger.op(
        "second_pass",
        round=round_no,
        parts=list(letters),
        first={role: first.get(role) for role in letters},
        states=dict(states),
        seconds=record["seconds"],
    )
    return _change(worktree)


def _bounded_diff(diff, limit=60000):
    """The diff a review letter can carry in one mailbox message.

    A mailbox message is capped at 65536 UTF-8 bytes; a large change (a whole library
    implemented from stubs, not a single fix) would exceed it. The reviewers run with
    the working tree mounted, so they read the rest from the files themselves."""
    data = diff.encode("utf-8")
    if len(data) <= limit:
        return diff
    head = data[:limit].decode("utf-8", "ignore")
    return (
        head
        + "\n\n# The diff is truncated\n"
        "This change is larger than one mailbox message. The list above is the first "
        "part; read the working tree directly for the rest.\n"
    )


async def review_round(
    mail,
    sessions,
    cfg,
    task,
    diff,
    round_no,
    thread_id,
    items,
    res,
    ledger,
    log,
    previous=None,
    budget=None,
):
    """One review round. The change goes to every reviewer by code, then one fresh
    session is started per reviewer; the round is over when every session has replied,
    ended or timed out. Returns the replies and the round's entry for the round log."""
    t_round = time.monotonic()
    roles = [review_name(item) for item in items]
    subject = f"review (round {round_no})"
    previous = previous or {}
    patch_sha = hashlib.sha256(diff.encode()).hexdigest()[:16]
    bodies = {}
    for role, item in zip(roles, items):
        if mail.board:
            name = board_task(round_no, role)
            await mail.board.open(name, item["focus"])
            bodies[role] = (
                prompts.board_note(name)
                + "\n\n"
                + prompts.review_letter(diff, round_no, patch_sha)
            )
        else:
            bodies[role] = prompts.review_letter(diff, round_no, patch_sha)
    letters = {}
    for role in roles:  # the same change, by code, to every reviewer
        letters[role] = None
        letters[role], _ = await _ensure_letter(
            mail, role, subject, bodies[role], thread_id, previous.get(role)
        )
    ledger.op(
        "fanout",
        to=roles,
        round=round_no,
        sha=hashlib.sha256(diff.encode()).hexdigest()[:16],
        bytes=len(diff),
        letters=letters,
    )
    live = []
    for role, item in zip(roles, items):
        if await mail.state(role, letters[role]) not in DONE:
            live.append((role, item))
    if budget is not None:
        budget.check()
        review_timeout = budget.timeout(cfg["reviewer_timeout_secs"])
    else:
        review_timeout = cfg["reviewer_timeout_secs"]
    started = await asyncio.gather(
        *(
            _start(
                sessions,
                role,
                prompts.REVIEWER.format(check=item["focus"], task=task),
                True,
                f"r{round_no}-{role}",
            )
            for role, item in live
        ),
        return_exceptions=True,
    )
    running = {}
    for (role, _item), session in zip(live, started):
        if isinstance(session, BaseException):
            log(f"{role} could not be started: {session!r}"[:200])
            res["sessions"].append(
                {"role": role, "outcome": "start_failed", "error": repr(session)[:200]}
            )
        else:
            running[role] = session
    outcomes = zip(
        running,
        await asyncio.gather(
            *(
                observe(
                    mail,
                    session,
                    letters[role],
                    thread_id,
                    review_timeout,
                    cfg,
                    ledger,
                    reply_to=letters[role],
                )
                for role, session in running.items()
            )
        ),
    )
    for role, outcome in outcomes:
        running[role].outcome = outcome
        res["sessions"].append(running[role].record())
    if budget is not None and _budget_spent(budget):
        raise BudgetExhausted("wall-clock budget is spent")
    replies = {}
    for role in roles:
        found = await mail.replies_to(role, letters[role], thread_id)
        replies[role] = found[-1]["body"] if found else None
    record = {
        "review_s": round(time.monotonic() - t_round, 1),
        "patch_sha": hashlib.sha256(diff.encode()).hexdigest()[:16],
        "letters": letters,
        # Which reviewers confirmed the identity of the tree they read. A review of a
        # stale or different tree is a review of nothing, so a missing citation is
        # recorded (advisory, like the boards).
        "sha_cited": {
            role: bool(body and patch_sha in body) for role, body in replies.items()
        },
    }
    if mail.board:
        record["boards"] = {}
        record["board_missing"] = []
        for role in roles:
            state = await mail.board.status(board_task(round_no, role))
            record["boards"][role] = {
                "state": state["state"],
                "owner": state.get("owner"),
                "evidence": state.get("evidence", ""),
                "artifacts": state.get("artifacts", []),
            }
            if state["state"] != "completed":
                record["board_missing"].append(role)
        if record["board_missing"] and cfg.get("board_required"):
            # A reviewer that did not finish its board task has no verdict, even if its
            # mailbox holds a reply. The writer gate failed earlier; a missing reviewer
            # is a straggler, not a reason to throw away the other reviews. A negative
            # verdict is kept: dropping it would let an unrecorded defect pass as clean.
            replies = {
                role: body
                for role, body in replies.items()
                if role not in record["board_missing"]
                or prompts.classify(body) == "NEEDS_FIX"
            }
    verdicts = {
        role: prompts.classify(body)
        for role, body in replies.items()
        if isinstance(body, str)
    }
    missing = [role for role, body in replies.items() if not isinstance(body, str)]
    if mail.board:
        missing += [
            role
            for role in record["board_missing"]
            if role not in verdicts and role not in missing
        ]
    res["stragglers"] += missing
    record["verdicts"] = verdicts
    record["no_reply"] = missing
    return replies, record


def _diff_for(worktree, patch_sha):
    """The diff of the round being reviewed. On a resume the worktree still carries it,
    and the checkpoint's hash says which one it must be."""
    diff = export_diff(worktree)
    if not diff or not diff.strip():
        raise WorkerFailed("the reviewed change disappeared from the working tree")
    if patch_sha and hashlib.sha256(diff.encode()).hexdigest()[:16] != patch_sha:
        raise WorkerFailed("the working tree changed since the round was sent")
    return diff


async def run_team(
    mail,
    sessions,
    cfg,
    task,
    worktree,
    ledger,
    items,
    log=print,
    resume=None,
    state_path=None,
    mode="codex",
    run_dir=None,
    task_dir=None,
    acceptance_runner=None,
):
    """Drive one write-review run, from the start or from a checkpoint. Every session is
    stopped before returning, whatever happens.

    `acceptance_runner` is the async callable that runs the acceptance command; without
    it (as in most unit tests) the acceptance gate is skipped. `run_dir` is where plan.md
    goes; when it is not given, the parent of `state_path` is used."""
    if cfg.get("mode") == "emergent":
        return await run_emergent(
            mail,
            sessions,
            cfg,
            task,
            worktree,
            ledger,
            items,
            log=log,
            resume=resume,
            state_path=state_path,
            mode=mode,
            run_dir=run_dir,
            task_dir=task_dir,
            acceptance_runner=acceptance_runner,
        )
    t0 = time.monotonic()
    state = resume or {}
    root = (
        pathlib.Path(run_dir)
        if run_dir is not None
        else (pathlib.Path(state_path).parent if state_path else None)
    )
    if cfg.get("plan_required") and root is None:
        raise ValueError("plan_required needs a run directory (run_dir or state_path)")
    if cfg.get("decompose") == "plan":
        # the planner session writes the items; the gate must be on (config checks it).
        # A resumed run finds them in its checkpoint.
        parts = (state.get("res") or {}).get("issues") or None
    else:
        parts = split_parts(task_dir, cfg.get("writers", 1))
    writer_roles = [part["name"] for part in parts] if parts else [WRITER]
    budget = Budget(
        cfg.get("run_budget_secs", 0),
        cfg.get("max_letters", 0),
        started=t0,
    )
    thread_id = state.get("thread_id") or uuid.uuid4().hex
    phase = state.get("phase", "team")
    round_no = state.get("round_no", 1)
    letter = state.get("letter")  # [subject, body] the writer is expected to answer
    patch_sha = state.get("patch_sha")
    res = state.get("res") or {
        "verdict": None,
        "rounds": 0,
        "round_log": [],
        "patches": 0,
        "first_patch_s": None,
        "reminders": 0,
        "stragglers": [],
        "items": items,
        "sessions": [],
    }
    res.setdefault("plan", None)
    res.setdefault("acceptance", None)
    res.setdefault("budget", None)
    res["writers"] = writer_roles
    # Letters already sent before a crash still count against the letter budget. The
    # wall clock starts again: the downtime of a killed process is not work.
    budget.letters = int((res.get("budget") or {}).get("letters", 0))
    mail.ledger = ledger  # the letters of this run go into its ledger
    mail.budget = budget  # every send is counted against the run's budget

    def save():
        if state_path:
            run_state.write(
                state_path,
                {
                    "version": 1,
                    "thread_id": thread_id,
                    "round_no": round_no,
                    "phase": phase,
                    "letter": letter,
                    "patch_sha": patch_sha,
                    "mode": mode,
                    "res": res,
                },
            )

    reviewers = [review_name(item) for item in items]
    try:
        # The directory's role registry is volatile: a resumed run must register the
        # roles again, which is also what makes the directory spawn the mailboxes and
        # let them recover from their journals.
        await mail.create_roles(
            items, plan=cfg.get("plan_required", False), writers=writer_roles
        )
        if phase == "team":
            workers = [*writer_roles, *reviewers]
            if cfg.get("plan_required"):
                workers.append(PLANNER)
            ledger.op("team", workers=workers, items=items)
            if cfg.get("plan_required"):
                letter = ["plan", prompts.plan_letter(task)]
                phase = "plan"
            elif parts:
                _schedule(worktree, parts, cfg, res)
                await _task_letters(mail, task, None, parts, round_no, res, cfg)
                letter = None
                phase = "writer"
            else:
                body = task + _test_command_note(cfg)
                if mail.board:
                    name = board_task(round_no, WRITER)
                    await mail.board.open(name, _brief(task))
                    body = prompts.board_note(name) + "\n\n" + body
                letter = ["task", body]
                phase = "writer"
            save()
        while True:
            if phase == "plan":
                plan = res.get("plan")
                if plan:
                    note = _plan_text(root, plan)
                    if parts:
                        await _task_letters(mail, task, note, parts, round_no, res, cfg)
                        letter = None
                    else:
                        body = prompts.writer_letter(
                            task, note
                        ) + _test_command_note(cfg)
                        if mail.board:
                            name = board_task(round_no, WRITER)
                            await mail.board.open(name, _brief(task))
                            body = prompts.board_note(name) + "\n\n" + body
                        letter = ["task", body]
                    phase = "writer"
                    save()
                else:
                    t_plan = time.monotonic()
                    subject, body = letter
                    letter_id, state_ = await _ensure_letter(
                        mail, PLANNER, subject, body, thread_id, None
                    )
                    session = None
                    if state_ not in DONE:
                        planned = cfg.get("decompose") == "plan"
                        session = await _start(
                            sessions,
                            PLANNER,
                            (
                                prompts.PLANNER_ISSUES.format(workers=cfg["writers"])
                                if planned
                                else prompts.PLANNER
                            ),
                            True,
                            "plan",
                        )
                        outcome = await observe(
                            mail,
                            session,
                            letter_id,
                            thread_id,
                            budget.timeout(cfg["writer_timeout_secs"]),
                            cfg,
                            ledger,
                            reply_to=letter_id,
                        )
                        session.outcome = outcome
                        res["sessions"].append(session.record())
                        if outcome == "timeout" and _budget_spent(budget):
                            raise BudgetExhausted("wall-clock budget is spent")
                        if outcome == "empty" and not res.get("plan_reminder"):
                            # The planner read for its whole session and then ended
                            # without the reply (a turn that fails, or a model that
                            # answers in text). One fresh session, with the task and a
                            # reminder in its letter, can still produce the plan.
                            res["plan_reminder"] = True
                            letter_id, state_ = await _ensure_letter(
                                mail,
                                PLANNER,
                                "reminder",
                                prompts.PLANNER_REMINDER + task,
                                thread_id,
                                letter_id,
                            )
                            if state_ not in DONE:
                                session = await _start(
                                    sessions,
                                    PLANNER,
                                    (
                                        prompts.PLANNER_ISSUES.format(
                                            workers=cfg["writers"]
                                        )
                                        if planned
                                        else prompts.PLANNER
                                    ),
                                    True,
                                    "plan-reminder",
                                )
                                outcome = await observe(
                                    mail,
                                    session,
                                    letter_id,
                                    thread_id,
                                    budget.timeout(cfg["writer_timeout_secs"]),
                                    cfg,
                                    ledger,
                                    reply_to=letter_id,
                                )
                                session.outcome = outcome
                                res["sessions"].append(session.record())
                                if outcome == "timeout" and _budget_spent(budget):
                                    raise BudgetExhausted(
                                        "wall-clock budget is spent"
                                    )
                    found = await mail.replies_to(PLANNER, letter_id, thread_id)
                    reply = found[-1]["body"] if found else ""
                    if not (reply or "").strip() and session is not None:
                        # The plan may be the session's last agent message: the model
                        # wrote it but never called mail_reply, or the turn failed
                        # after the text. Parse that text instead of losing the round.
                        log = getattr(session, "log", None)
                        fallback = last_agent_text(log.name) if log is not None else ""
                        if fallback.strip():
                            reply = fallback
                            ledger.op("plan_from_session", role=PLANNER)
                    text = (reply or "").strip()
                    if cfg.get("decompose") == "plan":
                        # The planner's reply is the split; code decides whether it can
                        # be worked. A refusal is the gate's answer, not a fallback.
                        try:
                            note, plan_items = issues.parse_issues(
                                text, worktree, cfg["writers"]
                            )
                        except ValueError as error:
                            res["verdict"] = "plan_missing"
                            res["error"] = f"the plan was refused: {error}"
                            ledger.op("plan_refused", role=PLANNER, reason=str(error)[:200])
                            phase = "done"
                            save()
                            break
                        parts = plan_items
                        writer_roles = [part["name"] for part in parts]
                        res["writers"] = writer_roles
                        res["issues"] = plan_items
                        _schedule(worktree, parts, cfg, res)
                        # their mailboxes exist from here on: the plan named them
                        for role in writer_roles:
                            await mail.client.create_role(role, "worker")
                        artifact = note + "\n" if note else "\n"
                        _path, plan_sha = _write_plan(root, artifact)
                        _write_issues(root, plan_items)
                        res["plan"] = {
                            "sha": plan_sha,
                            "chars": len(note),
                            "path": "plan.md",
                            "items": len(plan_items),
                        }
                        ledger.op(
                            "plan",
                            role=PLANNER,
                            sha=plan_sha,
                            chars=len(note),
                            items=len(items),
                            seconds=round(time.monotonic() - t_plan, 1),
                        )
                        await _task_letters(
                            mail, task, note, parts, round_no, res, cfg
                        )
                        letter = None
                        phase = "writer"
                        save()
                        continue
                    if len(text) < cfg["plan_min_chars"]:
                        res["verdict"] = "plan_missing"
                        res["error"] = (
                            f"the planner returned {len(text)} characters; "
                            f"the gate needs {cfg['plan_min_chars']}"
                        )
                        ledger.op("plan_missing", role=PLANNER, chars=len(text))
                        phase = "done"
                        save()
                        break
                    artifact = text + "\n"
                    _path, plan_sha = _write_plan(root, artifact)
                    res["plan"] = {
                        "sha": plan_sha,
                        "chars": len(text),
                        "path": "plan.md",
                    }
                    ledger.op(
                        "plan",
                        role=PLANNER,
                        sha=plan_sha,
                        chars=len(text),
                        seconds=round(time.monotonic() - t_plan, 1),
                    )
                    if parts:
                        await _task_letters(
                            mail, task, text, parts, round_no, res, cfg
                        )
                        letter = None
                    else:
                        body = prompts.writer_letter(
                            task, text
                        ) + _test_command_note(cfg)
                        if mail.board:
                            name = board_task(round_no, WRITER)
                            await mail.board.open(name, _brief(task))
                            body = prompts.board_note(name) + "\n\n" + body
                        letter = ["task", body]
                    phase = "writer"
                    save()
            if phase == "writer":
                res["rounds"] = round_no
                if len(res["round_log"]) < round_no:
                    entry = {"round": round_no}
                    res["round_log"].append(entry)
                else:
                    entry = res["round_log"][round_no - 1]
                t_w = time.monotonic()
                if parts:
                    if entry.get("second_pass"):
                        # Resumed in or after the second pass. The first pass is over:
                        # its letters are where the first sessions left them, and a
                        # letter a capped session still holds must not start another.
                        diff, states = _change(worktree), dict(entry["writers"])
                    elif cfg.get("skeleton"):
                        note = (
                            _plan_text(root, res.get("plan"))
                            if res.get("plan") and root is not None
                            else ""
                        )
                        diff, states = await scheduled_writer_round(
                            mail,
                            sessions,
                            cfg,
                            worktree,
                            task,
                            note,
                            parts,
                            res["skeleton"],
                            thread_id,
                            res,
                            ledger,
                            f"r{round_no}",
                            round_no,
                            entry,
                            budget,
                            save,
                        )
                    else:
                        diff, states = await wait_writers(
                            mail,
                            sessions,
                            cfg,
                            worktree,
                            res.get("letters") or {},
                            thread_id,
                            res,
                            ledger,
                            f"r{round_no}",
                            budget,
                        )
                    entry["writers"] = states
                    # A part whose files got no change is dead weight: retry it in a
                    # fresh session with a takeover letter (board lease/claim already
                    # keeps the task visible; this is the policy that acts on it).
                    if cfg.get("reassign_missing"):
                        attempts = 0
                        while attempts < int(cfg["reassign_missing"]):
                            changed = set(
                                re.findall(r"^diff --git a/(.+?) b/", diff or "", re.M)
                            )
                            missing = [
                                part
                                for part in parts
                                if not (set(part["files"]) & changed)
                            ]
                            if not missing:
                                break
                            attempts += 1
                            for part in missing:
                                role = part["name"]
                                note = (
                                    _plan_text(root, res.get("plan"))
                                    if res.get("plan") and root is not None
                                    else ""
                                )
                                body = (
                                    "The previous attempt on your part ended without "
                                    "a diff. You are taking it over. Write the smallest "
                                    "edit first, then keep going until your files are "
                                    "implemented.\n\n"
                                    + prompts.writer_letter(task, note, part=part)
                                    + _test_command_note(cfg)
                                )
                                if mail.board:
                                    name = f"round{round_no}-{role}-retry{attempts}"
                                    await mail.board.open(name, _brief(body))
                                    body = prompts.board_note(name) + "\n\n" + body
                                letter_id, state = await _ensure_letter(
                                    mail, role, f"retake {attempts}", body, thread_id, None
                                )
                                if state in DONE:
                                    continue
                                session = await _start(
                                    sessions,
                                    role,
                                    prompts.writer_prompt(
                                        role, letter_id=letter_id, body=body
                                    ),
                                    False,
                                    f"r{round_no}-{role}-retry{attempts}",
                                )
                                outcome = await observe(
                                    mail,
                                    session,
                                    letter_id,
                                    thread_id,
                                    budget.timeout(cfg["reassign_timeout_secs"]),
                                    cfg,
                                    ledger,
                                    reply_to=letter_id,
                                )
                                session.outcome = outcome
                                res["sessions"].append(session.record())
                                ledger.op(
                                    "reassign",
                                    role=role,
                                    attempt=attempts,
                                    outcome=outcome,
                                    seconds=session.seconds,
                                )
                                if outcome == "timeout" and _budget_spent(budget):
                                    raise BudgetExhausted(
                                        "wall-clock budget is spent"
                                    )
                            diff = export_diff(worktree)
                        entry["reassigns"] = attempts
                    res["writer_state"] = (
                        "patch" if diff is not None else "no_change"
                    )
                else:
                    if entry.get("second_pass"):
                        diff = _change(worktree)  # resumed in or after the second pass
                    else:
                        diff = await wait_patch(
                            mail,
                            sessions,
                            cfg,
                            worktree,
                            letter,
                            thread_id,
                            res,
                            ledger,
                            f"r{round_no}",
                            round_no,
                            budget,
                        )
                entry["writer"] = res.get("writer_state")
                if diff is None and not cfg.get("second_pass"):
                    res["verdict"] = "no_patch"
                    phase = "done"
                    save()
                    break
                if "writer_s" not in entry:
                    # the first pass's own time, not counting a resume's downtime
                    entry["writer_s"] = round(time.monotonic() - t_w, 1)
                if cfg.get("second_pass"):
                    # on the tree every unit's first change is in now
                    first = dict(states) if parts else {WRITER: res.get("writer_state")}
                    first_letters = (
                        {
                            role: body[-1]
                            for role, body in (res.get("letters") or {}).items()
                        }
                        if parts
                        else {}
                    )
                    again = await second_pass(
                        mail,
                        sessions,
                        cfg,
                        task,
                        worktree,
                        task_dir,
                        parts,
                        first_letters,
                        first,
                        thread_id,
                        res,
                        ledger,
                        f"r{round_no}",
                        round_no,
                        budget,
                        acceptance_runner,
                        entry,
                        save,
                        root,
                    )
                    if again is not None:
                        diff = again
                    if diff is None:
                        # neither pass left a change in the tree
                        res["verdict"] = "no_patch"
                        phase = "done"
                        save()
                        break
                if mail.board:
                    if parts:
                        boards = {}
                        for part in parts:
                            task_name = board_task(round_no, part["name"])
                            state = await mail.board.status(task_name)
                            boards[part["name"]] = {
                                "state": state["state"],
                                "owner": state.get("owner"),
                                "evidence": state.get("evidence", ""),
                                "artifacts": state.get("artifacts", []),
                            }
                        entry["writers_board"] = boards
                        open_parts = [
                            name
                            for name, board in boards.items()
                            if board["state"] != "completed"
                        ]
                        entry["writers_board_open"] = open_parts
                        # The board is a record, not the arbiter: a writer that wrote a
                        # valid change but left its board task open is audited here and
                        # does not lose the round. Only board_required makes it block.
                        if open_parts and cfg.get("board_required"):
                            res["verdict"] = "board_missing"
                            res["error"] = (
                                "writers did not finish their board tasks: "
                                f"{open_parts}"
                            )
                            phase = "done"
                            save()
                            break
                    else:
                        task_name = board_task(round_no, WRITER)
                        state = await mail.board.status(task_name)
                        entry["writer_board"] = {
                            "state": state["state"],
                            "owner": state.get("owner"),
                            "evidence": state.get("evidence", ""),
                            "artifacts": state.get("artifacts", []),
                        }
                        if state["state"] != "completed" and cfg.get("board_required"):
                            res["verdict"] = "board_missing"
                            res["error"] = (
                                f"the writer did not finish board task {task_name}: "
                                f"{state['state']}"
                            )
                            phase = "done"
                            save()
                            break
                res["patches"] = max(res["patches"], round_no)
                if res["first_patch_s"] is None:
                    res["first_patch_s"] = round(time.monotonic() - t0, 1)
                patch_sha = hashlib.sha256(diff.encode()).hexdigest()[:16]
                # The visible checks run before any reviewer: they are cheap, the writer
                # could have run them itself, and a failing change should not buy eight
                # reviewer sessions. The hidden acceptance stays the verdict.
                check = None
                visible = _feedback_command(cfg)
                if cfg.get("check_before_review", True) and visible:
                    if acceptance_runner is not None:
                        check = await acceptance_runner(
                            task_dir,
                            worktree,
                            cfg,
                            timeout=budget.timeout(cfg["acceptance_timeout_secs"]),
                            command=visible,
                            command_sandbox=cfg.get("feedback_command_sandbox") or "",
                        )
                    if check is not None:
                        entry["check"] = {
                            key: check.get(key)
                            for key in ("exit_code", "timed_out", "seconds", "output_sha")
                        }
                        ledger.op(
                            "check",
                            round=round_no,
                            exit_code=check.get("exit_code"),
                            timed_out=check.get("timed_out"),
                            seconds=check.get("seconds"),
                        )
                        if check.get("timed_out") or check.get("exit_code") != 0:
                            if round_no == cfg["max_rounds"]:
                                res["verdict"] = "check_failed"
                                res["error"] = "the visible checks failed on the change"
                                phase = "done"
                                save()
                                break
                            body = prompts.acceptance_sendback(
                                round_no, check, check
                            ) + _test_command_note(cfg)
                            if parts:
                                await _repair_letters(mail, body, parts, round_no + 1, res)
                                letter = None
                            else:
                                if mail.board:
                                    name = board_task(round_no + 1, WRITER)
                                    await mail.board.open(name, _brief(task))
                                    body = prompts.board_note(name) + "\n\n" + body
                                letter = [f"checks (round {round_no})", body]
                            ledger.op(
                                "sendback",
                                to=WRITER if not parts else writer_roles,
                                round=round_no,
                                reason="visible checks",
                                exit_code=check.get("exit_code"),
                            )
                            round_no += 1
                            phase = "writer"
                            save()
                            continue
                phase = "review"
                save()
            if phase == "review":
                entry = res["round_log"][round_no - 1]
                if cfg.get("skip_review"):
                    # No reviewer sessions (config: skip_review). The verdicts there
                    # would be are not pretended to: the entry says the round had no
                    # review, and the acceptance run decides on what the writers left.
                    entry["verdicts"] = {}
                    entry["no_reply"] = []
                    entry["review_skipped"] = True
                    ledger.op("review_skipped", round=round_no)
                else:
                    replies, record = await review_round(
                        mail,
                        sessions,
                        cfg,
                        task,
                        _diff_for(worktree, patch_sha),
                        round_no,
                        thread_id,
                        items,
                        res,
                        ledger,
                        log,
                        previous=entry.get("letters"),
                        budget=budget,
                    )
                    entry.update(record)
                phase = "decide"
                save()
            if phase == "decide":
                entry = res["round_log"][round_no - 1]
                verdicts = entry.get("verdicts", {})
                required = cfg.get("review_required", True)
                if len(verdicts) < cfg["min_reviews"] and not entry.get(
                    "review_skipped"
                ):
                    entry["review_missing"] = True
                    ledger.op(
                        "review_missing",
                        round=round_no,
                        got=len(verdicts),
                        need=cfg["min_reviews"],
                        required=required,
                    )
                    if required:
                        res["verdict"] = "no_reviews"
                        phase = "done"
                        save()
                        break
                if not any(v == "NEEDS_FIX" for v in verdicts.values()):
                    if any(v != "CLEAN" for v in verdicts.values()):
                        if required:
                            res["verdict"] = "unclear"
                            phase = "done"
                            save()
                            break
                        # Advisory review: something came back that is neither CLEAN
                        # nor NEEDS_FIX. It is recorded and the acceptance run decides.
                        entry["reviews_unclear"] = True
                    accept = None
                    if acceptance_runner is not None:
                        accept = await acceptance_runner(
                            task_dir,
                            worktree,
                            cfg,
                            timeout=budget.timeout(cfg["acceptance_timeout_secs"]),
                        )
                        entry["acceptance"] = accept
                        res["acceptance"] = accept
                        ledger.op(
                            "acceptance",
                            round=round_no,
                            patch_sha=entry.get("patch_sha", patch_sha),
                            exit_code=(accept or {}).get("exit_code"),
                            passed=(accept or {}).get("passed"),
                            failed=(accept or {}).get("failed"),
                            errors=(accept or {}).get("errors"),
                            timed_out=(accept or {}).get("timed_out"),
                            output_sha=(accept or {}).get("output_sha"),
                            seconds=(accept or {}).get("seconds"),
                        )
                    if accept is None:
                        if cfg["acceptance_required"]:
                            res["verdict"] = "acceptance_missing"
                            phase = "done"
                            save()
                            break
                        res["verdict"] = "clean"
                        phase = "done"
                        save()
                        break
                    if accept.get("timed_out") and _budget_spent(budget):
                        raise BudgetExhausted("wall-clock budget is spent")
                    if accept.get("exit_code") == 0 and not accept.get("timed_out"):
                        res["verdict"] = "clean"
                        phase = "done"
                        save()
                        break
                    if round_no == cfg["max_rounds"]:
                        res["verdict"] = "acceptance_failed"
                        phase = "done"
                        save()
                        break
                    # What the writer is shown is the checks it could run itself; the
                    # acceptance output stays here.
                    feedback = None
                    visible = _feedback_command(cfg)
                    if visible and acceptance_runner is not None:
                        feedback = await acceptance_runner(
                            task_dir,
                            worktree,
                            cfg,
                            timeout=budget.timeout(cfg["acceptance_timeout_secs"]),
                            command=visible,
                            command_sandbox=cfg.get("feedback_command_sandbox") or "",
                        )
                        ledger.op(
                            "feedback",
                            round=round_no,
                            exit_code=(feedback or {}).get("exit_code"),
                            output_sha=(feedback or {}).get("output_sha"),
                            seconds=(feedback or {}).get("seconds"),
                        )
                    body = prompts.acceptance_sendback(
                        round_no, accept, feedback
                    ) + _test_command_note(cfg)
                    if parts:
                        await _repair_letters(mail, body, parts, round_no + 1, res)
                        letter = None
                    else:
                        if mail.board:
                            name = board_task(round_no + 1, WRITER)
                            await mail.board.open(name, _brief(task))
                            body = prompts.board_note(name) + "\n\n" + body
                        letter = [f"acceptance (round {round_no})", body]
                    ledger.op(
                        "sendback",
                        to=WRITER if not parts else writer_roles,
                        round=round_no,
                        reason="acceptance",
                        exit_code=accept.get("exit_code"),
                    )
                    round_no += 1
                    phase = "writer"
                    save()
                else:
                    if round_no == cfg["max_rounds"]:
                        res["verdict"] = "needs_fix_unresolved"
                        phase = "done"
                        save()
                        break
                    replies = {}
                    for role, letter_id in (entry.get("letters") or {}).items():
                        found = await mail.replies_to(role, letter_id, thread_id)
                        replies[role] = found[-1]["body"] if found else None
                    body = prompts.sendback_letter(
                        round_no, replies
                    ) + _test_command_note(cfg)
                    if parts:
                        await _repair_letters(mail, body, parts, round_no + 1, res)
                        letter = None
                    else:
                        if mail.board:
                            name = board_task(round_no + 1, WRITER)
                            await mail.board.open(name, _brief(task))
                            body = prompts.board_note(name) + "\n\n" + body
                        letter = [f"send-back (round {round_no})", body]
                    ledger.op(
                        "sendback",
                        to=WRITER if not parts else writer_roles,
                        round=round_no,
                        reason="review",
                        needs_fix=sum(1 for v in verdicts.values() if v == "NEEDS_FIX"),
                    )
                    round_no += 1
                    phase = "writer"
                    save()
            if phase == "done":
                break
    except BudgetExhausted as e:
        res["verdict"] = "budget_exhausted"
        res["error"] = str(e)[:300]
        res["budget"] = budget.record()
        ledger.op("budget_exhausted", reason=str(e)[:200], **budget.record())
        log(f"budget exhausted: {e}")
        phase = "done"
    except WorkerFailed as e:
        res["verdict"] = "team_failed"
        res["error"] = str(e)[:300]
        log(f"team failed: {e}")
        phase = "done"
    except OSError as e:  # the mailboxes themselves failed
        res["verdict"] = "team_failed"
        res["error"] = f"the mailboxes failed: {e}"[:300]
        log(f"team failed: {e}")
        phase = "done"
    finally:
        await sessions.stop_all()
        res["wall_s"] = round(time.monotonic() - t0, 1)
        res["budget"] = budget.record()
        res["workers_stopped"] = not any(s.running for s in sessions.all)
        ledger.op(
            "end",
            verdict=res.get("verdict"),
            rounds=res["rounds"],
            wall_s=res["wall_s"],
            letters=budget.letters,
        )
        try:
            save()
        except run_state.StateError:
            pass
    return res


def _fast_gate(path, integrate_brief, task_dir, reviews=False, thorough=False):
    """`fast_team` (patch_ph18.py): the gate file gets "fast", what the board's server needs to run a
    fast team: the brief of `integrate`, and per file the definitions the task stubbed with their class
    (tinydb/utils.py: LRUCache.__init__) -- the list the stub gate works with has them as plain names.
    The server opens `integrate` itself when the last unit lands (the watchdog would a tick later), so
    that the worker that finished last goes on with it in the same session; it is the director's own
    brief, so opening the item twice is a no-op. The file is rewritten in place: a sandbox binds it."""
    try:
        gate = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        fast = {"integrate": _brief(integrate_brief or "")}
        targets = _stub_targets(task_dir)
        if targets:
            fast["targets"] = targets
        if reviews:
            # `fast_team` (patch_ph21.py): the second pass is on -- the server finishes a unit whose checks fail
            # only in the files of units not written yet, and the second pass runs them again
            fast["reviews"] = True
        if thorough:
            # `fast_team` (patch_ph25.py): the units' hand-ins are thorough too -- the server asks for checks
            # that assert and sets a check aside that failed the same way three hand-ins running
            fast["thorough"] = True
        gate["fast"] = fast
        pathlib.Path(path).write_text(json.dumps(gate, ensure_ascii=False, indent=1), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass


def _stub_targets(task_dir):
    """{file: [the definitions the task stubbed, with their class]} from `.<task dir>.targets.json` next
    to the task directory, or {} without it."""
    path = pathlib.Path(task_dir) if task_dir is not None else None
    tp = path.parent / ("." + path.name + ".targets.json") if path is not None else None
    try:
        targets = json.loads(tp.read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(targets, dict):
        return {}
    return {str(rel): [str(q) for q in quals] for rel, quals in targets.items() if isinstance(quals, (list, tuple))}


def _fast_review_brief(task_dir, area, files):
    """The brief of a second pass in a fast team (`fast_team`, patch_ph18.py): the "Files:" line the
    edit broker reads, what the unit had to implement, and the one-call hand-in."""
    did = ""
    try:
        parts = json.loads((pathlib.Path(task_dir) / "split.json").read_text(encoding="utf-8")).get("subtasks") or []
        did = next((" ".join(str(part.get("brief") or "").split())[:420] for part in parts if part.get("name") == area), "")
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return ("Second pass on one unit.\nFiles: " + files + "\n"
            "Another worker implemented this unit: " + did + " "
            "Check every one of those definitions against the task document with small examples of your own (a scratch "
            "script under /tmp, run from the repository root; the documented example and an edge case for each "
            "definition) and fix only what behaves differently from the documentation: patch, do not rewrite "
            "working functions. Stay inside these files. Hand the fixes in with one call: "
            "board_submit(task, token, edits=[...], checks=[...]) -- the checks call every definition of the "
            "unit; with nothing to fix, hand in the checks alone.")


async def _open_emergent_tasks(board, parts, cfg):
    """The director's only act in emergent mode: put the skeleton on the board. Who
    claims what, and in which order, is the workers' decision; the board enforces one
    owner, a lease and evidence.

    With `late_integrate`, `integrate` is not put on the board here: the watchdog opens
    it once every unit is completed or failed, because a worker that took it earlier
    would "integrate" a tree that is not whole. Returns the brief of `integrate`."""
    contract_file = (cfg.get("contract_file") or "CONTRACT.md").strip()
    contract = (cfg.get("contract_brief") or "").strip() or (
        f"Read the task and the repository. Write {contract_file} at the root with the "
        "module boundaries, the public interfaces, and the build and check commands. "
        "Do not implement the units."
    )
    fast = bool(cfg.get("fast_team"))     # `fast_team` (patch_ph18.py): no contract item, a short brief
    if not fast and not cfg.get("skip_contract"):
        await board.open("contract", _brief(contract))
    for part in parts:
        brief = (part.get("brief") or "").strip()
        files = ", ".join(part["files"])
        text = f"{brief}\n\nFiles you own: {files}\nDo not edit other files."
        if f"unit:{part['name']}" in _explorer_set(cfg):     # v0.1.7 explorer lane
            text += (
                "\n\nYou are an EXPLORER unit: do not copy another unit's result and do not "
                "start from the team's current best. Build your own construction/search "
                "direction and keep it distinct from the other units; a slower start that "
                "opens a different construction family is worth more to the team than a copy. "
                "The director will not overwrite this unit's files."
            )
        if fast:
            text += ("\nHand in with one call: board_submit(task, token, edits=[...], checks=[...]) -- the "
                     "board applies the edits, runs the checks and finishes the unit when they pass.")
            await board.open(f"unit:{part['name']}", _brief(text))
            continue
        if cfg.get("stub_gate"):
            text += (
                "\nBefore you finish, no stub may be left in the files you own (a definition "
                "whose body is only `raise NotImplementedError`): a finished unit with a stub "
                "left is put back on the board."
            )
        if cfg.get("edit_hint"):
            text += "\n" + _edit_hint(cfg)
        if cfg.get("finish_gate"):
            text += ("\nboard_finish is refused while a stub is left in the files you own: it answers "
                     "with the definitions that are left.")
        if cfg.get("evidence_gate"):
            text += ("\nboard_finish is also refused unless your evidence has one line for every definition "
                     "of the files you own, each with an example you ran and what it printed "
                     "(`name: the command -> its output`; scratch scripts go to /tmp).")
        if cfg.get("evidence_arrow"):
            text += ("\nEach evidence line counts only when it has `->` in it, what you ran then what it "
                     "printed: a line that only names the definition (`name: implemented`) is refused.")
        if cfg.get("evidence_examples"):
            text += "\n" + EVIDENCE_EXAMPLES
        if cfg.get("executable_evidence") and cfg.get("evidence_gate"):
            # the evidence is checked by running it (patch_ph14.py)
            text += "\n" + EXECUTABLE_EVIDENCE
        if cfg.get("evidence_depth") and cfg.get("executable_evidence") and cfg.get("evidence_gate"):
            text += "\n" + EVIDENCE_DEPTH          # the depth of the evidence (patch_ph15.py)
        if cfg.get("lenient_artifacts") and cfg.get("evidence_gate"):
            text += "\n" + LENIENT_ARTIFACTS         # the board completes the artifacts (patch_ph17.py)
        await board.open(f"unit:{part['name']}", _brief(text))
    check = _feedback_command(cfg)
    integrate = (
        "All units are complete. Run the check below, fix cross-unit failures "
        "(imports, CLI, build) in the smallest set of files, then finish with the "
        "command's exit code and the tail of its output."
    )
    if check:
        integrate += f"\n\nThe check:\n{check}"
    if not (cfg.get("late_integrate") and parts):
        await board.open("integrate", _brief(integrate))
    return integrate


async def _bounded(call, seconds=10.0):
    """Await one board call with a deadline. A lost response must not hang the director."""
    try:
        return await asyncio.wait_for(call, timeout=seconds)
    except asyncio.TimeoutError:
        return None


async def _emergent_release(board, role):
    """The board's items, after the ones `role` still claims are put back.

    Called when a session of `role` has ended: its claim token died with it, so nobody
    could finish or release the item, and the next worker would wait for the lease to
    run out. This is coordination, not a judgement of the work: the item keeps its
    brief and its attempt count."""
    counts = await board.tasks()
    for item in counts.get("items") or []:
        if item.get("state") == "claimed" and item.get("owner") == role:
            await board.force_release(item["task"])
    counts = await board.tasks()
    return counts.get("items") or []


REVIEW_AREAS = [
    ("aligned", "sqlparse/filters/aligned_indent.py, right_margin.py and output.py",
     "the formatting section on reindent_aligned, output_format, right_margin"),
    ("cli", "sqlparse/cli.py and __main__.py",
     "the CLI section (empty stdin, missing file, output file, -k, -i, --format)"),
    ("formatter", "sqlparse/formatter.py and __init__.py",
     "the API section (format options, split/parse/parsestream)"),
    ("reindent", "sqlparse/filters/reindent.py",
     "the formatting section on reindent, indent_width, wrap_after, comma_first"),
    ("grouping", "sqlparse/engine/grouping.py",
     "the parsing section (comparisons, identifiers, typecasts, aliases)"),
    ("sql", "sqlparse/sql.py",
     "the token and statement API section (Token, TokenList, Identifier)"),
]


def _review_areas(task_dir):
    """The second pass of `keep_working`: [(area, files, brief or None)]. With a split.json
    that has parts, one area per unit -- its files and a brief that says what the unit had to
    implement --; without one, the areas of the sqlparse task and their default brief."""
    out = []
    path = pathlib.Path(task_dir) / "split.json" if task_dir is not None else None
    if path is not None and path.is_file():
        try:
            for part in json.loads(path.read_text(encoding="utf-8")).get("subtasks") or []:
                files = [str(f) for f in part.get("files") or []]
                did = " ".join(str(part.get("brief") or "").split())
                if part.get("name") and files:
                    listed = ", ".join(files)
                    out.append((str(part["name"]), listed, (
                        # "Files:" on a line of its own: the edit broker reads the item's files
                        # from that line up to the end of the line
                        "Second pass on one unit while the integration runs.\nFiles: " + listed + "\n"
                        "Another worker implemented this unit: " + did[:420] + " "
                        "Check every one of those definitions against the task and the repository's documentation (MANUAL.txt, README.md) by running small "
                        "examples of your own in a scratch script under /tmp (import the package "
                        "from the repository root; the documented example and an edge case for "
                        "each definition) and fix only what behaves differently from the "
                        "documentation; patch, do not rewrite working functions. Stay inside "
                        "these files. Finish with a test artifact (kind test, the command as both "
                        "ref and command, exit 0) and the tail of its output.")))
        except (OSError, ValueError):
            pass
    return out or [(area, files, None) for area, files, _ in REVIEW_AREAS]


def _unit_files(task_dir):
    """{"unit:<part>": [its files]}, from the task's split.json ({} without a split)."""
    out = {}
    path = pathlib.Path(task_dir) / "split.json" if task_dir is not None else None
    if path is None or not path.is_file():
        return out
    try:
        for part in json.loads(path.read_text(encoding="utf-8")).get("subtasks") or []:
            files = [str(f) for f in part.get("files") or []]
            if part.get("name") and files:
                out["unit:" + str(part["name"])] = files
    except (OSError, ValueError):
        pass
    return out


def _stub_names(task_dir):
    """{file: {names}} of the definitions the task stubbed, from `.<task dir>.targets.json`
    next to the task directory; None without such a list. A plain name is a function or a
    whole class, `Class.name` one method."""
    if task_dir is None:
        return None
    path = pathlib.Path(task_dir)
    tp = path.parent / ("." + path.name + ".targets.json")
    if not tp.is_file():
        return None
    try:
        targets = json.loads(tp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    out = {}
    for rel, quals in (targets.items() if isinstance(targets, dict) else []):
        if isinstance(quals, (list, tuple)):
            out[str(rel)] = {str(q).split(".")[-1] for q in quals}
    return out


def _stubs_left(worktree, files, task_dir=None):
    """[(file, [the definitions whose whole body is `raise NotImplementedError`])]. With a
    task directory that has a list of stubs, only those count (a plain name that is a
    class in the file stands for all of its methods): a base method the reference leaves
    like that is not a stub left behind."""
    import ast

    wanted = _stub_names(task_dir)
    out = []
    for rel in files:
        try:
            tree = ast.parse((pathlib.Path(worktree) / rel).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue        # a file that cannot be read or parsed is the acceptance's to report
        names = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = list(node.body)
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                body = body[1:]
            if len(body) == 1 and isinstance(body[0], ast.Raise) \
                    and isinstance(body[0].exc, ast.Name) and body[0].exc.id == "NotImplementedError":
                names.append(node.name)
        if wanted is not None and wanted.get(rel) is not None:
            classes = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
            full = set(wanted[rel])
            for cls in full & set(classes):
                full |= {m.name for m in ast.walk(classes[cls])
                         if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
            names = [n for n in names if n in full]
        if names:
            out.append((rel, names))
    return out


NOTE_KINDS = ("FACT", "FAIL", "PATCH", "NOTICE")


def _one_line(text, limit=180):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:max(0, limit - 1)] + "…"


def _last_number(text):
    """The last number on the last line that holds one (a score command prints its score
    last), or None."""
    for line in reversed([line for line in str(text or "").splitlines() if line.strip()]):
        found = re.findall(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", line)
        if found:
            return float(found[-1])
    return None


def _score_runner(acceptance_runner, task_dir, worktree, cfg):
    """`run(unit)`: the output of `improve_score_command` on the worktree, or None when it
    could not run or did not exit 0 -- an invalid result is no score, not a low one."""
    command = (cfg.get("improve_score_command") or "").strip()
    timeout = float(cfg.get("improve_score_timeout_secs") or 120)

    async def run(unit):
        try:
            result = await acceptance_runner(
                task_dir, worktree, cfg, timeout=timeout, command=command.replace("{unit}", unit))
        except Exception:
            return None
        if not result or result.get("exit_code") != 0 or result.get("timed_out"):
            return None
        return result.get("output_tail") or ""
    return run


class _Ratchet:
    """`improve_score_command` (v0.1.2): the best-scoring files of every unit, kept by the
    director -- the merge gate of a shared working tree.

    A unit is scored when the board shows one of its passes ended (completed, or closed as
    failed -- a pass the deadline cut off may still hold a better result). A better score
    replaces the kept copy; a lower one puts the kept copy back into the tree, so a pass can
    only improve a unit. What happened is in `rows`, for the ledger and the result."""

    def __init__(self, worktree, unit_files, keep_dir, archive_k=0, archive_skip=None,
                 archive_include_programs=False):
        self.worktree = pathlib.Path(worktree)
        self.unit_files = dict(unit_files or {})
        self.keep_dir = pathlib.Path(keep_dir)
        self.best = {}      # unit -> the score of the kept copy
        self.best_attempt = {}   # unit -> the pass during which the kept score was reached
        self.live = {}      # unit -> file signature at the last live look (v0.1.6)
        self.seen = set()   # (unit, attempt) already looked at
        self.rows = []      # what the passes did, in order
        self.archive_k = int(archive_k or 0)                  # v0.1.8
        self.archive_skip = set(archive_skip or ())
        self.archive_include_programs = bool(archive_include_programs)   # v0.1.10
        self.archive = {}   # digest -> {"score", "unit", "files", "at"}

    def _copy(self, unit, back):
        """The unit's files that exist, from the tree to the kept copy -- or back. False when
        the tree (or the kept copy) holds none of them: a unit may own a file nobody wrote."""
        kept = self.keep_dir / unit
        src, dst = (kept, self.worktree) if back else (self.worktree, kept)
        copied = 0
        for rel in self.unit_files.get(unit, []):
            if not (src / rel).is_file():
                continue
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / rel, dst / rel)
            copied += 1
        return copied > 0

    def _row(self, unit, action, attempt, score):
        row = {"unit": unit, "action": action, "attempt": attempt, "score": score,
               "best": self.best.get(unit), "at": round(time.time(), 3)}
        self.rows.append(row)
        return row

    def _archive(self, unit, score):
        """v0.1.8: keep the top `archive_k` distinct results, de-duplicated by the content of
        the unit's result files (not its programs), and write them under
        `<worktree>/.pulsing/archive/<digest>/` so the workers can still read a near-best
        shape after their own lanes have converged on one result."""
        if self.archive_k <= 0:
            return
        all_files = list(self.unit_files.get(unit, []))
        result_files = [r for r in all_files
                        if os.path.splitext(r)[1].lower() not in self.archive_skip]
        result_files = result_files or all_files
        if not result_files:
            return
        # v0.1.10: the digest is always from the result files (so the same result with a
        # different program does not fill the archive); program files may be copied along.
        files = all_files if self.archive_include_programs else result_files
        h = hashlib.sha256()
        for rel in sorted(result_files):
            p = self.worktree / rel
            if not p.is_file():
                continue
            h.update(p.read_bytes())
            h.update(b"\0")
        digest = h.hexdigest()[:12]
        info = self.archive.get(digest)
        if info is not None:
            info["score"] = max(info["score"], score)
            info["unit"] = unit
            return
        self.archive[digest] = {"score": score, "unit": unit, "files": files,
                                "at": round(time.time(), 3)}
        while len(self.archive) > self.archive_k:
            worst = min(self.archive, key=lambda k: (self.archive[k]["score"], k))
            if worst == digest:
                other = [k for k in self.archive if k != digest]
                if not other:
                    break
                worst = min(other, key=lambda k: (self.archive[k]["score"], k))
            self.archive.pop(worst, None)
        self._archive_dir()

    def _archive_dir(self):
        """Write the archived results into the tree where the workers can read them."""
        adir = self.worktree / ".pulsing" / "archive"
        try:
            adir.mkdir(parents=True, exist_ok=True)
            for digest, info in list(self.archive.items()):
                target = adir / digest
                target.mkdir(parents=True, exist_ok=True)
                for rel in info["files"]:
                    src = self.worktree / rel
                    if src.is_file():
                        dst = target / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
                (target / "META.txt").write_text(
                    "score=%g\nunit=%s\n" % (info["score"], info["unit"]), encoding="utf-8")
            for child in adir.iterdir():
                if child.is_dir() and child.name not in self.archive:
                    shutil.rmtree(child, ignore_errors=True)
        except OSError:
            pass

    async def look(self, items, run, finalize=False):
        """Score the passes the board shows since the last look, and return what was done.
        With `finalize`, a unit whose last pass never completed is scored as its files stand:
        the deadline must not throw away a result that was already better."""
        done = []
        for item in items:
            name = str(item.get("task") or "")
            if name not in self.unit_files:
                continue
            state, attempt = item.get("state"), item.get("attempt")
            key = (name, attempt)
            # (At the end every unit is looked at again, whatever was seen: a worker may have
            # changed a unit's files while it held no claim on it -- seen in a smoke run.)
            if not finalize and (state not in ("completed", "failed") or key in self.seen):
                continue
            self.seen.add(key)
            output = await run(name.split(":", 1)[1])
            score = _last_number(output)
            if score is None:
                # not scored: the files may not even be valid. A completed pass passed its gate
                # and stays; a failed or unfinished one gives way to the kept copy.
                if name in self.best and (state == "failed" or finalize) and self._copy(name, back=True):
                    done.append(self._row(
                        name, "rollback_failed" if not finalize else "rollback_unfinished", attempt, None))
                else:
                    done.append(self._row(name, "unscored", attempt, None))
            elif name not in self.best:
                if self._copy(name, back=False):
                    self.best[name] = score
                    self.best_attempt[name] = attempt
                    self._archive(name, score)
                    done.append(self._row(name, "baseline", attempt, score))
                else:
                    done.append(self._row(name, "unscored", attempt, score))
            elif score > self.best[name]:
                if self._copy(name, back=False):
                    self.best[name] = score
                    self.best_attempt[name] = attempt
                    self._archive(name, score)
                    done.append(self._row(name, "keep", attempt, score))
            elif score < self.best[name]:
                if self._copy(name, back=True):
                    done.append(self._row(name, "rollback", attempt, score))
            else:
                row = self._row(name, "same", attempt, score)
                if self.best_attempt.get(name) == attempt:
                    row["raised"] = True      # a live look raised this unit's best during the pass
                done.append(row)
        return done

    def _file_sig(self, rel):
        try:
            st = (self.worktree / rel).stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    async def look_live(self, run, attempt_of=None):
        """v0.1.6: score the unit files that changed since the last live look. A better result
        is kept at once, so the team's best (the NOTICE broadcast, the delivery) is not held
        back to the end of a long pass. A lower or invalid intermediate state changes nothing:
        rollback stays a pass-end decision."""
        done = []
        for unit in sorted(self.unit_files):
            sig = tuple((rel, self._file_sig(rel)) for rel in self.unit_files[unit])
            if self.live.get(unit) == sig:
                continue
            self.live[unit] = sig
            if all(one is None for _, one in sig):
                continue
            output = await run(unit.split(":", 1)[1] if unit.startswith("unit:") else unit)
            score = _last_number(output)
            if score is None:
                continue
            attempt = (attempt_of or {}).get(unit)
            if unit not in self.best:
                if self._copy(unit, back=False):
                    self.best[unit] = score
                    self.best_attempt[unit] = attempt
                    self._archive(unit, score)
                    done.append(self._row(unit, "live_baseline", attempt, score))
            elif score > self.best[unit]:
                if self._copy(unit, back=False):
                    self.best[unit] = score
                    self.best_attempt[unit] = attempt
                    self._archive(unit, score)
                    done.append(self._row(unit, "live_keep", attempt, score))
        return done


_FOCUS_SKIP_DEFAULT = ".py,.sh,.bash,.pl,.rb,.js,.ts,.c,.cc,.cpp,.h,.hpp,.rs,.go,.java"


def _explorer_set(cfg):
    """v0.1.7: the units named in `explorer_units` -- explorer lanes keep their own
    construction and are never overwritten by the focus switch."""
    return {x.strip() for x in str((cfg or {}).get("explorer_units") or "").split(",") if x.strip()}


def _island_of(name, n):
    """v0.1.13: island of a unit/role name = its trailing number % n."""
    if not n or int(n) <= 1:
        return 0
    m = re.search(r'(\d+)(?!.*\d)', str(name or ""))
    return int(m.group(1)) % int(n) if m else 0


def _ci_tool_from_item(worktree, item, cfg):
    """v0.1.17: syntax-check a completed `tool:<name>` item's file artifact in the worker's
    branch and copy it into the shared tools shelf. Returns (ok, message, dest_rel)."""
    artifacts = item.get("artifacts") or []
    ref = None
    for art in artifacts:
        if not isinstance(art, dict):
            continue
        if str(art.get("kind") or "") == "file":
            r = str(art.get("ref") or "").strip()
            if r.endswith(".py"):
                ref = r
                break
    if not ref:
        return False, "no .py file artifact (kind=file, ref=.pulsing/branches/<role>/<name>.py)", None
    base = pathlib.Path(worktree).resolve()
    src = (base / ref).resolve()
    try:
        rel = src.relative_to(base)
    except ValueError:
        return False, "artifact is outside the worktree", None
    rel_s = str(rel).replace("\\", "/")
    if not (rel_s.startswith(".pulsing/branches/") or rel_s.startswith(".pulsing/proposals/")):
        return False, "tool artifact must live in .pulsing/branches/<role>/", None
    if not src.is_file():
        return False, "artifact file does not exist", None
    try:
        compile(src.read_text(encoding="utf-8"), str(src), "exec")
    except Exception as exc:
        return False, "syntax check failed: " + str(exc)[:200], None
    owner = str(item.get("owner") or "anon")
    name = str(item.get("task") or "tool").split(":", 1)[-1]
    safe = lambda x: "".join(c if (c.isalnum() or c in "-_.") else "_" for c in x)[:60] or "x"
    dest_dir = base / (cfg.get("shared_tools_dir") or ".pulsing/tools")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (safe(owner) + "_" + safe(name) + ".py")
    shutil.copy2(src, dest)
    return True, "CI ok -> " + str(dest.relative_to(base)).replace("\\", "/"), str(dest.relative_to(base)).replace("\\", "/")


def _pr_put_object(worktree, data):
    """v0.1.18: content-addressed store `.pulsing/objects/<sha256>`."""
    base = pathlib.Path(worktree)
    sha = hashlib.sha256(data).hexdigest()
    obj = base / ".pulsing" / "objects" / sha
    obj.parent.mkdir(parents=True, exist_ok=True)
    if not obj.exists():
        obj.write_bytes(data)
    return sha, ".pulsing/objects/" + sha


def _pr_unit_for_target(target):
    """The `{unit}` placeholder for a target path: lanes/lane-03.json -> lane-03."""
    name = pathlib.Path(target).name
    if name.endswith(".json"):
        name = name[:-5]
    return name


def _pr_parse_body(body):
    try:
        return json.loads(body)
    except Exception:
        pass
    a, b = body.find("{"), body.rfind("}")
    if a >= 0 and b > a:
        try:
            return json.loads(body[a:b + 1])
        except Exception:
            return None
    return None


async def _pr_ci_run(worktree, cfg, files, command):
    """v0.1.18: run CI in an isolated copy of the worktree with `files` (target->bytes)
    written on top. Returns (ok, output_tail). Never touches the shared tree."""
    base = pathlib.Path(worktree)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pulsing-pr-ci-"))
    wt = tmp / "wt"
    try:
        shutil.copytree(base, wt, ignore=shutil.ignore_patterns(".git", ".pulsing"))
        for target, data in files.items():
            dest = (wt / target).resolve()
            try:
                dest.relative_to(wt.resolve())
            except ValueError:
                return False, "target outside worktree: " + str(target)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        done = subprocess.run(["/bin/bash", "-lc", command], cwd=str(wt),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              timeout=float(cfg.get("pr_ci_timeout_secs") or 180))
        out = (done.stdout or "")[-600:]
        return done.returncode == 0, ("rc=%s %s" % (done.returncode, out)).strip()
    except subprocess.TimeoutExpired:
        return False, "CI timeout"
    except Exception as exc:
        return False, "CI error: %r" % (exc,)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def _pr_git_run(worktree, cfg, files, command, pr_id, subject):
    """v0.1.25: real git branch/worktree PR CI. Creates a linked git worktree from the
    `pulsing-main` branch (or HEAD), overlays the current shared tree (excluding .git and
    .pulsing), writes the proposed files, commits on branch `pulsing-pr/<id>`, runs the
    full CI command in that worktree, and on pass fast-forwards `pulsing-main` to the PR
    commit. Falls back to `_pr_ci_run` when the worktree is not a git repository.
    Returns (ok, tail, info_dict_or_None)."""
    base = pathlib.Path(worktree).resolve()
    try:
        chk = subprocess.run(["git", "-C", str(base), "rev-parse", "--is-inside-work-tree"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except Exception:
        chk = None
    if chk is None or chk.returncode != 0 or chk.stdout.strip() != "true":
        ok, tail = await _pr_ci_run(worktree, cfg, files, command)
        return ok, tail, None
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pulsing-pr-git-"))
    wt = tmp / "wt"
    branch = "pulsing-pr/" + "".join(c if (c.isalnum() or c in "-_") else "_" for c in str(pr_id))[:40]
    info = {}
    try:
        has_main = subprocess.run(["git", "-C", str(base), "rev-parse", "--verify", "--quiet",
                                   "pulsing-main"], stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode == 0
        base_ref = "pulsing-main" if has_main else "HEAD"
        add = subprocess.run(["git", "-C", str(base), "worktree", "add", "--detach", str(wt), base_ref],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if add.returncode != 0:
            return False, "git worktree add failed: " + (add.stdout or "")[-300:], None
        # overlay current shared worktree state (excluding .git and .pulsing)
        for src in base.rglob("*"):
            rel = src.relative_to(base)
            if not rel.parts or rel.parts[0] in (".git", ".pulsing"):
                continue
            if src.is_file():
                dst = wt / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        for target, data in files.items():
            dest = (wt / target).resolve()
            try:
                dest.relative_to(wt.resolve())
            except ValueError:
                return False, "target outside worktree: " + str(target), None
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        if subprocess.run(["git", "-C", str(wt), "add", "-A"], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True).returncode != 0:
            return False, "git add failed", None
        cm = subprocess.run(["git", "-C", str(wt), "-c", "user.email=pulsing@local",
                             "-c", "user.name=Pulsing", "commit", "-m",
                             "Pulsing PR %s: %s" % (pr_id, str(subject)[:80])],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if cm.returncode != 0:
            return False, "git commit failed: " + (cm.stdout or "")[-300:], None
        commit = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"],
                                stdout=subprocess.PIPE, text=True).stdout.strip()
        base_sha = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD^"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.strip()
        subprocess.run(["git", "-C", str(base), "branch", "-f", branch, commit],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        info = {"git_branch": branch, "git_commit": commit, "git_base": base_sha,
                "git_base_ref": base_ref}
        try:
            done = subprocess.run(["/bin/bash", "-lc", command], cwd=str(wt),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  timeout=float(cfg.get("pr_ci_timeout_secs") or 180))
            out = (done.stdout or "")[-600:]
            ok = done.returncode == 0
            tail = ("rc=%s %s" % (done.returncode, out)).strip()
        except subprocess.TimeoutExpired:
            ok, tail = False, "CI timeout"
        if ok:
            subprocess.run(["git", "-C", str(base), "branch", "-f", "pulsing-main", commit],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return ok, tail, info
    except Exception as exc:
        return False, "git CI error: %r" % (exc,), info or None
    finally:
        try:
            subprocess.run(["git", "-C", str(base), "worktree", "remove", "--force", str(wt)],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)


async def _pr_handle_proposal(worktree, cfg, mail, shared, ledger, log, msg):
    """v0.1.18: process one verifier-mail proposal. Returns (status, detail)."""
    owner = str(msg.get("sender") or "")
    body = _pr_parse_body(str(msg.get("body") or ""))
    if not isinstance(body, dict):
        status, detail = "rejected", "proposal body is not a JSON object"
        await _pr_notify(worktree, cfg, mail, shared, ledger, log, owner,
                         msg.get("thread_id") or "", msg.get("message_id") or "", status, detail)
        return status, detail
    kind = str(body.get("kind") or "").lower()
    base = pathlib.Path(worktree).resolve()
    def branch_bytes(rel):
        p = (base / str(rel or "")).resolve()
        try:
            rp = p.relative_to(base).as_posix()
        except ValueError:
            return None, None, "path outside worktree"
        if not rp.startswith(".pulsing/branches/"):
            return None, None, "proposal file must be under .pulsing/branches/<role>/"
        if p.parent.name != owner:
            return None, None, "proposal file must be in the sender's own branch"
        if not p.is_file():
            return None, None, "proposal file does not exist: " + rp
        return rp, p.read_bytes(), ""
    files = []
    _pr_git_info = None
    if kind == "result":
        entries = []
        if body.get("target") and body.get("file"):
            entries.append((str(body["target"]), str(body["file"])))
        if body.get("program_target") and body.get("program_file"):
            entries.append((str(body["program_target"]), str(body["program_file"])))
        for tf in body.get("files") or []:
            if isinstance(tf, dict) and tf.get("target") and tf.get("file"):
                entries.append((str(tf["target"]), str(tf["file"])))
        if not entries:
            status, detail = "rejected", "result proposal needs target+file"
        else:
            cas = []
            err = None
            for target, rel in entries:
                rp, data, e = branch_bytes(rel)
                if e:
                    err = e
                    break
                if not target.startswith(("lanes/", "solution.json", "search/")):
                    err = "result target not allowed: " + target
                    break
                sha, obj = _pr_put_object(worktree, data)
                cas.append((target, sha, obj, data))
            if err:
                status, detail = "rejected", err
            else:
                cmd_t = ((cfg.get("pr_full_ci_command") or "").strip()
                         or (cfg.get("pr_ci_command") or "").strip()
                         or (cfg.get("feedback_command") or "").strip())
                if not cmd_t:
                    status, detail = "rejected", "no pr_full_ci_command/pr_ci_command/feedback_command configured"
                else:
                    first_target = cas[0][0]
                    cmd = (cmd_t.replace("{unit}", _pr_unit_for_target(first_target))
                           .replace("{target}", first_target))
                    pr_id = str(msg.get("message_id") or uuid.uuid4().hex)
                    ok, tail, ginfo = await _pr_git_run(worktree, cfg, {t: d for t, _, _, d in cas},
                                                        cmd, pr_id, "result " + first_target)
                    if not ok:
                        status, detail = "rejected", "CI failed: " + tail
                    else:
                        for target, sha, obj, data in cas:
                            dst = base / target
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            dst.write_bytes(data)
                        status, detail = "merged", "CI passed (%s)" % cmd
                        if ginfo:
                            detail += " git=%s@%s" % (ginfo.get("git_branch"), str(ginfo.get("git_commit"))[:10])
                            _pr_git_info = ginfo
                        else:
                            _pr_git_info = None
    elif kind == "tool":
        rel = str(body.get("file") or "")
        rp, data, e = branch_bytes(rel)
        if e:
            status, detail = "rejected", e
        else:
            try:
                compile(data.decode("utf-8"), rp, "exec")
            except Exception as exc:
                status, detail = "rejected", "tool syntax check failed: " + str(exc)[:200]
            else:
                cmd_t = (str(body.get("test_command") or "").strip()
                         or (cfg.get("pr_tool_ci_command") or "").strip()
                         or "python3 -m py_compile {file}")
                cmd = cmd_t.replace("{file}", rp)
                pr_id = str(msg.get("message_id") or uuid.uuid4().hex)
                ok, tail, ginfo = await _pr_git_run(worktree, cfg, {rp: data}, cmd, pr_id, "tool " + rp)
                if not ok:
                    status, detail = "rejected", "tool CI failed: " + tail
                else:
                    sha, obj = _pr_put_object(worktree, data)
                    name = str(body.get("name") or pathlib.Path(rp).stem)
                    tools = base / (cfg.get("shared_tools_dir") or ".pulsing/tools")
                    tools.mkdir(parents=True, exist_ok=True)
                    safe = lambda x: "".join(c if (c.isalnum() or c in "-_.") else "_" for c in x)[:60] or "x"
                    dest = tools / (safe(owner) + "_" + safe(name) + ".py")
                    dest.write_bytes(data)
                    status, detail = "merged", "tool CI ok -> .pulsing/tools/" + dest.name
                    if ginfo:
                        detail += " git=%s@%s" % (ginfo.get("git_branch"), str(ginfo.get("git_commit"))[:10])
                        _pr_git_info = ginfo
    else:
        status, detail = "rejected", "unknown proposal kind: " + repr(kind)
    # manifest
    try:
        prdir = base / ".pulsing" / "pr"
        prdir.mkdir(parents=True, exist_ok=True)
        rec = {"owner": owner, "kind": kind, "status": status, "detail": detail[:600],
               "thread_id": msg.get("thread_id"), "message_id": msg.get("message_id"),
               "body": {k: v for k, v in body.items() if k not in ("body",)}}
        if _pr_git_info:
            rec.update(_pr_git_info)
        (prdir / (str(msg.get("message_id") or uuid.uuid4().hex)[:24] + ".json")).write_text(
            json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    await _pr_notify(worktree, cfg, mail, shared, ledger, log, owner,
                     msg.get("thread_id") or "", msg.get("message_id") or "", status, detail)
    return status, detail


async def _pr_notify(worktree, cfg, mail, shared, ledger, log, owner, thread_id, message_id, status, detail):
    """v0.1.18: verdict wake (queued for the proposer) + durable mail reply."""
    text = "PR %s: %s" % (status.upper(), detail[:300])
    if isinstance(shared, dict) and owner:
        shared.setdefault("wake", {}).setdefault(owner, []).append(text)
    try:
        if mail is not None and owner and hasattr(mail, "client"):
            await mail.client.send(owner, "PR " + status, detail[:1000],
                                   "pr-verdict-" + str(message_id or uuid.uuid4().hex),
                                   thread_id or "")
    except Exception:
        pass
    if ledger is not None:
        try:
            ledger.op("gate", unit="board", action=("pr_" + status), owner=owner,
                      status=status, detail=detail[:200])
        except Exception:
            pass
    if log is not None:
        try:
            log("PR CI: %s for %s: %s" % (status, owner, detail[:160]))
        except Exception:
            pass


async def _auto_pr_tick(worktree, cfg, items, ratchet, rows, shared, ledger, log, state, now):
    """v0.1.27: turn a new verified lane best (kept or live-kept) into an automatic mailbox PR:
    copy kept files into the owner's branch, submit via the same verifier handler (CAS + git
    worktree/branch + full CI + pulsing-main), throttled by auto_pr_gap_secs and one PR/tick.
    Returns the number of PRs submitted."""
    if not cfg.get("auto_pr") or ratchet is None:
        return 0
    gap = float(cfg.get("auto_pr_gap_secs") or 30.0)
    ming = float(cfg.get("auto_pr_min_gain") or 1.0)
    last_at = state.get("last_at")
    if last_at is not None and (now - last_at) < gap:
        return 0
    owner_of = {str(it.get("task")): str(it.get("owner") or "")
                for it in items if it.get("state") == "claimed" and it.get("owner")}
    for row in rows:
        if str(row.get("action") or "") not in ("keep", "live_keep", "baseline", "live_baseline"):
            continue
        unit = str(row.get("unit") or "")
        sc = row.get("best") if row.get("best") is not None else row.get("score")
        if not unit or sc is None or unit not in ratchet.unit_files:
            continue
        sc = float(sc)
        if cfg.get("auto_pr_team_best_only"):
            _tu, _ts = max(ratchet.best.items(), key=lambda kv: (kv[1], kv[0]))
            if unit != _tu:
                continue
        if sc < float(state.setdefault("done", {}).get(unit, 0.0)) + ming:
            continue
        owner = owner_of.get(unit)
        if not owner:
            continue
        base = pathlib.Path(worktree).resolve()
        keep = pathlib.Path(ratchet.keep_dir) / unit
        br = base / ".pulsing" / "branches" / owner
        br.mkdir(parents=True, exist_ok=True)
        files = []
        target_override = str(cfg.get("auto_pr_target") or "").strip()
        if target_override:
            skip = {x.strip().lower() for x in (_FOCUS_SKIP_DEFAULT or "").split(",") if x.strip()}
            res_rels = [r for r in (ratchet.unit_files.get(unit, []) or [])
                        if os.path.splitext(r)[1].lower() not in skip]
            rel0 = res_rels[0] if res_rels else None
            if rel0:
                src = keep / rel0
                if not src.is_file():
                    src = base / rel0
                if src.is_file():
                    bp = br / ("auto_solution_%d%s" % (int(time.time()), os.path.splitext(rel0)[1] or ".json"))
                    try:
                        shutil.copy2(src, bp)
                        files.append({"target": target_override,
                                      "file": ".pulsing/branches/%s/%s" % (owner, bp.name)})
                    except Exception:
                        pass
        else:
            for rel in ratchet.unit_files.get(unit, []) or []:
                src = keep / rel
                if not src.is_file():
                    src = base / rel
                if not src.is_file():
                    continue
                bp = br / ("auto_%d_%s" % (int(time.time()), pathlib.Path(rel).name))
                try:
                    shutil.copy2(src, bp)
                except Exception:
                    continue
                files.append({"target": rel, "file": ".pulsing/branches/%s/%s" % (owner, bp.name)})
        if not files:
            continue
        msg = {"sender": owner, "thread_id": "auto-pr-" + unit,
               "message_id": "auto-pr-" + uuid.uuid4().hex[:14],
               "body": json.dumps({"kind": "result", "files": files})}
        status, detail = await _pr_handle_proposal(worktree, cfg, None, None, ledger, log, msg)
        state.setdefault("done", {})[unit] = sc
        state["last_at"] = now
        ledger.op("gate", unit="board", action="auto_pr", target_unit=unit, owner=owner,
                  score=sc, status=status)
        log("auto PR: %s %g by %s -> %s (%s)" % (unit, sc, owner, status, detail[:120]))
        if status == "merged":
            state["merged"] = int(state.get("merged") or 0) + 1
        else:
            state["rejected"] = int(state.get("rejected") or 0) + 1
        return 1
    return 0


def _filter_island_entries(found, role, cfg, shared):
    """v0.1.13: before the focus merge, a worker only sees notes about its island (plus its
    own notes); director/team-wide notes are hidden so the global best does not leak."""
    n = int((cfg or {}).get("island_count") or 1)
    state = shared if isinstance(shared, dict) else {}
    if n <= 1 or state.get("focus"):
        return found
    ru = (state.get("role_unit") or {}).get(str(role))
    if not ru:
        return [e for e in found if str(e.get("by") or "") == str(role)]
    isl = _island_of(ru, n)
    out = []
    for e in found:
        if str(e.get("by") or "") == str(role):
            out.append(e)
            continue
        task = str(e.get("task") or "")
        if task.startswith("unit:") and _island_of(task, n) == isl:
            out.append(e)
    return out


def _div_result_sig(worktree, unit, unit_files, skip):
    """v0.1.20: hash of a unit's result files (program suffixes excluded)."""
    files = [r for r in (unit_files or {}).get(unit, [])
             if os.path.splitext(r)[1].lower() not in skip]
    if not files:
        return None
    h = hashlib.sha256()
    base = pathlib.Path(worktree)
    for rel in sorted(files):
        p = base / rel
        if not p.is_file():
            continue
        h.update(rel.encode())
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _program_broadcast(ratchet, worktree, items, cfg, shared, top_unit, top_score):
    """v0.1.23: copy the top unit's kept result+program into up to N lagging claimed lanes
    (non-top, non-explorer, outside focus_keep_margin), rotating over targets. Returns the
    list of target units changed."""
    if not ratchet.best:
        return []
    named = _explorer_set(cfg)
    if isinstance(shared, dict):
        named = named | {str(x) for x in (shared.get("forced_explorers") or [])}
    margin = float(cfg.get("focus_keep_margin") or 20.0)
    owner_of = {str(it.get("task")): str(it.get("owner") or "")
                for it in items if it.get("state") == "claimed" and it.get("owner")}
    targets = []
    for u, sc in ratchet.best.items():
        if u == top_unit or u in named or not owner_of.get(u):
            continue
        if float(sc) <= float(top_score) - margin:
            targets.append(u)
    if not targets:
        return []
    k = int(cfg.get("program_broadcast_lanes") or 4)
    if cfg.get("portfolio_bandit") and isinstance(shared, dict):
        st = shared.setdefault("bandit", {"step": 0, "arms": {}})
        arms = st.setdefault("arms", {})
        top_s = max(1.0, float(top_score or 1.0))
        for u in list(targets):
            a = arms.setdefault(u, {"n": 0, "sum": 0.0, "pending": None})
            if a.get("pending") is not None:
                cur = float(ratchet.best.get(u, 0) or 0)
                a["sum"] = float(a.get("sum", 0.0)) + max(0.0, (cur - float(a["pending"])) / top_s)
                a["pending"] = None
        st["step"] = int(st.get("step", 0)) + 1
        step = st["step"]
        c = float(cfg.get("bandit_c") or 1.0)
        def _ucb(u):
            a = arms.setdefault(u, {"n": 0, "sum": 0.0, "pending": None})
            n = int(a.get("n", 0))
            mean = (float(a.get("sum", 0.0)) / n) if n else 0.0
            bonus = 1e6 if n == 0 else c * math.sqrt(math.log(step + 1.0) / n)
            return mean + bonus
        ranked = sorted(targets, key=lambda u: (-_ucb(u), u))
        chosen = ranked[:min(k, len(ranked))]
        for u in chosen:
            a = arms.setdefault(u, {"n": 0, "sum": 0.0, "pending": None})
            a["n"] = int(a.get("n", 0)) + 1
            a["pending"] = float(ratchet.best.get(u, 0) or 0)
        shared["bandit_last"] = {"step": step, "chosen": chosen,
                                 "ucb": {u: round(_ucb(u), 3) for u in ranked[:min(k, len(ranked))]}}
    else:
        targets.sort(key=lambda u: (float(ratchet.best.get(u, 0)), u))
        i0 = int((shared.setdefault("program_broadcast_rot", {"i": 0}).get("i", 0))) % len(targets)
        chosen = [targets[(i0 + j) % len(targets)] for j in range(min(k, len(targets)))]
        shared["program_broadcast_rot"] = {"i": (i0 + len(chosen)) % len(targets)}
    src_files = list(ratchet.unit_files.get(top_unit, []) or [])
    keep_src = pathlib.Path(ratchet.keep_dir) / top_unit
    work = pathlib.Path(worktree)
    changed = []
    for tgt in chosen:
        tfiles = list(ratchet.unit_files.get(tgt, []) or [])
        if not tfiles:
            continue
        got = []
        for rel in tfiles:
            ext = os.path.splitext(rel)[1].lower()
            cand = [x for x in src_files if os.path.splitext(x)[1].lower() == ext]
            if not cand:
                continue
            srel = cand[0]
            if rel in src_files:
                srel = rel
            sp = keep_src / srel
            if not sp.is_file():
                sp = work / srel
            if not sp.is_file():
                continue
            dp = work / rel
            dp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sp, dp)
            got.append(rel)
        if not got:
            continue
        try:
            side = work / ".pulsing" / "branches" / owner_of[tgt] / "fork_info.json"
            side.parent.mkdir(parents=True, exist_ok=True)
            side.write_text(json.dumps({"source_unit": top_unit, "source_score": top_score,
                                        "target_unit": tgt, "at": round(time.time(), 1),
                                        "files": got}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        except Exception:
            pass
        if isinstance(shared, dict):
            shared.setdefault("wake", {}).setdefault(owner_of[tgt], []).append(
                "PROGRAM BROADCAST: verified team-best program+result from %s (%g) was copied into "
                "your unit %s. Run/extend this algorithm with your own seed/parameters; do not just "
                "leave it unchanged." % (top_unit, top_score, tgt))
        ratchet.live.pop(tgt, None)
        changed.append(tgt)
    return changed


def _focus_flood(ratchet, worktree, cfg, extra_explorers=None):
    """v0.1.6 focus switch (explore -> exploit): copy the kept result files of the best unit
    into the lagging units. The programs are not copied (a suffix in `focus_skip_suffixes`
    is skipped): the result is shared, each unit keeps its own search program. v0.1.7:
    units within `focus_keep_margin` of the best and the `explorer_units` are left alone,
    so distinct near-best shapes stay in the tree. Returns
    (top_unit, top_score, flooded_units, copied_files)."""
    top_unit, top_score = max(ratchet.best.items(), key=lambda kv: (kv[1], kv[0]))
    src_files = list(ratchet.unit_files.get(top_unit, []) or [])
    keep_src = ratchet.keep_dir / top_unit
    raw_skip = cfg.get("focus_skip_suffixes")
    if raw_skip is None:
        raw_skip = _FOCUS_SKIP_DEFAULT
    skip = {x.strip().lower() for x in str(raw_skip).split(",") if x.strip()}
    explorers = int(cfg.get("focus_explorers") or 0)
    named = _explorer_set(cfg)
    if extra_explorers:
        named = named | {str(x) for x in extra_explorers}
    margin = float(cfg.get("focus_keep_margin") or 0)
    targets = [u for u in sorted(ratchet.unit_files) if u != top_unit and u not in named]
    if explorers > 0:
        targets = targets[explorers:]
    if margin > 0:
        targets = [u for u in targets
                   if u not in ratchet.best or ratchet.best[u] < top_score - margin]
    flooded, copied = [], []
    for tgt in targets:
        tfiles = list(ratchet.unit_files.get(tgt, []) or [])
        got = []
        for idx, rel in enumerate(tfiles):
            ext = os.path.splitext(rel)[1].lower()
            if ext in skip:
                continue
            cand = [x for x in src_files if os.path.splitext(x)[1].lower() == ext]
            if not cand:
                continue
            srel = cand[0]
            if idx < len(src_files) and src_files[idx] in cand:
                srel = src_files[idx]
            sp = keep_src / srel
            if not sp.is_file():
                continue
            dp = pathlib.Path(worktree) / rel
            dp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sp, dp)
            got.append(rel)
            copied.append(rel)
        if got:
            flooded.append(tgt)
            ratchet.live.pop(tgt, None)
    return top_unit, top_score, flooded, copied


def _team_state(items, shared, limit=4200, role=None, cfg=None):
    """`# What the board holds`: one line per unit -- its state, its passes, the best the
    director kept -- and the passes that were put back. v0.1.13: before focus in island
    mode, only the caller's island is shown."""
    state = shared if isinstance(shared, dict) else {}
    best = state.get("best") or {}
    explorers = set(state.get("explorers") or [])
    island_n = int((cfg or {}).get("island_count") or 1)
    pre_island = None
    if island_n > 1 and role and not state.get("focus"):
        ru = (state.get("role_unit") or {}).get(str(role))
        if not ru:
            for item in items:
                if item.get("state") == "claimed" and str(item.get("owner") or "") == str(role):
                    ru = item.get("task")
                    break
        if ru:
            pre_island = _island_of(ru, island_n)
            best = {k: v for k, v in best.items() if _island_of(k, island_n) == pre_island}
            items = [it for it in items
                     if not str(it.get("task") or "").startswith("unit:")
                     or _island_of(it.get("task"), island_n) == pre_island]
    lines = []
    for item in items:
        name = str(item.get("task") or "")
        if not name.startswith("unit:"):
            continue
        line = "- `%s`: %s, pass %s" % (name, item.get("state"), item.get("attempt") or 0)
        if name in best:
            line += ", best %g" % best[name]
        if name in explorers:
            line += " (explorer -- keep your own construction, do not copy)"
        if item.get("evidence"):
            # what the last pass reported; a reopened unit keeps it
            line += ' -- "%s"' % _one_line(str(item["evidence"]).splitlines()[0], 120)
        lines.append(line)
    if not lines:
        return ""
    header = ""
    if best:
        top_unit, top_score = max(best.items(), key=lambda kv: (kv[1], kv[0]))
        ratchet = state.get("_ratchet")
        files = list((getattr(ratchet, "unit_files", {}) or {}).get(top_unit, []))
        where = (" (" + ", ".join("`%s`" % f for f in files) + ")") if files else ""
        if pre_island is not None:
            header = (
                "# ISLAND BEST so far (island %d/%d, pre-focus): %g -- %s%s\n"
                "Other islands are hidden from your letter until the focus merge; work inside "
                "your island. If your unit is well below it, you may copy it; if close, keep "
                "your own construction or try a different construction family -- do not make "
                "every lane the same. A pass that ends at the same score is not a gain.\n\n"
                % (pre_island, island_n, top_score, top_unit, where))
        else:
            header = (
                "# TEAM BEST so far: %g -- %s%s\n"
                "If your unit is well below it, you may copy the team best and continue from it "
                "(the tree is shared). If your unit is already close, keep your own construction: "
                "every lane copying the same best leaves one shape to polish -- combining parts "
                "of distinct good results or trying a different construction is worth more. A "
                "pass that ends at the same score is not a gain.\n\n" % (top_score, top_unit, where))
    back = state.get("rolled_back") or []
    if back:
        lines.append("Put back by the director (a pass scored below the unit's best): "
                     + "; ".join(back[-4:]))
    focus = state.get("focus")
    if focus:
        lines.append("Focus phase: at t=%ss the team best (%g, %s) was copied into the lagging "
                     "lanes; near-best and explorer lanes kept their own results."
                     % (focus.get("at"), focus.get("score"), focus.get("source")))
    arch = state.get("archive") or []                              # v0.1.8
    if arch and pre_island is None:                                # v0.1.13 hide before focus
        lines.append("Distinct near-best results archived (readable under `.pulsing/archive/`; "
                     "combining parts of two distinct results is allowed): "
                     + "; ".join("%g in %s" % (a.get("score"), a.get("dir")) for a in arch[:6]))
    main = state.get("main")                                       # v0.1.10
    if main and pre_island is None:                                # v0.1.13 hide before focus
        tools = state.get("tools") or []
        lines.append("Merged main: %g from %s -- read/pull with `python3 .pulsing/bin/pulsing_main.py "
                     "status|pull <unit> --as <role>`; shared tools in `.pulsing/tools/`: %s"
                     % (main.get("score"), main.get("unit"),
                        ", ".join(str(t) for t in tools[:8]) or "(none yet)"))
    no_gain = state.get("no_gain") or []
    if no_gain:
        lines.append("No-gain passes (same score as the unit's best -- not progress): "
                     + "; ".join(no_gain[-6:]))
    if cfg and cfg.get("tool_ci_merge"):
        lines.append("Task wall: open your own `tool:<name>` or `research:<name>` item with "
                     "board_open, claim it, prototype in `.pulsing/branches/<role>/`; finish a "
                     "tool with a file artifact in your branch so the director CI check merges "
                     "it into `.pulsing/tools/`.")
    if cfg and cfg.get("mailbox_pr_ci"):
        lines.append("Mailbox PR/CI: one-line submit: `python3 .pulsing/bin/pulsing_pr.py propose "
                     "--as <role> --kind result --target <file> --file .pulsing/branches/<role>/<cand>` "
                     "(or --kind tool --name <name> --file ...); CAS + verifier + isolated CI + verdict.")
    text = "# What the board holds\n\n" + header + "\n".join(lines) + "\n"
    return text if len(text) <= limit else text[:limit] + "…\n"


async def _entries_since(board, since, limit=150):
    """The board's entries after `since`, and the entry the next look starts from. A board
    that does not answer is read as nothing seen: (None, since)."""
    try:
        answer = await _bounded(board.entries(since=int(since or 0), limit=limit))
    except Exception:
        return None, since
    if not isinstance(answer, dict):
        return None, since
    return answer.get("items") or [], int(answer.get("last_seq") or since)


async def _next_turn_letter(board, role, worktree, left, items, task, cfg, shared, since,
                            answered, deadline, plain=False, quiet=False):
    """The letter of a worker's next turn (v0.1.2): how to go on, what the board holds, the
    notes written since its last letter, and -- when its last turn left nothing on the board
    -- the reminder to write down what it learned. Returns (body, where the next look starts)."""
    state = shared if isinstance(shared, dict) else {}
    attempts = {str(item.get("task") or ""): int(item.get("attempt") or 0) for item in items}
    improving = (not plain and bool(left)
                 and all(attempts.get(str(name), 0) >= 1 for name in left))
    if improving:
        # every item open to this worker was worked on before: it is open again for a pass
        text = prompts.emergent_improve(
            role, worktree, {str(name): attempts.get(str(name), 0) + 1 for name in left})
    else:
        text = prompts.emergent_continue(role, worktree, left)
    if cfg.get("keep_improving"):
        text = text.replace("When the board is complete, reply `DONE` with the board counts.",
                            "Never reply `DONE`: when no item is open, end your turn with `IDLE`.")
        text = text.replace("claim only `integrate` when every `unit:*` is completed, ", "")
    text += "\n%d minutes of the run are left.\n" % max(0, int((deadline - time.monotonic()) / 60))
    if cfg.get("keep_improving") or state.get("best"):
        text += "\n" + _team_state(items, state, role=role, cfg=cfg)
    found, since = await _entries_since(board, since)
    if found:
        found = _filter_island_entries(found, role, cfg, state)     # v0.1.13
        notes = [e for e in found if str(e.get("kind") or "") in NOTE_KINDS]
        if notes:
            text += ("\n# Notes written since your last letter (newest first)\n\n"
                     + "\n".join("- %s by %s: %s" % (e.get("kind"), e.get("by"), _one_line(e.get("text"), 200))
                                 for e in reversed(notes[-12:])) + "\n")
    if answered:
        text += ("\nYou replied DONE. This run is fixed-length: never reply DONE. When no item "
                 "is open, end your turn with the single line `IDLE`.\n")
    elif found and not quiet and not any(str(e.get("by") or "") == str(role) for e in found):
        text += ("\nYour last turn left nothing on the board: no claim, no finish, no note. If it "
                 "taught you something -- a dead end, a trick that worked, where a better result "
                 "lies -- write it down now with `board_note` (FACT, FAIL, PATCH or NOTICE), then "
                 "take an item.\n")
    wake = (state.get("wake") or {}).get(role) or []          # v0.1.9 pending nudge(s)
    if wake:
        state["wake"][role] = []
        text += ("\n# Director nudge\n\n"
                 + "\n".join("- %s" % str(x) for x in wake[-3:]) + "\n")
    return text + "\n# The task\n\n" + str(task or "").rstrip(), since


async def _checkpoint_letter(board, role, worktree, held, left, items, task, cfg, shared,
                             since, deadline, reason=""):
    """v0.1.8/v0.1.9: the letter of a turn checkpoint or an event wake -- the worker's long
    turn was paused; it keeps what it holds and sees the board as it stands now. With a
    `reason` the nudge prompt is used; with nothing held and no reason, the ordinary
    next-turn letter is sent instead."""
    if not held and not reason:
        return await _next_turn_letter(board, role, worktree, left, items, task, cfg, shared,
                                       since, False, deadline, plain=True, quiet=True)
    state = shared if isinstance(shared, dict) else {}
    text = (prompts.emergent_nudge(role, worktree, held, reason) if reason
            else prompts.emergent_checkpoint(role, worktree, held))
    text += "\n%d minutes of the run are left.\n" % max(0, int((deadline - time.monotonic()) / 60))
    if cfg.get("keep_improving") or state.get("best"):
        text += "\n" + _team_state(items, state, role=role, cfg=cfg)
    found, since = await _entries_since(board, since)
    if found:
        found = _filter_island_entries(found, role, cfg, state)     # v0.1.13
        notes = [e for e in found if str(e.get("kind") or "") in NOTE_KINDS]
        if notes:
            text += ("\n# Notes written since your last letter (newest first)\n\n"
                     + "\n".join("- %s by %s: %s" % (e.get("kind"), e.get("by"), _one_line(e.get("text"), 200))
                                 for e in reversed(notes[-12:])) + "\n")
    return text + "\n# The task\n\n" + str(task or "").rstrip(), since


RESTART_HEAD = (
    "# You were restarted\n\n"
    "Your process died in the middle of the run, and this is a fresh session: it has no memory "
    "of your earlier turns. What you wrote into the tree and onto the board is still there; what "
    "you only said or thought is gone.\n\n"
)


async def _release_held(board, role):
    """`_emergent_release`, and the names of the items it put back."""
    counts = await board.tasks()
    held = [str(item.get("task")) for item in counts.get("items") or []
            if item.get("state") == "claimed" and item.get("owner") == role]
    items = (await _emergent_release(board, role)) if held else (counts.get("items") or [])
    return held, items


async def _restart_letter(board, role, worktree, held, items, task, cfg, shared, deadline):
    """The letter of the session that replaces one that died (v0.1.4): what happened, which
    items it held when it died (the director put their claims back: a claim's token dies with
    the process that made it), and then what the letter of a next turn says. Returns
    (body, where the next look at the board's notes starts)."""
    text = RESTART_HEAD
    if held:
        one = len(held) == 1
        names = ", ".join(f"`{name}`" for name in held)
        text += (
            f"You held {names} when it died. Nobody can finish, release or renew a claim without "
            "its token, so the director put " + ("it" if one else "them")
            + " back on the list: the files are as you left them. Read what is in "
            + ("its" if one else "their") + " files, claim " + ("it" if one else "one of them")
            + " again before you edit anything, and go on from there.\n\n"
        )
    else:
        text += "You held no item when it died.\n\n"
    text += (
        "Read the board's record before you choose what to do "
        "(`board_entries(kinds=\"FACT,FAIL,PATCH,NOTICE\")`): your own notes from before the restart "
        "are in it.\n\n"
    )
    left = _runnable(items, integrate_anytime=bool(cfg.get("keep_improving")))
    body, since = await _next_turn_letter(
        board, role, worktree, left, items, task, cfg, shared, 0, False, deadline,
        plain=True, quiet=True)
    return text + body, since


async def _emergent_watchdog(board, board_lock, task_dir, worktree, cfg, acceptance_runner, t0, log, ledger,
                              integrate_brief=None, done=None, halt=None, shared=None, mail=None):
    """The end-game gates, the late integration and the non-empty backlog.

    Before the writers' budget ends, one part of it is reserved for `integrate`: when the
    reservation starts, any unit still open or claimed is closed as failed, so the board
    lets a worker claim the integration. With `late_integrate` the item is not on the
    board before that: it is opened when every unit is completed or failed. Without it,
    an `integrate` finished while a unit was still open is opened once more when the
    units settle. With `stub_gate`, a completed unit whose files still hold a stub is put
    back on the list, naming the definitions. With `unit_gate`, every completed
    `unit:*`, `integrate` or `review:*` is checked on the worktree with the visible
    command, and a failure puts it back on the list. And with `keep_working`, when the
    board is empty while the budget is not, a `review` item is opened.

    With `keep_improving` a finished board is not the end of a fixed-length run. While
    `improve_min_secs` (and the integrate reserve) is still ahead, a completed or failed unit
    goes back on the list as soon as the board holds less than the team can hold, so nobody
    waits for the slowest unit. With `improve_score_command` every ended pass is scored and
    the best-scoring files of a unit are kept (`_Ratchet`): a pass that scores lower is put
    back. After every kept pass the task's `deliver_command` runs on the tree (v0.1.3); without
    one, `integrate` is opened every `improve_integrate_secs`. What the workers' loops need
    for their letters is kept in `shared`.

    Every board call goes through `board_lock`: the client is shared with the worker
    coroutines and the bridge loses responses under concurrent calls on one client. A
    gate that throws is logged and the loop goes on: in the mini-repo runs p2 and p3 this
    watchdog ended on its first gate (an unexpected keyword argument) and nothing was
    put back on the board after that.
    """
    reserve = float(cfg.get("integrate_reserve_secs") or 0)
    gate = bool(cfg.get("unit_gate"))
    keep = bool(cfg.get("keep_working"))
    fast = bool(cfg.get("fast_team"))         # `fast_team` (patch_ph18.py)
    late = bool(cfg.get("late_integrate"))
    stub_gate = bool(cfg.get("stub_gate"))
    stub_targets = bool(cfg.get("stub_targets"))
    stall = float(cfg.get("stall_seconds") or 0)
    visible = _feedback_command(cfg)
    if acceptance_runner is None:
        return
    phase_end = t0 + float(cfg["writer_timeout_secs"]) - reserve
    hard_end = t0 + float(cfg["writer_timeout_secs"]) + 180.0
    checked, stub_checked, closed, reviews, ticks = set(), set(), False, 0, 0
    claims_seen = {}  # (unit, attempt) -> (monotonic, wall clock) of the first tick that saw it claimed
    stall_released = set()  # (unit, attempt) the stall gate put back on the list, once
    early, redone, integrated = False, False, False
    unit_files = _unit_files(task_dir) if (stub_gate or stall) else {}
    # `stop_when_done` (patch_ph12.py): the round ends once the board is settled -- every unit and
    # the integration are completed, nothing is open or claimed and no second pass is left -- and
    # it stays so for `stop_wait_secs`. The event then ends the workers' sessions; the moment is
    # kept in `halt` for the result.
    stop_when_done = done is not None
    review_areas = _review_areas(task_dir) if (keep and stop_when_done) else []
    settled_at = None

    async def board_gate(action, *args, **kwargs):
        """One board call of a gate: it answers None when it failed, and leaves a trace."""
        try:
            async with board_lock:
                return await _bounded(getattr(board, action)(*args, **kwargs))
        except Exception as exc:  # a gate must never kill the round, nor this watchdog
            log("board gate: %s(%s) failed: %r" % (action, ", ".join(map(str, args))[:60], exc))
            return None

    # v0.1.2: the passes over a settled board (`keep_improving`), and the best-scoring files
    # of every unit (`improve_score_command`)
    improve = bool(cfg.get("keep_improving")) and not stop_when_done
    improve_min = float(cfg.get("improve_min_secs") or 0)
    if improve:
        # the passes take the place of `keep_working`'s second pass, whose brief reviews code
        # against a project's documentation -- not what an open-ended task needs
        keep = False
    rounds, rolled_back, delivers = 0, [], 0  # how often units were put back; delivery runs
    reopened = []                             # the units put back, in order
    ratchet, score, deliver = None, None, None
    writers = int(cfg.get("writers") or 0)
    integrate_every = float(cfg.get("improve_integrate_secs") or 900)
    next_integrate = integrate_every
    reopen_at, reopen_gap = {}, float(cfg.get("improve_reopen_secs") or 0)
    live_secs = float(cfg.get("live_score_secs") or 0)          # v0.1.6
    next_live = t0 + live_secs
    last_top, notified_top, best_changed_at, focused = None, None, t0, False
    last_plateau_note = None                                    # v0.1.7
    unit_changed_at, unit_last_score, last_nudge = {}, {}, {}   # v0.1.9
    main_score = None                                           # v0.1.10
    msg_offsets, evt_state, last_publish_nudge, claim_since = {}, {"n": 0}, {}, {}
    mail_evt_state = {"n": 0}                                   # v0.1.11
    pr_evt_state = {"n": 0}                                     # v0.1.18
    last_plateau_nudge = None
    plateau_rot = {"i": 0}                                      # v0.1.11b
    islands = int(cfg.get("island_count") or 1)                  # v0.1.13
    tool_ci_done = set()                                         # v0.1.17
    pr_files_done = set()                                        # v0.1.19
    div_waves, div_last, div_rot = 0, None, {"i": 0}             # v0.1.20
    prog_bcast_score, prog_bcast_at = 0.0, None                 # v0.1.23
    div_seeds = {}                                               # v0.1.20 initial unit bytes
    auto_tasks_opened = set()                                    # v0.1.25
    router_evt_state = {"n": 0}                                  # v0.1.26
    task_props_done = set()                                      # v0.1.26
    auto_pr_state = {}                                           # v0.1.27
    if (cfg.get("improve_score_command") or "").strip():
        ledger_path = getattr(getattr(ledger, "path", None), "parent", None)
        keep_dir = ((ledger_path.parent / "best") if ledger_path is not None
                    else pathlib.Path(worktree).parent / (".pulsing-best-" + uuid.uuid4().hex[:8]))
        arch_k = int(cfg.get("archive_k") or 0)                 # v0.1.8
        arch_raw = cfg.get("archive_skip_suffixes")
        if arch_raw is None:
            arch_raw = _FOCUS_SKIP_DEFAULT
        arch_skip = {x.strip().lower() for x in str(arch_raw).split(",") if x.strip()}
        ratchet = _Ratchet(worktree, _unit_files(task_dir), keep_dir,
                           archive_k=arch_k, archive_skip=arch_skip,
                           archive_include_programs=bool(cfg.get("archive_include_programs")))
        score = _score_runner(acceptance_runner, task_dir, worktree, cfg)
        if isinstance(shared, dict):
            shared["_ratchet"], shared["_score"] = ratchet, score
        if cfg.get("diversity_restart"):                    # v0.1.20 seed snapshot
            for _unit, _files in (ratchet.unit_files or {}).items():
                for _rel in _files:
                    _p0 = pathlib.Path(task_dir) / "repo" / _rel
                    try:
                        if _p0.is_file():
                            div_seeds[_rel] = _p0.read_bytes()
                        else:
                            _p1 = pathlib.Path(worktree) / _rel
                            if _p1.is_file():
                                div_seeds[_rel] = _p1.read_bytes()
                    except Exception:
                        pass
    if improve and (cfg.get("deliver_command") or "").strip():
        # the director delivers after every kept pass: the board needs no `integrate` item
        deliver = (cfg.get("deliver_command") or "").strip()
        integrate_brief = None
    if isinstance(shared, dict):
        shared["_deliver"] = deliver

    def note_rows(rows, t=None):
        """Log ratchet rows: ledger, rolled_back, and the no-gain list (v0.1.5/v0.1.6)."""
        stalls = shared.setdefault("no_gain", []) if isinstance(shared, dict) else None
        for row in rows:
            ledger.op("ratchet", **row)
            if row["action"] in ("baseline", "keep", "live_baseline", "live_keep") \
                    and row.get("score") is not None:      # v0.1.9 per-unit change time
                u = str(row.get("unit") or "")
                prev = unit_last_score.get(u)
                if prev is None or row["score"] > prev:
                    unit_last_score[u] = row["score"]
                    unit_changed_at[u] = t if t is not None else time.monotonic()
            if row["action"].startswith("rollback"):
                scored = "%g" % row["score"] if row["score"] is not None else "an unscored pass"
                rolled_back.append("%s pass %s scored %s, below its best %g" % (
                    row["unit"], row["attempt"], scored, row["best"]))
                log("board gate: %s put back: pass %s scored %s, the kept copy has %g" % (
                    row["unit"], row["attempt"], scored, row["best"]))
            elif row["action"] in ("baseline", "keep"):
                log("ratchet: %s pass %s scored %s (kept)" % (
                    row["unit"], row["attempt"], row["score"]))
            elif row["action"] in ("live_baseline", "live_keep"):
                log("ratchet: %s pass %s scored %s (kept, live)" % (
                    row["unit"], row["attempt"], row["score"]))
            if stalls is not None and (row["action"].startswith("rollback")
                                       or (row["action"] == "same" and not row.get("raised"))):
                sc = ("%g" % row["score"]) if row["score"] is not None else "unscored"
                stalls.append("%s pass %s scored %s" % (row["unit"], row["attempt"], sc))
        if stalls is not None and len(stalls) > 8:
            del stalls[:-8]

    def drain_teamspace():
        """v0.1.10: deliver worker messages as nudge wakes and log pull events."""
        if not cfg.get("teamspace"):
            return
        wakeq = shared.setdefault("wake", {}) if isinstance(shared, dict) else None
        mdir = pathlib.Path(worktree) / ".pulsing" / "msgs"
        if mdir.is_dir():
            for path in sorted(mdir.glob("*.jsonl")):
                to = path.stem
                try:
                    lines = path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                n0 = msg_offsets.get(str(path), 0)
                if len(lines) <= n0:
                    continue
                for line in lines[n0:n0 + 20]:
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    frm = str(rec.get("from") or "?")
                    text = str(rec.get("text") or "")[:300]
                    if wakeq is not None:
                        wakeq.setdefault(to, []).append("message from %s: %s" % (frm, text))
                    ledger.op("gate", unit="board", action="dm", sender=frm, to=to, text=text[:120])
                    log("teamspace: message %s -> %s: %s" % (frm, to, text[:80]))
                msg_offsets[str(path)] = min(len(lines), n0 + 20)
        ep = pathlib.Path(worktree) / ".pulsing" / "events.jsonl"
        if ep.is_file():
            try:
                lines = ep.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            n0 = evt_state.get("n", 0)
            for line in lines[n0:n0 + 50]:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                ledger.op("worker_event", **{k: rec.get(k) for k in
                                             ("kind", "as", "unit", "score", "files") if k in rec})
            evt_state["n"] = min(len(lines), n0 + 50)
        if cfg.get("mailbox_dm_watch"):                       # v0.1.11 native mailbox DMs
            evpath = (pathlib.Path(worktree).parent / "mail" / "director"
                      / "mail-events.jsonl")
            msgs, n1 = _teamspace.read_mail_events(evpath, mail_evt_state.get("n", 0), limit=100)
            for m in msgs:
                to = str(m.get("recipient") or "")
                if not to:
                    continue
                subj = str(m.get("subject") or "")
                body = str(m.get("body") or "")
                text = (("[%s] " % subj if subj else "") + body).strip()[:300]
                if wakeq is not None:
                    wakeq.setdefault(to, []).append("message from %s: %s" % (m.get("sender"), text))
                ledger.op("gate", unit="board", action="dm", channel="mailbox",
                          sender=m.get("sender"), to=to, text=text[:120])
                log("mailbox: dm %s -> %s: %s" % (m.get("sender"), to, text[:80]))
            mail_evt_state["n"] = n1

    async def run_deliver():
        """The task's delivery step on the tree, and a line in the ledger for it."""
        nonlocal delivers
        try:
            out = await acceptance_runner(
                task_dir, worktree, cfg, timeout=float(cfg.get("improve_score_timeout_secs") or 120),
                command=deliver)
        except Exception as exc:
            ledger.op("deliver", error=str(exc)[:200])
            log("deliver: the step could not run: %r" % (exc,))
            return
        delivers += 1
        tail = str((out or {}).get("output_tail") or "").strip().splitlines()[-1:]
        ledger.op("deliver", exit_code=(out or {}).get("exit_code"),
                  tail=str((out or {}).get("output_tail") or "")[-300:])
        log("deliver: exit %s%s" % ((out or {}).get("exit_code"), ": " + tail[0] if tail else ""))
    print("watchdog: start (reserve %.0fs, gate=%s keep=%s late_integrate=%s stub_gate=%s stall=%.0fs, "
          "stop_when_done=%s)" % (
        reserve, gate, keep, late, stub_gate, stall, stop_when_done), flush=True)
    while True:
        now = time.monotonic()
        if now >= hard_end:
            print("watchdog: hard end", flush=True)
            return
        ticks += 1
        if ticks % 12 == 1:
            print("watchdog tick t=%.0f" % (now - t0), flush=True)
        try:
            async with board_lock:
                snapshot = await _bounded(board.tasks())
            if snapshot is None:
                await asyncio.sleep(5.0)
                continue
            items = snapshot.get("items") or []
            states = {str(i.get("task")): i.get("state") for i in items}
            units_open = any(
                state in ("open", "claimed")
                for name, state in states.items()
                if name.startswith("unit:")
            )
            in_time = now < hard_end - 150.0
            # v0.1.10: track claims for the publish nudge; drain messages/pull events
            claimed_now = {}
            for item in items:
                if item.get("state") == "claimed" and item.get("owner"):
                    key = (str(item.get("task") or ""), item.get("attempt"))
                    claimed_now[key] = item
                    claim_since.setdefault(key, now)
            if cfg.get("mailbox_task_router"):               # v0.1.26 task wall proposals
                try:
                    _evp2 = pathlib.Path(worktree).parent / "mail" / "director" / "mail-events.jsonl"
                    _tmsgs, _tn1 = _teamspace.read_router_events(_evp2, router_evt_state.get("n", 0), limit=20)
                except Exception:
                    _tmsgs, _tn1 = [], router_evt_state.get("n", 0)
                _tproposals = []
                for _tm in _tmsgs:
                    _tproposals.append((_tm.get("sender"), _tm.get("message_id") or uuid.uuid4().hex,
                                        _pr_parse_body(str(_tm.get("body") or ""))))
                try:
                    _tq = pathlib.Path(worktree) / ".pulsing" / "task-proposals"
                    if _tq.is_dir():
                        for _tp in sorted(_tq.glob("*.json")):
                            if str(_tp) in task_props_done:
                                continue
                            task_props_done.add(str(_tp))
                            try:
                                _man = json.loads(_tp.read_text(encoding="utf-8"))
                                _tproposals.append((str(_man.get("owner") or ""),
                                                    str(_man.get("proposal_id") or _tp.stem),
                                                    {"kind": _man.get("kind"), "name": _man.get("name"),
                                                     "brief": _man.get("brief"),
                                                     "test_command": _man.get("test_command")}))
                                try:
                                    _tp.rename(_tp.with_suffix(".ingested"))
                                except Exception:
                                    pass
                            except Exception:
                                pass
                except Exception:
                    pass
                for _own2, _pid2, _tb in _tproposals:
                    if not isinstance(_tb, dict):
                        continue
                    _kind2 = str(_tb.get("kind") or "").lower()
                    if _kind2 not in ("research", "tool", "fix"):
                        continue
                    _name2 = str(_tb.get("name") or "").strip()[:48]
                    if not _name2:
                        continue
                    _tname2 = _kind2 + ":" + _name2
                    _key2 = _tname2 + "|" + str(_pid2)
                    if _key2 in task_props_done:
                        continue
                    task_props_done.add(_key2)
                    _brief2 = str(_tb.get("brief") or "")[:900]
                    if _tb.get("test_command"):
                        _brief2 += (" Test command: " + str(_tb.get("test_command"))[:200])
                    if await board_gate("open", _tname2, _brief2) is not None:
                        if _own2 and isinstance(shared, dict):
                            shared.setdefault("wake", {}).setdefault(_own2, []).append(
                                "TASK WALL: %s proposed by you is now open on the board; claim it with board_claim."
                                % _tname2)
                        ledger.op("gate", unit="board", action="router_task", task=_tname2,
                                  owner=_own2, proposal_id=_pid2)
                        log("task router: opened %s for %s" % (_tname2, _own2))
                router_evt_state["n"] = _tn1
            if cfg.get("mailbox_pr_ci"):                     # v0.1.18 mailbox PR/CI
                try:
                    _evp = pathlib.Path(worktree).parent / "mail" / "director" / "mail-events.jsonl"
                    _msgs, _n1 = _teamspace.read_pr_events(_evp, pr_evt_state.get("n", 0), limit=20)
                    for _m in _msgs:
                        _res = await _pr_handle_proposal(worktree, cfg, mail, shared, ledger, log, _m)
                        if cfg.get("auto_tasks") and _res and _res[0] == "rejected":
                            _tname = "fix:" + str(_m.get("message_id") or uuid.uuid4().hex)[:12]
                            if _tname not in auto_tasks_opened:
                                auto_tasks_opened.add(_tname)
                                await board_gate("open", _tname,
                                                 ("CI rejected PR %s from %s: %s. Fix the candidate in your branch and resubmit via pulsing_pr.py."
                                                  % (_m.get("message_id"), _m.get("sender"), str(_res[1])[:260]))[:900])
                                _own = str(_m.get("sender") or "")
                                if _own and isinstance(shared, dict):
                                    shared.setdefault("wake", {}).setdefault(_own, []).append(
                                        "AUTO TASK %s opened for your rejected PR; claim it, fix the candidate and resubmit." % _tname)
                                ledger.op("gate", unit="board", action="auto_task", task=_tname,
                                          kind="fix", owner=_own)
                                log("auto task: opened %s for rejected PR of %s" % (_tname, _own))
                    pr_evt_state["n"] = _n1
                except Exception as _exc:
                    log("PR CI: tick failed: %r" % (_exc,))
                try:                                     # v0.1.19 CLI file fallback
                    _qdir = pathlib.Path(worktree) / ".pulsing" / "proposals"
                    if _qdir.is_dir():
                        for _qp in sorted(_qdir.glob("*.json")):
                            _key = str(_qp)
                            if _key in pr_files_done:
                                continue
                            pr_files_done.add(_key)
                            try:
                                _man = json.loads(_qp.read_text(encoding="utf-8"))
                                _msg = {"sender": str(_man.get("owner") or ""),
                                        "thread_id": str(_man.get("thread_id") or ""),
                                        "message_id": str(_man.get("proposal_id") or _qp.stem),
                                        "body": json.dumps(_man.get("body") or {})}
                                _res = await _pr_handle_proposal(worktree, cfg, mail, shared, ledger, log, _msg)
                                if cfg.get("auto_tasks") and _res and _res[0] == "rejected":
                                    _tname = "fix:" + str(_man.get("proposal_id") or _qp.stem)[:12]
                                    if _tname not in auto_tasks_opened:
                                        auto_tasks_opened.add(_tname)
                                        await board_gate("open", _tname,
                                                         ("CI rejected PR %s from %s: %s. Fix the candidate in your branch and resubmit via pulsing_pr.py."
                                                          % (_man.get("proposal_id"), _man.get("owner"), str(_res[1])[:260]))[:900])
                                        _own = str(_man.get("owner") or "")
                                        if _own and isinstance(shared, dict):
                                            shared.setdefault("wake", {}).setdefault(_own, []).append(
                                                "AUTO TASK %s opened for your rejected PR; claim it, fix the candidate and resubmit." % _tname)
                                        ledger.op("gate", unit="board", action="auto_task", task=_tname,
                                                  kind="fix", owner=_own)
                                        log("auto task: opened %s for rejected PR of %s" % (_tname, _own))
                                try:
                                    _qp.rename(_qp.with_suffix(".ingested"))
                                except Exception:
                                    pass
                            except Exception as _exc2:
                                log("PR CI: proposal file failed: %r" % (_exc2,))
                except Exception as _exc:
                    log("PR CI: file fallback failed: %r" % (_exc,))
            if cfg.get("tool_ci_merge"):                     # v0.1.17 CI merge for tool:<name>
                for _item in items:
                    _name = str(_item.get("task") or "")
                    if not _name.startswith("tool:") or _item.get("state") != "completed":
                        continue
                    _key = (_name, _item.get("attempt"))
                    if _key in tool_ci_done:
                        continue
                    tool_ci_done.add(_key)
                    _ok, _msg, _dest = _ci_tool_from_item(worktree, _item, cfg)
                    if _ok:
                        if await board_gate("note", "NOTICE", ("TOOL MERGED (CI ok): %s by %s -> %s -- import/read it from the tools shelf"
                                                               % (_name, _item.get("owner"), _dest))[:300]) is not None:
                            ledger.op("gate", unit="board", action="tool_merge", tool=_name,
                                      owner=_item.get("owner"), dest=_dest)
                            log("tool CI: merged %s -> %s" % (_name, _dest))
                    else:
                        if await board_gate("reopen", _name, reason=("tool CI failed: " + _msg)[:400]) is not None:
                            ledger.op("gate", unit="board", action="tool_reject", tool=_name,
                                      owner=_item.get("owner"), reason=_msg[:200])
                            log("tool CI: rejected %s: %s" % (_name, _msg))
            if isinstance(shared, dict):                     # v0.1.13 role -> current unit
                _ru = shared.setdefault("role_unit", {})
                for _item in items:
                    if _item.get("state") == "claimed" and _item.get("owner"):
                        _ru[str(_item["owner"])] = str(_item.get("task") or "")
            for key in list(claim_since):
                if key not in claimed_now:
                    claim_since.pop(key, None)
            try:
                drain_teamspace()
            except Exception as exc:
                log("teamspace: drain failed: %r" % (exc,))

            # integrate: opened once every unit is completed or failed (`late_integrate`)
            if late and integrate_brief and not integrated and "integrate" not in states \
                    and not units_open and in_time:
                if await board_gate("open", "integrate", _brief(integrate_brief)) is not None:
                    integrated = True
                    ledger.op("gate", unit="integrate", action="open")
                    log("board gate: integrate opened (every unit is completed or failed)")
            # an integrate finished while a unit was still open was not an integration: the
            # tree was not whole yet. When the units settle it is opened once more.
            # (Not under `keep_improving`: there the units never settle, and integrate runs on
            # a timer or not at all.)
            if "integrate" in states and states["integrate"] == "completed":
                if units_open:
                    early = True
                elif early and not redone and in_time and not improve:
                    redone = True
                    if await board_gate("reopen", "integrate", reason=(
                            "finished before the last unit settled; run the check again on the "
                            "integrated tree and fix cross-unit failures")) is not None:
                        ledger.op("gate", unit="integrate", action="reopen_early")
                        log("board gate: integrate reopened (it was finished before the units settled)")
            # `improve_score_command`: score the passes ended since the last tick, before
            # anything puts a unit back on the list (the copy is taken from files nobody holds)
            if ratchet is not None:
                attempt_of = {str(i.get("task")): i.get("attempt") for i in items}
                rows = await ratchet.look(items, score)
                if live_secs > 0 and now >= next_live and in_time:
                    next_live = now + live_secs
                    rows = rows + await ratchet.look_live(score, attempt_of)
                note_rows(rows, now)
                if ratchet.best:
                    top_unit, top_score = max(ratchet.best.items(), key=lambda kv: (kv[1], kv[0]))
                    if last_top is None or top_score > last_top:
                        last_top, best_changed_at = top_score, now
                    if cfg.get("teamspace") and (main_score is None or top_score > main_score):
                        try:                                       # v0.1.10 shared main (merge gate)
                            _teamspace.update_main(worktree, top_unit, top_score,
                                                   ratchet.unit_files, ratchet.keep_dir,
                                                   tools_dir=cfg.get("shared_tools_dir") or ".pulsing/tools")
                            main_score = top_score
                            if isinstance(shared, dict):
                                shared["main"] = {"score": top_score, "unit": top_unit,
                                                  "at": round(time.time(), 1)}
                            ledger.op("gate", unit="board", action="main_update",
                                      score=top_score, source=top_unit)
                            log("teamspace: main updated: %g from %s" % (top_score, top_unit))
                        except Exception as exc:
                            log("teamspace: main update failed: %r" % (exc,))
                    min_gain = float(cfg.get("broadcast_min_gain") or 0)
                    fresh = notified_top is None or top_score >= notified_top + min_gain
                    if (notified_top != top_score and fresh and cfg.get("team_broadcast", True)
                            and (islands <= 1 or focused)):        # v0.1.13 no global leak pre-focus
                        files = ", ".join(ratchet.unit_files.get(top_unit, []) or [])
                        txt = ("TEAM BEST %g: %s (%s). If your unit is well below it, you may "
                               "copy it and continue; if you are close, keep your own "
                               "construction and try combining distinct results -- do not make "
                               "every lane the same." % (top_score, top_unit, files))
                        if len(txt) > 300:
                            txt = txt[:297] + "..."
                        if await board_gate("note", "NOTICE", txt) is not None:
                            notified_top = top_score
                            ledger.op("gate", unit="board", action="best_note",
                                      score=top_score, best_unit=top_unit)
                            log("board gate: TEAM BEST %g broadcast (%s)" % (top_score, top_unit))
                    # v0.1.7: when the best stops moving, say so plainly on the board
                    psecs = float(cfg.get("plateau_notice_secs") or 0)
                    if (psecs > 0 and in_time and (now - t0) >= float(cfg.get("plateau_min_secs") or 0)
                            and (now - best_changed_at) >= psecs
                            and (last_plateau_note is None or (now - last_plateau_note) >= psecs)
                            and (islands <= 1 or focused)):        # v0.1.13
                        mins = int((now - best_changed_at) / 60.0)
                        ptail = ("PLATEAU: team best %g has not moved for %d min. Local +2 "
                                 "polishing of the same result is likely exhausted: try a "
                                 "different construction family, or a restart from a different "
                                 "seed, instead of more patches of the same result." % (top_score, mins))
                        if await board_gate("note", "NOTICE", ptail[:300]) is not None:
                            last_plateau_note = now
                            ledger.op("gate", unit="board", action="plateau_notice",
                                      score=top_score, stagnant=mins)
                            log("board gate: PLATEAU %g stagnant %d min -> NOTICE" % (top_score, mins))
                    # v0.1.9: nudge the owner of a claimed unit that stopped improving and lags
                    nudge_stale = float(cfg.get("nudge_stagnant_secs") or 0)
                    nudge_gap = float(cfg.get("nudge_gap") or 0)
                    nudge_min = float(cfg.get("nudge_min_secs") or 0)
                    if (nudge_stale > 0 and (now - t0) >= nudge_min and isinstance(shared, dict)
                            and (islands <= 1 or focused)):        # v0.1.13
                        wakeq = shared.setdefault("wake", {})
                        for item in items:
                            name = str(item.get("task") or "")
                            if not name.startswith("unit:") or item.get("state") != "claimed":
                                continue
                            owner = str(item.get("owner") or "")
                            if not owner:
                                continue
                            best_u = ratchet.best.get(name)
                            gap = (top_score - best_u) if best_u is not None else top_score
                            if gap <= nudge_gap:
                                continue
                            since = unit_changed_at.get(name, t0)
                            if now - since < nudge_stale:
                                continue
                            if now - last_nudge.get(name, 0.0) < nudge_stale:
                                continue
                            last_nudge[name] = now
                            reason = ("your unit %s has not improved for %d min and is %g behind "
                                      "the team best %g (%s). If local polishing is stuck, copy "
                                      "the team best into your unit or start from an archived "
                                      "shape, or try a different construction family / a restart "
                                      "with a different seed"
                                      % (name, int((now - since) / 60.0), gap, top_score, top_unit))
                            wakeq.setdefault(owner, []).append(reason)
                            ledger.op("gate", unit=name, action="nudge", role=owner,
                                      stale=int(now - since), gap=gap)
                            log("board gate: nudge %s (%s): %d min without gain, %g behind %g"
                                % (name, owner, int((now - since) / 60.0), gap, top_score))
                    # v0.1.10: plateau nudge to EVERY claimed lane (not only gap laggards)
                    pnsecs = float(cfg.get("plateau_nudge_secs") or 0)
                    if (pnsecs > 0 and in_time and (now - t0) >= float(cfg.get("plateau_min_secs") or 0)
                            and (now - best_changed_at) >= pnsecs
                            and (last_plateau_nudge is None or (now - last_plateau_nudge) >= pnsecs)
                            and isinstance(shared, dict)
                            and (islands <= 1 or focused)):        # v0.1.13
                        wakeq = shared.setdefault("wake", {})
                        mins = int((now - best_changed_at) / 60.0)
                        reason = ("PLATEAU: team best %g has not moved for %d min. Local +2 "
                                  "polishing of one result is likely exhausted: try a different "
                                  "construction family, restart from a different seed, or pull "
                                  "a distinct archived shape and combine it with yours"
                                  % (top_score, mins))
                        owners = [str(item["owner"]) for item in items
                                  if item.get("state") == "claimed" and item.get("owner")]
                        limit_roles = int(cfg.get("plateau_nudge_roles") or 0)   # v0.1.11b
                        if limit_roles > 0 and owners:
                            i0 = plateau_rot.get("i", 0) % len(owners)
                            chosen = [owners[(i0 + j) % len(owners)]
                                      for j in range(min(limit_roles, len(owners)))]
                            plateau_rot["i"] = (i0 + limit_roles) % len(owners)
                        else:
                            chosen = owners
                        for owner in chosen:
                            wakeq.setdefault(owner, []).append(reason)
                        sent = len(chosen)
                        last_plateau_nudge = now
                        ledger.op("gate", unit="board", action="plateau_nudge",
                                  score=top_score, stagnant=mins, roles=sent)
                        log("board gate: PLATEAU nudge %g stagnant %d min -> %d worker(s)"
                            % (top_score, mins, sent))
                    # v0.1.10: publish nudge -- holding a claimed unit too long without finishing
                    pub_secs = float(cfg.get("publish_nudge_secs") or 0)
                    if pub_secs > 0 and in_time and isinstance(shared, dict):
                        wakeq = shared.setdefault("wake", {})
                        for key, item in claimed_now.items():
                            unit_name, owner = key[0], str(item.get("owner") or "")
                            if not owner or not unit_name.startswith("unit:"):
                                continue
                            held_for = now - claim_since.get(key, now)
                            if held_for < pub_secs:
                                continue
                            if now - last_publish_nudge.get(unit_name, 0.0) < pub_secs:
                                continue
                            last_publish_nudge[unit_name] = now
                            reason = ("you have held %s for %d min. Write your best result to its "
                                      "files now, finish the pass with board_finish, and let the "
                                      "director hand you the next letter/pass"
                                      % (unit_name, int(held_for / 60.0)))
                            wakeq.setdefault(owner, []).append(reason)
                            ledger.op("gate", unit=unit_name, action="publish_nudge", role=owner,
                                      held=int(held_for))
                            log("board gate: publish nudge %s (%s) held %d min"
                                % (unit_name, owner, int(held_for / 60.0)))
                # v0.1.6 focus switch (explore -> exploit): once, copy the kept result files of
                # the best unit into the other units (never their programs). 16 private
                # notebooks -> one shared recipe book; each program still does the searching.
                if ratchet.best and not focused and in_time:
                    frac = float(cfg.get("focus_after_frac") or 0)
                    at = float(cfg.get("focus_after_secs") or 0)
                    plateau = float(cfg.get("focus_plateau_secs") or 0)
                    earliest = float(cfg.get("focus_min_secs") or 0)
                    elapsed = now - t0
                    due = ((frac > 0 and elapsed >= frac * float(cfg["writer_timeout_secs"]))
                           or (at > 0 and elapsed >= at)
                           or (plateau > 0 and elapsed >= earliest
                               and now - best_changed_at >= plateau))
                    if due and (phase_end - now) >= float(cfg.get("focus_min_left_secs") or 0):
                        focused = True
                        top_unit, top_score, flooded, copied = _focus_flood(
                            ratchet, worktree, cfg,
                            extra_explorers=(set(shared.get("forced_explorers") or [])
                                             if isinstance(shared, dict) else None))
                        ledger.op("gate", unit="board", action="focus_flood", source=top_unit,
                                  score=top_score, units=flooded, copied=copied,
                                  margin=float(cfg.get("focus_keep_margin") or 0),
                                  explorers=sorted(_explorer_set(cfg)))
                        log("board gate: focus -> the team best %g from %s copied into %d unit(s)"
                            % (top_score, top_unit, len(flooded)))
                        if isinstance(shared, dict):
                            shared["focus"] = {"at": round(now - t0, 1), "source": top_unit,
                                               "score": top_score, "units": flooded}
                        if flooded:
                            front = ("FOCUS: lagging lanes now start from TEAM BEST %g (%s); "
                                     "near-best and explorer lanes kept their own results. "
                                     "Continue from where you are and beat it."
                                     % (top_score, top_unit))
                            await board_gate("note", "NOTICE", front[:300])
                            live_rows = await ratchet.look_live(score, attempt_of)
                            note_rows(live_rows, now)
                            rows = rows + live_rows
                if (cfg.get("program_broadcast") and ratchet is not None and ratchet.best
                        and isinstance(shared, dict) and in_time):
                    _pmin = float(cfg.get("program_broadcast_min_secs") or 600.0)
                    _pgap = float(cfg.get("program_broadcast_gap_secs") or 240.0)
                    _pgain = float(cfg.get("program_broadcast_min_gain") or 1.0)
                    _top_u, _top_s = max(ratchet.best.items(), key=lambda kv: (kv[1], kv[0]))
                    if ((now - t0) >= _pmin and (phase_end - now) >= 1800.0
                            and float(_top_s) >= float(prog_bcast_score) + _pgain
                            and (prog_bcast_at is None or (now - prog_bcast_at) >= _pgap)):
                        _targets = _program_broadcast(ratchet, worktree, items, cfg, shared, _top_u, _top_s)
                        if _targets:
                            prog_bcast_score = float(_top_s)
                            prog_bcast_at = now
                            shared["program_broadcast"] = {"at": round(now - t0, 1),
                                                           "source": _top_u, "score": _top_s,
                                                           "targets": list(_targets)}
                            ledger.op("gate", unit="board", action="program_broadcast",
                                      source=_top_u, score=_top_s, targets=_targets)
                            log("program broadcast: %s %g -> %s"
                                % (_top_u, _top_s, ", ".join(_targets)))
                            live_rows = await ratchet.look_live(score, attempt_of)
                            note_rows(live_rows, now)
                            rows = rows + live_rows
                if cfg.get("diversity_restart") and ratchet is not None and isinstance(shared, dict):
                    _dmin = float(cfg.get("diversity_min_secs") or 1200)
                    _dgap = float(cfg.get("diversity_gap_secs") or 1500)
                    _dmax = int(cfg.get("diversity_max_waves") or 0)
                    if ((now - t0) >= _dmin and div_waves < _dmax
                            and (div_last is None or (now - div_last) >= _dgap)
                            and (phase_end - now) >= 1800.0):
                        _skip = {x.strip().lower() for x in
                                 str(cfg.get("focus_skip_suffixes") if cfg.get("focus_skip_suffixes") is not None
                                     else _FOCUS_SKIP_DEFAULT).split(",") if x.strip()}
                        _sigs = {}
                        _band_frac = float(cfg.get("diversity_score_band_frac") or 0)
                        if _band_frac > 0 and ratchet.best:
                            _top_sc = max(ratchet.best.values())
                            _band = max(1.0, float(_top_sc) * _band_frac)
                            for _u, _sc in ratchet.best.items():
                                _sigs.setdefault(int(float(_sc) / _band), []).append(_u)
                        else:
                            for _u in ratchet.unit_files:
                                _sg = _div_result_sig(worktree, _u, ratchet.unit_files, _skip)
                                if _sg:
                                    _sigs.setdefault(_sg, []).append(_u)
                        if _sigs:
                            _cluster = max(_sigs.values(), key=len)
                            if len(_cluster) >= int(cfg.get("diversity_min_dup") or 6):
                                _top = (max(ratchet.best.items(), key=lambda kv: (kv[1], kv[0]))[0]
                                        if ratchet.best else None)
                                _static = _explorer_set(cfg)
                                _forced = set(shared.get("forced_explorers") or [])
                                _owner = {str(it.get("task")): str(it.get("owner") or "")
                                          for it in items if it.get("state") == "claimed"}
                                _cand = sorted(u for u in _cluster
                                               if u != _top and u not in _static and _owner.get(u))
                                if _cand:
                                    _chosen = []
                                    _i0 = div_rot.get("i", 0) % len(_cand)
                                    for _j in range(len(_cand)):
                                        _u = _cand[(_i0 + _j) % len(_cand)]
                                        _chosen.append((_u, _owner[_u]))
                                        if len(_chosen) >= int(cfg.get("diversity_restart_count") or 4):
                                            break
                                    _arch_choices = []
                                    if cfg.get("diversity_use_archive"):
                                        try:
                                            _tbest = float(ratchet.best.get(_top, 0) or 0)
                                            _arch_choices = [
                                                (k, v) for k, v in sorted(
                                                    ratchet.archive.items(),
                                                    key=lambda kv: -float(kv[1].get("score") or 0))
                                                if float(v.get("score") or 0) < _tbest
                                            ]
                                        except Exception:
                                            _arch_choices = []
                                    _reset = []
                                    for _u, _own in _chosen:
                                        try:
                                            ratchet._archive(_u, ratchet.best.get(_u, 0))
                                        except Exception:
                                            pass
                                        _arch_pick = None
                                        if _arch_choices:
                                            _arch_pick = _arch_choices[(int(div_rot.get("i", 0)) + len(_reset)) % len(_arch_choices)]
                                        _arch_digest = _arch_pick[0] if _arch_pick else None
                                        _arch_files = list((_arch_pick[1].get("files") or [])) if _arch_pick else []
                                        for _rel in ratchet.unit_files.get(_u, []):
                                            _ext = os.path.splitext(_rel)[1].lower()
                                            _p = pathlib.Path(worktree) / _rel
                                            if _ext in _skip:
                                                if _p.is_file():
                                                    _br = pathlib.Path(worktree) / ".pulsing" / "branches" / _own
                                                    _br.mkdir(parents=True, exist_ok=True)
                                                    try:
                                                        shutil.copy2(_p, _br / ("restart_%d_%s" % (int(now - t0), _p.name)))
                                                    except Exception:
                                                        pass
                                                _acand = [f for f in _arch_files
                                                          if os.path.splitext(f)[1].lower() == _ext
                                                          and (pathlib.Path(worktree) / ".pulsing" / "archive" / str(_arch_digest) / f).is_file()] if _arch_digest else []
                                                if _acand:
                                                    _p.parent.mkdir(parents=True, exist_ok=True)
                                                    shutil.copy2(pathlib.Path(worktree) / ".pulsing" / "archive" / str(_arch_digest) / _acand[0], _p)
                                                elif _rel in div_seeds:
                                                    _p.parent.mkdir(parents=True, exist_ok=True)
                                                    _p.write_bytes(div_seeds[_rel])
                                                elif _p.is_file():
                                                    try:
                                                        _p.unlink()
                                                    except Exception:
                                                        pass
                                            else:
                                                _acand = [f for f in _arch_files
                                                          if os.path.splitext(f)[1].lower() == _ext
                                                          and (pathlib.Path(worktree) / ".pulsing" / "archive" / str(_arch_digest) / f).is_file()] if _arch_digest else []
                                                if _acand:
                                                    _p.parent.mkdir(parents=True, exist_ok=True)
                                                    shutil.copy2(pathlib.Path(worktree) / ".pulsing" / "archive" / str(_arch_digest) / _acand[0], _p)
                                                elif _rel in div_seeds:
                                                    _p.parent.mkdir(parents=True, exist_ok=True)
                                                    _p.write_bytes(div_seeds[_rel])
                                        ratchet.best.pop(_u, None)
                                        ratchet.best_attempt.pop(_u, None)
                                        ratchet.live.pop(_u, None)
                                        try:
                                            shutil.rmtree(pathlib.Path(ratchet.keep_dir) / _u, ignore_errors=True)
                                        except Exception:
                                            pass
                                        _forced.add(_u)
                                        _how = ("restarted from a distinct archived shape %s (score %s), not seed=1"
                                                % (_arch_digest, (_arch_pick[1].get("score") if _arch_pick else "?"))
                                                if _arch_pick else "reset to the seed")
                                        shared.setdefault("wake", {}).setdefault(_own, []).append(
                                            "DIVERSITY RESTART: unit %s was one of %d lanes with the same result. "
                                            "Your result file was %s and your old program archived under "
                                            ".pulsing/branches/%s/ (restart_*). Continue from this distinct base and "
                                            "open a NEW construction family / decomposition; do not simply copy the team best."
                                            % (_u, len(_cluster), _how, _own))
                                        _reset.append(_u)
                                    if _reset:
                                        if cfg.get("auto_tasks"):
                                            for _u2, _o2 in _chosen:
                                                if _u2 not in _reset:
                                                    continue
                                                _tname = "research:%s-alt-%d" % (_u2.split(":", 1)[-1], div_waves + 1)
                                                if _tname in auto_tasks_opened:
                                                    continue
                                                auto_tasks_opened.add(_tname)
                                                await board_gate("open", _tname,
                                                                 ("Explore a NEW construction family/direction for %s from scratch in .pulsing/branches/%s/ (do not copy team best). Publish any reusable tool via tool:<name> PR or write a FACT/PATCH note; finish with evidence."
                                                                  % (_u2, _o2))[:900])
                                                shared.setdefault("wake", {}).setdefault(_o2, []).append(
                                                    "AUTO TASK %s opened: claim it and explore a new construction family." % _tname)
                                                ledger.op("gate", unit="board", action="auto_task", task=_tname,
                                                          kind="research", owner=_o2)
                                                log("auto task: opened %s for reset unit %s" % (_tname, _u2))
                                        shared["forced_explorers"] = sorted(_forced)
                                        shared["explorers"] = sorted(set(shared.get("explorers") or []) | _forced)
                                        div_waves += 1
                                        div_last = now
                                        div_rot["i"] = (_i0 + len(_reset)) % max(1, len(_cand))
                                        await board_gate("note", "NOTICE",
                                                         ("DIVERSITY RESTART (%d lanes had the same result): %s were reset to the seed as forced explorers; they must open a NEW construction family."
                                                          % (len(_cluster), ", ".join(_reset)))[:300])
                                        ledger.op("gate", unit="board", action="diversity_restart",
                                                  units=_reset, cluster=len(_cluster), wave=div_waves)
                                        log("diversity: restart wave %d, %d/%d duplicate lanes reset: %s"
                                            % (div_waves, len(_reset), len(_cluster), ", ".join(_reset)))
                if deliver and any(row["action"] in ("baseline", "keep", "live_baseline", "live_keep")
                                   for row in rows):
                    # a pass raised a unit's best: the task's delivery step puts it where the
                    # answer is expected, now -- not when the slowest unit happens to land
                    await run_deliver()
                if cfg.get("auto_pr") and ratchet is not None:
                    await _auto_pr_tick(worktree, cfg, items, ratchet, rows, shared, ledger,
                                        log, auto_pr_state, now)
            # `keep_improving`: nobody waits for the slowest unit. While `improve_min_secs` (and
            # the reserve) is still ahead, a completed or failed unit goes back on the list as
            # soon as the board holds less than the team can hold: a worker that hands in a pass
            # finds its unit open again, or another one, and goes on. The pass just handed in was
            # scored above.
            if improve and in_time and any(name.startswith("unit:") for name in states):
                ahead = phase_end - now - improve_min
                free = writers - sum(1 for state in states.values() if state in ("open", "claimed"))
                if ahead >= 0 and free > 0:
                    done = sorted(
                        (item for item in items
                         if str(item.get("task") or "").startswith("unit:")
                         and item.get("state") in ("completed", "failed")),
                        key=lambda item: float(item.get("updated_at") or 0))
                    opened = []
                    for item in done:
                        name = str(item["task"])
                        if reopen_at.get(name, 0.0) + reopen_gap > now:
                            continue        # put back a moment ago and handed in again: not a hot loop
                        if len(opened) >= free:
                            break
                        if await board_gate("reopen", name, reason=(
                                "pass %d: this unit is complete and passes its gate. Make its "
                                "result strictly better than its best so far by the task's own "
                                "measure (read the TEAM BEST line and the board's NOTICE "
                                "entries; a pass at the same score is not a gain)"
                                % (int(item.get("attempt") or 0) + 1))[:400]) \
                                is not None:
                            opened.append(name)
                            reopen_at[name] = now
                    if opened:
                        rounds += 1
                        reopened.extend(opened)
                        ledger.op("gate", unit="board", action="improve_open", round=rounds,
                                  units=opened)
                        log("board gate: %d unit(s) put back for another pass (%d s ahead): %s" % (
                            len(opened), int(ahead), ", ".join(opened)))
                # without a delivery step of its own, `integrate` runs on a timer whatever the
                # state of the units: a fixed-length run never has a moment where every unit has
                # just landed
                if integrate_brief and now - t0 >= next_integrate:
                    if "integrate" not in states:
                        if await board_gate("open", "integrate", _brief(integrate_brief)) is not None:
                            integrated = True
                            next_integrate = now - t0 + integrate_every
                            ledger.op("gate", unit="integrate", action="open_pass")
                    elif states["integrate"] in ("completed", "failed"):
                        if await board_gate("reopen", "integrate", reason=(
                                "another pass: run the full check on the tree as it stands and "
                                "fix cross-unit failures")) is not None:
                            next_integrate = now - t0 + integrate_every
                            ledger.op("gate", unit="integrate", action="reopen_pass")
                    else:
                        next_integrate = now - t0 + integrate_every      # still being done
            # a claimed unit whose files were not edited once since the claim is put back on the
            # list (`stall_seconds`): its holder went to work on something else. A unit whose
            # files are not known (no split) is left alone.
            if stall and in_time:
                for item in items:
                    name = str(item.get("task") or "")
                    if not name.startswith("unit:") or item.get("state") != "claimed":
                        continue
                    files = unit_files.get(name)
                    key = (name, item.get("attempt"))
                    if key not in claims_seen:
                        claims_seen[key] = (now, time.time())
                        continue
                    if key in stall_released:
                        continue
                    if not files or now - claims_seen[key][0] < stall:
                        continue
                    edited = 0.0
                    for rel in files:
                        try:
                            edited = max(edited, os.path.getmtime(os.path.join(str(worktree), rel)))
                        except OSError:
                            pass
                    # when the claim began: the first tick that saw it, or (earlier) the start of
                    # its lease, which the board records
                    since = claims_seen[key][1]
                    try:
                        since = min(since, float(item.get("lease_until") or 0) - float(cfg.get("lease_seconds") or 0))
                    except (TypeError, ValueError):
                        pass
                    if edited >= since - 1.0:
                        continue
                    if await board_gate("force_release", name) is not None:
                        stall_released.add(key)
                        waited = int(now - claims_seen[key][0])
                        ledger.op("gate", unit=name, action="release_stalled", seconds=waited)
                        log("board gate: %s put back on the list: claimed %d s ago and its files "
                            "were not edited" % (name, waited))
            if stub_gate and in_time:
                for item in items:
                    name = str(item.get("task") or "")
                    if not name.startswith("unit:") or item.get("state") != "completed":
                        continue
                    key = (name, item.get("attempt"))
                    if key in stub_checked:
                        continue
                    stub_checked.add(key)
                    left = _stubs_left(worktree, unit_files.get(name) or [],
                                      task_dir if stub_targets else None)
                    if not left:
                        continue
                    said = "; ".join("%s: %s" % (rel, ", ".join(names)) for rel, names in left)
                    if await board_gate("reopen", name, reason=(
                            "stubs are still in the files of this unit (%s): implement every one "
                            "of them, check the file, then finish again" % said)[:400]) is not None:
                        ledger.op("gate", unit=name, action="reopen_stubs",
                                  files=[rel for rel, _ in left], stubs=sum(len(n) for _, n in left))
                        log("board gate: %s put back on the list, stubs left (%s)" % (name, said[:200]))
            if reserve > 0 and now >= phase_end and not closed:
                closed = True
                for item in items:
                    name = str(item.get("task") or "")
                    if not name.startswith("unit:") or item.get("state") not in ("open", "claimed"):
                        continue
                    await board_gate("force_release", name)
                    if await board_gate("close_failed", name, reason=(
                            "the writers' phase ended %d s before the budget; the unit was "
                            "closed as failed so integrate could run" % int(reserve))) is not None:
                        ledger.op("gate", unit=name, action="close_failed")
                        log("board gate: %s closed as failed so integrate can run" % name)
            if keep and in_time:
                if True:  # pjlab-178 v4: a second pass opens as soon as its own unit is completed
                    for area, files, ready in _review_areas(task_dir):
                        name = "review:" + area
                        if name in states:
                            continue
                        if units_open and states.get("unit:" + area) not in ("completed", "failed"):
                            # `fast_team` (patch_ph21.py): a second pass opens as soon as its unit is completed,
                            # while the other units are still being written (before: once every unit had
                            # settled -- x3g1: they began after nine minutes and the budget was over)
                            continue
                        brief = ready or (
                            "Audit one area against the task document while the integration runs. "
                            "Files: " + files + ". Re-read the task document on " + spec + ", run every "
                            "documented example for these files, and fix only the mismatches you "
                            "find; patch, do not rewrite working functions. Stay inside these "
                            "files. Finish with a test artifact (kind test, the command as both "
                            "ref and command, exit 0) and the tail of its output."
                        )
                        if cfg.get("evidence_gate"):
                            brief += (" board_finish is refused unless your evidence has one line for every "
                                      "definition of this unit: `name: the example you ran -> what it printed`.")
                        if cfg.get("evidence_arrow"):
                            brief += (" Each line counts only when it has `->` in it; a line that only "
                                      "names the definition is refused.")
                        if cfg.get("evidence_examples"):
                            brief += " " + EVIDENCE_EXAMPLES
                        if cfg.get("executable_evidence") and cfg.get("evidence_gate"):
                            brief += " " + EXECUTABLE_EVIDENCE      # patch_ph14.py
                        if cfg.get("evidence_depth") and cfg.get("executable_evidence") and cfg.get("evidence_gate"):
                            brief += " " + EVIDENCE_DEPTH      # patch_ph15.py
                        if cfg.get("lenient_artifacts") and cfg.get("evidence_gate"):
                            brief += " " + LENIENT_ARTIFACTS     # the board completes the artifacts (patch_ph17.py)
                        if fast:
                            # `fast_team` (patch_ph18.py): the second pass is handed in with one call as well
                            brief = _fast_review_brief(task_dir, area, files)
                        if await board_gate("open", name, _brief(brief)) is not None:
                            ledger.op("gate", unit=name, action="open")
                            log("board gate: opened %s (units settled, budget left)" % name)
                        if fast:
                            continue        # `fast_team` (patch_ph18.py): every second pass at once
                        break
            if gate and visible:
                for item in items:
                    name = str(item.get("task") or "")
                    if not (
                        name == "integrate"
                        or name.startswith("unit:")
                        or name.startswith("review:")
                    ):
                        continue
                    if item.get("state") != "completed":
                        continue
                    key = (name, item.get("attempt"))
                    if key in checked:
                        continue
                    checked.add(key)
                    try:
                        # pjlab-178 v2: the visible check takes the item's unit name ({unit})
                        unit = name.split(":", 1)[1] if ":" in name else "all"
                        result = await acceptance_runner(
                            task_dir, worktree, cfg, timeout=180.0,
                            command=visible.replace("{unit}", unit),
                        )
                    except Exception as exc:  # a gate must never kill the round
                        log("board gate: the check for %s could not run: %r" % (name, exc))
                        continue
                    ok = bool(result) and result.get("exit_code") == 0 and not result.get("timed_out")
                    if not ok:
                        tail = str((result or {}).get("output_tail") or "")[-200:]
                        if await board_gate("reopen", name, reason=("visible check failed: " + tail)[:400]) is not None:
                            ledger.op("gate", unit=name, action="reopen", tail=tail)
                            log("board gate: %s reopened, the visible check failed" % name)
            if stop_when_done and not done.is_set():
                # after the gates of this tick. The snapshot is from the start of the tick, so a
                # gate that reopened something now is seen at the next tick: the event is never
                # set in the tick that first saw the board settled.
                busy = any(state in ("open", "claimed") for state in states.values())
                units = [state for name, state in states.items() if name.startswith("unit:")]
                reviews_left = [area for area, _, _ in review_areas if ("review:" + area) not in states]
                settled = (
                    bool(units) and not busy and (not early or redone) and not reviews_left
                    and (not integrate_brief or states.get("integrate") == "completed")
                )
                if not settled:
                    settled_at = None
                else:
                    settled_at = settled_at if settled_at is not None else now
                    if now - settled_at >= max(float(cfg.get("stop_wait_secs") or 0), 5.0):
                        done.set()
                        halt["settled_s"] = now - t0
                        halt["counts"] = dict(snapshot.get("counts") or {})
                        ledger.op("gate", unit="board", action="settled", seconds=int(now - t0))
                        log("board gate: the board is settled %d s after the start: the round ends here "
                            "(stop_when_done)" % int(now - t0))
                        print("watchdog: the board is settled at t=%.0f: the round ends here" % (now - t0),
                              flush=True)
                        return
            if isinstance(shared, dict):
                # what the workers' loops read when they write a letter, and the run's summary
                shared["round"] = rounds
                if ratchet is not None:
                    shared["best"] = dict(ratchet.best)
                    shared["rolled_back"] = list(rolled_back)
                    shared["archive"] = [                               # v0.1.8
                        {"hash": k, "score": v["score"], "unit": v["unit"],
                         "dir": ".pulsing/archive/" + k}
                        for k, v in sorted(ratchet.archive.items(),
                                           key=lambda kv: (-kv[1]["score"], kv[0]))]
                    shared["tools"] = (_teamspace.list_tools(worktree, cfg.get("shared_tools_dir") or ".pulsing/tools")
                                       if cfg.get("teamspace") else [])   # v0.1.10
                shared["summary"] = {"rounds": rounds, "passes": len(ratchet.rows) if ratchet else 0,
                                     "best": dict(ratchet.best) if ratchet else {},
                                     "rolled_back": list(rolled_back), "delivers": delivers,
                                     "reopened": reopened}
        except Exception as exc:
            traceback.print_exc()
            log("watchdog: a tick failed, the loop goes on: %r" % (exc,))
        await asyncio.sleep(2.0 if fast else 5.0)     # a fast team waits less for `integrate` (patch_ph18.py)


def _runnable(items, integrate_anytime=False):
    """The open items a worker can take now: `integrate` only once every `unit:*` is
    no longer open or claimed -- or whenever it is open, under `keep_improving`, where
    `integrate` runs on a timer -- everything else as soon as it is open."""
    units = [
        item for item in items if str(item.get("task", "")).startswith("unit:")
    ]
    units_settled = integrate_anytime or all(
        item.get("state") in ("completed", "failed") for item in units
    )
    return [
        item["task"]
        for item in items
        if item.get("state") == "open"
        and (item.get("task") != "integrate" or units_settled)
    ]


async def _idle_reaper(board, lock, session, cfg, ledger, role):
    """`idle_reap` (patch_ph13.py): stop `session` once its worker has held no item while
    nothing was claimable for `idle_reap_secs`. Returns True when it stopped the session.

    A worker that holds an item is never touched, nor one while something is open for it. A
    board that does not answer is not read as an empty board: the reaper looks again later.
    """
    limit = float(cfg.get("idle_reap_secs") or 0)
    since = None
    while session.running:
        await asyncio.sleep(5.0)
        if not session.running:
            return False
        try:
            if lock is not None:
                async with lock:
                    items = (await _bounded(board.tasks())).get("items") or []
            else:
                items = (await _bounded(board.tasks())).get("items") or []
        except Exception:  # the board did not answer: nothing is known, nothing is done
            continue
        held = any(str(item.get("owner")) == role and item.get("state") == "claimed" for item in items)
        if held or _runnable(items):
            since = None
            continue
        since = since if since is not None else time.monotonic()
        if time.monotonic() - since >= limit:
            waited = int(time.monotonic() - since)
            await session.stop()
            if ledger:
                ledger.op("reap", role=role, seconds=waited)
            return True
    return False


async def _emergent_worker(
    mail,
    sessions,
    cfg,
    task,
    parts,
    worktree,
    check,
    role,
    letter,
    thread_id,
    res,
    ledger,
    budget,
    tag,
    phase_end,
    done=None,
    board_lock=None,
    shared=None,
):
    """One emergent worker, from its first letter to the end of the round.

    A session ends whenever the model writes without calling a tool. The first version
    of this mode took that for the end of the work: on one early coding task six
    workers left five of eight items open. So when a session has ended its claims go
    back, and while an item can be taken now the role gets a continuation letter in a
    fresh session -- up to `max_respawns`, and inside the writer's time. Which item it
    takes is still the worker's decision.

    Returns the outcome of its last session."""
    if cfg.get("worker_lifecycle") == "resident":
        return await _emergent_resident_worker(
            mail, sessions, cfg, task, parts, worktree, check, role, letter,
            thread_id, res, ledger, budget, tag, phase_end, done, board_lock, shared)
    deadline = time.monotonic() + cfg["writer_timeout_secs"]
    respawns = 0
    while True:
        remaining = budget.timeout(deadline - time.monotonic())
        if remaining <= 0:
            await _emergent_release(mail.board, role)
            return "timeout"
        subject, body = letter
        letter_id, held = await _ensure_letter(
            mail, role, subject, body, thread_id, None
        )
        if held in DONE:
            await _emergent_release(mail.board, role)
            return "answered"
        session = await _start(
            sessions,
            role,
            prompts.emergent_prompt(role, letter_id=letter_id, body=body,
                                    edit_tools=bool(cfg.get("edit_tools"))),
            False,
            f"{tag}-{role}" if not respawns else f"{tag}-{role}-c{respawns}",
        )
        reaper = None
        if cfg.get("idle_reap"):
            # `idle_reap` (patch_ph13.py): a worker that holds no item while nothing is claimable
            # has its session ended by the director after `idle_reap_secs`; observe then returns
            # as it does when the model stops by itself, and the role gets a continuation letter
            # in a fresh session as soon as an item can be taken
            reaper = asyncio.create_task(_idle_reaper(mail.board, board_lock, session, cfg, ledger, role))
        outcome = await observe(
            mail,
            session,
            letter_id,
            thread_id,
            remaining,
            cfg,
            ledger,
            reply_to=letter_id,
            done=done,
        )
        if reaper is not None:
            reaper.cancel()
        session.outcome = outcome
        res["sessions"].append(session.record())
        ledger.op(
            "writer",
            role=role,
            outcome=outcome,
            seconds=session.seconds,
            respawn=respawns,
        )
        if outcome == "timeout" and _budget_spent(budget):
            raise BudgetExhausted("wall-clock budget is spent")
        left = _runnable(await _emergent_release(mail.board, role),
                         integrate_anytime=bool(cfg.get("keep_improving")))
        if not left:
            # Stay alive until the director's gate has closed the writers' phase:
            # at that point `integrate` becomes claimable and this worker can take it.
            wait_until = deadline - 5.0
            while not left and time.monotonic() < wait_until \
                    and not (done is not None and done.is_set()):
                await asyncio.sleep(10.0)
                left = _runnable(await _emergent_release(mail.board, role),
                                 integrate_anytime=bool(cfg.get("keep_improving")))
            if done is not None and done.is_set():
                # `stop_when_done` (patch_ph12.py): the board is settled and the round is ending
                return outcome
        if not left or respawns >= int(cfg.get("max_respawns", 6)):
            return outcome
        # a respawn counts only when a session follows it
        if budget.timeout(deadline - time.monotonic()) <= 0:
            return "timeout"
        respawns += 1
        res["respawns"] = res.get("respawns", 0) + 1
        ledger.op("respawn", role=role, left=left)
        # a fresh session has not seen the first letter; the task goes with it
        letter = (
            f"continue {respawns}",
            prompts.emergent_continue(role, worktree, left)
            + "\n\n# The task\n\n"
            + str(task or "").rstrip(),
        )



async def _observe_resident(mail, session, prompt, letter_id, thread_id, timeout, cfg, ledger,
                            done=None, shared=None, board_lock=None,
                            yield_after_finish=False, yield_check_secs=1.5):
    """Run one turn in a resident app-server session; the process stays alive.

    v0.1.9: besides a turn that ends by itself, two event sources can end it early: a
    queued nudge for this worker (`shared["wake"][role]`, outcome `woken`), and -- with
    `yield_after_finish` -- the worker no longer holding a unit it had claimed (outcome
    `yielded`), so the turn boundary follows real work units instead of only a timer."""
    turn_task = asyncio.create_task(session.run_turn(prompt, timeout=timeout))
    halted = False
    poll = max(0.2, float(cfg.get("poll_secs") or 0.5))
    held_seen = False
    last_yield_check = time.monotonic()
    try:
        while True:
            try:
                result = await asyncio.wait_for(asyncio.shield(turn_task), timeout=poll)
                break
            except asyncio.TimeoutError:
                if done is not None and done.is_set():
                    halted = True
                    try:
                        await asyncio.wait_for(session.interrupt_current(), 5)
                    except Exception:
                        pass
                    try:
                        result = await asyncio.wait_for(turn_task, 5)
                    except Exception:
                        result = {"outcome": "interrupted"}
                    break
                # v0.1.9: mailbox event wake -- a nudge was queued for this worker
                if shared is not None and (shared.get("wake") or {}).get(session.role):
                    try:
                        await asyncio.wait_for(session.interrupt_current(), 5)
                    except Exception:
                        pass
                    try:
                        await asyncio.wait_for(turn_task, 5)
                    except Exception:
                        turn_task.cancel()
                    return "woken"
                # v0.1.9: yield after finish -- the turn boundary follows the work unit
                if yield_after_finish and (time.monotonic() - last_yield_check) >= yield_check_secs:
                    last_yield_check = time.monotonic()
                    items = None
                    try:
                        if board_lock is not None:
                            async with board_lock:
                                snap = await _bounded(mail.board.tasks())
                        else:
                            snap = await _bounded(mail.board.tasks())
                        items = (snap or {}).get("items") or []
                    except Exception:
                        items = None
                    if items is not None:
                        mine = any(i.get("state") == "claimed"
                                   and str(i.get("owner") or "") == str(session.role)
                                   for i in items)
                        if mine:
                            held_seen = True
                        elif held_seen:
                            try:
                                await asyncio.wait_for(session.interrupt_current(), 5)
                            except Exception:
                                pass
                            try:
                                await asyncio.wait_for(turn_task, 5)
                            except Exception:
                                turn_task.cancel()
                            return "yielded"
    except asyncio.CancelledError:
        turn_task.cancel()
        raise
    outcome = (result or {}).get("outcome")
    if isinstance(result, dict) and result.get("error"):
        session.last_error = str(result["error"])[:400]
    if outcome == "dead":
        return "dead"
    if halted:
        return "halted"
    if outcome == "timeout":
        return "timeout"
    seen = False
    try:
        replies = await mail.replies(session.role, thread_id, since=0.0)
    except Exception:
        replies = []
    for letter in replies:
        if letter.get("in_reply_to") == letter_id:
            seen = True
            if ledger:
                ledger.inbound(session.role, letter["body"])
    try:
        state = await mail.state(session.role, letter_id)
    except Exception:
        state = None
    if seen or state in DONE:
        return "replied"
    return "empty"


async def _emergent_resident_worker(
    mail, sessions, cfg, task, parts, worktree, check, role, letter,
    thread_id, res, ledger, budget, tag, phase_end, done=None, board_lock=None, shared=None,
):
    """One resident worker: one app-server for the whole run, turns on demand.

    With `keep_improving` (v0.1.2) a reply of DONE is a pause: the worker waits for the next
    pass instead of leaving, and the letter of every turn after the first says what the
    board holds and which notes were written since its last one."""
    deadline = time.monotonic() + cfg["writer_timeout_secs"]
    session = None
    respawns = 0
    started = False
    turn_no = 0
    current_letter = letter
    keep_improving = bool(cfg.get("keep_improving"))
    seen_seq = 0        # the board entry the notes of the next letter start from
    while True:
        remaining = budget.timeout(deadline - time.monotonic())
        if remaining <= 0:
            await _emergent_release(mail.board, role)
            if session is not None and session.ended is None:
                session.outcome = "timeout"
                session.ended = asyncio.get_running_loop().time()
                res["sessions"].append(session.record())
            return "timeout"
        if session is None or not getattr(session, "running", False):
            if session is not None:
                # the process is gone: record it, and make sure nothing of it is left running
                if session.ended is None:
                    session.ended = asyncio.get_running_loop().time()
                session.outcome = session.outcome or "dead"
                if not getattr(session, "running", True):
                    _capture_death(session)
                res["sessions"].append(session.record())
                try:
                    await session.stop()
                except Exception:
                    pass
                session = None
            if started:
                # every session after the first is a respawn, and `max_respawns` caps them: a worker
                # whose app-server keeps dying stops here instead of reopening it until the budget ends
                if respawns >= int(cfg.get("max_respawns", 6)):
                    return "dead"
                respawns += 1
                res["respawns"] = res.get("respawns", 0) + 1
                ledger.op("respawn", role=role, left=[])
                backoff = float(cfg.get("respawn_backoff_secs") or 0)    # v0.1.11b
                if backoff > 0:
                    await asyncio.sleep(min(60.0, backoff * min(respawns, 6)))
            started = True
            try:
                session = await sessions.start_resident(
                    role, f"{tag}-{role}" if not respawns else f"{tag}-{role}-r{respawns}")
            except Exception as exc:
                raise WorkerFailed(f"{role} could not start resident session: {exc}") from exc
        subject, body = current_letter
        letter_id, held = await _ensure_letter(mail, role, subject, body, thread_id, None)
        answered = held in DONE
        if answered and not keep_improving:
            await _emergent_release(mail.board, role)
            session.outcome = "answered"
            if session.ended is None:
                session.ended = asyncio.get_running_loop().time()
            res["sessions"].append(session.record())
            return "answered"
        turn_started = time.monotonic()
        checkpoint_cap = float(cfg.get("turn_checkpoint_secs") or 0)    # v0.1.8
        capped = checkpoint_cap > 0 and remaining > checkpoint_cap + 1.0
        limit = min(remaining, checkpoint_cap) if checkpoint_cap > 0 else remaining
        checkpoint = False
        if answered:
            # `keep_improving`: "DONE" is a pause, not the end of the work. The worker waits
            # below for the next pass and gets a fresh letter once an item is open.
            outcome = "idle"
        else:
            prompt = prompts.emergent_prompt(
                role, letter_id=letter_id, body=body, edit_tools=bool(cfg.get("edit_tools")))
            outcome = await _observe_resident(
                mail, session, prompt, letter_id, thread_id, limit, cfg, ledger, done=done,
                shared=shared, board_lock=board_lock,
                yield_after_finish=bool(cfg.get("yield_after_finish")),
                yield_check_secs=float(cfg.get("yield_check_secs") or 1.5))
            # a capped timeout is a checkpoint, not the end of the run: the worker keeps its
            # claim and gets a fresh letter with the current board state
            checkpoint = (outcome == "timeout" and capped and not _budget_spent(budget)
                          and time.monotonic() < deadline - 1.0)
        ledger.op("turn", role=role, turn=turn_no + 1,
                  outcome=("checkpoint" if checkpoint else outcome),
                  seconds=round(time.monotonic() - turn_started, 1))
        if outcome == "dead":
            if session.ended is None:
                session.ended = asyncio.get_running_loop().time()
            session.outcome = "dead"
            _capture_death(session)      # exit status and last log lines, before anything is cleaned up
            res["sessions"].append(session.record())
            try:
                await session.stop()
            except Exception:
                pass
            session = None
            if _budget_spent(budget):
                raise BudgetExhausted("wall-clock budget is spent")
            # v0.1.4: its claim token died with it, so nobody could finish, release or renew what
            # it held. The claim goes back now, and the session that replaces it is told what
            # happened instead of getting the first letter again as if nothing were claimed.
            held, items = await _release_held(mail.board, role)
            body, seen_seq = await _restart_letter(
                mail.board, role, worktree, held, items, task, cfg, shared, deadline)
            current_letter = (f"restarted {respawns + 1}", body)
            continue
        if outcome == "timeout" and _budget_spent(budget):
            # the session that was working when the budget ended is recorded like the others (v0.1.4)
            if session is not None and session.ended is None:
                session.ended = asyncio.get_running_loop().time()
            if session is not None:
                session.outcome = session.outcome or outcome
                res["sessions"].append(session.record())
            raise BudgetExhausted("wall-clock budget is spent")
        if outcome == "woken":
            # v0.1.9 event wake: keep what the worker holds and send a letter with the nudge
            reasons = []
            if isinstance(shared, dict):
                wq = shared.setdefault("wake", {}).get(role) or []
                reasons = [str(x) for x in wq]
                shared["wake"][role] = []
            if board_lock is not None:
                async with board_lock:
                    counts = await _bounded(mail.board.tasks())
            else:
                counts = await _bounded(mail.board.tasks())
            items = (counts or {}).get("items") or []
            held_now = [str(i.get("task")) for i in items
                        if i.get("state") == "claimed" and i.get("owner") == role]
            left = _runnable(items, integrate_anytime=keep_improving)
            turn_no += 1
            body, seen_seq = await _checkpoint_letter(
                mail.board, role, worktree, held_now, left, items, task, cfg, shared,
                seen_seq, deadline, reason="; ".join(reasons[-2:]))
            ledger.op("wake", role=role, held=held_now, reasons=reasons[:2])
            current_letter = (f"wake {turn_no}", body)
            continue
        if checkpoint:
            # v0.1.8 turn checkpoint: do NOT release what the worker holds; read the board
            # and send a fresh letter with the current TEAM BEST, notes and time left.
            if board_lock is not None:
                async with board_lock:
                    counts = await _bounded(mail.board.tasks())
            else:
                counts = await _bounded(mail.board.tasks())
            items = (counts or {}).get("items") or []
            held_now = [str(i.get("task")) for i in items
                        if i.get("state") == "claimed" and i.get("owner") == role]
            left = _runnable(items, integrate_anytime=keep_improving)
            turn_no += 1
            body, seen_seq = await _checkpoint_letter(
                mail.board, role, worktree, held_now, left, items, task, cfg, shared,
                seen_seq, deadline)
            ledger.op("checkpoint", role=role, held=held_now)
            current_letter = (f"checkpoint {turn_no}", body)
            continue
        items = await _emergent_release(mail.board, role)
        left = _runnable(items, integrate_anytime=keep_improving)
        if not left:
            wait_until = deadline - 5.0
            waited = 0.0
            while not left and time.monotonic() < wait_until and not (done is not None and done.is_set()):
                # Nothing to take now. In a fixed-length run the watchdog opens the next pass
                # within a few seconds of the board settling; a long wait polls less often.
                step = 2.0 if waited < 20.0 else 5.0
                await asyncio.sleep(min(step, max(0.2, wait_until - time.monotonic())))
                waited += step
                if session is None or not getattr(session, "running", False):
                    break
                items = await _emergent_release(mail.board, role)
                left = _runnable(items, integrate_anytime=keep_improving)
            if done is not None and done.is_set():
                if session is not None and session.ended is None:
                    session.ended = asyncio.get_running_loop().time()
                    session.outcome = outcome
                    res["sessions"].append(session.record())
                return outcome
            if session is None or not getattr(session, "running", False):
                if session is not None:
                    # it died between turns, while nothing was claimed: keep the evidence (v0.1.4)
                    if session.ended is None:
                        session.ended = asyncio.get_running_loop().time()
                    session.outcome = "dead"
                    _capture_death(session)
                    res["sessions"].append(session.record())
                    try:
                        await session.stop()
                    except Exception:
                        pass
                    session = None
                continue
        if not left:
            if session.ended is None:
                session.ended = asyncio.get_running_loop().time()
            session.outcome = outcome
            res["sessions"].append(session.record())
            return outcome
        turn_no += 1
        body, seen_seq = await _next_turn_letter(
            mail.board, role, worktree, left, items, task, cfg, shared, seen_seq, answered, deadline)
        current_letter = (f"continue {turn_no}", body)


async def run_emergent(
    mail,
    sessions,
    cfg,
    task,
    worktree,
    ledger,
    items,
    log=print,
    resume=None,
    state_path=None,
    mode="codex",
    run_dir=None,
    task_dir=None,
    acceptance_runner=None,
):
    """One emergent round: the board is the work list, the workers choose the order.

    The director opens the skeleton (contract, one unit per split part, integration)
    and then does nothing but wait: claims, retries after an expired lease and the
    choice of which unit to take next are the workers'. The verdict is still the
    acceptance command's exit code. This is the Agensh-style self-organizing arm on
    the Rivet-style durable board: the journal is fsynced, a lease that runs out puts
    the task back, and the next worker can take it."""
    if not mail.board:
        raise ValueError("emergent mode needs a board (mode=emergent or board_tools)")
    if cfg.get("artifact_ref_max"):
        # the board reads it when it checks an artifact (`artifact_ref_max`); set before anything is finished
        os.environ["PULSING_ARTIFACT_REF_MAX"] = str(int(cfg["artifact_ref_max"]))
    if cfg.get("gate_in_sandbox"):
        # the finish gate inside the workers' sandboxes (`gate_in_sandbox`): sessions.py mounts the gate
        # file there and names the tree; set before any session is started
        os.environ["PULSING_GATE_IN_SANDBOX"] = "1"
    prompts.LEASE_SECONDS = int(cfg.get("lease_seconds") or 600)
    resident = cfg.get("worker_lifecycle") == "resident"
    prompts.IDLE_STOPS = bool(cfg.get("idle_stops")) or resident  # patch_ph12.py
    prompts.RESIDENT_MODE = resident
    prompts.KEEP_IMPROVING = bool(cfg.get("keep_improving"))     # v0.1.2
    t0 = time.monotonic()
    parts = split_parts(task_dir, cfg.get("writers", 1))
    if not parts:
        raise ValueError("emergent mode needs split.json with at least two parts")
    finish_gate = _write_finish_gate(cfg, run_dir, task_dir, worktree, parts)
    if finish_gate:
        log("finish gate: %s" % finish_gate)
    roles = [f"w{i}" for i in range(1, int(cfg.get("writers") or 0) + 1)]
    budget = Budget(
        cfg.get("run_budget_secs", 0), cfg.get("max_letters", 0), started=t0
    )
    thread_id = (resume or {}).get("thread_id") or uuid.uuid4().hex
    res = (resume or {}).get("res") or {
        "verdict": None,
        "rounds": 0,
        "round_log": [],
        "patches": 0,
        "first_patch_s": None,
        "reminders": 0,
        "stragglers": [],
        "items": items,
        "sessions": [],
        "plan": None,
        "acceptance": None,
        "budget": None,
        "board": None,
    }
    res["writers"] = roles
    mail.ledger = ledger
    mail.budget = budget
    watchdog = None
    shared = {}     # v0.1.2: what the watchdog knows; the workers' loops read it for their letters
    shared["explorers"] = sorted(_explorer_set(cfg))      # v0.1.7
    if cfg.get("teamspace"):                              # v0.1.10
        try:
            _teamspace.setup_workspace(worktree, roles, _unit_files(task_dir),
                                       tools_dir=cfg.get("shared_tools_dir") or ".pulsing/tools")
            shared["teamspace"] = True
        except Exception as exc:
            log("teamspace: setup failed: %r" % (exc,))
    board_lock = asyncio.Lock()
    # `stop_when_done` (patch_ph12.py): set by the watchdog once the board is settled; `halt` keeps
    # the moment for the result
    done = asyncio.Event() if cfg.get("stop_when_done") else None
    halt = {}
    try:
        await mail.create_roles(items, plan=False, writers=roles)
        if cfg.get("mailbox_pr_ci"):
            await mail.client.create_role("verifier", "reviewer")
        if cfg.get("mailbox_task_router"):
            await mail.client.create_role("router", "router")
        integrate_brief = await _open_emergent_tasks(mail.board, parts, cfg)
        watchdog = asyncio.create_task(
            _emergent_watchdog(
                mail.board, board_lock, task_dir, worktree, cfg, acceptance_runner,
                t0, log, ledger, integrate_brief=integrate_brief, done=done, halt=halt,
                shared=shared, mail=mail,
            )
        )
        check = _feedback_command(cfg)
        # `fast_team` (patch_ph18.py): the fast letter, each worker starting with another unit; the gate
        # file gets what the board's server needs to run the team (the brief of `integrate`)
        fast = bool(cfg.get("fast_team"))
        prompts.FAST_TEAM = fast
        if fast and finish_gate:
            _fast_gate(finish_gate, integrate_brief, task_dir,
                       bool(cfg.get("keep_working") and cfg.get("stop_when_done")),     # `patch_ph21.py`
                       bool(cfg.get("fast_thorough")))                                   # `patch_ph25.py`
        letters = {
            role: [
                "emergent",
                prompts.fast_letter(task, parts, role, worktree, cfg, check=check,
                                    first=parts[index % len(parts)]["name"])
                if fast else prompts.emergent_letter(
                    task, parts, role, worktree, cfg, check=check
                ),
            ]
            for index, role in enumerate(roles)
        }
        res["letters"] = letters
        phase_end = t0 + float(cfg["writer_timeout_secs"]) - float(
            cfg.get("integrate_reserve_secs") or 0
        )
        exhausted = False
        try:
            outcomes = await asyncio.gather(
                *(
                    _emergent_worker(
                        mail,
                        sessions,
                        cfg,
                        task,
                        parts,
                        worktree,
                        check,
                        role,
                        letters[role],
                        thread_id,
                        res,
                        ledger,
                        budget,
                        "emergent",
                        phase_end,
                        done,
                        board_lock,
                        shared,
                    )
                    for role in roles
                )
            )
        except BudgetExhausted:
            exhausted = True
            outcomes = None
        states = (
            dict(zip(roles, outcomes))
            if outcomes is not None
            else {"budget": "exhausted"}
        )
        if shared.get("_ratchet") is not None:
            # a pass the deadline cut off is scored as its files stand: kept when it beats the
            # unit's best, undone otherwise -- the acceptance sees the best of every pass
            try:
                final_items = (await mail.board.tasks()).get("items") or []
                for row in await shared["_ratchet"].look(final_items, shared["_score"], finalize=True):
                    ledger.op("ratchet", **row)
            except Exception as exc:
                log("ratchet: the final look failed, the tree stays as it is: %r" % (exc,))
        if shared.get("_deliver") and acceptance_runner is not None:
            # the look above may have kept a pass the deadline cut off: deliver once more, so the
            # team's answer is the best of every pass
            try:
                out = await acceptance_runner(
                    task_dir, worktree, cfg, timeout=float(cfg.get("improve_score_timeout_secs") or 120),
                    command=shared["_deliver"])
                res["deliver"] = {"runs": int(shared.get("delivers") or 0),
                                  "final_exit_code": (out or {}).get("exit_code"),
                                  "final_tail": str((out or {}).get("output_tail") or "")[-400:]}
                ledger.op("deliver", final=True, exit_code=(out or {}).get("exit_code"))
            except Exception as exc:
                log("deliver: the final run failed, the tree stays as it is: %r" % (exc,))
        res["improve"] = dict(shared.get("summary") or {})
        diff = export_diff(worktree)
        diff = diff if diff and diff.strip() else None
        if exhausted:
            res["verdict"] = "budget_exhausted"
        res["writer_states"] = states
        if done is not None:
            # `stop_when_done` (patch_ph12.py): set when the round ended because the board was settled
            res["halt"] = dict(halt) if done.is_set() else None
        counts = await mail.board.tasks()
        res["board"] = {
            "counts": counts.get("counts"),
            "items": counts.get("items"),
            # False when the round ended with items nobody finished: the verdict is
            # still the acceptance's, but a failed run must show whether the board
            # ran dry or was abandoned.
            "complete": not (
                (counts.get("counts") or {}).get("open")
                or (counts.get("counts") or {}).get("claimed")
            ),
        }
        acceptance = None
        if acceptance_runner is not None and not exhausted:
            try:
                acceptance = await acceptance_runner(
                    task_dir,
                    worktree,
                    cfg,
                    timeout=budget.timeout(cfg["acceptance_timeout_secs"]),
                )
            except BudgetExhausted:
                res["verdict"] = "budget_exhausted"
        res["acceptance"] = acceptance
        if not res.get("verdict"):
            if acceptance is None:
                res["verdict"] = "clean" if diff else "no_patch"
            else:
                res["verdict"] = (
                    "clean"
                    if acceptance.get("exit_code") == 0
                    and not acceptance.get("timed_out")
                    else "acceptance_failed"
                )
        res["rounds"] = 1
        res["patches"] = 1 if diff else 0
        res["budget"] = budget.record()
        ledger.op(
            "emergent",
            verdict=res["verdict"],
            board=(res.get("board") or {}).get("counts"),
            complete=(res.get("board") or {}).get("complete"),
            respawns=res.get("respawns", 0),
            acceptance=(
                None
                if acceptance is None
                else {
                    key: acceptance.get(key)
                    for key in ("exit_code", "timed_out", "seconds", "output_sha")
                }
            ),
        )
        if state_path:
            run_state.write(
                state_path,
                {
                    "version": 1,
                    "thread_id": thread_id,
                    "round_no": 1,
                    "phase": "done",
                    "letter": None,
                    "patch_sha": (
                        hashlib.sha256(diff.encode()).hexdigest()[:16] if diff else None
                    ),
                    "mode": mode,
                    "res": res,
                },
            )
        return res
    finally:
        if watchdog is not None:
            watchdog.cancel()
        if not res.get("budget"):
            res["budget"] = budget.record()
