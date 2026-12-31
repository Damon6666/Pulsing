"""v0.1.10 team space: shared main, shared tools, private branches, worker messages.

File-level analogs of the Agensh mechanisms that compound:
  - `.pulsing/main/` holds the team's merged best: MANIFEST.json + files/ copies of the best
    unit's files (updated by the director only after the verifier accepted a better score).
  - `.pulsing/bin/pulsing_main.py` lets a worker read main or pull it into its unit.
  - `.pulsing/tools/` is the shared shelf for reusable search engines / helpers.
  - `.pulsing/branches/<role>/` is each worker's private branch directory.
  - `.pulsing/bin/pulsing_msg.py <from> <to> "<text>"` sends a worker-to-worker message; the
    director delivers new messages as nudge wakes.
"""
import json
import os
import pathlib
import shutil
import stat
import time

MAIN_SCRIPT = r'''#!/usr/bin/env python3
"""Read or pull the team's merged best (`main`) into your unit.

usage:
  python3 .pulsing/bin/pulsing_main.py status
  python3 .pulsing/bin/pulsing_main.py read <rel-path-in-main>
  python3 .pulsing/bin/pulsing_main.py pull <unit> --as <role> [--program]
"""
import json
import pathlib
import shutil
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
PUL = ROOT / ".pulsing"
MAIN = PUL / "main"
PROGRAM_SUFFIXES = {".py", ".sh", ".bash", ".pl", ".rb", ".js", ".ts", ".c", ".cc", ".cpp",
                    ".h", ".hpp", ".rs", ".go", ".java"}


def manifest():
    p = MAIN / "MANIFEST.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def units():
    p = PUL / "units.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def log_event(rec):
    try:
        with (PUL / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def main():
    args = sys.argv[1:]
    if not args or args[0] == "status":
        m = manifest()
        print(json.dumps({"score": m.get("score"), "unit": m.get("unit"),
                          "files": [x.get("rel") for x in m.get("files", [])]},
                         ensure_ascii=False))
        return 0
    if args[0] == "read":
        if len(args) < 2:
            print("usage: pulsing_main.py read <rel-path-in-main>")
            return 2
        p = MAIN / "files" / args[1]
        if not p.is_file():
            print("not in main: " + args[1])
            return 1
        print(p.read_text(encoding="utf-8", errors="replace"))
        return 0
    if args[0] == "pull":
        if len(args) < 2:
            print("usage: pulsing_main.py pull <unit> --as <role> [--program]")
            return 2
        unit = args[1]
        role = ""
        with_program = "--program" in args
        if "--as" in args:
            i = args.index("--as")
            if i + 1 < len(args):
                role = args[i + 1]
        m = manifest()
        umap = units()
        files = (umap.get(unit) or umap.get("unit:" + unit)
                 or umap.get("unit:" + unit.replace("unit:", "")) or [])
        if not files:
            print("unknown unit: " + unit)
            return 1
        srcs = {}
        for x in m.get("files", []):
            rel = str(x.get("rel") or "")
            srcs.setdefault(pathlib.PurePosixPath(rel).suffix.lower(), rel)
        copied = []
        for rel in files:
            ext = pathlib.PurePosixPath(rel).suffix.lower()
            if ext in PROGRAM_SUFFIXES and not with_program:
                continue
            src_rel = srcs.get(ext)
            if not src_rel:
                continue
            src = MAIN / "files" / src_rel
            if not src.is_file():
                continue
            dst = ROOT / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
        log_event({"ts": round(time.time(), 3), "kind": "pull", "as": role, "unit": unit,
                   "score": m.get("score"), "files": copied})
        print("pulled main (%s from %s) into %s: %s"
              % (m.get("score"), m.get("unit"), unit, ", ".join(copied) or "nothing"))
        return 0
    print("usage: pulsing_main.py status|read|pull")
    return 2


if __name__ == "__main__":
    sys.exit(main())
'''

