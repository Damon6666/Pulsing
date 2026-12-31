#!/usr/bin/env python3
"""The one writer of a shared working tree.

    edit_broker.py SOCKET_DIR WORKTREE RUN_DIR TASK_DIR [--mxbin DIR] [--no-ownership]

The workers' sandboxes get the tree read-only (sessions.py, `sandbox_edit_socket`); their
mx_replace / mx_edit / mx_append are the clients in mxbin_b, which send the edit here. An
edit is applied only for a file that belongs to an item the sender holds a claim on, and it
is applied by the lab's own helper command (mxbin/mx_replace ...), so that helper's
refusals stay in force: a hunk that is not found, a whole-file overwrite that cuts a file
to a stub.

Why: in the first mini-repo run with the 30B model, workers that held no item "helped" on
a file another worker owned (a script with sed -i and cat >>), and the owner undid its own
work with `git checkout -- file`; the tree ended with the LRUCache class gone. Ownership
was a sentence in a letter, and nothing enforced it.

Protocol, one JSON line per connection:
    {"role": "w3", "op": "replace", "path": "tinydb/utils.py", "data": "<the client's stdin>",
     "qual": "JSONStorage.read"}                      # qual is optional, replace only
    {"ok": true, "code": 0, "out": "<what the helper printed>"}

`qual` is the second argument of mx_replace (the definition to replace when several classes
define the same name); the broker passes it on to the helper unchanged.

What a worker may edit follows from what it holds: `contract` -> CONTRACT.md; `unit:<part>`
-> the files of that part in the task's split.json (or the "Files you own:" line of the
brief); `integrate` -> any file; any other item -> the files named in its brief. A claim
whose lease has run out is not a claim.
"""
import argparse
import asyncio
import json
import os
import pathlib
import re
import subprocess
import sys
import time

OPS = ("replace", "edit", "append")
LIMIT = 8 * 1024 * 1024
QUAL = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*\Z")
KEY = re.compile(r"[A-Za-z0-9:_.-]{1,90}\Z")      # `patch_ph33.py`: the name a note is kept under
NOTE_LIMIT = 64 * 1024                            # `patch_ph33.py`: a note is small


