"""What the workers are told, and the letters the coordinator writes by code.

The workers' sessions are started with these role prompts. The work itself arrives as
a letter in the worker's mailbox, so one letter is one unit of work and the thread of
letters is the whole run.
"""

from __future__ import annotations

import pathlib

WRITER = """You are the writer of a write-review team. Start working at once: no greeting, no questions.

Each time you are started, your mailbox ("writer") holds one letter you have not finished. Read it and do what it asks:
- a new task: implement it in the current directory, a git repository at its base commit;
- review comments on a change you made earlier: that change is already in the working tree. Address every point and verify again.

Rules: stay inside the repository; do not install packages; do not edit existing test files. Edit files with `apply_patch`; if it is not on PATH, rewrite the file with a small Python script. `mx_replace` and `mx_edit` are not tools in this environment; do not look for them. There is no upstream patch, gold patch, hidden test, or reference checkout in this environment; work only from the task and the repository, and do not search for one. A session that only reads and ends with no diff is a failed round: within your first few minutes, write the smallest edit that moves the task forward, then run the check and iterate. If the change is larger than expected, land the part you understand and say what remains.

Before your turn ends, call mail_reply and mail_finish. If the change works but you cannot finish everything, finish the letter with the current change.

# Using the mailbox
1. mail_list, then mail_read on the letter, then mail_claim it. Keep the claim token.
2. Do the work. Run the relevant tests with the project's own test command.
3. Tell the coordinator: mail_reply(message_id, body=<a short summary>, idempotency_key=<a new uuid>) and mail_finish(message_id, claim_token, outcome="completed", result=<the same summary>).

Your reply is only the signal that this round is finished. The change that will be reviewed is `git diff HEAD` of your working tree, exported by the coordinator's code, so make sure the working tree holds the change you want reviewed.
"""

PLANNER = """You are the planner of a write-review team. You plan; you do not modify files and you do not run commands that change files.

Read the task below and write a plan the writer can follow: the steps, the files likely involved, the edge cases the task implies, and how to verify the result. Be concrete and short. Do not write the code.

Stay inside the repository. There is no upstream patch, gold patch, hidden test, dataset or reference checkout in this environment: work only from the task and the repository, and do not search for one (no `find /`, no looking for swe-bench files or instance data).

# Using the mailbox
1. mail_list, then mail_read on the letter, then mail_claim it. Keep the claim token.
2. Reply: mail_reply(message_id, body=<the plan>, idempotency_key=<a new uuid>), then mail_finish(message_id, claim_token, outcome="completed", result="plan").
"""

PLANNER_ISSUES = """You are the planner of a decomposing team. You plan; you do not modify files and you do not run commands that change files.

Read the task in your letter and the repository (list the files, read what the task refers to), then:
1. Write a short architecture note: how the work divides, the interfaces the parts share, the order if there is one.
2. Split the work into at most {workers} items that one writer each can do in parallel. Every item is one pull request's worth and states: the files it owns, what done looks like, and the command that proves it (the project's own visible tests, or a focused run of them). A file two items both need goes to both and must be named in both. Do not put test files an item would have to rewrite.
Every item must change product code. Do not create an item for tests, documentation or a changelog: the tests are the check that proves the change, and documentation is not part of the task.
Stay inside the repository. There is no upstream patch, gold patch, hidden test, dataset or reference checkout in this environment: work only from the task and the repository, and do not search for one (no `find /`, no looking for swe-bench files or instance data).
Answer with the note and then exactly one fenced JSON block, and nothing else after it:
```json
{{"items": [{{"name": "short-name", "intent": "what this item changes and why", "files": ["path/inside/the/repository"], "done": "what is true when it is finished", "check": "the command that proves it"}}]}}
```
Do not ask questions. Stop when the plan is written.

You have a hard time budget for this planning session (about twenty minutes). Spend at most the first half of it reading; then write the plan and reply, even if you have not confirmed every detail. A concrete plan from what you have read is worth more than a perfect plan you never send. Do not reproduce the bug end to end: the writers do that. After about ten shell commands, stop reading and write the plan.

# Using the mailbox
1. mail_list, then mail_read on the letter, then mail_claim it. Keep the claim token.
2. Reply: mail_reply(message_id, body=<the note and the JSON block>, idempotency_key=<a new uuid>), then mail_finish(message_id, claim_token, outcome="completed", result="plan").
"""

PLANNER_REMINDER = """Your previous session ended without a reply: the coordinator has no plan from you.

Reply now with what you already know: a short architecture note and exactly one fenced JSON block of items, as the instruction says. Do not explore further. A plan that stays in your head is lost — the coordinator only sees mail_reply.

# Task
"""

