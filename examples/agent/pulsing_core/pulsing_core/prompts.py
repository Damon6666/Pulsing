"""What the workers are told, and the letters the coordinator writes by code.

The workers' sessions are started with these role prompts. The work itself arrives as
a letter in the worker's mailbox, so one letter is one unit of work and the thread of
letters is the whole run.
"""

from __future__ import annotations

import pathlib
import re

WRITER = """You are the writer of a write-review team. Start working at once: no greeting, no questions.

Each time you are started, your mailbox ("writer") holds one letter you have not finished. Read it and do what it asks:
- a new task: implement it in the current directory, a git repository at its base commit;
- review comments on a change you made earlier: that change is already in the working tree. Address every point and verify again.

Rules: stay inside the repository; do not install packages; do not edit existing test files. Use your normal file-editing tools (apply_patch) or shell commands to create and edit files; the working tree is writable. Keep scratch files in /tmp, not in the repository. There is no upstream patch, gold patch, hidden test, or reference checkout in this environment; work only from the task and the repository, and do not search for one. A session that only reads and ends with no diff is a failed round: within your first few minutes, write the smallest edit that moves the task forward, then run the check and iterate. If the change is larger than expected, land the part you understand and say what remains.

A message that calls no tool ends your session. Never write a progress note, and never say that you are waiting for something: keep calling tools until the letter's work is done, and write your summary only in mail_reply. When your turn ends, call mail_reply and mail_finish. If the change works but you cannot finish everything, finish the letter with the current change.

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
Each path in `files` must be inside the repository and its directory must already exist there: a new file is fine when its directory exists; in a repository without a source directory yet, name new files at the repository root (for example `main.c`), not under a directory that does not exist.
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
    "Your previous session ended without a reply: its edits are still in the working "
    "tree and the letter in your mailbox is still open. Continue the letter's work from "
    "where that session stopped -- if the letter carries review comments, address them; "
    "if it is the task, keep implementing until it is done. Run the check, then call "
    "mail_reply and mail_finish. Do not look for a reference patch and do not start a "
    "redesign. A message that calls no tool ends the session: work through tools and "
    "reply only when the letter's work is done."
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


# How a unit's first session ended, as its second letter says it. The two the first
# pass cannot act on -- cut off by the cap, gone without a reply -- are the ones the
# second pass is for; a unit that answered is verified again all the same.
SECOND_PASS_ENDINGS = {
    "timeout": (
        "ran out of time in the middle of the work. Whatever it had written is in the "
        "working tree: continue from there."
    ),
    "empty": (
        "ended without a reply to the coordinator. Whatever it had written is in the "
        "working tree: look at what it left, then finish the unit."
    ),
}
SECOND_PASS_ANSWERED = (
    "reported the work done. That was before the rest of the team's work was in "
    "place, so verify it again on the tree as it is now."
)
SECOND_PASS_ANSWERED_NOTHING = (
    "reported the work done, but your files hold no change from it. Look at the "
    "tree and do the unit now."
)
# The same, for a unit whose files hold no change from its first session.
SECOND_PASS_NOTHING = {
    "timeout": (
        "ran out of time and left no change in your files. Start the unit now, "
        "from its brief: write the smallest edit that moves it forward first, "
        "then keep going."
    ),
    "empty": (
        "ended without a reply and left no change in your files. Start the unit "
        "now, from its brief: write the smallest edit that moves it forward "
        "first, then keep going."
    ),
}
# The same for a team of one writer, whose second session gets the whole task again:
# no team in it, no unit, no brief.
SECOND_PASS_SINGLE = {
    "timeout": SECOND_PASS_ENDINGS["timeout"],
    "empty": (
        "ended without a reply. Whatever it had written is in the working tree: "
        "look at what it left first."
    ),
}
SECOND_PASS_SINGLE_ANSWERED = (
    "reported the work done. That is its own account of the work, made while it "
    "was doing it: check it against the task on the tree as it is now."
)
SECOND_PASS_SINGLE_ANSWERED_NOTHING = (
    "reported the work done, but the working tree holds no change from it. Start "
    "from the task below: write the smallest edit that moves it forward first, "
    "then keep going."
)
SECOND_PASS_SINGLE_NOTHING = {
    "timeout": (
        "ran out of time and left no change in the working tree. Start from the "
        "task below: write the smallest edit that moves it forward first, then "
        "keep going."
    ),
    "empty": (
        "ended without a reply and left no change in the working tree. Start from "
        "the task below: write the smallest edit that moves it forward first, then "
        "keep going."
    ),
}



def _clip(text, head=480, tail=220):
    """A reply as a letter can carry it: its beginning and its end. What a writer could
    not finish, it says at the end."""
    text = (text or "").strip()
    if len(text) <= head + tail:
        return text
    return text[:head] + "\n...\n" + text[-tail:]


def _squash(text):
    return re.sub(r"[\s_\-.:/\\]+", "", (text or "").lower())


def _written_as(path):
    """How a reply may write one file: its path from the repository root, or any
    shorter end of it (`filters/aligned_indent.py`, `output.py`), squashed.
    `__init__.py` counts only behind its directory."""
    parts = pathlib.PurePosixPath(path).parts
    found = []
    for start in range(len(parts)):
        piece = parts[start:]
        if len(piece) == 1 and piece[0] == "__init__.py":
            continue
        found.append(_squash("/".join(piece)))
    return found


def mentions(report, files, name):
    """Whether a reply names one of a unit's files, or the unit itself: by the file's
    path or any end of it, by its stem, or by the unit's name, with case and
    separators ignored (`filters/aligned_indent.py`, `AlignedIndentFilter`). A stem is
    looked for on its own only from eight characters: `sql` is in every other word of
    this task, and `output`, `tokens` and `others` are ordinary words in a reply."""
    text = _squash(report)
    needles = [form for path in files or [] for form in _written_as(path)]
    for path in files or []:
        stem = _squash(pathlib.PurePosixPath(path).stem)
        if len(stem) >= 8:
            needles.append(stem)
    if len(_squash(name)) >= 6:
        needles.append(_squash(name))
    return any(needle and needle in text for needle in needles)


def _tree_note(check, single=False):
    """The visible check on the whole tree, as it stands before the second pass."""
    if check is None:
        if single:
            return "No check of the whole tree is configured here."
        return (
            "No check of the whole tree is configured here. Find out with your unit's "
            "own check."
        )
    if check.get("exit_code") == 0 and not check.get("timed_out"):
        return f"`{check.get('command')}` passes on the whole tree."
    why = "timed out" if check.get("timed_out") else f"exited {check.get('exit_code')}"
    tail = (check.get("output_tail") or "").strip()
    who = "" if single else ", a check anyone on the team can run"
    return f"`{check.get('command')}`{who} {why} on the whole tree right now.\n```\n" + (
        tail + "\n```"
    )


def _minutes(seconds):
    count = max(1, int(float(seconds) // 60))
    return f"about {count} minute{'s' if count != 1 else ''}"


def second_pass_letter(
    first_letter, ending, reports, check, seconds=900, drafted=True
):
    """The letter of one unit's second pass, written by code: what is new since its
    first session, then the first letter again. `ending` is how that session ended,
    `reports` the replies of the other units that name this unit's files, `check` the
    visible check on the integrated tree (None: none is configured), `seconds` how
    long this session may run, `drafted` False when the first pass left no change
    in the tree at all."""
    others = "".join(
        f"## {role}\n{_clip(body)}\n\n" for role, body in (reports or {}).items()
    )
    return (
        (
            "Second pass on your unit. The team's first pass is over: every writer "
            "has made its first change, so the working tree holds the whole library "
            "as the team left it. The code outside your files is there now, as your "
            "peers wrote it; during your first session some of it was still a stub.\n\n"
            if drafted
            else
            "Second pass on your unit. The team's first pass is over, and it left no "
            "change in the working tree: the tree is still the repository as it was "
            "given. Your unit starts from its brief.\n\n"
        )
        + f"Your first session {ending}\n\n"
        "Do now, in this order:\n"
        "1. Run your unit's check on the tree as it is. A failure in a file you do not "
        "own is not yours to fix: name the file in your reply.\n"
        "2. Finish what the first session left in the middle, and what your brief asks "
        "for and is still missing. For everything the task documents about your files, "
        "try it on the tree and compare.\n"
        "3. Where a report below names something in your files, fix it, or say why it "
        "is not a defect.\n"
        "4. Run the checks again -- your unit's and the whole-tree one -- then reply "
        "and finish. Say in the reply what works now and what is still missing. If the "
        "whole tree would not import when you started, try it again now: its owner "
        "worked in this pass too, and once it imports you can test what you could not "
        "test before.\n\n"
        f"You have {_minutes(seconds)} in this session. Land what matters most first.\n\n"
        "The rules of your first letter hold: edit only your files, do not edit test "
        "files, do not install packages.\n\n"
        "# The tree as it stands now\n"
        f"{_tree_note(check)}\n\n"
        "# Reports from your team that name your files\n"
        + (others or "None of the other writers named your files in their replies.\n\n")
        + "\n# Your unit, as your first letter gave it\n"
        + str(first_letter or "").rstrip()
        + "\n"
    )


def second_pass_single(task, ending, check, seconds=900):
    """The second letter of a team of one writer: the task again, behind how its first
    session ended and the visible check on the tree as it stands."""
    return (
        "Second pass. Everything the first session wrote is in the working tree.\n\n"
        f"Your first session {ending}\n\n"
        "In this fresh session, go through the task again on the tree as it is. For "
        "everything the task and its specification document -- every function, class "
        "and option -- run it and compare with what is documented; finish what is "
        "missing, half-written or wrong. Run the whole-tree check below when you "
        "start, and once more before you finish if it did not pass then; if the task "
        "below names a test command, run that too. Then reply and say what works now "
        "and what is still missing.\n\n"
        f"You have {_minutes(seconds)} in this session. Land what matters most first.\n\n"
        "# The tree as it stands now\n"
        f"{_tree_note(check, single=True)}\n\n"
        "# Task\n"
        + str(task or "").rstrip()
        + "\n"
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


# How long the workers are told to claim for; the director sets it from `lease_seconds`.
LEASE_SECONDS = 600


# v0.1.2: the board's record is the team's shared context. The tools were always there; the
# letters never named them, so a worker neither read the others' findings nor left its own.
TEAM_NOTES = (
    "\n# What the team knows\n\n"
    "Every claim, finish and note is on the board's record. Before you choose what to try, read "
    "it: `board_entries(kinds=\"FACT,FAIL,PATCH,NOTICE\")` for the notes, `board_status` for an item's "
    "evidence. A FAIL is a path someone already walked; a FACT is something that was checked; "
    "a NOTICE from the director names the team's best result so far (TEAM BEST), where it "
    "is, and when the best has stopped moving (PLATEAU). If the team best is well above "
    "your unit, you may copy it and go on from it; if your unit is already close, keep your "
    "own construction -- every lane copying the same best leaves one shape to polish. "
    "Combining parts of two distinct good results or trying a different construction is "
    "worth more than a copy.\n\n"
    "Leave notes as you go, with `board_note(kind, text, evidence, detail)`: `FACT` for "
    "something you checked (the command and its result as `evidence`), `FAIL` for what you "
    "tried and how it failed, `PATCH` for a change you made (with its evidence), `NOTICE` for "
    "anything else the team should know. `text` is one line of at most 300 characters, the "
    "detail goes in `detail`. Write one when you learned something another worker needs; a "
    "note that repeats the record is noise.\n"
)

TEAMSPACE_NOTE = (
    "\n# Shared main, tools and messages (team space)\n\n"
    "- `.pulsing/main/` holds the team's merged best (`MANIFEST.json` + `files/`). Read it or "
    "pull it into your unit at any time: `python3 .pulsing/bin/pulsing_main.py status` / "
    "`python3 .pulsing/bin/pulsing_main.py pull <unit> --as <role>` (copies main's result "
    "files into your unit; add `--program` to also take its search program). The director "
    "updates main only after the verifier accepted a better result -- you do not need to wait "
    "for a letter to start from it.\n"
    "- `.pulsing/tools/` is the shared engine shelf: when you write a reusable search script "
    "or helper, save it as `.pulsing/tools/<role>_<name>.py` (never edit another worker's "
    "file) and mention it in a board note; other workers can read or import it.\n"
    "- `.pulsing/branches/<role>/` is your private branch directory: prototype new tools, "
    "ideas and risky changes there before moving anything verified into your lane or the "
    "tools shelf.\n"
    "- Task wall (self-organized work): if you see a direction, tool or repair that deserves "
    "its own worker, one-line CLI: `python3 .pulsing/bin/pulsing_task.py propose --as <role> "
    "--kind research|tool|fix --name <name> --brief \"...\"` (or board_open "
    "`tool:<name>` / `research:<name>` directly), then claim it with `board_claim(task, "
    "ttl_seconds=10800)` (you may hold your lane and one extra item). "
    "For a tool, finish `tool:<name>` with evidence and a file artifact "
    "`{\"kind\":\"file\",\"ref\":\".pulsing/branches/<role>/<name>.py\"}`; the director runs "
    "a CI check and merges passing tools into `.pulsing/tools/<role>_<name>.py`, reopening "
    "a failing one. For `research:<name>`, explore a new construction family/direction in "
    "your branch, write a FACT/PATCH note with the result, and finish the item.\n"
    "- Mailbox PR/CI (v0.1.19): submit a change in one line instead of editing shared files "
    "directly. Result: `python3 .pulsing/bin/pulsing_pr.py propose --as <role> --kind result "
    "--target lanes/lane-03.json --file .pulsing/branches/<role>/cand.json` (add "
    "`--program-target lanes/lane-03.py --program-file .pulsing/branches/<role>/lane-03.py` "
    "to include the program). Tool: `python3 .pulsing/bin/pulsing_pr.py propose --as <role> "
    "--kind tool --name <name> --file .pulsing/branches/<role>/<name>.py`. The CLI stores the "
    "candidate in `.pulsing/objects/<sha256>`, writes the manifest and sends the `verifier` "
    "mail automatically (file fallback if mailbox is offline); the director runs CI on an "
    "isolated copy, merges only on pass, and sends a verdict + wake. Raw mail_send JSON (proposal:result / proposal:tool) is "
    "still accepted as a fallback.\n"
    "- To ask another worker for a result, program or half-recipe, use the mailbox tool "
    "`mail_send(to=\"<their_role>\", subject=\"request\", body=\"your text\", "
    "idempotency_key=\"<a new unique string>\")`; the message goes into their durable "
    "mailbox and the director delivers it to them as a nudge (`mail_list` shows your own "
    "inbox). `python3 .pulsing/bin/pulsing_msg.py <your_role> <their_role> \"text\"` stays "
    "as a file fallback.\n"
)


def emergent_letter(task, parts, role, worktree, cfg, check=""):
    """The one letter of an emergent worker. It is task-agnostic: the task pack
    supplies TASK.md, split.json and optional task.toml hooks; the core supplies the
    board protocol and generic verification wording."""
    units = "\n".join(
        f"- `unit:{part['name']}` — {part.get('brief', '').strip()}\n"
        f"  Files: {', '.join(part['files'])}"
        for part in parts
    )
    seconds = int(cfg.get("writer_timeout_secs") or 2400)
    feedback = (check or cfg.get("feedback_command") or "").strip()
    check_all = (cfg.get("check_all_command") or "").strip()
    check_hint = (cfg.get("check_hint") or "").strip()
    contract_file = (cfg.get("contract_file") or "CONTRACT.md").strip()
    protected = (cfg.get("protected_paths") or "").strip()
    contract_brief = (cfg.get("contract_brief") or "").strip() or (
        f"Read the task and the repository. Write {contract_file} at the root with the "
        "module boundaries, public interfaces, and the build and check commands. "
        "Do not implement the units."
    )
    land_note = (cfg.get("land_note") or "").strip() or (
        "Put a working artifact in your unit's files early (a small valid version is "
        "better than none), run the gate command, then improve it step by step. A unit "
        "with no valid output at the deadline scores nothing; scratch files in /tmp are "
        "not collected. Do not spend the whole budget probing before landing something."
    )
    prompt_note = (cfg.get("prompt_note") or "").strip()
    commands = [line for line in (check_all, feedback, check_hint) if line]
    check_block = (
        "\n# Gates you can run yourself\n\nThe gate commands are part of the task, "
        "not the coordinator's hidden test. Run them before finishing an item.\n\n```\n"
        + "\n".join(commands) + "\n```\n"
        if commands else ""
    )
    protected_rule = (f"Never edit protected paths: {protected}. " if protected else "")
    note_block = ("\n# Task notes\n\n" + prompt_note + "\n") if prompt_note else ""
    gate_note = (
        "\n# Writing the tree\n\nShell commands cannot write the repository here (a write "
        "fails with `Read-only file system`): only "
        + ("the tools `edit_replace`, `edit_write` and `edit_append` " if cfg.get("edit_tools")
           else "`mx_replace`, `mx_edit` and `mx_append` ")
        + "change it, and only for a file of the item you hold. Scratch files go to /tmp.\n"
        if cfg.get("sandbox_edit_socket")
        else ""
    )
    text = (
        "# Emergent team: the board is the work list\n\n"
        f"You are `{role}`. The team shares one working tree: `{worktree}`.\n"
        "No coordinator assigns work. Every item is claimed before it is edited and "
        "finished with evidence; a claim you do not hold is someone else's. The board "
        "already lists the items below; if one is missing, open it with the exact name "
        "and brief (opening the same item with the same brief is a no-op).\n\n"
        "# Task\n\n" + str(task or "").rstrip()
        + "\n\n# Work items\n\n"
        + ("" if cfg.get("skip_contract") else f"- `contract` — {contract_brief}\n")
        + units
        + "\n- `integrate` — All units are complete. Run the full gate, fix cross-unit "
        "failures in the smallest set of files, and keep improving until your session is "
        "nearly out of time or a full pass is clean. Finish with the final exit code and "
        "the tail of the last output.\n"
        + "\nThe coordinator opens `review:<area>` items when the units settle: each "
        "audits one area against the task while `integrate` runs. Claim them before "
        "replying DONE.\n"
        + check_block + "\n# Land and iterate\n\n" + land_note + "\n"
        + gate_note + note_block + TEAM_NOTES
        + (TEAMSPACE_NOTE if cfg.get("teamspace") else "") + "\n# Your loop\n\n"
        "1. Call `board_tasks` first. Claim an open item with "
        "`board_claim(task, ttl_seconds=" + str(LEASE_SECONDS) + ")`.\n"
        + (
            "   - If the claim fails, another worker owns it: look at `board_tasks` once more\n"
            "   and claim another open item; when none is open for you, go to step 5.\n"
            if cfg.get("idle_stops")
            else "   - If the claim fails, another worker owns it: claim another open item, or "
            "sleep 20 seconds and look again. Do not wait on one item.\n"
        )
        + (
            "   - `contract` and the units may be claimed in any order, and a unit somebody "
            "handed in may be open again for another pass: take it. `integrate` may be claimed "
            "whenever it is open. Never edit a file another worker owns.\n"
            if cfg.get("keep_improving") else
            "   - `contract` and the units may be claimed in any order. Claim `integrate` "
            "only when `board_tasks` shows every `unit:*` completed or failed. Never claim "
            "it while a unit is open or claimed, and never edit a file another worker owns: "
            "an integration finished before the units land is opened again.\n"
        ) +
        "   - If a claim reports `attempt 2` or more, the file already has work in it: "
        "read it first, keep what behaves correctly, and patch only what is broken.\n"
        "2. Do the work in the files named by the item. Edit only those files (for "
        "`contract`, only `" + contract_file + "`; for `integrate`, cross-unit files). "
        + protected_rule + "Do not edit the board's files.\n"
        "3. For a long item, call `board_renew(task, token, ttl_seconds=" + str(LEASE_SECONDS) + ")` every "
        "few minutes and always renew when the lease has two or three minutes left. A lease "
        "that runs out returns the item to the open list; whoever takes it over must patch, not rewrite.\n"
        "4. Finish with `board_finish(task, token, evidence=\"...\", artifacts=[...])`. "
        "A completed item needs evidence or an artifact; for a file pass "
        "`{\"kind\":\"file\",\"ref\":\"path\",\"sha256\":\"<64 hex>\"}`. Text evidence "
        "is enough when the artifact is not convenient. A `unit:*` or `integrate` finish is "
        "refused unless it carries a `test` artifact with exit 0; run your visible gate and "
        "pass that command as both ref and command. Do not chase a hidden acceptance suite.\n"
        "5. Go back to step 1. If there is no open item:\n"
        + (
            "   - if some `unit:*` is still claimed, end your turn with the single line `IDLE`\n"
            "   and the board counts. The director sends you a new turn when an item is free.\n"
            if cfg.get("idle_stops")
            else "   - if some `unit:*` is still claimed, sleep 20 seconds and check again;\n"
        )
        + "   - if every `unit:*` is completed and `integrate` is open, claim it;\n"
        "   - if a `review:*` item is open, claim it;\n"
        + (
            "   - if nothing is open, end your turn with the single line `IDLE` and the board "
            "counts: the director puts a unit back on the list as soon as there is room for "
            "one, and sends you a new letter then. Never reply `DONE`: this run is "
            "fixed-length.\n"
            if cfg.get("keep_improving") else
            "   - if `integrate` and every `review:*` are completed, reply `DONE` with the "
            "board counts. Do not reply DONE while any unit is still claimed.\n"
        )
        + (
            "   A message that calls no tool ends your turn; never end to wait.\n\n"
            if cfg.get("idle_stops") else
            "   A message that calls no tool ends your session: to wait, run `sleep 20` as a "
            "shell command and look at the board again.\n\n"
        )
        + f"You have {seconds} seconds in this session. Land what matters most first.\n"
    )
    return _resident_text(text)


# `idle_stops` (patch_ph12.py): a worker with nothing it may claim ends its session with the line
# `IDLE` instead of polling the board every 20 seconds -- each poll is a model turn on the replica
# the busy workers share. The director starts a new session for the role as soon as an item can
# be taken (the continuation letter below); run_emergent sets the flag from the configuration.
IDLE_STOPS = False
RESIDENT_MODE = False


def _resident_text(text):
    """Rewrite one-shot wording when workers are resident app-server sessions."""
    if not RESIDENT_MODE:
        return text
    return (
        text
        .replace("ends your session", "ends your turn")
        .replace("The director starts a new session for you", "The director keeps this session alive and sends you")
        .replace("Your previous session ended", "Your previous turn ended")
        .replace("your session ended", "your turn ended")
    )
IDLE_CONTINUE = (
    "A message that calls no tool ends your session. Never write a progress note "
    "and never say that you are waiting. When there is no item you may claim now, end "
    "your turn with the single line `IDLE` and the board counts: the director starts a "
    "new session for you as soon as an item can be taken. When the board is complete, "
    "reply `DONE` with the board counts.\n"
)


def emergent_continue(role, worktree, left):
    """The letter a worker gets when its session ended while the board still had open
    items. A turn ends whenever the model writes without calling a tool; that is not
    the end of the work. `left` is the list of open items after the claims of ended
    sessions were put back."""
    names = "\n".join(f"- `{name}`" for name in left)
    if FAST_TEAM:
        # `fast_team` (patch_ph18.py): the same three calls as the first letter
        return FAST_CONTINUE.format(role=role, worktree=worktree, names=names, lease=LEASE_SECONDS)
    text = (
        "# Continue: the board is not finished\n\n"
        f"You are `{role}`. The team shares one working tree: `{worktree}`. Your "
        "previous session ended while these items were still open (claims held by "
        "ended sessions are put back, so they are claimable again):\n"
        f"{names}\n\n"
        "Call `board_tasks`, claim one of them with `board_claim(task, "
        "ttl_seconds=" + str(LEASE_SECONDS) + ")`, do the work in the files the item names, finish it with "
        "`board_finish(task, token, evidence=..., artifacts=[...])`, and take the next "
        "open item until `board_tasks` shows none. The rules of the first letter still "
        "apply: claim only `integrate` when every `unit:*` is completed, renew the "
        "lease on a long item, edit only the item's files. Read the team's notes before "
        "you choose what to try (`board_entries(kinds=\"FACT,FAIL,PATCH,NOTICE\")`), and write one "
        "(`board_note`) when you learned something.\n\n"
        + (IDLE_CONTINUE if IDLE_STOPS else (
        "A message that calls no tool ends your session. Never write a progress note "
        "and never say that you are waiting: to wait, run `sleep 20` and look at the "
        "board again. When the board is complete, reply `DONE` with the board counts.\n"
        ))
    )
    return _resident_text(text)


def emergent_improve(role, worktree, passes):
    """The letter of a pass over work that is already complete (`keep_improving`, v0.1.2).
    `passes` is {item: the number of the pass it is open for}. Every unit passed its gate;
    the pass is to make its result better by the task's own measure, and to leave it no worse."""
    names = "\n".join(f"- `{name}` (pass {number})" for name, number in passes.items())
    text = (
        "# Another pass: the work is complete, make it better\n\n"
        f"You are `{role}`. The team shares one working tree: `{worktree}`. These items were "
        "completed and passed their gate. The run is fixed-length, and the board puts a unit "
        "back on the list as soon as there is room for it. Open now:\n"
        f"{names}\n\n"
        "Take one -- a unit you worked on before, if it is among them: you know its files. "
        "This is not a repair. Keep what is there working and make the result better by the "
        "task's own measure (the task says what better means). Before you choose what to try, "
        "read the item's files, its evidence (`board_status`) and the notes of the team "
        "(`board_entries(kinds=\"FACT,FAIL,PATCH,NOTICE\")`). You may read every file of the tree: a "
        "better result found in another unit's files may be your starting point, copied into "
        "the files of the unit you hold -- but only when your unit is well below it. The board "
        "state below names the team's best so far (the TEAM BEST line) and the unit that holds "
        "it. If your unit is already close to the team best, do not collapse into a copy: "
        "keep your own construction, combine parts of two distinct good results, or try a "
        "different construction family. Do not stop at a copy -- a pass that ends at the same "
        "score as the team best is not a gain; keep searching for a better construction. "
        "Every improvement of the team best is broadcast on the board as a NOTICE "
        "(`board_entries(kinds=\"FACT,FAIL,PATCH,NOTICE\")`); a PLATEAU NOTICE means the team "
        "best has stopped moving and local polishing is likely exhausted.\n\n"
        "Then claim the item with `board_claim(task, ttl_seconds=" + str(LEASE_SECONDS) + ")`, "
        "work in its files, run its gate, and finish it with evidence (`board_finish`) exactly "
        "as in your first letter; renew the lease on a long pass; take the next open item "
        "until none is left. The rules of the first letter hold: edit only the files of the "
        "item you hold, never the task's protected files.\n\n"
        "- A pass leaves the item no worse than it found it. If what you tried did not beat "
        "what was there, put the previous version back before you finish and say so in the "
        "evidence.\n"
        "- Write notes for the team as you go (`board_note`): what worked, what did not and "
        "why. Another worker's FAIL saves the team that dead end.\n\n"
        "A message that calls no tool ends your turn; never end to wait. When no item is open, "
        "end your turn with the single line `IDLE` and the board counts: the director sends "
        "you a new letter when a unit is put back. Never reply `DONE`: this run is "
        "fixed-length.\n"
    )
    return _resident_text(text)