MSG_SCRIPT = r'''#!/usr/bin/env python3
"""Send a message from one worker to another; the director delivers it as a nudge.

usage: python3 .pulsing/bin/pulsing_msg.py <from> <to> "<text>"
"""
import json
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]


def main():
    args = sys.argv[1:]
    if len(args) < 3 or args[0] in ("-h", "--help"):
        print('usage: pulsing_msg.py <from> <to> "<text>"')
        return 2
    frm, to, text = args[0], args[1], " ".join(args[2:])
    for x in (frm, to):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", x):
            print("bad role name: " + x)
            return 2
    if len(text) > 600:
        text = text[:600]
    d = ROOT / ".pulsing" / "msgs"
    d.mkdir(parents=True, exist_ok=True)
    rec = {"ts": round(time.time(), 3), "from": frm, "to": to, "text": text}
    with (d / (to + ".jsonl")).open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("sent to %s" % to)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

README_TOOLS = """# Shared tools shelf (`.pulsing/tools/`)

Save reusable search engines, helpers and scripts here so other workers can read or import
them instead of rewriting them:

- write a NEW file named `<role>_<name>.py` (never edit another worker's file);
- keep it runnable with the standard library only (or the task's documented deps);
- mention it in a board note (`board_note("PATCH", "...", evidence="...")`) with a one-line
  usage example;
- you may read/import any file in this directory.

The director lists this directory in the board state. The main snapshot (`.pulsing/main/`)
also carries the best unit's files.
"""


TASK_SCRIPT = r'''
"""Propose a task on the team task wall in one line (mailbox -> router actor).

usage:
  python3 .pulsing/bin/pulsing_task.py propose --as w1 --kind research --name alt-family \
      --brief "Explore a different construction family from scratch in your branch; publish a tool if useful."
  python3 .pulsing/bin/pulsing_task.py propose --as w1 --kind tool --name lns2 \
      --brief "Build and test a new LNS tool" --test-cmd "python3 -m py_compile {file}"
"""
import argparse
import asyncio
import json
import pathlib
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[2]
PUL = ROOT / ".pulsing"


def main():
    ap = argparse.ArgumentParser(prog="pulsing_task.py")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("propose")
    p.add_argument("--as", dest="role", required=True)
    p.add_argument("--kind", choices=["research", "tool", "fix"], default="research")
    p.add_argument("--name", required=True)
    p.add_argument("--brief", required=True)
    p.add_argument("--test-cmd", default="")
    p.add_argument("--idempotency-key", default="")
    a = ap.parse_args()
    if a.cmd != "propose":
        ap.print_help()
        return 2
    name = "".join(c if (c.isalnum() or c in "-_.") else "-" for c in a.name).strip("-")[:48] or "task"
    body = {"kind": a.kind, "name": name, "brief": a.brief[:900]}
    if a.test_cmd:
        body["test_command"] = a.test_cmd
    pid = "task-" + uuid.uuid4().hex[:16]
    key = a.idempotency_key or pid
    sent, err = False, ""
    seed_path = PUL / "mail_seed"
    if seed_path.is_file():
        seed = seed_path.read_text(encoding="utf-8", errors="ignore").strip()
        if seed:
            try:
                import pulsing as pul
                from pulsing.mailbox import MailboxClient
                async def _send():
                    await pul.init(addr="127.0.0.1:0", seeds=[seed])
                    try:
                        c = await MailboxClient.connect(a.role)
                        return await c.send("router", "task-proposal:" + a.kind,
                                            json.dumps(body), key, "")
                    finally:
                        await pul.shutdown()
                res = asyncio.run(_send())
                sent = True
                print(json.dumps({"ok": True, "sent": "router-mailbox",
                                  "id": res.get("id") if isinstance(res, dict) else None, "body": body}))
            except Exception as exc:
                err = repr(exc)[:200]
    if not sent:
        qdir = PUL / "task-proposals"
        qdir.mkdir(parents=True, exist_ok=True)
        man = {"proposal_id": pid, "owner": a.role, "kind": a.kind, "name": name,
               "brief": a.brief[:900], "test_command": a.test_cmd,
               "idempotency_key": key, "created_at": time.time(), "mail_error": err}
        qp = qdir / (a.role + "_" + pid + ".json")
        qp.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"ok": True, "sent": "file-fallback",
                          "proposal": str(qp.relative_to(ROOT)), "body": body}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