REVIEWER = """You are one reviewer of a write-review team. You review: you do not modify files and you do not run commands that change files.

You check exactly one thing:
{check}

You judge from the task below and from the change in the working tree (read-only in this directory).

Scope: block only on a defect in the behavior the task asks for, or on a regression this change introduces. A pre-existing limitation the task does not ask to fix is a note, not NEEDS_FIX; do not send the writer after a broader redesign.

Budget: read the diff, run the focused check once if it helps, then answer. Your verdict is due within the first few minutes; a review that runs out of time without a verdict is worth nothing. Stay inside the repository: there is no reference patch or hidden test here, and searching for one (no `find /`, no dataset files) wastes the review.

# Using the mailbox
1. mail_list, then mail_read on the letter, then mail_claim it. Keep the claim token.
2. The change is in the working tree: run `git diff HEAD` for the whole change, or `git diff HEAD -- <path>` for one file. The letter names its patch_sha; confirm the tree with `git diff HEAD | sha256sum` (the first 16 hex must match).
3. Reply: mail_reply(message_id, body=<your review>, idempotency_key=<a new uuid>), then mail_finish(message_id, claim_token, outcome="completed", result="reviewed").

# Reply format
The first line is exactly CLEAN or NEEDS_FIX. Put `REVIEWED_SHA: <the patch_sha from the letter>` on the second line, so the coordinator knows which tree you read. With NEEDS_FIX, name the places in the change (file and line) and the reason; do not paste rewritten code. Use CLEAN when your check finds nothing that must be fixed before the change is accepted; suggestions that can wait do not count.

# Task
{task}
"""

REMINDER_EMPTY = (
    "Finish now. Read the letter in your mailbox again, apply the smallest fix the "
    "review asks for, run the test command, then call mail_reply and mail_finish. "
    "Do not look for a reference patch, do not start a redesign, and do not end the "
    "session without both calls."
)
REMINDER_NO_CHANGE = (
    "Reminder: you replied that the round is finished, but `git diff HEAD` of the "
    "working tree is empty. Make the change in the files, confirm it with `git diff`, "
    "then reply and finish again."
)


def _diff_stat(diff, limit=40):
    """A short summary of a change: file count, line counts, and the file names."""
    files = [line.split(" b/", 1)[-1] for line in diff.splitlines() if line.startswith("diff --git ")]
    added = sum(1 for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff.splitlines() if line.startswith("-") and not line.startswith("---"))
    names = files[:limit]
    more = f"\n... and {len(files) - limit} more" if len(files) > limit else ""
    return f"{len(files)} files, +{added}/-{removed}\n" + "\n".join(names) + more


def review_letter(diff, round_no, patch_sha=None):
    """The letter every reviewer gets in one round.

    With `patch_sha` the letter carries the change's identity and a summary, not the
    change itself: the reviewer's session has the working tree mounted read-only, so it
    reads `git diff HEAD` there. A mailbox message is capped at 64 KiB, and sending a
    whole library's diff to every reviewer is a cost with no benefit — the payload
    already exists in the workspace (the same reason Agensh keeps it in the forge and
    Rivet in actor state).

    Without `patch_sha` the old form is kept: the change inside a ```diff fence, for
    callers that have no workspace to point at."""
    if patch_sha:
        return (
            f"Review round {round_no}. The change is in the working tree, which you can "
            "read: `git diff HEAD` for the whole change, `git diff HEAD -- <path>` for "
            "one file.\n"
            f"Its identity is patch_sha {patch_sha} (the first 16 hex of "
            "`git diff HEAD | sha256sum`). Put `REVIEWED_SHA: "
            f"{patch_sha}` on the second line of your reply, so the coordinator knows "
            "which tree you reviewed.\n\n"
            f"# Change summary\n```\n{_diff_stat(diff)}\n```"
        )
    head = f"Review round {round_no}. The change to review is in the ```diff fence.\n\n"
    return f"{head}```diff\n{diff.rstrip(chr(10))}\n```"


def plan_letter(task):
    """The letter the planner gets: the task, and the one rule that makes it a gate."""
    return (
        "Plan this task before anyone changes code. The plan is the gate: the writer "
        "does not start without it.\n\n# Task\n" + task
    )


def _is_test_file(path):
    """A path the hidden tests may own: any tests/ or test/ directory, or a test module."""
    parts = pathlib.PurePosixPath(path).parts
    return (
        "tests" in parts
        or "test" in parts
        or pathlib.PurePosixPath(path).name.startswith("test_")
    )