def emergent_checkpoint(role, worktree, held):
    """v0.1.8: the letter of a turn checkpoint. The worker's long turn was paused at a fixed
    interval; it keeps the items it holds and gets the board as it stands now, so it can
    re-decide (continue its own line / start from the team best / combine a distinct result /
    try another construction) with the time that is left."""
    holds = ", ".join("`%s`" % h for h in held)
    return _resident_text(
        "# Checkpoint: your turn was paused, go on\n\n"
        f"You are `{role}`. The team shares one working tree: `{worktree}`. Your long turn was "
        "paused for a checkpoint so you can see the board as it stands now. You still hold: "
        f"{holds}. Do not claim an item you already hold; keep working in its files, run its "
        "gate, finish it with evidence (`board_finish`) exactly as your first letter says, "
        "then take the next open item.\n\n"
        "Before you continue, read the board state below (the TEAM BEST line and the passes "
        "that were kept or put back) and the notes written since your last letter. Ask "
        "yourself whether the line you are on is still the best use of the time left. If your "
        "unit is well below the team best, starting from it is allowed; if your unit is close, "
        "keep your own construction or combine it with a distinct result from another lane or "
        "from the archive; if a PLATEAU notice says the team best has stopped moving, a "
        "different construction family or a restart from a different seed may be worth more "
        "than more +2 patches of the same result. Write a note (`board_note`) when a finding "
        "changes what the team should try, then go on.\n\n"
        "A message that calls no tool ends your turn; never end to wait. Never reply `DONE`: "
        "this run is fixed-length.\n"
    )


