"""A team board owned by one Pulsing actor.

A task is a name and a brief. A worker claims it with a lease and gets a token; only that
token can renew, release or finish it. A lease that runs out puts the task back in the
open list with the attempt counted. Claims, finishes and expiries are recorded next to
the notes a team writes by hand (``FACT``, ``FAIL``, ``PATCH``, ``NOTICE``), so the board
is both the work list and its history.

The board is a trusted-cluster prototype like the mailbox layer: an identity keeps honest
workers apart, it is not authentication.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

import pulsing as pul

TASK_STATES = ("open", "claimed", "completed", "failed")
NOTE_KINDS = ("FACT", "FAIL", "PATCH", "NOTICE")
ARTIFACT_KINDS = ("patch", "commit", "file", "test", "review", "url", "note")
ENTRY_KINDS = ("OPEN", "CLAIM", "RENEW", "RELEASE", "EXPIRE", "FINISH") + NOTE_KINDS
PLACEHOLDER_EVIDENCE = {"tbd", "todo", "n/a", "na", "-", "none", "should work"}
ARTIFACT_KEYS = {
    "kind",
    "ref",
    "sha256",
    "command",
    "exit",
    "verdict",
    "media_type",
    "description",
}
MAX_TASKS = 1000
MAX_ENTRIES = 10000
MAX_TEXT = 300
MAX_DETAIL = 8000
MAX_EVIDENCE = 4000
MAX_BRIEF = 4000
MAX_ARTIFACTS = 20
MAX_ARTIFACT_BYTES = 1000
MAX_ARTIFACTS_BYTES = 4000

_IDENTITY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
_TASK = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/#-]{0,127}")
_BOARD = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")


def board_name(board: str = "team") -> str:
    return f"board/{_board(board)}"


def _board(value: str) -> str:
    if not isinstance(value, str) or not _BOARD.fullmatch(value):
        raise ValueError("board must be 1–32 lowercase letters, digits or -")
    return value


def _identity(value: str, field: str = "by") -> str:
    if not isinstance(value, str) or not _IDENTITY.fullmatch(value):
        raise ValueError(f"{field} must be 1–64 ASCII letters, digits, _, . or -")
    return value


def _task(value: str) -> str:
    if not isinstance(value, str) or not _TASK.fullmatch(value):
        raise ValueError("task must be 1–128 letters, digits or _ . : / # -")
    return value


def _text(value: str, field: str, maximum: int, *, empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if not value and not empty:
        raise ValueError(f"{field} must not be empty")
    if len(value.encode("utf-8")) > maximum:
        raise ValueError(f"{field} must be at most {maximum} bytes")
    return value


def _lease(seconds: int) -> int:
    if not isinstance(seconds, int) or not 1 <= seconds <= 86400:
        raise ValueError("ttl_seconds must be an integer between 1 and 86400")
    return seconds


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _artifacts(value) -> list[dict]:
    """Structured references to what someone can check: a patch, a file, a command and
    its exit, a review. ``evidence`` stays the human-readable summary; this is the
    machine part. It is bounded so one journal line cannot grow without limit."""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("artifacts must be a list")
    if len(value) > MAX_ARTIFACTS:
        raise ValueError(f"at most {MAX_ARTIFACTS} artifacts")
    clean, total = [], 0
    for artifact in value:
        if not isinstance(artifact, dict):
            raise ValueError("each artifact must be an object")
        unknown = set(artifact) - ARTIFACT_KEYS
        if unknown:
            raise ValueError(f"unknown artifact keys: {sorted(unknown)}")
        kind = artifact.get("kind")
        if kind not in ARTIFACT_KINDS:
            raise ValueError(f"artifact kind must be one of {ARTIFACT_KINDS}")
        ref = artifact.get("ref")
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("an artifact needs a ref")
        if len(ref.encode("utf-8")) > 300:
            raise ValueError("artifact ref must be at most 300 bytes")
        item = {"kind": kind, "ref": ref}
        sha = artifact.get("sha256")
        if sha is not None:
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
                raise ValueError("artifact sha256 must be 64 hex characters")
            item["sha256"] = sha.lower()
        if kind in ("file", "patch") and "sha256" not in item:
            raise ValueError(f"a {kind} artifact needs sha256")
        if kind == "test":
            command = artifact.get("command")
            if not isinstance(command, str) or not command.strip():
                raise ValueError("a test artifact needs the command")
            exit_code = artifact.get("exit")
            if not isinstance(exit_code, int) or isinstance(exit_code, bool):
                raise ValueError("a test artifact needs an integer exit")
            item.update(command=command, exit=exit_code)
        elif "command" in artifact or "exit" in artifact:
            raise ValueError("command and exit belong to a test artifact")
        if kind == "review":
            verdict = artifact.get("verdict")
            if verdict not in ("CLEAN", "NEEDS_FIX", "unclear"):
                raise ValueError("a review artifact needs a verdict")
            item["verdict"] = verdict
        elif "verdict" in artifact:
            raise ValueError("verdict belongs to a review artifact")
        for key in ("media_type", "description"):
            if key in artifact:
                item[key] = _text(artifact[key], key, 300, empty=True)
        size = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
        if size > MAX_ARTIFACT_BYTES:
            raise ValueError(f"an artifact must be at most {MAX_ARTIFACT_BYTES} bytes")
        total += size
        if total > MAX_ARTIFACTS_BYTES:
            raise ValueError(
                f"artifacts must be at most {MAX_ARTIFACTS_BYTES} bytes in total"
            )
        clean.append(item)
    return clean


@pul.remote
class Board:
    """The tasks of one team and the record of what happened to them.

    With ``state_dir`` set, every change is appended to ``<state_dir>/<board>.jsonl``
    and fsynced before it is published, and the board rebuilds its tasks and entries from
    that journal on start. It covers a process restart and a power loss on the machine
    that holds the file; it is not replicated, and one live board per state directory is
    assumed.
    """

    def __init__(self, board: str = "team", state_dir: str | None = None):
        self._board = _board(board)
        self._tasks: dict[str, dict] = {}
        self._entries: list[dict] = []
        self._seq = 0
        self._journal_path: Path | None = None
        if state_dir is not None:
            root = Path(state_dir).expanduser()
            root.mkdir(parents=True, exist_ok=True)
            self._journal_path = root / f"{self._board}.jsonl"
            self._recover()

    # ---- the record ---------------------------------------------------------

    def _recover(self) -> None:
        """Rebuild from the journal. A half-written last line is a crash during an append
        and is dropped; damage anywhere else is reported."""
        if self._journal_path is not None and self._journal_path.exists():
            lines = self._journal_path.read_text(encoding="utf-8").splitlines()
            for number, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    if record.get("version") != 1:
                        raise ValueError("unsupported board journal version")
                    if "task" in record:
                        task = record["task"]
                        task.setdefault("artifacts", [])
                        self._tasks[_task(task["task"])] = task
                    elif "entry" in record:
                        entry = record["entry"]
                        entry.setdefault("artifacts", [])
                        self._seq = max(self._seq, int(entry["seq"]))
                        self._entries.append(entry)
                    else:
                        raise ValueError("journal record has neither task nor entry")
                except (ValueError, KeyError, TypeError) as error:
                    if number == len(lines):
                        break
                    raise ValueError(
                        f"board journal is damaged at line {number}"
                    ) from error
        self._compact()

    def _compact(self) -> None:
        if self._journal_path is None:
            return
        temporary = self._journal_path.with_suffix(".jsonl.tmp")
        with temporary.open("w", encoding="utf-8") as sink:
            for task in sorted(self._tasks.values(), key=lambda t: t["created_at"]):
                sink.write(json.dumps({"version": 1, "task": task}, ensure_ascii=False))
                sink.write("\n")
            for entry in self._entries:
                sink.write(
                    json.dumps({"version": 1, "entry": entry}, ensure_ascii=False)
                )
                sink.write("\n")
            sink.flush()
            os.fsync(sink.fileno())
        os.replace(temporary, self._journal_path)
        self._fsync_dir()

    def _fsync_dir(self) -> None:
        """Make the rename durable where the platform allows it. On Windows a directory
        cannot be opened this way; the files themselves are still fsynced."""
        if self._journal_path is None:
            return
        try:
            fd = os.open(
                self._journal_path.parent,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
            )
        except OSError:
            return
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _journal(self, record: dict) -> None:
        if self._journal_path is None:
            return
        with self._journal_path.open("a", encoding="utf-8") as sink:
            sink.write(json.dumps({"version": 1, **record}, ensure_ascii=False))
            sink.write("\n")
            sink.flush()
            os.fsync(sink.fileno())

    def _entry(
        self,
        kind: str,
        by: str,
        task: str = "",
        text: str = "",
        evidence: str = "",
        detail: str = "",
        artifacts=None,
    ) -> dict:
        if len(self._entries) >= MAX_ENTRIES:
            raise ValueError("board entry limit reached")
        artifacts = _artifacts(artifacts)
        self._seq += 1
        entry = {
            "seq": self._seq,
            "ts": time.time(),
            "kind": kind,
            "task": task,
            "by": by,
            "text": text,
            "evidence": evidence,
            "artifacts": artifacts,
            "detail": detail,
        }
        self._journal({"entry": entry})
        self._entries.append(entry)
        return entry

    def _save(self, task: dict) -> None:
        task["updated_at"] = time.time()
        self._journal({"task": dict(task)})

    def _public(self, task: dict) -> dict:
        return {
            key: copy.deepcopy(value)
            for key, value in task.items()
            if key != "token_hash"
        }

    # ---- time ----------------------------------------------------------------

    def _expire(self, now: float) -> None:
        for task in self._tasks.values():
            if task["state"] != "claimed" or task["lease_until"] is None:
                continue
            if task["lease_until"] > now:
                continue
            owner = task["owner"]
            task.update(state="open", owner=None, token_hash=None, lease_until=None)
            self._save(task)
            self._entry(
                "EXPIRE",
                owner or "system",
                task=task["task"],
                text=f"lease expired after {task['attempt']} attempt(s)",
            )

    # ---- tasks ---------------------------------------------------------------

    def open(self, task: str, brief: str = "", by: str = "director") -> dict:
        """Put a task on the board. Opening the same task again is a no-op when the brief
        is the same, and an error when it is not."""
        task, by = _task(task), _identity(by)
        _text(brief, "brief", MAX_BRIEF, empty=True)
        if task in self._tasks:
            existing = self._tasks[task]
            if existing["brief"] != brief:
                raise ValueError("task already opened with a different brief")
            return self._public(existing)
        if len(self._tasks) >= MAX_TASKS:
            raise ValueError("board task limit reached")
        now = time.time()
        record = {
            "task": task,
            "brief": brief,
            "state": "open",
            "owner": None,
            "token_hash": None,
            "lease_until": None,
            "attempt": 0,
            "outcome": None,
            "evidence": "",
            "artifacts": [],
            "created_at": now,
            "updated_at": now,
        }
        self._journal({"task": dict(record)})
        self._tasks[task] = record
        self._entry("OPEN", by, task=task, text=brief[:MAX_TEXT])
        return self._public(record)

    def claim(self, task: str, by: str, ttl_seconds: int = 3600) -> dict:
        """Take a task for ``ttl_seconds``. Returns the task and the claim token; only that
        token can renew, release or finish it."""
        task, by, ttl = _task(task), _identity(by), _lease(ttl_seconds)
        self._expire(time.time())
        try:
            record = self._tasks[task]
        except KeyError:
            raise ValueError("task not found") from None
        if record["state"] == "claimed":
            raise ValueError(
                f"task is already claimed by {record['owner']} until {record['lease_until']}"
            )
        if record["state"] in ("completed", "failed"):
            raise ValueError(f"task is {record['state']}")
        token = uuid.uuid4().hex
        now = time.time()
        record.update(
            state="claimed",
            owner=by,
            token_hash=_token_hash(token),
            lease_until=now + ttl,
            attempt=record["attempt"] + 1,
        )
        self._save(record)
        self._entry(
            "CLAIM",
            by,
            task=task,
            text=f"attempt {record['attempt']}, lease {ttl}s",
        )
        return self._public(record) | {"token": token}

    def _held(self, task: str, token: str) -> dict:
        task = _task(task)
        _text(token, "token", 128)
        self._expire(time.time())
        try:
            record = self._tasks[task]
        except KeyError:
            raise ValueError("task not found") from None
        if record["state"] != "claimed":
            raise ValueError(f"task is {record['state']}")
        if not isinstance(token, str) or record["token_hash"] != _token_hash(token):
            raise ValueError("claim token does not match")
        return record

    def renew(self, task: str, token: str, ttl_seconds: int = 3600) -> dict:
        ttl = _lease(ttl_seconds)
        record = self._held(task, token)
        record["lease_until"] = time.time() + ttl
        self._save(record)
        self._entry("RENEW", record["owner"], task=record["task"], text=f"lease {ttl}s")
        return self._public(record)

    def release(self, task: str, token: str) -> dict:
        record = self._held(task, token)
        owner = record["owner"]
        record.update(state="open", owner=None, token_hash=None, lease_until=None)
        self._save(record)
        self._entry("RELEASE", owner, task=record["task"], text="gave it back")
        return self._public(record)

    def force_release(self, task: str) -> dict:
        """Put a claimed task back on the open list without its token.

        The coordinator uses this when a worker's session ended after claiming a board
        task: the token died with the session, so no reminder session can finish or
        release it. This is coordination, not authentication; the board is not a
        security boundary."""
        task = _task(task)
        self._expire(time.time())
        try:
            record = self._tasks[task]
        except KeyError:
            raise ValueError("task not found") from None
        if record["state"] != "claimed":
            return self._public(record)
        owner = record["owner"]
        record.update(state="open", owner=None, token_hash=None, lease_until=None)
        self._save(record)
        self._entry("RELEASE", owner or "director", task=record["task"], text="forced")
        return self._public(record)

    def finish(
        self,
        task: str,
        token: str,
        outcome: str = "completed",
        evidence: str = "",
        detail: str = "",
        artifacts=None,
    ) -> dict:
        # State and token first: an expired lease is reported as such, whatever the
        # finish would have said.
        record = self._held(task, token)
        if outcome not in ("completed", "failed"):
            raise ValueError("outcome must be completed or failed")
        _text(evidence, "evidence", MAX_EVIDENCE, empty=True)
        _text(detail, "detail", MAX_DETAIL, empty=True)
        artifacts = _artifacts(artifacts)
        checkable = bool(
            evidence.strip() and evidence.strip().lower() not in PLACEHOLDER_EVIDENCE
        ) or bool(artifacts)
        if outcome == "completed" and not checkable:
            raise ValueError("a completed task needs evidence or an artifact")
        owner = record["owner"]
        record.update(
            state=outcome,
            outcome=outcome,
            evidence=evidence,
            artifacts=artifacts,
            token_hash=None,
            lease_until=None,
        )
        self._save(record)
        self._entry(
            "FINISH",
            owner,
            task=record["task"],
            text=outcome,
            evidence=evidence,
            detail=detail,
            artifacts=artifacts,
        )
        return self._public(record)

    def note(
        self,
        kind: str,
        text: str,
        by: str,
        evidence: str = "",
        task: str = "",
        detail: str = "",
        artifacts=None,
    ) -> dict:
        """A typed note. ``PATCH`` must carry evidence or an artifact: a note that claims
        work without something to check is the one thing a board should refuse."""
        if kind not in NOTE_KINDS:
            raise ValueError(f"kind must be one of {NOTE_KINDS}")
        by = _identity(by)
        _text(text, "text", MAX_TEXT)
        _text(evidence, "evidence", MAX_EVIDENCE, empty=True)
        _text(detail, "detail", MAX_DETAIL, empty=True)
        artifacts = _artifacts(artifacts)
        if task:
            _task(task)
            if task not in self._tasks:
                raise ValueError("task not found")
        if kind == "PATCH":
            checkable = bool(
                evidence.strip()
                and evidence.strip().lower() not in PLACEHOLDER_EVIDENCE
            ) or bool(artifacts)
            if not checkable:
                raise ValueError(
                    "a PATCH note needs evidence: a command and its result"
                )
        return copy.deepcopy(
            self._entry(
                kind,
                by,
                task=task,
                text=text,
                evidence=evidence,
                detail=detail,
                artifacts=artifacts,
            )
        )

    # ---- reading -------------------------------------------------------------

    def tasks(self, state: str | None = None, limit: int = 100) -> dict:
        if state is not None and state not in TASK_STATES:
            raise ValueError(f"state must be one of {TASK_STATES}")
        if not 1 <= limit <= 200:
            raise ValueError("limit must be 1–200")
        self._expire(time.time())
        counts = dict.fromkeys(TASK_STATES, 0)
        for record in self._tasks.values():
            counts[record["state"]] += 1
        items = [
            self._public(record)
            for record in sorted(self._tasks.values(), key=lambda t: t["created_at"])
            if state is None or record["state"] == state
        ]
        return {"items": items[:limit], "counts": counts, "total": len(items)}

    def status(self, task: str) -> dict:
        task = _task(task)
        self._expire(time.time())
        try:
            return self._public(self._tasks[task])
        except KeyError:
            raise ValueError("task not found") from None

    def entries(
        self, since: int = 0, limit: int = 200, kinds: str | None = None
    ) -> dict:
        if not isinstance(since, int) or since < 0:
            raise ValueError("since must be a nonnegative integer")
        if not 1 <= limit <= 500:
            raise ValueError("limit must be 1–500")
        wanted = None
        if kinds:
            wanted = {kind.strip().upper() for kind in kinds.split(",") if kind.strip()}
            unknown = wanted - set(ENTRY_KINDS)
            if unknown:
                raise ValueError(f"unknown entry kinds: {sorted(unknown)}")
        found = [
            entry
            for entry in self._entries
            if entry["seq"] > since and (wanted is None or entry["kind"] in wanted)
        ]
        return {
            "items": copy.deepcopy(found[:limit]),
            "last_seq": found[-1]["seq"] if found[:limit] else since,
            "total": len(self._entries),
        }


class BoardClient:
    """A small client for one identity talking to a board actor."""

    def __init__(self, board, by: str):
        self.board = board
        self.by = _identity(by)

    @classmethod
    async def connect(
        cls, by: str, board: str = "team", timeout: float = 15
    ) -> "BoardClient":
        actor = await Board.resolve(board_name(board), timeout=timeout)
        return cls(actor, by)

    async def open(self, task: str, brief: str = "") -> dict:
        return await self.board.open(task, brief, self.by)

    async def claim(self, task: str, ttl_seconds: int = 3600) -> dict:
        return await self.board.claim(task, self.by, ttl_seconds)

    async def renew(self, task: str, token: str, ttl_seconds: int = 3600) -> dict:
        return await self.board.renew(task, token, ttl_seconds)

    async def release(self, task: str, token: str) -> dict:
        return await self.board.release(task, token)

    async def force_release(self, task: str) -> dict:
        """Release a claim whose session is gone, so a reminder worker can claim it."""
        return await self.board.force_release(task)

    async def finish(
        self,
        task: str,
        token: str,
        outcome: str = "completed",
        evidence: str = "",
        detail: str = "",
        artifacts=None,
    ) -> dict:
        return await self.board.finish(
            task, token, outcome, evidence, detail, artifacts
        )

    async def note(
        self,
        kind: str,
        text: str,
        evidence: str = "",
        task: str = "",
        detail: str = "",
        artifacts=None,
    ) -> dict:
        return await self.board.note(
            kind, text, self.by, evidence, task, detail, artifacts
        )

    async def tasks(self, state: str | None = None, limit: int = 100) -> dict:
        return await self.board.tasks(state, limit)

    async def status(self, task: str) -> dict:
        return await self.board.status(task)

    async def entries(
        self, since: int = 0, limit: int = 200, kinds: str | None = None
    ) -> dict:
        return await self.board.entries(since, limit, kinds)