class Broker:
    def __init__(self, worktree, run_dir, task_dir, mxbin, ownership=True):
        self.worktree = pathlib.Path(worktree).resolve()
        self.run_dir = pathlib.Path(run_dir)
        self.mxbin = pathlib.Path(mxbin)
        self.ownership = ownership
        self.parts = {}
        split = pathlib.Path(task_dir) / "split.json"
        if split.is_file():
            try:
                for part in json.loads(split.read_text()).get("subtasks") or []:
                    self.parts[part.get("name")] = [str(f) for f in part.get("files") or []]
            except (OSError, ValueError):
                pass

    def board(self):
        """task -> its last record in the board's journal (state, owner, brief, lease_until)."""
        out = {}
        journal = self.run_dir / "board" / "team.jsonl"
        if not journal.is_file():
            return out
        try:
            lines = journal.read_text(errors="replace").splitlines()
        except OSError:
            return out
        for line in lines[-4000:]:
            try:
                task = json.loads(line).get("task")
            except ValueError:
                continue
            if isinstance(task, dict) and task.get("task"):
                out[task["task"]] = task
        return out

    @staticmethod
    def held(board, role):
        """[(name, brief)] of the items `role` holds: claimed by it, with the lease still in force."""
        now = time.time()
        return [
            (name, task.get("brief") or "")
            for name, task in board.items()
            if task.get("state") == "claimed" and task.get("owner") == role
            and isinstance(task.get("lease_until"), (int, float)) and task["lease_until"] > now
        ]

    def files_of(self, name, brief):
        if name == "contract":
            return ["CONTRACT.md"]
        if name.startswith("unit:") and name[5:] in self.parts:
            return self.parts[name[5:]]
        # the director's briefs name the files: "Files you own: a, b" or "Files: a, b."
        m = re.search(r"Files(?: you own)?: ([^\n]+)", brief)
        if not m:
            return []
        return [f.strip().rstrip(".") for f in m.group(1).split(",") if f.strip()]

    def why_not(self, role, rel):
        """None, or why `role` may not edit `rel` right now."""
        if not self.ownership:
            return None
        board = self.board()
        held = self.held(board, role)
        if not held:
            return ("you hold no item on the board (or your lease has run out): call board_tasks, "
                    "then board_claim(task) for an open item; only the files of an item you hold "
                    "can be edited")
        if any(name == "integrate" for name, _ in held):
            return None
        if any(rel in self.files_of(name, brief) for name, brief in held):
            return None
        for name, task in board.items():
            if rel in self.files_of(name, task.get("brief") or ""):
                by = " claimed by %s" % task.get("owner") if task.get("state") == "claimed" else ""
                return "%s belongs to `%s`%s: edit only the files of an item you hold" % (rel, name, by)
        return ("%s is not among the files of the item(s) you hold (%s)"
                % (rel, ", ".join("`%s`" % name for name, _ in held)))

    def handle(self, req):
        role = str(req.get("role") or "")
        op = str(req.get("op") or "")
        data = req.get("data")
        path = str(req.get("path") or "").strip()
        if op in ("keep", "kept"):
            # `patch_ph33.py`: the board's notes for the other workers of the run -- one JSON list per key, in the run
            # directory (the /tmp of a worker's sandbox is its own: a file there never reaches the next worker)
            key = str(req.get("key") or "")
            if not KEY.match(key):
                return {"ok": False, "code": 2, "out": "refused: the key of a note is a name (letters, digits, : _ . -)"}
            note = self.run_dir / "board" / "keep" / (key.replace(":", "__") + ".json")
            if op == "keep":
                if not isinstance(data, str) or len(data) > NOTE_LIMIT:
                    return {"ok": False, "code": 2, "out": "refused: a note is a text of at most %d bytes" % NOTE_LIMIT}
                try:
                    note.parent.mkdir(parents=True, exist_ok=True)
                    pending = note.with_name(note.name + ".%d.tmp" % os.getpid())
                    pending.write_text(data, encoding="utf-8")
                    pending.replace(note)
                except OSError as error:
                    return {"ok": False, "code": 2, "out": "the note could not be kept (%s)" % (error,)}
                return {"ok": True, "code": 0, "out": "kept"}
            try:
                return {"ok": True, "code": 0, "out": note.read_text(encoding="utf-8")}
            except OSError:
                return {"ok": True, "code": 0, "out": "[]"}
        if op not in OPS:
            return {"ok": False, "code": 2, "out": "unknown edit %r" % op}
        if not isinstance(data, str):
            return {"ok": False, "code": 2, "out": "no content was sent"}
        if len(data) > LIMIT:
            return {"ok": False, "code": 2,
                    "out": "refused, nothing was written: the edit is larger than %d bytes" % LIMIT}
        if not path:
            return {"ok": False, "code": 2,
                    "out": "refused, nothing was written: no path was given (mx_%s PATH <<'EOF' ... EOF)" % op}
        if path.startswith("/") or path.startswith("~") or ".." in path.split("/"):
            return {"ok": False, "code": 2,
                    "out": "refused, nothing was written: the path must be relative to the repository root (%r)" % path}
        root = self.worktree
        try:
            rel = (root / path).resolve().relative_to(root)
        except ValueError:
            return {"ok": False, "code": 2,
                    "out": "refused, nothing was written: %s is outside the repository" % path}
        if ".git" in rel.parts:
            return {"ok": False, "code": 2, "out": "refused, nothing was written: .git is not editable"}
        qual = req.get("qual")
        if qual is not None and (op != "replace" or not isinstance(qual, str) or not QUAL.match(qual)):
            return {"ok": False, "code": 2,
                    "out": "refused, nothing was written: the definition to replace must be a name "
                           "like JSONStorage.read (mx_replace PATH JSONStorage.read <<'EOF' ... EOF)"}
        why = self.why_not(role, rel.as_posix())
        if why:
            return {"ok": False, "code": 2, "out": "refused, nothing was written: " + why}
        code, out = self.apply(op, rel.as_posix(), data, qual if qual else None)
        return {"ok": code == 0, "code": code, "out": out.strip()}

    def apply(self, op, rel, data, qual=None):
        """The lab's own helper does the write, on the real tree, outside any sandbox."""
        helper = self.mxbin / ("mx_" + op)
        try:
            p = subprocess.run(
                [sys.executable, str(helper), rel] + ([qual] if qual else []),
                cwd=str(self.worktree), input=data, capture_output=True, text=True, timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return 2, "the edit could not be applied: %r" % (error,)
        out = p.stdout
        if p.stderr.strip():
            out += ("" if out.endswith("\n") else "\n") + p.stderr
        return p.returncode, out


async def serve(broker, log):
    async def handle(reader, writer):
        req = {}
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=120)
            try:
                req = json.loads(line.decode("utf-8", "replace") or "{}")
                if not isinstance(req, dict):
                    raise ValueError("not an object")
                out = broker.handle(req)
            except Exception as error:  # a bad request must not take the broker down
                out = {"ok": False, "code": 2, "out": "edit broker: %r" % (error,)}
            writer.write((json.dumps(out) + "\n").encode("utf-8"))
            await writer.drain()
            if req.get("op") in ("keep", "kept"):
                # `patch_ph33.py`: a note is not an edit -- this line must not look like one (the tables of the runs
                # count the lines with `ok=True` as applied edits)
                print("%s %-4s note    %s %s" % (time.strftime("%H:%M:%S"), str(req.get("role", "?")),
                                                 str(req.get("op", "?")), str(req.get("key", "?"))), file=log, flush=True)
                return
            print("%s %-4s %-7s %-40s%s ok=%s code=%s %s" % (
                time.strftime("%H:%M:%S"), str(req.get("role", "?")), str(req.get("op", "?")),
                str(req.get("path", "?"))[:40],
                (" [" + str(req.get("qual")) + "]") if req.get("qual") else "",
                out.get("ok"), out.get("code"),
                (out.get("out") or "")[:110].replace("\n", " ")), file=log, flush=True)
        except Exception as error:
            print("edit broker: connection error %r" % (error,), file=log, flush=True)
        finally:
            try:
                writer.close()
            except Exception:
                pass
    return handle


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("socket_dir")
    ap.add_argument("worktree")
    ap.add_argument("run_dir")
    ap.add_argument("task_dir")
    ap.add_argument("--mxbin", default="mxbin")
    ap.add_argument("--no-ownership", action="store_true")
    args = ap.parse_args()
    broker = Broker(args.worktree, args.run_dir, args.task_dir, args.mxbin, not args.no_ownership)
    sock_dir = pathlib.Path(args.socket_dir)
    sock_dir.mkdir(parents=True, exist_ok=True)
    sock = sock_dir / "broker.sock"
    if sock.exists():
        sock.unlink()
    log = sys.stderr

    async def run():
        server = await asyncio.start_unix_server(await serve(broker, log), path=str(sock), limit=LIMIT + 4096)
        print("edit broker: listening on %s (tree %s, ownership %s)" % (
            sock, broker.worktree, "on" if broker.ownership else "off"), file=log, flush=True)
        async with server:
            await server.serve_forever()

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