def emergent_nudge(role, worktree, held, reason):
    """v0.1.9: the letter of an event wake (a nudge queued by the director for this worker).
    The worker keeps what it holds and sees why it was woken plus the current board state."""
    holds = ", ".join("`%s`" % h for h in held) if held else "no item"
    return _resident_text(
        "# A nudge from the director\n\n"
        f"You are `{role}`. The team shares one working tree: `{worktree}`. Your turn was "
        "paused because the director queued a nudge for you:\n\n"
        f"  {reason}\n\n"
        f"You still hold: {holds}. Do not claim an item you already hold; keep working in its "
        "files, run its gate, finish it with evidence (`board_finish`), then take the next "
        "open item as your first letter says. Read the board state below (TEAM BEST, the "
        "archive of distinct near-best results, the notes written since your last letter). "
        "If the nudge says your unit lags the team best, consider starting from it or from "
        "an archived shape; if it says the team best has stopped moving, a different "
        "construction family or a restart from a different seed may be worth more than more "
        "+2 patches of the same result.\n\n"
        "A message that calls no tool ends your turn; never end to wait. Never reply `DONE`: "
        "this run is fixed-length.\n"
    )


EMERGENT = """You are one worker of an emergent team. Start working at once: no greeting, no questions.

This prompt carries your letter. Claim it before you work, then follow the loop in the
letter: claim items from the board, do them, finish them with evidence, and take the
next one. Your turn is not over after one item -- the letter says when the board is
done. Do not call mail_reply or mail_finish after a single item. The director may end
your turn right after you finish a unit and hand you a fresh letter with the current
board state; everything you wrote in the tree is kept.

Rules: stay inside the repository; do not install packages; do not edit existing test
files. Work only from the task, the repository and the board.

Edit files with the helper commands of your own tooling -- the `apply_patch` tool, or
ordinary shell commands (`cat > PATH <<'EOF' ... EOF`, `python3 - <<'PY' ... PY`): the
working tree is writable. Keep scratch files in /tmp, not in the repository.

A message that calls no tool ends your session. Never write a progress note and never
say that you are waiting for another worker: to wait, run a shell command (`sleep 20`)
and look at the board again. Your turn ends only when the letter says the board is
done.

# Using the mailbox and the board
1. mail_claim(message_id="{message_id}"). Keep the claim token.
2. The board tools (board_tasks, board_claim, board_renew, board_finish, board_status)
   are in the letter's loop. Use them; do not keep a claim you are not working on.
3. When the letter's loop says the board is done, call
   mail_reply(message_id="{message_id}", body=<"DONE" and the board counts>,
   idempotency_key=<a new uuid>) and mail_finish(message_id, claim_token,
   outcome="completed", result=<the same summary>).
"""


