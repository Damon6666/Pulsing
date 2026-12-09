"""Worker sessions: one session per piece of work, bound to a mailbox identity.

A session is started by the director when there is a letter for it, and ends by itself
when the worker is done. Nothing wakes a session that is not running, so nothing waits
for a model: the director starts the session it needs, and waits for a reply, for the
end of the session, or for a timeout, whichever comes first.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import pathlib
import shutil
import sys
import uuid

from pulsing.mailbox import MailboxClient

SERVER = "pulsing-mailbox"  # the MCP server's name in Codex, for this one call
SERVER_KEY = f"mcp_servers.{SERVER}"
BOARD_SERVER = "pulsing-board"
BOARD_SERVER_KEY = f"mcp_servers.{BOARD_SERVER}"
# Codex's own logging for a session: errors, and what the mailbox server prints. The
# server is a child of Codex and its stderr goes into Codex's log, not into the
# session's output; without this a server that fails to start leaves only "handshaking
# with MCP server failed" behind. Used only when RUST_LOG is not set already.
RUST_LOG = "error,codex_rmcp_client::stdio_server_launcher=info"


def search_path():
    """The directories this process imports from, to hand them to the mailbox server.

    The server is a separate process that Codex starts, and Codex does not pass this
    process's PYTHONPATH on. Started with the bare interpreter, the server then imports
    whatever copy of pulsing it finds first, or none, and the session dies before it
    begins with "handshaking with MCP server failed"."""
    seen, dirs = set(), []
    for entry in sys.path:
        if not entry or not os.path.isabs(entry) or entry in seen:
            continue
        if os.path.isdir(entry):
            seen.add(entry)
            dirs.append(entry)
    return dirs


_SYSTEM_PREFIXES = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc")
_SANDBOX_NEVER = {"testlib", "write_review"}


def sandbox_dirs():
    """The import directories to mount under /opt/pulsing.

    Only what the mailbox and board servers import is mounted. The runner's current
    directory is not: it can hold the task directory with ``test.patch`` and earlier
    runs, and mounting it would put both inside the sandbox. A directory named
    ``write_review`` is the runner's own package, not an import the servers need. The
    harness's ``testlib`` carries pytest plugins for the director, not the task."""
    cwd = pathlib.Path.cwd().resolve()
    dirs = []
    for entry in search_path():
        path = pathlib.Path(entry).resolve()
        if entry.startswith(_SYSTEM_PREFIXES):
            continue
        if path.name in _SANDBOX_NEVER:
            continue
        try:
            cwd.relative_to(path)  # path is cwd, or an ancestor of it
        except ValueError:
            pass
        else:
            continue
        dirs.append(entry)
    return dirs


class _Empty:
    def __repr__(self):
        return "EMPTY"


EMPTY = _Empty()  # a session that ends without a reply


class Session:
    """One worker session. `running` tells whether it is still going; `exit_code` is
    set once it has ended."""

    def __init__(self, role, tag):
        self.role = role
        self.tag = tag
        self.started = asyncio.get_running_loop().time()
        self.ended = None  # the moment the session stopped, once it has
        self.outcome = None  # filled in by the director
        self.letter_state = None  # the state of its letter when the session ended

    @property
    def running(self):
        raise NotImplementedError

    @property
    def exit_code(self):
        raise NotImplementedError

    @property
    def seconds(self):
        """How long the session ran. Fixed once it has stopped, so that a session
        recorded after a long round does not take the round's duration for its own."""
        now = self.ended or asyncio.get_running_loop().time()
        return round(now - self.started, 1)

    async def stop(self):
        """End the session if it is still going, and release what it holds."""
        raise NotImplementedError

    def record(self):
        record = {
            "role": self.role,
            "tag": self.tag,
            "outcome": self.outcome,
            "exit_code": self.exit_code,
            "seconds": self.seconds,
        }
        if self.letter_state is not None:
            record["letter"] = self.letter_state
        return record


def rollout_usage(home, thread_id):
    """The last token count Codex wrote into the rollout of a thread: what a session had
    used by the moment it was stopped. None when the thread has no rollout, or no count
    yet. The keys are those of a completed turn."""
    if not home or not thread_id:
        return None
    pattern = f"sessions/*/*/*/rollout-*-{thread_id}.jsonl"
    for path in sorted(pathlib.Path(home).glob(pattern)):
        totals = None
        try:
            with open(path, "rb") as log:
                for raw in log:
                    if not raw.startswith(b"{"):
                        continue
                    try:
                        event = json.loads(raw)
                    except ValueError:
                        continue
                    payload = event.get("payload") or {}
                    if (
                        event.get("type") == "event_msg"
                        and payload.get("type") == "token_count"
                    ):
                        count = (payload.get("info") or {}).get("total_token_usage")
                        if isinstance(count, dict):
                            totals = count
        except OSError:
            return None
        return totals
    return None


