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

import asyncio
import hashlib
import json
import os
import pathlib
import time
import uuid

from . import issues, prompts, run_state
from .budget import Budget, BudgetExhausted
from .checklist import review_name
from .mail import DONE, PLANNER, WRITER
from .sessions import last_agent_text
from .worktree import export_diff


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
    mail, session, letter_id, thread_id, timeout, cfg, ledger, reply_to=None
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
        if replied_at is not None:
            state = await mail.state(session.role, letter_id)
            if state in DONE or time.monotonic() - replied_at >= cfg["settle_secs"]:
                await session.stop()
                session.letter_state = state
                return "replied"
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
                subject, body = "reminder", prompts.REMINDER_EMPTY
            else:
                res["writer_state"] = outcome  # timeout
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
    mail, sessions, cfg, worktree, letters, thread_id, res, ledger, tag, budget
):
    """Every writer of a decomposed round, in parallel: each gets its letter, a session
    and its board task, and the round waits for all of them. The change that is reviewed
    is the working tree's diff, exported by code once they are done; a writer that ends
    without a reply leaves its files unwritten, and the round goes on without it."""
    states = {}

    async def one(role, letter):
        subject, body = letter
        remaining = budget.timeout(cfg["writer_timeout_secs"])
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
            prompts.writer_prompt(role, letter_id=letter_id, body=body),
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
                    res["writer_state"] = (
                        "patch" if diff is not None else "no_change"
                    )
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
                if diff is None:
                    res["verdict"] = "no_patch"
                    phase = "done"
                    save()
                    break
                entry["writer_s"] = round(time.monotonic() - t_w, 1)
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
                if len(verdicts) < cfg["min_reviews"]:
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