TOOLS_SECTION = """Edit files with the tools `edit_replace`, `edit_write` and `edit_append` of the
pulsing-board server, not with `sed -i`, a heredoc redirect or git: shell commands cannot
write the repository.

To fill a stub, call `edit_replace(path, code)` once per definition: `path` is the file
(relative to the repository root) and `code` the whole new definition, from its `def` line
to its last line, indented as it is in the file. It replaces the definition of that name,
however its first line was written before. When several classes in the file define the same
name, add `qual` (like `LRUCache.get`).

`edit_write(path, code)` writes a whole new file; `edit_append(path, code)` adds at the end
of one. The shell commands `mx_replace PATH <<'EOF' ... EOF`, `mx_edit` and `mx_append` do
the same.

"""


EMERGENT_TOOLS = (                 # the same prompt, with the edits as tools (`edit_tools`)
    EMERGENT[:EMERGENT.index("Edit files with the helper commands")]
    + TOOLS_SECTION
    + EMERGENT[EMERGENT.index("A message that calls no tool ends your session."):]
)
# The two prompts with the waiting paragraph of `idle_stops` (patch_ph12.py). The paragraph is
# replaced; when it is not there exactly once -- the text was changed since -- the worker gets
# the old paragraph, never a broken prompt.
_POLL_PARAGRAPH = (
    "A message that calls no tool ends your session. Never write a progress note and never\n"
    "say that you are waiting for another worker: to wait, run a shell command (`sleep 20`)\n"
    "and look at the board again. Your turn ends only when the letter says the board is\n"
    "done.\n"
)
_IDLE_PARAGRAPH = (
    "A message that calls no tool ends your session. Never write a progress note and never\n"
    "say that you are waiting for another worker. When there is no item you may claim (nothing\n"
    "is open, or only items that are not yours to take yet), do not poll: end your turn with\n"
    "the single line `IDLE` and the board counts. The director starts a new session for you\n"
    "as soon as an item can be taken. Your turn ends when the letter says the board is done,\n"
    "or with `IDLE`.\n"
)
EMERGENT_IDLE = EMERGENT.replace(_POLL_PARAGRAPH, _IDLE_PARAGRAPH) \
    if EMERGENT.count(_POLL_PARAGRAPH) == 1 else EMERGENT