def last_agent_text(path):
    """The text of the last `agent_message` in a session log, or "".

    A planner can write its plan as the turn's final message and then end the session
    without calling `mail_reply` (the gateway's tool_choice guard can also make the
    turn fail after the text was emitted). The text is still the model's answer, and
    the coordinator can parse it like a reply instead of losing the whole round."""
    text = ""
    try:
        with open(path, "rb") as log:
            for raw in log:
                if not raw.startswith(b"{"):
                    continue
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if event.get("type") != "item.completed":
                    continue
                item = event.get("item") or {}
                if item.get("type") == "agent_message" and isinstance(
                    item.get("text"), str
                ):
                    text = item["text"]
    except OSError:
        return ""
    return text


def log_usage(path, home=None):
    """What `codex exec --json` wrote into a session log: the token counts summed over
    the turns, how many items of each kind the model completed, how many turns failed,
    and whether the model ever answered. A session stopped before its turn ended has no
    count in its log; with `home`, the rollout Codex keeps there is read instead, and
    `source` says which of the two the counts came from. None when the log cannot be
    read."""
    totals, items, failed, found, thread = {}, {}, 0, False, None
    try:
        with open(path, "rb") as log:
            for raw in log:
                if not raw.startswith(b"{"):
                    continue
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                kind = event.get("type")
                if kind == "turn.completed":
                    found = True
                    for key, value in (event.get("usage") or {}).items():
                        if isinstance(value, int):
                            totals[key] = totals.get(key, 0) + value
                elif kind == "turn.failed":
                    failed += 1
                elif kind == "thread.started":
                    thread = event.get("thread_id")
                elif kind == "item.completed":
                    name = (event.get("item") or {}).get("type", "?")
                    items[name] = items.get(name, 0) + 1
    except OSError:
        return None
    source = "turn" if found else None
    if not found and not failed:
        rollout = rollout_usage(home, thread)
        if rollout:
            totals, source = dict(rollout), "rollout"
    # an item of the kind "error" is Codex reporting, not the model at work
    answered = (
        found
        or any(totals.values())
        or any(count for kind, count in items.items() if kind != "error")
    )
    return {
        "tokens": totals,
        "items": items,
        "failed_turns": failed,
        "answered": answered,
        "source": source,
    }


def unfinished(sessions):
    """True when a session never got an answer from the model at all.

    A turn that failed mid-flight and was retried inside the session does not by
    itself make the attempt unfinished: the session may still have finished its work,
    and the final patch is what the measurement judges. What does count is a session
    that ended without the model ever completing a turn — that one never had a chance
    to do its job. (A session stopped at its time limit after answering is a sample:
    it spent its budget.)

    Each argument is a session record (its `usage`)."""
    for session in sessions:
        usage = session.get("usage") or {}
        if not usage.get("answered"):
            return True
    return False


class ProcessSession(Session):
    """A worker that is a process, started by `CodexSessions`."""

    def __init__(self, role, tag, proc, log, home=None):
        super().__init__(role, tag)
        self.proc = proc
        self.log = log
        self.home = home

    @property
    def running(self):
        return self.proc.returncode is None

    @property
    def exit_code(self):
        return self.proc.returncode

    @property
    def usage(self):
        """The token counts and the item counts of the session, read from its log and,
        for a session stopped before its turn ended, from the rollout in its home."""
        return log_usage(self.log.name, self.home)

    async def stop(self):
        if self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 10)
            except asyncio.TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        if self.ended is None:
            self.ended = asyncio.get_running_loop().time()
        if not self.log.closed:
            self.log.close()


class TaskSession(Session):
    """A worker that is a task in this process: what the scripted sessions use."""

    def __init__(self, role, tag, task):
        super().__init__(role, tag)
        self.task = task

    @property
    def running(self):
        return not self.task.done()

    @property
    def exit_code(self):
        if not self.task.done():
            return None
        return 1 if self.task.cancelled() or self.task.exception() else 0

    async def stop(self):
        if not self.task.done():
            self.task.cancel()
        try:
            await self.task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        if self.ended is None:
            self.ended = asyncio.get_running_loop().time()