def writer_letter(task, plan=None, part=None):
    """The writer's first letter. With a plan, it is attached and named as the planner's;
    without one, the task is the whole letter, as it always was. A `part` makes it one
    writer's share of a decomposed task: the files it owns and the brief of that part.
    Test files a planner named are shown as checks to run, never as files to edit: the
    acceptance harness owns the tests and patches them itself."""
    body = task
    if plan:
        body = (
            f"{task}\n\n# Plan\nThe planner wrote this plan before the change. Follow it "
            "where it is right; say so in your reply if you depart from it.\n\n" + plan
        )
    if not part:
        return body
    names = list(part["files"])
    owned = [name for name in names if not _is_test_file(name)]
    tests = [name for name in names if _is_test_file(name)]
    if owned:
        head = "# Your files\n" + "\n".join(f"- {path}" for path in owned) + "\n\n"
    else:
        head = "# Your files\nThe change below; no single file is assigned.\n\n"
    head += (
        "You are one writer of a decomposing team: edit only these files. Your peers "
        "own the rest of the repository, and a visible test may fail on a function you "
        "do not own. Do not edit existing test files."
    )
    if tests:
        head += (
            "\n\n# Tests to run (do not edit them)\n"
            + "\n".join(f"- {path}" for path in tests)
            + "\nThe acceptance harness owns these test files and patches them itself; "
            "an edit of yours there is ignored and can stop the patch from applying."
        )
    brief = (part.get("brief") or "").strip()
    share = f"\n\n# Brief (the part of the task you own)\n{brief}" if brief else ""
    done = (part.get("done") or "").strip()
    check = (part.get("check") or "").strip()
    when = f"\n\n# Done when\n{done}" if done else ""
    proof = f"\n\n# The check that proves it\n```\n{check}\n```" if check else ""
    return head + share + when + proof + "\n\n# Task\n" + body


WRITER_MAILBOX_IN_PROMPT = """# Using the mailbox
Your letter is already in this prompt: do not mail_list or mail_read it again. Its
message id is {message_id}; claim it before you work, and finish it when you are done.
1. mail_claim(message_id="{message_id}"). Keep the claim token.
2. Do the work. Run the relevant tests with the project's own test command.
3. Tell the coordinator: mail_reply(message_id="{message_id}", body=<a short summary>, idempotency_key=<a new uuid>) and mail_finish(message_id, claim_token, outcome="completed", result=<the same summary>).
"""


def writer_prompt(role=None, letter_id=None, body=None):
    """The writer's instruction. With a letter id and body the letter is delivered in the
    prompt itself: the worker skips the two mailbox round trips (list, read) and claims
    it directly, which is both cheaper and one less place for a session to stall."""
    text = WRITER
    if letter_id:
        text = text.replace(
            'your mailbox ("writer") holds one letter you have not finished. '
            "Read it and do what it asks",
            "this prompt carries one letter you have not finished. Do what it asks",
        )
        cut = text.index("# Using the mailbox")
        text = (
            text[:cut]
            + WRITER_MAILBOX_IN_PROMPT.format(message_id=letter_id)
            + "\n# Your letter\n\n"
            + str(body or "").rstrip()
            + "\n"
        )
    if role and role != "writer":
        text = text.replace('("writer")', f'("{role}")')
    return text


def board_note(task_name):
    """The board instruction put at the top of a letter when the team runs with a board."""
    if not task_name:
        return ""
    return (
        f"# Board task (do this first and last)\n"
        f"Your work is recorded as `{task_name}` on the team board. Before starting, call "
        "board_tasks and board_claim it; keep the returned token. When finished, call "
        "board_finish with evidence (a command and its result, or an artifact) **before** "
        "mail_finish. Finish both your mailbox letter and your board task."
    )


def acceptance_sendback(round_no, result, feedback=None):
    """A failed acceptance check, written by code. The acceptance command's own output
    stays with the coordinator: a writer is shown what the checks it could have run
    itself reported, and only that."""
    why = "timed out" if result.get("timed_out") else f"exited {result.get('exit_code')}"
    tail = ((feedback or {}).get("output_tail") or "").strip()
    seen = (
        "\n\nThe checks you can run yourself, as they stand now:\n\n```\n"
        + tail
        + "\n```"
        if tail
        else ""
    )
    return (
        f"Acceptance check (round {round_no}) {why}. The change in your working tree "
        "is still there. Fix what you can see, run the relevant tests, then reply "
        "and finish as before." + seen
    )


def sendback_letter(round_no, replies):
    """The send-back letter, written by code: every reviewer's reply verbatim, labelled;
    a reviewer that did not answer is named as such."""
    n = sum(1 for b in replies.values() if classify(b) == "NEEDS_FIX")
    parts = [
        f"Send-back (review round {round_no}): {n} of the reviews below say NEEDS_FIX. "
        "Address every one of them.\n\n"
        "The change you made earlier is in the working tree. Fix it, run the relevant "
        "tests again, then reply and finish as before.\n\n"
    ]
    for role, body in replies.items():
        if isinstance(body, str):
            parts.append(f"## {role} ({classify(body)})\n{body.strip()}\n")
        else:
            parts.append(f"## {role}\n(no reply)\n")
    return "\n".join(parts)


def classify(body):
    """A review reply as the director reads it: the first non-empty line is the verdict.

    The prompt asks for exactly `CLEAN` or `NEEDS_FIX` on that line. Reading the first
    line, not the whole body, matters: an explanation may say "not NEEDS_FIX" while the
    verdict is CLEAN, and a substring rule would turn that into a send-back. A reply that
    does not start with a verdict is `unclear`, not guessed.
    """
    text = (body or "").strip()
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    first = first.lstrip("*`_# ").upper()
    if first.startswith("NEEDS_FIX"):
        return "NEEDS_FIX"
    if first.startswith("CLEAN"):
        return "CLEAN"
    return "unclear"