EMERGENT_TOOLS_IDLE = EMERGENT_TOOLS.replace(_POLL_PARAGRAPH, _IDLE_PARAGRAPH) \
    if EMERGENT_TOOLS.count(_POLL_PARAGRAPH) == 1 else EMERGENT_TOOLS


def emergent_prompt(role, letter_id=None, body=None, edit_tools=False):
    """The emergent worker's instruction: the mailbox claim, then the board loop that
    the letter carries. Unlike WRITER, it does not stop after one item."""
    if globals().get("IDLE_STOPS"):  # `idle_stops` (patch_ph12.py)
        text = (globals().get("EMERGENT_TOOLS_IDLE") if edit_tools else globals().get("EMERGENT_IDLE"))
    else:
        text = EMERGENT_TOOLS if edit_tools else EMERGENT
    if globals().get("FAST_TEAM"):        # `fast_team` (patch_ph19.py): the letter's three calls are the loop
        text = fast_prompt()
    text = text.replace('("writer")', f'("{role}")')
    if letter_id:
        text = text.replace("{message_id}", str(letter_id))
        text += "\n# Your letter\n\n" + str(body or "").rstrip() + "\n"
    if globals().get("KEEP_IMPROVING"):     # `keep_improving` (v0.1.2): a fixed-length run has no DONE
        text += ("\n# The run is fixed-length\n\nNever reply DONE. When no item is open, end your "
                 "turn with the single line `IDLE`; the board is opened again for another pass "
                 "while the budget lasts, and the director sends you a new letter then.\n")
    return _resident_text(text)