def server_command(python, role, seed, runtime_dir):
    """The mailbox MCP server of one worker: stdio, bound to the worker's identity,
    joined to the director's node through the seed. It is the documented entry point
    ``python -m pulsing.mailbox mcp``."""
    kind = "reviewer" if role.startswith("review_") else "worker"
    return [
        python,
        "-m",
        "pulsing.mailbox",
        "mcp",
        "--identity",
        role,
        "--seed",
        str(seed),
        "--kind",
        kind,
        "--runtime-dir",
        str(runtime_dir),
    ]


class CodexSessions:
    """Starts workers as ``codex exec`` sessions.

    The mailbox reaches a session through an MCP server that is added to Codex for this
    one call (``-c mcp_servers...``) and bound to the worker's identity; the user's Codex
    configuration is not touched. Which model answers is Codex's own setting, unless the
    team configuration names one.
    """

    def __init__(self, cfg, seed, run_dir, worktree, board=None, plain=False):
        self.cfg = cfg
        self.seed = str(seed)
        self.board = board
        self.plain = plain
        self.worktree = pathlib.Path(worktree)
        self.runtime = pathlib.Path(run_dir) / "mail"
        self.logs = pathlib.Path(run_dir) / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.all = []
        self.sandbox = cfg.get("sandbox", "none") == "bwrap"
        self.sandbox_dirs = sandbox_dirs() if self.sandbox else []
        self.sandbox_paths = {
            entry: f"/opt/pulsing/{index}"
            for index, entry in enumerate(self.sandbox_dirs)
        }
        self.sandbox_python = (
            "/usr/bin/python3"
            if self.sandbox and os.path.exists("/usr/bin/python3")
            else sys.executable
        )
        self.codex_home = pathlib.Path(
            os.environ.get("CODEX_HOME") or os.path.expanduser("~")
        )
        template = (cfg.get("codex_home_template") or "").strip()
        self.own_home = bool(template)
        if template:
            source = pathlib.Path(template)
            home = pathlib.Path(run_dir) / "codex-home"
            home.mkdir(parents=True, exist_ok=True)
            for name in ("config.toml", "installation_id"):
                if (source / name).is_file() and not (home / name).exists():
                    shutil.copy2(source / name, home / name)
            self.codex_home = home

    def server_command(self, role):
        runtime = "/run/mail" if self.sandbox else self.runtime / role
        return server_command(self.sandbox_python, role, self.seed, runtime)

    def board_server_command(self, role):
        """The board MCP server of one worker, bound to the same identity as its mailbox."""
        return [
            self.sandbox_python,
            "-m",
            "pulsing.board",
            "mcp",
            "--identity",
            role,
            "--board",
            self.board,
            "--seed",
            self.seed,
        ]

    def server_env(self, role):
        """What the mailbox server's process needs in its environment, beyond what Codex
        passes on: where to import pulsing from, the same as this process."""
        env = {}
        dirs = (
            [self.sandbox_paths[entry] for entry in self.sandbox_dirs]
            if self.sandbox
            else search_path()
        )
        if dirs:
            env["PYTHONPATH"] = os.pathsep.join(dirs)
        return env

    def command(self, role, prompt, *, read_only):
        """The command line of one session."""
        if self.plain:
            cmd = [
                "/opt/codex" if self.sandbox else self.cfg["codex"],
                "exec",
                "--json",
                "--ephemeral",
                "--sandbox",
                (
                    "danger-full-access"
                    if self.sandbox
                    else ("read-only" if read_only else "workspace-write")
                ),
            ]
            if self.cfg["model"]:
                cmd += ["-m", self.cfg["model"]]
            return self._wrap(
                role, self._keep_rollout(cmd) + [prompt], read_only=read_only
            )
        server = self.server_command(role)
        cmd = [
            "/opt/codex" if self.sandbox else self.cfg["codex"],
            "exec",
            "--json",
            "--ephemeral",
            "--sandbox",
            (
                "danger-full-access"
                if self.sandbox
                else ("read-only" if read_only else "workspace-write")
            ),
            "-c",
            f"mcp_servers.{SERVER}.command={json.dumps(server[0])}",
            "-c",
            f"mcp_servers.{SERVER}.args={json.dumps(server[1:])}",
        ]
        for key, value in sorted(self.server_env(role).items()):
            cmd += ["-c", f"mcp_servers.{SERVER}.env.{key}={json.dumps(value)}"]
        if self.board:
            board = self.board_server_command(role)
            cmd += [
                "-c",
                f"mcp_servers.{BOARD_SERVER}.command={json.dumps(board[0])}",
                "-c",
                f"mcp_servers.{BOARD_SERVER}.args={json.dumps(board[1:])}",
            ]
            for key, value in sorted(self.server_env(role).items()):
                cmd += [
                    "-c",
                    f"mcp_servers.{BOARD_SERVER}.env.{key}={json.dumps(value)}",
                ]
            cmd += [
                "-c",
                f'{BOARD_SERVER_KEY}.default_tools_approval_mode="approve"',
                "-c",
                f"{BOARD_SERVER_KEY}.required=true",
            ]
        cmd += [
            "-c",
            # Nobody can answer a prompt in a one-shot session, and Codex asks before an
            # MCP tool runs unless the server says not to ("approve" is no prompt). The
            # mailbox tools are the worker's only way to its coordinator, and they reach
            # nothing else: the server is the one this command line starts.
            f'{SERVER_KEY}.default_tools_approval_mode="approve"',
            "-c",
            f"{SERVER_KEY}.required=true",
        ]
        if self.cfg["model"]:
            cmd += ["-m", self.cfg["model"]]
        return self._wrap(role, self._keep_rollout(cmd) + [prompt], read_only=read_only)

    def _keep_rollout(self, cmd):
        """A session with a Codex home of its own keeps the rollout Codex writes there:
        the token count after every step, which is all a session stopped at its time
        limit leaves to count. A session in the user's own home still leaves nothing."""
        if self.own_home:
            cmd.remove("--ephemeral")
        return cmd

    def _wrap(self, role, inner, read_only):
        return (
            self._sandbox_wrap(role, inner, read_only=read_only)
            if self.sandbox
            else inner
        )

    def _system_binds(self):
        """The read-only system directories a session needs: Python, the loader and /etc.

        The host's /bin, /sbin and /lib are symlinks into /usr on current Ubuntu; a
        symlink is recreated, a real directory is bind-mounted read-only."""
        args = []
        if os.path.isdir("/usr"):
            args += ["--ro-bind", "/usr", "/usr"]
        if os.path.isdir("/etc"):
            args += ["--ro-bind", "/etc", "/etc"]
        for link in ("/bin", "/sbin", "/lib", "/lib64"):
            if os.path.islink(link):
                args += ["--symlink", os.readlink(link), link]
            elif os.path.isdir(link):
                args += ["--ro-bind", link, link]
        return args

    def _sandbox_wrap(self, role, command, read_only=False):
        """Run the Codex command inside bubblewrap.

        Inside the namespace there is the worktree at /repo, the Codex home, this
        worker's own mailbox directory, the import directories and the task environment.
        The rest of the machine — the task directory with test.patch, earlier runs,
        other workers' mailboxes — is not mounted. A reviewer gets the worktree read-only,
        which is stronger than asking its prompt to behave. Codex itself runs with
        danger-full-access: bubblewrap is the sandbox, and a nested Codex sandbox would
        block writes to the mailbox and Codex home."""
        pythonpath = os.pathsep.join(
            self.sandbox_paths[entry] for entry in self.sandbox_dirs
        )
        # a repository whose package is under src/ imports it from there
        extra = [f"/repo/{entry}" for entry in self.cfg.get("pythonpath") or []]
        if extra:
            pythonpath = os.pathsep.join(
                [part for part in (pythonpath, *extra) if part]
            )
        home = os.path.realpath(str(self.codex_home))
        args = [
            self.cfg["bwrap"],
            "--unshare-all",
            "--share-net",
            "--die-with-parent",
            "--clearenv",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--tmpfs",
            "/dev/shm",
        ]
        args += self._system_binds()
        args += [
            "--ro-bind" if read_only else "--bind",
            str(self.worktree),
            "/repo",
            "--ro-bind",
            self.cfg["codex"],
            "/opt/codex",
        ]
        for entry in self.sandbox_dirs:
            args += ["--ro-bind", entry, self.sandbox_paths[entry]]
        if self.cfg.get("sandbox_venv"):
            args += ["--ro-bind", self.cfg["sandbox_venv"], "/opt/venv"]
        args += [
            "--bind",
            home,
            "/codex-home",
            "--bind",
            str(self.runtime / role),
            "/run/mail",
            "--chdir",
            "/repo",
            "--setenv",
            "HOME",
            "/codex-home",
            "--setenv",
            "CODEX_HOME",
            "/codex-home",
            "--setenv",
            "PATH",
            "/usr/local/bin:/usr/bin:/bin",
            "--setenv",
            "PYTHONPATH",
            pythonpath,
            "--setenv",
            "TMPDIR",
            "/tmp",
            "--setenv",
            "PYTHONDONTWRITEBYTECODE",
            "1",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--setenv",
            "RUST_LOG",
            RUST_LOG,
        ]
        return args + ["--"] + command

    def session_env(self):
        """The environment of a session: this process's, with Codex's logging set and a
        per-run Codex home when one was prepared."""
        env = dict(os.environ)
        env["HOME"] = str(self.codex_home)
        env["CODEX_HOME"] = str(self.codex_home)
        env.setdefault("RUST_LOG", RUST_LOG)
        return env

    async def start(self, role, prompt, *, read_only, tag):
        (self.runtime / role).mkdir(parents=True, exist_ok=True)
        cmd = self.command(role, prompt, read_only=read_only)
        log = open(self.logs / f"{tag}.log", "wb")
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(self.worktree),
                env=self.session_env(),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=log,
                stderr=asyncio.subprocess.STDOUT,
            )
        except BaseException:
            log.close()
            raise
        session = ProcessSession(
            role, tag, proc, log, self.codex_home if self.own_home else None
        )
        self.all.append(session)
        return session

    async def stop_all(self):
        for session in self.all:
            await session.stop()