PR_SCRIPT = r'''
"""Submit a mailbox PR proposal in one line.

usage:
  python3 .pulsing/bin/pulsing_pr.py propose --as w1 --kind result \
      --target lanes/lane-01.json --file .pulsing/branches/w1/cand.json \
      [--program-target lanes/lane-01.py --program-file .pulsing/branches/w1/lane-01.py]
  python3 .pulsing/bin/pulsing_pr.py propose --as w1 --kind tool \
      --name lns --file .pulsing/branches/w1/lns.py
"""
import argparse
import asyncio
import hashlib
import json
import pathlib
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[2]
PUL = ROOT / ".pulsing"


def _ingest(rel, role):
    p = (ROOT / rel).resolve()
    try:
        rp = p.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        raise SystemExit("file is outside the worktree: " + rel)
    if not rp.startswith(".pulsing/branches/" + role + "/"):
        raise SystemExit("proposal file must be under .pulsing/branches/%s/" % role)
    if not p.is_file():
        raise SystemExit("proposal file does not exist: " + rp)
    data = p.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    obj = PUL / "objects" / sha
    obj.parent.mkdir(parents=True, exist_ok=True)
    if not obj.exists():
        obj.write_bytes(data)
    return rp, sha


def main():
    ap = argparse.ArgumentParser(prog="pulsing_pr.py")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("propose")
    p.add_argument("--as", dest="role", required=True)
    p.add_argument("--kind", choices=["result", "tool"], default="result")
    p.add_argument("--target", default="")
    p.add_argument("--file", dest="src", required=True)
    p.add_argument("--program-target", default="")
    p.add_argument("--program-file", default="")
    p.add_argument("--name", default="")
    p.add_argument("--test-cmd", default="")
    p.add_argument("--idempotency-key", default="")
    p.add_argument("--thread-id", default="")
    p.add_argument("--no-send", action="store_true")
    a = ap.parse_args()
    if a.cmd != "propose":
        ap.print_help()
        return 2
    rel, sha = _ingest(a.src, a.role)
    body = {"kind": a.kind, "file": rel, "sha256": sha}
    if a.kind == "result":
        if not a.target:
            raise SystemExit("--target is required for --kind result")
        body["target"] = a.target
        if a.program_target or a.program_file:
            if not (a.program_target and a.program_file):
                raise SystemExit("give both --program-target and --program-file")
            prel, psha = _ingest(a.program_file, a.role)
            body["program_target"] = a.program_target
            body["program_file"] = prel
            body["program_sha256"] = psha
        subject = "proposal:result"
    else:
        body["name"] = a.name or pathlib.Path(rel).stem
        if a.test_cmd:
            body["test_command"] = a.test_cmd
        subject = "proposal:tool"
    pid = "pr-" + uuid.uuid4().hex[:16]
    key = a.idempotency_key or pid
    sent, mode, err = False, "none", ""
    seed_path = PUL / "mail_seed"
    if not a.no_send and seed_path.is_file():
        seed = seed_path.read_text(encoding="utf-8", errors="ignore").strip()
        if seed:
            try:
                import pulsing as pul
                from pulsing.mailbox import MailboxClient
                async def _send():
                    await pul.init(addr="127.0.0.1:0", seeds=[seed])
                    try:
                        c = await MailboxClient.connect(a.role)
                        return await c.send("verifier", subject, json.dumps(body), key, a.thread_id)
                    finally:
                        await pul.shutdown()
                res = asyncio.run(_send())
                sent = True
                mode = "verifier-mailbox"
                print(json.dumps({"ok": True, "sent": mode, "id": res.get("id") if isinstance(res, dict) else None,
                                  "sha256": sha, "body": body}))
            except Exception as exc:
                err = repr(exc)[:200]
    if not sent:
        qdir = PUL / "proposals"
        qdir.mkdir(parents=True, exist_ok=True)
        man = {"proposal_id": pid, "owner": a.role, "subject": subject, "body": body,
               "idempotency_key": key, "thread_id": a.thread_id, "created_at": time.time(),
               "mail_error": err}
        qp = qdir / (a.role + "_" + pid + ".json")
        qp.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
        mode = "file-fallback"
        print(json.dumps({"ok": True, "sent": mode, "proposal": str(qp.relative_to(ROOT)),
                          "sha256": sha, "body": body, "mail_error": err}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def _write_exec(path, text):
    path.write_text(text, encoding="utf-8")
    try:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def setup_workspace(worktree, roles, unit_files=None, tools_dir=".pulsing/tools",
                    branches_dir=".pulsing/branches"):
    """Create the team space in the worktree (idempotent). `unit_files` maps unit -> files."""
    root = pathlib.Path(worktree)
    pul = root / ".pulsing"
    (pul / "bin").mkdir(parents=True, exist_ok=True)
    (pul / "main" / "files").mkdir(parents=True, exist_ok=True)
    (pul / "msgs").mkdir(parents=True, exist_ok=True)
    (root / tools_dir).mkdir(parents=True, exist_ok=True)
    (root / branches_dir).mkdir(parents=True, exist_ok=True)
    for role in roles or []:
        (root / branches_dir / str(role)).mkdir(parents=True, exist_ok=True)
    _write_exec(pul / "bin" / "pulsing_main.py", MAIN_SCRIPT)
    _write_exec(pul / "bin" / "pulsing_msg.py", MSG_SCRIPT)
    _write_exec(pul / "bin" / "pulsing_pr.py", PR_SCRIPT)
    _write_exec(pul / "bin" / "pulsing_task.py", TASK_SCRIPT)
    readme = root / tools_dir / "README.md"
    if not readme.exists():
        readme.write_text(README_TOOLS, encoding="utf-8")
    man = pul / "main" / "MANIFEST.json"
    if not man.exists():
        man.write_text(json.dumps({"score": None, "unit": None, "files": [], "at": None},
                                  ensure_ascii=False), encoding="utf-8")
    if unit_files:
        umap = {}
        for unit, files in dict(unit_files or {}).items():
            rels = list(files or [])
            umap[str(unit)] = rels
            short = str(unit).split(":", 1)[-1]
            umap[short] = rels
        (pul / "units.json").write_text(json.dumps(umap, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    return pul


def update_main(worktree, top_unit, top_score, unit_files, keep_dir, tools_dir=".pulsing/tools"):
    """Snapshot the kept files of `top_unit` into `.pulsing/main/` with a MANIFEST."""
    root = pathlib.Path(worktree)
    main = root / ".pulsing" / "main"
    files_dir = main / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    rels = list((unit_files or {}).get(top_unit, []) or [])
    out = []
    for rel in rels:
        src = pathlib.Path(keep_dir) / top_unit / rel
        if not src.is_file():
            src = root / rel
        if not src.is_file():
            continue
        dst = files_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        out.append({"rel": rel})
    man = {"score": top_score, "unit": top_unit, "files": out, "at": round(time.time(), 3)}
    tmp = main / "MANIFEST.json.tmp"
    tmp.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, main / "MANIFEST.json")
    return man


def list_tools(worktree, tools_dir=".pulsing/tools"):
    """Names of files on the shared tools shelf (README.md excluded)."""
    d = pathlib.Path(worktree) / tools_dir
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir()
                  if p.is_file() and p.name != "README.md" and not p.name.startswith("."))


def read_mail_events(path, offset=0, limit=100):
    """Read `message.delivered` events after `offset` lines from the mailbox actor event
    log; return (worker_to_worker_messages, new_offset). Director letters (sender
    "director") and self-messages are skipped; each item is
    {"sender","recipient","subject","body"}."""
    path = pathlib.Path(path)
    if not path.is_file():
        return [], offset
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return [], offset
    out = []
    end = min(len(lines), offset + limit)
    for line in lines[offset:end]:
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("event") != "message.delivered":
            continue
        msg = rec.get("message") or {}
        sender = str(msg.get("sender") or "")
        recipient = str(msg.get("recipient")
                        or str(rec.get("actor") or "").split("/")[-1])
        if not sender or not recipient or sender == "director" or sender == recipient:
            continue
        out.append({"sender": sender, "recipient": recipient,
                    "subject": str(msg.get("subject") or ""),
                    "body": str(msg.get("body") or "")})
    return out, end

def read_pr_events(path, offset=0, limit=100):
    """v0.1.18: `message.delivered` events delivered to the registered `verifier` mailbox
    (worker proposals). Returns (messages, next_offset)."""
    import json as _json
    out = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            lines = fh.readlines()
    except OSError:
        return out, offset
    n = offset
    for line in lines[offset:offset + limit]:
        n += 1
        try:
            e = _json.loads(line)
        except Exception:
            continue
        if e.get("event") != "message.delivered":
            continue
        m = e.get("message") or {}
        if m.get("recipient") != "verifier" or m.get("sender") == "director":
            continue
        out.append({
            "sender": str(m.get("sender") or ""),
            "recipient": "verifier",
            "subject": str(m.get("subject") or ""),
            "body": str(m.get("body") or ""),
            "thread_id": str(m.get("thread_id") or ""),
            "message_id": str(m.get("id") or ""),
        })
    return out, n

def read_router_events(path, offset=0, limit=100):
    """v0.1.26: message.delivered events delivered to the `router` mailbox (task proposals)."""
    import json as _json
    out = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            lines = fh.readlines()
    except OSError:
        return out, offset
    n = offset
    for line in lines[offset:offset + limit]:
        n += 1
        try:
            e = _json.loads(line)
        except Exception:
            continue
        if e.get("event") != "message.delivered":
            continue
        m = e.get("message") or {}
        if m.get("recipient") != "router" or m.get("sender") == "director":
            continue
        out.append({"sender": str(m.get("sender") or ""),
                    "subject": str(m.get("subject") or ""),
                    "body": str(m.get("body") or ""),
                    "thread_id": str(m.get("thread_id") or ""),
                    "message_id": str(m.get("id") or "")})
    return out, n