# `fast_team` (patch_ph18.py): the letter of a worker of the fast team. A unit costs three calls -- the
# claim (its answer holds the unit's files), board_submit (the edits and the checks; the board applies,
# runs and finishes), the next claim -- where the emergent flow took twelve to forty-nine: reading the
# files, one call per definition for the edit tools, the evidence, the hand-in thrown back for its form.
# run_emergent sets FAST_TEAM; the continuation letter then follows the same flow.
FAST_TEAM = False
# `fast_team` (patch_ph19.py): the instruction of a fast worker. The emergent one tells the worker to change
# files with edit_replace, one call per definition, to finish with evidence and to call board_finish; in m3g1 a
# worker followed it -- nine edit_replace calls, then board_finish -- while its letter said one board_submit.
# Here the three calls of the letter are the loop and board_submit is the way to change a file.
_FAST_HEAD = """You are one worker of a fast team. Start working at once: no greeting, no questions.

This prompt carries your letter. Claim it before you work, then follow the letter's three calls:
claim one item (board_claim), hand it in with one call (board_submit), and follow `next` in
the answer. Your turn is not over after one item -- the letter says when the board is done.
Do not call mail_reply or mail_finish after a single item.

Rules: stay inside the repository; do not install packages; do not edit existing test
files. Work only from the task, the repository and the board.

Files are changed by the `edits` of board_submit, as your letter shows: shell commands
cannot write the repository.

A hand-in that is not finished comes back with what is missing: hand in again with it
(board_submit with what changed). Do not give an item back with board_release while your edits
are in it: the board refuses that once and repeats what the last answer asked for.

Checks that failed in your last hand-in are run again in your next one until they pass or you
send a new check for the same definition; the checks that passed are run again too. So hand in
again with the edits that changed and the checks that are new or mended. Keep every definition a
file had when you claimed it: a new version of a class keeps the methods that were already written.

`edits` and `checks` are JSON arrays, not the text of one. In a check keep single quotes inside, as the
letter shows (then nothing needs a backslash); for double quotes use the letter's quoted here-document.

"""
_FAST_WAIT_IDLE = (
    "A message that calls no tool ends your session. Never write a progress note and never\n"
    "say that you are waiting for another worker. When there is no item you may claim (nothing\n"
    "is open, or only items that are not yours to take yet), do not poll: end your turn with\n"
    "the single line `IDLE` and the board counts. The director starts a new session for you\n"
    "as soon as an item can be taken. Your turn ends when the letter says the board is done,\n"
    "or with `IDLE`.\n"
)
_FAST_WAIT_POLL = (
    "A message that calls no tool ends your session. Never write a progress note and never\n"
    "say that you are waiting for another worker: to wait, run a shell command (`sleep 20`)\n"
    "and look at the board again. Your turn ends only when the letter says the board is\n"
    "done.\n"
)
_FAST_END = """

# Using the mailbox and the board
1. mail_claim(message_id="{message_id}"). Keep the claim token.
2. The board tools (board_claim, board_submit, board_tasks, board_status) are in the
   letter's loop. Use them; do not keep a claim you are not working on.
3. When the letter's loop says the board is done, call
   mail_reply(message_id="{message_id}", body=<"DONE" and the board counts>,
   idempotency_key=<a new uuid>) and mail_finish(message_id, claim_token,
   outcome="completed", result=<the same summary>).
"""