class Handle:
    """What a scripted worker may do: what a real worker is told to do."""

    def __init__(self, sessions, role, client, letter, claim, nth, board=None):
        self.sessions = sessions
        self.role = role
        self.client = client
        self.board = (
            board  # BoardClient bound to the same identity, when the team has one
        )
        self.letter = letter
        self.claim = claim
        self.nth = nth  # the n-th session of this role in the run
        self.replied = False

    @property
    def worktree(self):
        return self.sessions.worktree

    async def reply(self, text):
        self.replied = True
        return await self.client.reply(self.letter["id"], text, uuid.uuid4().hex)

    async def finish(self, result=""):
        return await self.client.finish(
            self.letter["id"], self.claim["claim_token"], result=result
        )


class ScriptedSessions:
    """Sessions that follow a script instead of calling a model. Each one is a task in
    this process that uses the mailbox as a worker is told to: list, read, claim, reply,
    finish. For offline tests and for a model-free run of the bundled task.

    The script is called with a Handle and returns what the worker does: a str (reply
    with it), EMPTY (end without a reply), None (never answer), or (delay, any of these).
    A script may also be a coroutine function that drives the Handle itself; what it
    returns then counts the same way, except that None from a script that has already
    replied ends the session."""

    def __init__(self, worktree, script, board=None):
        self.worktree = pathlib.Path(worktree)
        self.script = script
        self.board = board
        self.all = []
        self.count = {}

    async def start(self, role, prompt, *, read_only, tag):
        self.count[role] = self.count.get(role, 0) + 1
        task = asyncio.create_task(self._act(role, self.count[role]))
        session = TaskSession(role, tag, task)
        self.all.append(session)
        return session

    async def _act(self, role, nth):
        client = await MailboxClient.connect(role)
        board = None
        if self.board:
            from pulsing.board import BoardClient

            board = await BoardClient.connect(role, self.board)
        while True:  # the session is started for a letter; wait until it has arrived
            inbox = await client.inbox(limit=100)
            todo = [
                item
                for item in inbox["items"]
                if item["state"] in ("unread", "read", "processing")
            ]
            if todo:
                break
            await asyncio.sleep(0.02)
        newest = max(todo, key=lambda item: item["created_at"])
        letter = await client.read(newest["id"])
        claim = await client.claim(letter["id"])
        handle = Handle(self, role, client, letter, claim, nth, board=board)
        action = self.script(handle)
        if inspect.isawaitable(action):
            action = await action
            if action is None and handle.replied:
                return  # the script did the talking itself
        if action is None:
            await asyncio.sleep(3600)
            return
        delay, content = action if isinstance(action, tuple) else (0, action)
        if delay:
            await asyncio.sleep(delay)
        if content is EMPTY:
            return
        await handle.reply(content)
        await handle.finish(content[:200])

    async def stop_all(self):
        for session in self.all:
            await session.stop()