def fast_prompt():
    """The instruction of a fast worker (`fast_team`, patch_ph19.py): the head, then how to wait -- with
    `idle_stops` a worker with nothing to claim ends its turn with IDLE, otherwise it waits with a shell
    command --, then the mailbox and the board."""
    return _FAST_HEAD + (_FAST_WAIT_IDLE if globals().get("IDLE_STOPS") else _FAST_WAIT_POLL) + _FAST_END


# The two forms of a check, shown in the letter as the model is to write them (patch_ph19.py)
FAST_CHECK_ONE = "\"python3 -c \\\"from pkg.mod import add; assert add(1, 2) == 3; print('add ok')\\\"\""   # `patch_ph20.py`: a check asserts
FAST_CHECK_HEREDOC = ("\"python3 - <<'PY'\\nfrom pkg.mod import add\\nassert add(1, 2) == 3\\n"
                      "assert add(-1, 1) == 0\\nprint('add ok')\\nPY\"")
FAST_CONTINUE = (
    "# Continue: the board is not finished\n\n"
    "You are `{role}`. The team shares one working tree -- your working directory. Your previous session ended "
    "while these items were still open (claims held by ended sessions are put back, so they are "
    "claimable again):\n{names}\n\n"
    "The rules of the first letter still apply, in the same three calls: `board_claim(task, "
    "ttl_seconds={lease})` -- the answer holds the token and the item's files --, then one "
    "`board_submit(task, token, edits=[...], checks=[...])`, then follow `next` in the answer. "
    "When no item is open for you, end your turn with the single line `IDLE`; when the board is "
    "complete, end with the single line `DONE`.\n"
)


def fast_letter(task, parts, role, worktree, cfg, check="", first=""):
    """The one letter of a fast worker (`fast_team`, patch_ph18.py): the board is the work list, and a
    unit is one claim and one `board_submit`. `first` is the unit this worker starts with, so that the
    workers do not all claim the same one."""
    units = "\n".join(
        f"- `unit:{part['name']}` — {part.get('brief', '').strip()[:400]}\n"
        f"  Files: {', '.join(part['files'])}"
        for part in parts
    )
    seconds = int(cfg.get("writer_timeout_secs") or 2400)
    lease = int(cfg.get("lease_seconds") or LEASE_SECONDS)
    check = (check or "").strip()
    # With the team's edit broker the tree is read-only for shell commands; say so, or the worker
    # takes the failed write for a broken repository.
    gate_note = (
        "\n- Shell commands cannot write the repository here (a write fails with `Read-only file "
        "system`): the edits of board_submit are the only way to change it. Scratch files go to /tmp.\n"
        if cfg.get("sandbox_edit_socket") else "\n"
    )
    check_block = "\n# The check (for `integrate`)\n\n```\n" + check + "\n```\n" if check else ""
    # `patch_ph19.py`: the second pass is spoken of only when the configuration opens its items
    reviews = bool(cfg.get("keep_working") and cfg.get("stop_when_done"))
    name = first or (parts[0]["name"] if parts else "NAME")
    # `patch_ph19b.py`: the name the worker has for the tree (inside its sandbox /repo; in x3f1 a worker went
    # looking for the host path of the letter)
    tree = "/repo" if cfg.get("sandbox") == "bwrap" else worktree
    thorough = bool(cfg.get("fast_thorough"))      # `patch_ph25.py`: the units' hand-ins are thorough too
    return (
        "# Fast team: claim, write, hand in\n\n"
        f"You are `{role}`. The team shares one working tree: `{tree}` -- your working directory. The board lists the units "
        "below; nothing is assigned -- a claim makes a unit yours, and `board_submit` hands it in.\n\n"
        "# Task\n\n"
        + str(task or "").rstrip()
        # `patch_ph24.py`: what the repository is -- the fast team stayed under the tests on the corner cases
        # (mini3: 183 of 201 three times) while the single agent, which reads the repository first, did not
        + "\n\n# What this is\n\n"
        "This repository is the source tree of a published library. The definitions you write are the "
        "library's own, and its tests were written for the original code: write them the way its authors "
        "did -- you know this library --, complete with the cases its docstrings name (the exceptions "
        "raised, empty and missing values, the order of results), not a new implementation that fits one "
        "example.\n"
        + "\n\n# The units\n\n"
        + units
        + "\n\n`integrate` (the check on the whole tree) is opened once every unit is completed"
        + ("; `review:<unit>` items (a second look at one unit) are opened while the time lasts" if reviews else "")
        + ".\n\n"
        "# Your calls -- start with `unit:" + name + "`\n\n"
        "1. Claim one item: `board_claim(task=\"unit:" + name + "\", ttl_seconds=" + str(lease) + ")`. The answer is "
        "one text: the token, the item's brief, and the packet -- the item's files as they are now, with "
        "the stubs (`raise NotImplementedError`) and their docstrings, what SPEC.md says of them, and where "
        "the project's other files use them. You need not read the files; look further only when something "
        "is unclear (`sed -n 'A,Bp' PATH`).\n\n"
        "2. Write the code and hand it in with one call:\n\n"
        "   board_submit(task=\"unit:" + name + "\", token=\"<the token from the claim>\", edits=[...], checks=[...])\n\n"
        "   - `edits`: one object per definition: {\"path\": \"pkg/mod.py\", \"code\": \"<the whole new "
        "definition, from its `def` (or `class`) line to its last line>\", \"qual\": \"Class.name\"}. `qual` "
        "only for a method that several classes of the file define. To add or change other text (an import, "
        "a line), `code` may hold a block: `<<<<<<<`, the exact old text, `=======`, the new text, `>>>>>>>`.\n"
        "   - How a definition behaves is decided by the project, not by its name: the stub's docstring, "
        "the lines under `where the project's other files use these definitions` in the packet, and -- "
        "when its result is handed on to another function of the project -- that function (`sed -n "
        "'A,Bp' PATH` shows it). Write what they ask for, the documented examples included, not a quick "
        "substitute that fits one example" + ("; the corner cases of the docstrings included: this item is yours "
        "alone until it is right." if thorough else "; the corner cases are the second pass's (below).") + "\n"
        "   - `checks`: short commands, run by the board from the repository root -- in a scratch copy of "
        "it, so a check may create a file there --, each calling what you wrote on an input, asserting "
        "what must come out and printing a line. The simplest form keeps single quotes inside: " + FAST_CHECK_ONE + ". For more "
        "than one line, or double quotes, use a quoted here-document, where nothing needs a backslash: "
        + FAST_CHECK_HEREDOC + ". Every definition of the item must be called by one of them: the documented "
        "example and an edge case each (an empty input, a missing key, an iterator where a list is "
        "accepted, a boundary value)" + ("; one with an `assert` for each corner case of a docstring. The values a document "
        "holds are not always of the kind the first example shows: for each definition that reads into a "
        "value, hand in one more check where that value is of another kind -- a number where a dict, a string "
        "or a list was expected; None; a key that is missing -- and assert what the docstring promises "
        "(usually that nothing matches; never an exception the docstring does not name); for one whose "
        "result is hashed, compared or kept, one check that does that with it. The library's own tests "
        "are the model: you know the ones its authors wrote for these definitions -- write those. "
        "Every check "
        "asserts what must come out: one that only prints does not count. Do not run your checks one by one in "
        "the shell before you hand in -- hand them in, the board runs them and shows what each printed; a check "
        "may itself be wrong (an escaped quote, a doubled backslash), then mend the check." if thorough else
        ". The values a document holds are not always of the kind the first example shows: for a definition "
        "that reads into a value, one more check where that value is of another kind (a number where a dict "
        "was expected, None, a key that is missing); for one whose result is hashed, compared or kept (a query "
        "object), one check that does that with it. The library's own tests are the model: you know the ones "
        "its authors wrote for these definitions -- write those. A check that asserts what must come out "
        "proves more than one that only prints; in a `review:*` item only a check that asserts counts.") + "\n"
        "   - A long text needs no backslash: write it to a file under /tmp with a quoted here-document (cat >\n"
        "     /tmp/query.py <<'EOF' ... EOF) and hand it in by name: {\"path\": \"pkg/mod.py\", \"from_file\":\n"
        "     \"/tmp/query.py\"}; a check the same way: {\"from_file\": \"/tmp/check_hash.py\", \"names\": [\"__hash__\"]}\n"
        "     (the names: the definitions it calls). A whole class may come as one text (`class Query:` from its line\n"
        "     to its last): each method in it replaces its own, the methods the text does not have stay.\n"
        "   - An item of many definitions (a whole file to write): write the new file under /tmp this way and hand it in by\n"
        "     name -- do not put its text into the call, where a long text loses its last bracket or a backslash. When a new\n"
        "     version of the file lacks a definition the file had, the board writes the definitions of this item out of it\n"
        "     one by one and leaves the other definitions of the file as they are. A method of a class's text "
        "     that the class of the file does not have is not written -- to add one, use the block form (`<<<<<<<`, "
        "     `=======`, `>>>>>>>`) on the class's last lines.\n\n"
        "   The board applies the edits, runs the checks itself and finishes the item when they pass. "
        "Otherwise the answer says what failed (a refused edit, a stub left, a syntax error, a check's "
        "output, a definition no check calls -- in a review: one no check asserts): fix it and call "
        "board_submit again with only what changed -- "
        "the edits that are different (edits=[] when the code is right; what was applied stays in the "
        "tree) and the checks that are new or mended -- a check that passed in an earlier hand-in of the same item "
        "is run again by the board.\n\n"
        "3. Follow `next` in the answer: claim the item it names (a unit, `integrate`, a `review:*`); for "
        "`integrate` hand in board_submit(task=\"integrate\", token=..., edits=[], checks=[\"<the check "
        "below>\"]) -- with edits when something is broken across units; for a `review:*` item the packet "
        "shows the file as it is now: check what its brief asks and hand in the fixes the same way. When "
        "it says nothing is open for you, end your turn with the single line `IDLE`. When it says the "
        "board is complete, end with the single line `DONE`.\n\n"
        "# Rules\n\n"
        "- Edit only the files of the item you hold. Never edit protected paths, test files, or the board's files.\n"
        "- When the claim says attempt 2 or more, the file already has work in it: keep the functions that "
        "behave correctly and patch only what is broken, and work by handing in: the tree you can read in your "
        "sandbox cannot be changed, so a command there cannot try your code -- the board runs the checks.\n"
        "- To check a method, make a real object the way the project's other files do (the lines under `where "
        "the project's other files use these definitions`) and call the method on it -- never unbound, never "
        "with a made-up `self`.\n"
        "- In a `review:*` item, or one you took over, the checks that passed on it before are run again after "
        "your edits: one that fails then means an edit broke something that worked.\n"
        "- A check that failed on an item before with an error raised in the code, whoever wrote it and however many new "
        "checks come, runs again with "
        "every hand-in on the item until it passes: mend the code it calls -- other checks do not stand in for it.\n"
        "- A message that calls no tool ends your session: never write a progress note and never say that "
        "you are waiting.\n"
        "- To try something out before you hand in, copy the tree (`cp -r . /tmp/try`) and work there; what "
        "you hand in goes through board_submit.\n"
        + gate_note
        + check_block
        + "\nYou have " + str(seconds) + " seconds in this session.\n"
    )
