"""The collaboration benches: the measurements and the merge, without a model.

From the repository root: ``python -m pytest examples/agent/write_review -q``
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import pathlib
import sys
import types

import pytest

pytest.importorskip("pulsing.mailbox")

import bench_matrix  # noqa: E402
import bench_pulsing  # noqa: E402
import bench_perfunction  # noqa: E402
import bench_report  # noqa: E402
import bench_single  # noqa: E402
import bench_synthgen  # noqa: E402
import bench_team  # noqa: E402
from bench_synthbank import BANK  # noqa: E402
from bench_synthgen import _hidden, _split, _write_package  # noqa: E402
from write_review import acceptance, config  # noqa: E402
from write_review import worktree as worktree_mod  # noqa: E402
from write_review.sessions import (  # noqa: E402
    CodexSessions,
    ScriptedSessions,
    log_usage,
    unfinished,
)
from write_review.worktree import prepare  # noqa: E402


def test_pooled_counts_and_stratified_tests(tmp_path):
    """The pooled table counts the finished attempts of every task; CMH controls for
    the task, so a team that wins on the tasks the single agent never wins on still
    comes out ahead."""

    def put(matrix, kind, flags, start=0):
        for index, ok in enumerate(flags, start):
            run = tmp_path / matrix / kind / f"run{index}"
            run.mkdir(parents=True)
            result = {
                "task": matrix,
                "unfinished": False,
                "acceptance": {
                    "exit_code": 0 if ok else 1,
                    "failed": 0 if ok else 1,
                    "errors": 0,
                },
            }
            (run / "result.json").write_text(json.dumps(result), encoding="utf-8")

    put("team_a", "pulsing-plan-r1", [True, True, False, False])
    put("single_a", "single", [False, False, False, False])
    put("team_b", "pulsing-plan-r1", [False, False, False, False])
    put("single_b", "single", [True, False, False, False])
    # an unfinished attempt is not a sample
    run = tmp_path / "team_b" / "pulsing-plan-r1" / "run9"
    run.mkdir(parents=True)
    (run / "result.json").write_text(
        json.dumps({"task": "team_b", "unfinished": True}), encoding="utf-8"
    )

    rows = bench_report.pooled_rows(
        tmp_path, [("team_a", "single_a"), ("team_b", "single_b")], "pulsing-plan-r1"
    )
    assert rows == [
        ("team_a", [False, False, False, False], [True, True, False, False]),
        ("team_b", [True, False, False, False], [False, False, False, False]),
    ]
    team_passes = sum(sum(team) for _, _, team in rows)
    team_total = sum(len(team) for _, _, team in rows)
    single_passes = sum(sum(single) for _, single, _ in rows)
    single_total = sum(len(single) for _, single, _ in rows)
    assert (team_passes, team_total, single_passes, single_total) == (2, 8, 1, 8)
    # 2/8 vs 1/8 is not distinguishable; 1/4 vs 0/4 alone is also weak, and CMH
    # must not report certainty either way.
    assert bench_report.fisher(2, 8, 1, 8) > 0.5
    assert 0.0 < bench_report.cmh([(2, 4, 0, 4), (0, 4, 1, 4)]) < 1.0


def _event(kind, **fields):
    return json.dumps({"type": kind, **fields})


def test_worktrees_of_one_repository_share_their_baseline_commit(tmp_path):
    """Prepared at different times, they must still have one history: that is what
    lets the branches made in them be merged."""
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("A = 0\n", encoding="utf-8")
    first, second = tmp_path / "first", tmp_path / "second"
    prepare(repo, first)
    prepare(repo, second)
    head = worktree_mod.git(first, "rev-parse", "HEAD").stdout
    assert head == worktree_mod.git(second, "rev-parse", "HEAD").stdout
    assert worktree_mod.git(first, "log", "-1", "--format=%cI").stdout.strip() == (
        "2000-01-01T00:00:00+00:00"
    )


def _failing(package_root, tests):
    """The names of the test functions of `tests` that raise, run on the package at
    `package_root` in this interpreter."""
    saved = {
        name: sys.modules.pop(name) for name in list(sys.modules) if name == "synthlib"
    }
    sys.path.insert(0, str(package_root))
    module = types.ModuleType("hidden_tests")
    try:
        exec(compile(tests, "test_hidden.py", "exec"), module.__dict__)
        failed = []
        for name, value in vars(module).items():
            if name.startswith("test_") and callable(value):
                try:
                    value()
                except BaseException:
                    failed.append(name)
        return failed
    finally:
        sys.path.remove(str(package_root))
        for name in list(sys.modules):
            if name == "synthlib" or name.startswith("synthlib."):
                del sys.modules[name]
        sys.modules.update(saved)


class TestUsage:
    def test_tokens_are_summed_and_failed_turns_counted(self, tmp_path):
        log = tmp_path / "agent.log"
        log.write_text(
            "\n".join(
                [
                    "Reading additional input from stdin...",
                    _event("thread.started", thread_id="t"),
                    _event(
                        "item.completed",
                        item={"id": "item_1", "type": "command_execution"},
                    ),
                    _event(
                        "item.completed", item={"id": "item_2", "type": "agent_message"}
                    ),
                    _event(
                        "turn.completed",
                        usage={
                            "input_tokens": 100,
                            "output_tokens": 20,
                            "reasoning_output_tokens": 5,
                        },
                    ),
                    _event("turn.failed", error={"message": "502 Bad Gateway"}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        usage = log_usage(log)
        assert usage["tokens"] == {
            "input_tokens": 100,
            "output_tokens": 20,
            "reasoning_output_tokens": 5,
        }
        assert usage["items"] == {"command_execution": 1, "agent_message": 1}
        assert usage["failed_turns"] == 1
        assert usage["answered"] is True
        assert not unfinished(
            [{"usage": usage, "timed_out": False}]
        ), "a failed turn that the session retried is not a missing answer"

    def test_a_session_without_an_answer_is_unfinished(self, tmp_path):
        log = tmp_path / "agent.log"
        log.write_text(_event("thread.started", thread_id="t") + "\n", encoding="utf-8")
        assert log_usage(log)["answered"] is False
        assert log_usage(tmp_path / "missing.log") is None
        assert unfinished([{"usage": None}]), "the log cannot be read"
        assert unfinished(
            [{"usage": log_usage(log), "timed_out": False}]
        ), "ended by itself, no answer"
        stopped = log_usage(log)
        assert unfinished(
            [{"usage": stopped, "timed_out": True}]
        ), "stopped at its limit before the model answered once: no verdict on the agent"
        whole = {
            "tokens": {},
            "items": {"command_execution": 1},
            "failed_turns": 0,
            "answered": True,
            "source": None,
        }
        assert not unfinished(
            [{"usage": whole, "timed_out": True}]
        ), "stopped at its limit after the model answered: a sample"
        log.write_text(
            "\n".join(
                [
                    _event("thread.started", thread_id="t"),
                    _event("item.completed", item={"id": "item_0", "type": "error"}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        assert (
            log_usage(log)["answered"] is False
        ), "an error item is Codex, not the model"

    def test_a_stopped_session_is_counted_from_its_rollout(self, tmp_path):
        home = tmp_path / "codex-home"
        folder = home / "sessions" / "2026" / "12" / "7"
        folder.mkdir(parents=True)
        own = folder / "rollout-2026-12-07T23-27-02-t.jsonl"
        other = folder / "rollout-2026-12-07T23-27-02-u.jsonl"

        def step(used):
            return json.dumps(
                {
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "info": {"total_token_usage": used, "last_token_usage": used},
                    },
                }
            )

        own.write_text(
            "\n".join(
                [
                    json.dumps({"type": "session_meta", "payload": {"id": "t"}}),
                    step({"input_tokens": 100, "cached_input_tokens": 50}),
                    "not json",
                    step(
                        {
                            "input_tokens": 300,
                            "cached_input_tokens": 200,
                            "output_tokens": 30,
                            "reasoning_output_tokens": 10,
                            "total_tokens": 330,
                        }
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        other.write_text(step({"input_tokens": 9999}) + "\n", encoding="utf-8")
        log = tmp_path / "agent.log"
        log.write_text(
            "\n".join(
                [
                    _event("thread.started", thread_id="t"),
                    _event(
                        "item.completed",
                        item={"id": "item_1", "type": "command_execution"},
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        usage = log_usage(log, home)
        assert usage["source"] == "rollout" and usage["answered"]
        assert (
            usage["tokens"]["input_tokens"],
            usage["tokens"]["cached_input_tokens"],
            usage["tokens"]["output_tokens"],
        ) == (
            300,
            200,
            30,
        ), "the last count of the thread's own rollout"
        assert not unfinished([{"usage": usage, "timed_out": True}])
        assert log_usage(log)["source"] is None, "no home, no count: not tallied"
        assert log_usage(log, tmp_path / "elsewhere")["tokens"] == {}
        # a turn that ended is counted from the log, whatever the rollout says
        log.write_text(
            _event("turn.completed", usage={"input_tokens": 7, "output_tokens": 1})
            + "\n",
            encoding="utf-8",
        )
        assert log_usage(log, home) == {
            "tokens": {"input_tokens": 7, "output_tokens": 1},
            "items": {},
            "failed_turns": 0,
            "answered": True,
            "source": "turn",
        }

    def test_only_a_session_with_a_home_of_its_own_keeps_a_rollout(self, tmp_path):
        template = tmp_path / "template"
        template.mkdir()
        cfg = {"codex": "codex", "model": "", "sandbox": "none"}

        def sessions(where, **extra):
            return CodexSessions(
                dict(cfg, **extra),
                "127.0.0.1:0",
                tmp_path / where,
                tmp_path,
                plain=True,
            )

        own = sessions("own", codex_home_template=str(template))
        command = own.command("w", "do it", read_only=False)
        assert own.own_home and "--ephemeral" not in command
        assert command[command.index("exec") + 1] == "--json", "the events still come"
        user = sessions("user")
        command = user.command("w", "do it", read_only=False)
        assert (
            not user.own_home and "--ephemeral" in command
        ), "the user's home is left as it is"


def test_run_directories_of_one_second_are_told_apart(tmp_path, monkeypatch):
    monkeypatch.setattr(worktree_mod.time, "strftime", lambda fmt: "20261207-120000")
    first = worktree_mod.new_run_dir(tmp_path, "task")
    second = worktree_mod.new_run_dir(tmp_path, "task")
    assert first.name == "20261207-120000-task"
    assert second.name == "20261207-120000-task-2"
    assert first.is_dir() and second.is_dir()


class TestImportPath:
    def test_the_tree_and_then_its_own_directories(self):
        cfg = config.load(None, pythonpath=["src", "lib"])
        assert config.import_path(cfg, "/repo/") == "/repo:/repo/src:/repo/lib"
        assert config.import_path(config.load(None), pathlib.Path("/w")) == "/w"

    @pytest.mark.parametrize("bad", [["/abs"], ["../x"], ["a/../../b"], "src", [1]])
    def test_only_directories_inside_the_repository(self, bad):
        with pytest.raises(ValueError):
            config.load(None, pythonpath=bad)

    @pytest.mark.asyncio
    async def test_acceptance_imports_a_package_that_lives_under_src(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / "src" / "pkg").mkdir(parents=True)
        (repo / "src" / "pkg" / "__init__.py").write_text(
            "VALUE = 7\n", encoding="utf-8"
        )
        worktree = tmp_path / "wt"
        prepare(repo, worktree)
        command = f"{sys.executable} -c 'import pkg, sys; sys.exit(0 if pkg.VALUE == 7 else 3)'"
        plain = config.load(None, acceptance_command=command)
        verdict = await acceptance.run(tmp_path, worktree, plain)
        assert verdict["exit_code"] != 0, "the package is not on the path by default"
        laid_out = config.load(None, acceptance_command=command, pythonpath=["src"])
        assert (await acceptance.run(tmp_path, worktree, laid_out))["exit_code"] == 0


def _repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text('ITEMS = ["base"]\n', encoding="utf-8")
    (repo / "pkg" / "a.py").write_text("A = 0\n", encoding="utf-8")
    (repo / "pkg" / "b.py").write_text("B = 0\n", encoding="utf-8")
    return repo


def _write(worktree, path, text):
    (worktree / path).write_text(text, encoding="utf-8")


def _isolated(repo, run, edits):
    """One worktree per writer, with its edits committed on its own branch."""
    results = []
    for name, changes in edits.items():
        worktree = run / "worktrees" / name
        prepare(repo, worktree)
        for path, text in changes.items():
            _write(worktree, path, text)
        results.append(
            {
                "name": name,
                "committed": bench_team._commit(worktree, f"w-{name}", name),
                "worktree": str(worktree),
            }
        )
    return results


class TestMerge:
    def test_a_file_two_writers_changed_is_a_conflict_the_merger_can_see(
        self, tmp_path
    ):
        repo = _repo(tmp_path)
        results = _isolated(
            repo,
            tmp_path / "run",
            {
                "w0": {
                    "pkg/a.py": "A = 1\n",
                    "pkg/__init__.py": 'ITEMS = ["base", "a"]\n',
                },
                "w1": {
                    "pkg/b.py": "B = 1\n",
                    "pkg/__init__.py": 'ITEMS = ["base", "b"]\n',
                },
            },
        )
        assert [result["committed"] for result in results] == [True, True]
        worktree = tmp_path / "run" / "worktree"
        prepare(repo, worktree)
        for result in results:
            bench_team._merge(worktree, result)

        assert results[0]["merge"] == "clean"
        assert results[1]["merge"] == "conflict"
        assert results[1]["conflicts"] == ["pkg/__init__.py"]
        assert results[1]["unresolved"] == ["pkg/__init__.py"]
        shared = (worktree / "pkg" / "__init__.py").read_text(encoding="utf-8")
        assert "<<<<<<<" in shared
        assert 'ITEMS = ["base", "a"]' in shared
        assert 'ITEMS = ["base", "b"]' in shared
        assert (worktree / "pkg" / "a.py").read_text(encoding="utf-8") == "A = 1\n"
        assert (worktree / "pkg" / "b.py").read_text(encoding="utf-8") == "B = 1\n"
        # the conflicting merge is concluded, so the next merge would start clean
        assert worktree_mod.git(worktree, "status", "--porcelain").stdout == ""

    def test_union_keeps_both_sides_and_leaves_no_marker(self, tmp_path):
        repo = _repo(tmp_path)
        results = _isolated(
            repo,
            tmp_path / "run",
            {
                "w0": {
                    "pkg/a.py": "A = 1\n",
                    "pkg/__init__.py": 'ITEMS = ["base"]\nEXTRA = ["a"]\n',
                },
                "w1": {
                    "pkg/b.py": "B = 1\n",
                    "pkg/__init__.py": 'ITEMS = ["base"]\nEXTRA = ["b"]\n',
                },
            },
        )
        worktree = tmp_path / "run" / "worktree"
        prepare(repo, worktree)
        for result in results:
            bench_team._merge(worktree, result, union=True)

        assert [result["merge"] for result in results] == ["clean", "union"]
        assert results[1]["conflicts"] == ["pkg/__init__.py"]
        assert results[1]["unresolved"] == []
        shared = (worktree / "pkg" / "__init__.py").read_text(encoding="utf-8")
        assert bench_team.MARKER not in shared
        assert shared.splitlines() == [
            'ITEMS = ["base"]',
            'EXTRA = ["a"]',
            'EXTRA = ["b"]',
        ]
        assert worktree_mod.git(worktree, "status", "--porcelain").stdout == ""
        assert not (worktree / ".git" / "merge-union").exists()

    def test_edits_in_different_parts_of_one_file_merge_cleanly(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / "pkg").mkdir(parents=True)
        (repo / "pkg" / "__init__.py").write_text(
            "TOP = 0\n\n\nMIDDLE = 0\n\n\nBOTTOM = 0\n", encoding="utf-8"
        )
        results = _isolated(
            repo,
            tmp_path / "run",
            {
                "w0": {"pkg/__init__.py": "TOP = 1\n\n\nMIDDLE = 0\n\n\nBOTTOM = 0\n"},
                "w1": {"pkg/__init__.py": "TOP = 0\n\n\nMIDDLE = 0\n\n\nBOTTOM = 1\n"},
            },
        )
        worktree = tmp_path / "run" / "worktree"
        prepare(repo, worktree)
        for result in results:
            bench_team._merge(worktree, result)
        assert [result["merge"] for result in results] == ["clean", "clean"]
        assert (worktree / "pkg" / "__init__.py").read_text(encoding="utf-8") == (
            "TOP = 1\n\n\nMIDDLE = 0\n\n\nBOTTOM = 1\n"
        )

    def test_a_writer_that_left_nothing_behind_merges_as_empty(self, tmp_path):
        results = [{"name": "w0", "committed": False, "worktree": "/nowhere"}]
        bench_team._merge(tmp_path, results[0])
        assert results[0]["merge"] == "empty"

    def test_a_merge_git_refuses_is_reported_and_not_called_clean(self, tmp_path):
        """Two worktrees of two repositories have no common ancestor: git refuses, and
        that must not read as a merge without conflicts."""
        here, there = _repo(tmp_path / "here"), _repo(tmp_path / "there")
        (there / "UNRELATED").write_text("another repository\n", encoding="utf-8")
        source = tmp_path / "run" / "worktrees" / "w1"
        prepare(there, source)
        _write(source, "pkg/b.py", "B = 1\n")
        result = {
            "name": "w1",
            "committed": bench_team._commit(source, "w-w1", "w1"),
            "worktree": str(source),
        }
        worktree = tmp_path / "run" / "worktree"
        prepare(here, worktree)
        bench_team._merge(worktree, result)
        assert result["merge"] == "failed"
        assert "unrelated histories" in result["merge_error"]
        assert (worktree / "pkg" / "b.py").read_text(encoding="utf-8") == "B = 0\n"


class TestPrompts:
    def test_the_brief_replaces_the_whole_task_only_when_scoped(self):
        cfg = {"test_command": "pytest -q"}
        subtask = {"name": "w0", "files": ["pkg/a.py"], "brief": "BRIEF TEXT"}
        full = bench_team._writer_prompt("TASK TEXT", subtask, False, cfg)
        scoped = bench_team._writer_prompt("TASK TEXT", subtask, True, cfg)
        assert "TASK TEXT" in full and "BRIEF TEXT" not in full
        assert "BRIEF TEXT" in scoped and "TASK TEXT" not in scoped
        assert "- pkg/a.py" in scoped and "pytest -q" in scoped

    def test_without_a_brief_the_scoped_writer_still_gets_the_task(self):
        prompt = bench_team._writer_prompt("TASK TEXT", {"files": ["a.py"]}, True, {})
        assert "TASK TEXT" in prompt and "# Test command" not in prompt


@pytest.mark.parametrize(
    "job, expected",
    [
        (
            "single:8",
            {
                "single": True,
                "isolate": False,
                "scope": False,
                "merger": "never",
                "repeats": 8,
            },
        ),
        (
            "team",
            {
                "single": False,
                "isolate": False,
                "scope": False,
                "merger": "never",
                "repeats": 1,
            },
        ),
        (
            "team-iso-scope:4",
            {"isolate": True, "scope": True, "merger": "never", "repeats": 4},
        ),
        ("team-iso-conflict:2", {"isolate": True, "merger": "conflict", "repeats": 2}),
        (
            "team-iso-scope-union:3",
            {"isolate": True, "scope": True, "union": True, "merger": "never"},
        ),
        ("team-merger:1", {"merger": "always", "repeats": 1}),
        (
            "pulsing-split-r1:4",
            {"pulsing": True, "split": True, "reviewers": 1, "repeats": 4},
        ),
        ("pulsing-r8:2", {"pulsing": True, "split": False, "reviewers": 8}),
        ("pulsing:1", {"pulsing": True, "split": False, "reviewers": None}),
    ],
)
def test_jobs_are_parsed_into_flags(job, expected):
    parsed = bench_matrix.parse_job(job)
    assert {key: parsed[key] for key in expected} == expected


@pytest.mark.parametrize("job", ["writer:1", "team-bogus", "single:0"])
def test_unknown_jobs_are_refused(job):
    with pytest.raises(SystemExit):
        bench_matrix.parse_job(job)


def _result(ok, seconds, unfinished=False):
    return {
        "acceptance": {
            "exit_code": 0 if ok else 1,
            "failed": 0 if ok else 1,
            "errors": 0,
        },
        "session_seconds": seconds,
        "tokens": {"input_tokens": 1000, "output_tokens": 100},
        "items": {"command_execution": 3, "file_change": 1, "agent_message": 2},
        "unfinished": unfinished,
    }


def test_the_table_counts_only_the_attempts_that_reached_the_model(tmp_path):
    out = tmp_path / "runs"
    for index, result in enumerate(
        [_result(True, 10), _result(False, 20), _result(False, 99, unfinished=True)]
    ):
        run = out / "single" / f"run-{index}"
        run.mkdir(parents=True)
        (run / "result.json").write_text(json.dumps(result), encoding="utf-8")
    row = bench_matrix.load(out)["single"]
    assert (row["n"], row["passes"], row["unfinished"]) == (2, 1, 1)
    assert row["agent_seconds"] == 15.0
    assert (row["input_tokens"], row["output_tokens"], row["tool_calls"]) == (
        1000,
        100,
        4.0,
    )
    assert row["best_of_2"] == 1.0
    assert bench_matrix.best_of(
        [_result(True, 1), _result(False, 1), _result(False, 1)], 2
    ) == pytest.approx(2 / 3, abs=1e-3)
    low, high = bench_matrix.wilson(1, 2)
    assert 0 < low < 0.51 < high < 1


def _attempt(passed, agent_seconds, billed):
    """One attempt as the report reads them: whether it passed and what it cost."""
    return {
        "task": "t",
        "passed": passed,
        "billed": billed,
        "agent_seconds": agent_seconds,
        "wall_seconds": agent_seconds,
        "untallied": 0,
        "seconds": agent_seconds,
    }


def _codex_home(tmp_path):
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text(
        'model = "m"\nmodel_provider = "edge"\n\n[model_providers.edge]\n'
        'base_url = "http://127.0.0.1:18807/v1"\n',
        encoding="utf-8",
    )
    return {"codex_home_template": str(home), "model": "m"}


class TestGateway:
    def test_the_endpoint_is_read_from_the_codex_home(self, tmp_path):
        cfg = _codex_home(tmp_path)
        assert bench_matrix.model_url(cfg) == "http://127.0.0.1:18807/v1"
        assert bench_matrix.model_url({"codex_home_template": ""}) is None
        missing = {"codex_home_template": str(tmp_path / "elsewhere")}
        assert bench_matrix.model_url(missing) is None

    @pytest.mark.asyncio
    async def test_a_job_waits_while_the_gateway_is_down(self, monkeypatch, tmp_path):
        cfg = _codex_home(tmp_path)
        answers = iter([502, 503, 200])
        pauses = []

        async def record(seconds):
            pauses.append(seconds)

        monkeypatch.setattr(bench_matrix, "_probe", lambda url, model: next(answers))
        monkeypatch.setattr(bench_matrix, "_sleep", record)
        monkeypatch.setattr(bench_matrix, "PROBE_EVERY", 30)
        monkeypatch.setattr(bench_matrix, "_down_until", 0.0)
        await bench_matrix.wait_for_model(cfg)
        assert len(pauses) == 2, "one pause per answer that said the gateway is down"
        assert all(0 < pause <= 30 for pause in pauses)
        assert bench_matrix._down_until > 0, "the other jobs wait without probing again"

    @pytest.mark.asyncio
    async def test_without_an_endpoint_nothing_is_probed(self, monkeypatch):
        def never(url, model):
            raise AssertionError("no endpoint, no probe")

        monkeypatch.setattr(bench_matrix, "_probe", never)
        await bench_matrix.wait_for_model({"codex_home_template": ""})


class TestPerFunction:
    def test_a_module_is_judged_on_its_own(self, tmp_path):
        entry = BANK[1]
        path = tmp_path / f"{entry.name}.py"
        path.write_text(entry.gold, encoding="utf-8")
        assert bench_perfunction.right(path, entry.name)
        path.write_text(entry.stub(), encoding="utf-8")
        assert not bench_perfunction.right(path, entry.name)
        path.write_text("def broken(:\n", encoding="utf-8")
        assert not bench_perfunction.right(path, entry.name)

    def test_the_report_separates_the_writers_work_from_what_survived(self):
        records = {
            "team-iso": [
                {
                    "run": "a",
                    "passed": False,
                    "merged": {"f": True, "g": False},
                    "local": {"w0": {"f": True}, "w1": {"g": True}},
                },
                {
                    "run": "b",
                    "passed": True,
                    "merged": {"f": True, "g": True},
                    "local": {"w0": {"f": True}, "w1": {"g": True}},
                },
            ],
            "single": [{"run": "c", "error": "boom"}],
        }
        summary = bench_perfunction.report(records)
        team = summary["team-iso"]
        assert (team["pass_rate"], team["function_accuracy"]) == (0.5, 0.75)
        assert (team["writer_accuracy"], team["lost_in_merge"]) == (1.0, 0.25)
        assert team["most_wrong"] == [("g", 1)]
        assert (summary["single"]["runs"], summary["single"]["errors"]) == (1, 1)

    def test_a_planned_team_is_read_by_the_files_its_plan_gave_the_writers(
        self, tmp_path
    ):
        task, _ = _task(tmp_path, "none")
        gold, stub = task / "gold" / "synthlib", task / "repo" / "synthlib"
        names = sorted(
            path.stem for path in gold.glob("*.py") if path.stem != "__init__"
        )
        plan = [("w0", names[:2]), ("w1", names[2:])]
        run = tmp_path / "run"

        def write(root, wrong):
            for name in names:
                (root / "synthlib").mkdir(parents=True, exist_ok=True)
                source = stub if name in wrong else gold
                (root / "synthlib" / f"{name}.py").write_bytes(
                    (source / f"{name}.py").read_bytes()
                )

        write(run / "worktree", {names[0]})
        write(run / "worktrees" / "w0", {names[0]})
        write(run / "worktrees" / "w1", set())
        (run / "result.json").write_text(
            json.dumps(
                {
                    "run": "r",
                    "worktree": str(run / "worktree"),
                    "isolate": True,
                    "planned": True,
                    "workers": [
                        {
                            "name": writer,
                            "files": [f"synthlib/{name}.py" for name in files],
                        }
                        for writer, files in plan
                    ],
                    "acceptance": {"exit_code": 0, "failed": 0, "errors": 0},
                }
            ),
            encoding="utf-8",
        )
        record = bench_perfunction.evaluate(run / "result.json", task)
        assert set(record["merged"]) == set(
            names
        ), "every function of the task is judged"
        assert [record["merged"][name] for name in names] == [False] + [True] * 5
        assert record["local"] == {
            "w0": {names[0]: False, names[1]: True},
            "w1": {name: True for name in names[2:]},
        }, "each writer's own worktree, for the files its part of the plan gave it"


class TestBank:
    def test_every_entry_is_a_module_with_one_public_function_and_its_tests(self):
        assert len({entry.name for entry in BANK}) == len(BANK)
        for entry in BANK:
            functions = [
                node.name
                for node in ast.parse(entry.gold).body
                if isinstance(node, ast.FunctionDef)
            ]
            assert functions == [entry.name], entry.name
            stub = ast.parse(entry.stub())
            assert [
                node.name for node in stub.body if isinstance(node, ast.FunctionDef)
            ] == [entry.name]
            assert entry.spec in entry.stub()
            assert f"def test_{entry.name}():" in entry.test()

    @pytest.mark.parametrize("count", [1, 9, 40])
    def test_the_reference_implementation_passes_and_the_stubs_fail(
        self, tmp_path, count
    ):
        entries = BANK[:count]
        tests = _hidden(entries)
        expected = [f"test_{entry.name}" for entry in entries]
        for gold in (True, False):
            root = tmp_path / f"gold-{gold}"
            _write_package(root, entries, gold=gold)
            failing = _failing(root, tests)
            assert sorted(failing) == ([] if gold else sorted(expected))

    def test_the_split_gives_each_writer_about_the_same_code(self):
        entries = BANK[:37]
        split = _split(entries, 4)["subtasks"]
        owned = sorted(name for subtask in split for name in subtask["functions"])
        assert owned == sorted(entry.name for entry in entries)
        loads = [subtask["lines"] for subtask in split]
        assert max(loads) - min(loads) <= max(entry.lines() for entry in entries)
        assert [subtask["name"] for subtask in split] == ["w0", "w1", "w2", "w3"]
        assert all(subtask["files"] and subtask["brief"] for subtask in split)

    def test_shared_init_puts_the_init_file_in_every_writers_hands(self):
        shared = _split(BANK[:9], 3, "shared-init")["subtasks"]
        assert all("synthlib/__init__.py" in subtask["files"] for subtask in shared)
        assert all(
            "a file the other writers edit as well" in subtask["brief"]
            for subtask in shared
        )
        plain = _split(BANK[:9], 3, "none")["subtasks"]
        assert all("synthlib/__init__.py" not in subtask["files"] for subtask in plain)
        assert all("do not change it" in subtask["brief"] for subtask in plain)

    def test_with_shared_init_the_task_asks_for_the_exports(self):
        shared = bench_synthgen._task(BANK[:5], "shared-init")
        plain = bench_synthgen._task(BANK[:5], "none")
        assert "imports nothing yet" in shared and "imports nothing yet" not in plain
        assert "already imports and re-exports" in plain
        assert "already imports and re-exports" not in shared

    def test_a_task_is_written_with_all_its_parts(self, tmp_path):
        """`build` checks the reference implementation with `<venv>/bin/python`: here
        the interpreter that runs this test, so that no task venv is needed."""
        venv = tmp_path / "venv"
        (venv / "bin").mkdir(parents=True)
        os.symlink(sys.executable, venv / "bin" / "python")
        out = tmp_path / "tasks_synth3"
        built = bench_synthgen.build(
            out, 3, 2, 7, 2, str(venv), "codex", "model", "bwrap", ""
        )
        assert built == out
        for name in ("TASK.md", "test.patch", "split.json", "team.toml"):
            assert (out / name).is_file(), name
        assert (out / "repo" / "synthlib" / "__init__.py").is_file()
        assert (out / "gold" / "synthlib" / "__init__.py").is_file()
        split = json.loads((out / "split.json").read_text(encoding="utf-8"))
        assert [subtask["name"] for subtask in split["subtasks"]] == ["w0", "w1"]
        assert not pathlib.Path(f"{out}.check").exists()
        text = (out / "team.toml").read_text(encoding="utf-8")
        assert 'codex = "codex"' in text and 'model = "model"' in text


FAKE_CODEX = r'''#!/usr/bin/env python3
"""A stand-in for `codex exec`: the reference implementation of the files the prompt
names, written into the current directory, the events a session log is read from, and,
into the Codex home of the session, the rollout with a token count after every step."""
import json, os, pathlib, re, sys, time

prompt = sys.argv[-1]
gold = pathlib.Path(os.environ["FAKE_GOLD"])
# FAKE_REPAIR: the first call writes the stubs of the task instead of the reference
# implementation, so that the visible tests fail and a repair round has work to do.
stub = pathlib.Path(os.environ["FAKE_STUB"]) if os.environ.get("FAKE_STUB") else None
home = pathlib.Path(os.environ.get("CODEX_HOME") or "/nonexistent")
first = bool(os.environ.get("FAKE_REPAIR")) and stub is not None and not (home / ".first-round").exists()
# a session with a home of its own keeps its rollout there; FAKE_NO_ROLLOUT leaves none
rollout = None
if os.environ.get("CODEX_HOME") and not os.environ.get("FAKE_NO_ROLLOUT"):
    rollout = pathlib.Path(os.environ["CODEX_HOME"]) / "sessions" / "2026" / "12" / "7" / "rollout-2026-12-07T00-00-00-fake.jsonl"
used = 0


def count():
    """One step of the model: its cost so far, the way Codex writes it after a step."""
    global used
    used += 1
    if rollout:
        rollout.parent.mkdir(parents=True, exist_ok=True)
        with rollout.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"timestamp": "2026-12-07T00:00:00Z", "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 250 * used, "cached_input_tokens": 200 * used, "output_tokens": 25 * used, "total_tokens": 275 * used}, "last_token_usage": {}}}}) + "\n")


listed = re.search(r"# Your files\n((?:- .+\n?)+)", prompt)
if listed:  # a writer of a team: the files it owns
    files = [line[2:].strip() for line in listed.group(1).splitlines() if line.startswith("- ")]
elif "You are the merger" in prompt:  # a merger that leaves the tree as it is
    files = []
elif "You are the planner" in prompt:  # a planner that deals the modules out
    limit = int(re.search(r"at most (\d+) parts", prompt).group(1))
    modules = sorted(str(p) for p in pathlib.Path("synthlib").glob("*.py") if p.name != "__init__.py")
    init = pathlib.Path("synthlib/__init__.py").read_text(encoding="utf-8")
    shared = ["synthlib/__init__.py"] if not re.search(r"^from \.\w+ import ", init, re.M) else []
    parts = [{"name": "w%d" % index, "files": modules[index::limit] + shared, "brief": "Implement " + ", ".join(modules[index::limit]) + " as their docstrings say."} for index in range(limit)]
    pathlib.Path("plan").mkdir(exist_ok=True)
    pathlib.Path("plan/split.json").write_text(json.dumps({"subtasks": parts}))
    files = []
else:  # a single agent: every module
    files = [str(path.relative_to(gold)) for path in sorted((gold / "synthlib").glob("*.py"))]
print(json.dumps({"type": "thread.started", "thread_id": "fake"}), flush=True)
for name in files:
    target = pathlib.Path(name)
    if name.endswith("__init__.py") and listed:
        functions = [pathlib.Path(f).stem for f in files if f.startswith("synthlib/") and not f.endswith("__init__.py")]
        out = []
        for line in target.read_text(encoding="utf-8").split("\n"):
            if line.startswith("    # one"):
                out.extend('    "%s",' % fn for fn in functions)
            out.append(line)
            if line.startswith("# Imports:"):
                out.extend("from .%s import %s" % (fn, fn) for fn in functions)
        target.write_text("\n".join(out), encoding="utf-8")
    else:
        source = stub if first else gold
        target.write_text((source / name).read_text(encoding="utf-8"), encoding="utf-8")
    count()
    print(json.dumps({"type": "item.completed", "item": {"id": "item", "type": "command_execution", "command": "write " + name, "exit_code": 0}}), flush=True)
if first:
    home.mkdir(parents=True, exist_ok=True)
    (home / ".first-round").touch()
print(json.dumps({"type": "item.completed", "item": {"id": "item", "type": "agent_message", "text": "done"}}), flush=True)
if os.environ.get("FAKE_HANG"):  # an agent that goes on until its time limit
    time.sleep(float(os.environ["FAKE_HANG"]))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 100}}), flush=True)
'''


def _task(tmp_path, coupling):
    """A task of six functions for three writers, checked with this interpreter."""
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    os.symlink(sys.executable, venv / "bin" / "python")
    task = bench_synthgen.build(
        tmp_path / "task", 6, 3, 7, 2, str(venv), "codex", "", "bwrap", "", coupling
    )
    fake = tmp_path / "fake-codex"
    fake.write_text(FAKE_CODEX, encoding="utf-8")
    fake.chmod(0o755)
    template = tmp_path / "codex-template"
    template.mkdir()
    cfg = config.load(
        str(task / "team.toml"),
        codex=str(fake),
        model="",
        sandbox="none",
        # a home of its own per session, as on the machine the benches run on
        codex_home_template=str(template),
        acceptance_sandbox="none",
        # the visible tests, run with this interpreter (the task names the sandbox's)
        test_command=f"{venv}/bin/python -m pytest tests/test_visible.py -q -p no:cacheprovider",
    )
    return task, cfg


def _plannerless(tmp_path):
    """A stand-in that answers every session and writes nothing: a planner with no plan."""
    path = tmp_path / "codex-empty"
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'type': 'turn.completed', "
        "'usage': {'input_tokens': 10, 'output_tokens': 1}}))\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


class TestReport:
    def test_the_fisher_test_of_two_pass_counts(self):
        assert (
            bench_report.fisher(4, 4, 0, 8) < 0.01
        ), "four of four against none of eight"
        assert bench_report.fisher(2, 4, 4, 8) == pytest.approx(1.0, abs=0.01)
        assert bench_report.fisher(0, 0, 0, 5) == 1.0

    def test_billed_tokens_leave_the_cached_ones_out(self):
        row = {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 100}
        assert bench_report.billed(row) == 300

    def test_under_a_time_limit_an_attempt_that_needed_longer_fails(self):
        def sample(seconds, passed):
            return {"sessions": [seconds], "passed": passed}

        single = [
            sample(10, True),
            sample(20, False),
            sample(30, True),
            sample(40, True),
        ]
        teams = {"team": [sample(40, True), sample(50, True)]}
        limits = bench_report.under_limits(single, teams, (25, 40, 60))
        assert list(limits) == [
            25,
            40,
            60,
        ], "up to the longest session of them all, and the first limit past it"
        assert (
            limits[25]["single"]["pass"] == 0.25
        ), "at 25 the three that needed longer would have been stopped there: they fail"
        assert limits[40]["single"] == {"pass": 0.75, "agent_seconds": 25.0}
        assert limits[25]["team"]["pass"] == 0.0 and limits[40]["team"]["pass"] == 0.5
        # at 25 a single sample costs 20 seconds on average and the team 25: one sample
        assert (limits[25]["team"]["k"], limits[25]["team"]["B"]) == (1, 0.25)
        # at 60 nobody is stopped: the team passes both, and costs 45 seconds, which
        # is one whole single sample of 25 seconds, and a fraction of another
        assert (limits[60]["team"]["pass"], limits[60]["team"]["k"]) == (1.0, 1)
        assert bench_report.under_limits([], {}, (25, 40)) == {}
        alone = bench_report.under_limits([sample(40, True)], {}, (25, 40, 60))
        assert (
            alone[40]["single"]["pass"] == 1.0
        ), "stopped at the limit, and what it wrote passed"

    def test_passes_by_wall_clock(self):
        def sample(wall, passed):
            return {"wall_seconds": wall, "passed": passed}

        samples = [sample(100, True), sample(200, False), sample(500, True)]
        assert bench_report.latency(samples, (100, 300, 600)) == {
            100: 0.33,
            300: 0.33,
            600: 0.67,
        }, "a pass counts at the first checkpoint after it finished"
        assert bench_report.checkpoints(samples, (100, 300, 600, 900)) == [
            100,
            300,
            600,
        ], "every point below the longest attempt, and the first one past it"
        assert bench_report.latency([], (100,)) == {}

    def test_the_sessions_of_an_attempt(self):
        def record(seconds):
            return {"seconds": seconds}

        assert bench_matrix.sessions_of({"session_seconds": 12.0}) == [12.0]
        assert bench_matrix.sessions_of({"workers": None, "planner": record(3)}) == [
            0.0
        ]
        team = {"workers": [record(5), record(7)], "planner": record(2), "merger": None}
        assert bench_matrix.sessions_of(team) == [5.0, 7.0, 2.0]
        assert bench_matrix.sessions_of(dict(team, merger=record(4), planner=None)) == [
            5.0,
            7.0,
            4.0,
        ]
        assert bench_matrix.stopped_sessions({"session_seconds": 12.0}) == 0
        assert bench_matrix.stopped_sessions({"timed_out": True}) == 1
        stopped = dict(team, workers=[record(5), {"seconds": 60, "timed_out": True}])
        assert bench_matrix.stopped_sessions(stopped) == 1
        assert (
            bench_matrix.stopped_sessions(dict(stopped, merger={"timed_out": True}))
            == 2
        )

    def test_what_kept_an_attempt_from_passing_is_named(self):
        ok = {"acceptance": {"exit_code": 0, "failed": 0, "errors": 0}, "patch": True}
        assert bench_matrix.why(ok) == ""
        assert bench_matrix.why({"acceptance": None}) == "nothing written"
        failing = {"acceptance": {"exit_code": 1, "failed": 3, "errors": 0}}
        assert bench_matrix.why(dict(failing, patch=True)) == "tests"
        assert (
            bench_matrix.why(dict(failing, patch=True, unresolved=["pkg/a.py"]))
            == "conflict"
        )
        assert (
            bench_matrix.why(
                dict(failing, patch=False, planned=True, planner={"error": "no plan"})
            )
            == "no plan"
        )
        slow = {"acceptance": {"exit_code": None, "timed_out": True}}
        assert bench_matrix.why(dict(slow, patch=True)) == "tests timed out"
        row = bench_matrix.summarize(
            [
                ok,
                dict(failing, patch=True),
                {"acceptance": None},
                dict(slow, patch=True),
            ]
        )
        assert row["failed_because"] == {
            "tests": 1,
            "nothing written": 1,
            "tests timed out": 1,
        }

    def test_independent_sampling_buys_whole_samples(self):
        single = [
            _attempt(passed, 100, 1000) for passed in (True, False) for _ in (0, 1)
        ]
        assert bench_report.sampling(single, 2900, "billed") == (
            2,
            0.75,
        ), "a budget buys whole samples, not 2.9 of them"
        assert bench_report.sampling(single, 3000, "billed") == (3, 0.875)
        assert bench_report.sampling(single, 999, "billed") == (0, 0.0)
        assert bench_report.sampling([], 5000, "billed") == (0, 0.0)

    def test_the_team_is_compared_with_sampling_over_resamples_of_both(self):
        single = [_attempt(passed, 100, 1000) for passed in (True, False, True, False)]
        team = [_attempt(True, 200, 3000)] * 4
        # every resample buys the same k; only the single agent's own rate moves, over
        # the rates four resampled samples can have: none, one, two, three or all four
        for cost in ("billed", "agent_seconds"):
            diff = bench_report.ahead(team, single, cost, draws=2000)
            assert diff["low"] == 0.0, "when all four resampled samples passed"
            assert (
                diff["high"] == 1.0
            ), "when none of the four did: sampling reaches nothing"
            assert diff["ahead"] == pytest.approx(
                15 / 16, abs=0.04
            ), "ahead unless every single sample resampled passed"
        losing = bench_report.ahead(
            [_attempt(False, 200, 3000)] * 4, single, "billed", 800
        )
        assert losing == {"low": -1.0, "high": 0.0, "ahead": 0.0}
        assert bench_report.ahead(team, [], "billed", 10) is None
        assert bench_report.ahead([], single, "billed", 10) is None

    def test_a_matrix_on_disk_is_read_against_its_single_agent(self, tmp_path, capsys):
        out = tmp_path / "runs"

        def put(kind, index, result):
            run = out / "matrix_synth8" / kind / f"run-{index}"
            run.mkdir(parents=True)
            (run / "result.json").write_text(json.dumps(result), encoding="utf-8")

        for index in range(4):
            put("single", index, dict(_result(index < 2, 100), task="tasks_synth8"))
        for index in range(4):
            put(
                "team-iso",
                index,
                dict(
                    _result(True, 50),
                    task="tasks_synth8",
                    agent_seconds=200,
                    wall_seconds=60,
                    workers=[{"seconds": 100}, {"seconds": 100}],
                ),
            )
        rows, (*_, limits, taken) = bench_report.matrix_rows(
            out, "matrix_synth8", draws=200
        )
        assert taken == "", "the matrix has its own single agent"
        assert [row["kind"] for row in rows] == ["single", "team-iso"]
        assert (rows[0]["passes"], rows[0]["n"], rows[0]["billed"]) == (2, 4, 1100)
        assert "against_sampling" not in rows[0] and "under_limits" not in rows[0]
        team = rows[1]["against_sampling"]
        assert (team["tokens"]["k"], team["agent-s"]["k"]) == (1, 2)
        assert (team["tokens"]["B"], team["tokens"]["C"]) == (0.5, 1.0)
        assert (team["wall"]["k"], team["wall"]["B"]) == (
            0,
            0.0,
        ), "the team's wall clock (60s) is shorter than one single sample (100s)"
        assert team["fisher_p"] == pytest.approx(6 / 14, abs=0.01)
        assert team["agent-s"]["diff"]["ahead"] > 0.9
        assert list(limits) == [
            60,
            120,
        ], "up to the longest session, and the first limit past it"
        assert (
            limits[60]["single"]["pass"] == 0.0
        ), "every sample took 100 seconds: under a limit of 60 none of them finishes"
        assert limits[120]["single"] == {"pass": 0.5, "agent_seconds": 100.0}
        assert limits[120]["team-iso"] == {
            "pass": 1.0,
            "agent_seconds": 200.0,
            "k": 2,
            "B": 0.75,
        }, "two writers of 100 seconds cost two single samples"
        assert limits[60]["team-iso"]["pass"] == 0.0, "its writers needed 100 seconds"
        assert (
            rows[1]["under_limits"][120]["k"] == 2
        ), "a team row carries its own line of the table"
        bench_report.report(out, ["matrix_synth8", "matrix_none"], draws=100)
        text = capsys.readouterr().out
        assert "=== matrix_synth8  (tasks_synth8)" in text
        assert "=== matrix_none: no finished attempt" in text
        assert "against independent sampling that costs the same" in text
        assert "-- under a time limit per agent" in text
        assert "   60 single" in text and "  120 team-iso" in text
        assert "-- passes by wall clock" in text

    def test_a_matrix_of_teams_only_takes_its_single_agent_from_the_same_task(
        self, tmp_path, capsys
    ):
        out = tmp_path / "runs"

        def put(matrix, kind, index, result):
            run = out / matrix / kind / f"run-{index}"
            run.mkdir(parents=True)
            (run / "result.json").write_text(json.dumps(result), encoding="utf-8")

        team = dict(
            _result(True, 50),
            task="an-issue",
            agent_seconds=200,
            wall_seconds=60,
            workers=[{"seconds": 100}, {"seconds": 100}],
        )
        for index in range(4):
            put(
                "matrix_real_issue",
                "single",
                index,
                dict(_result(index < 2, 100), task="an-issue"),
            )
        for index in range(2):
            put("matrix_real_team_issue", "team-iso", index, team)
        rows, (*_, taken) = bench_report.matrix_rows(out, "matrix_real_team_issue", 100)
        assert (
            taken == "" and "against_sampling" not in rows[0]
        ), "nothing to compare with"
        rows, (*_, taken) = bench_report.matrix_rows(
            out, "matrix_real_team_issue", 100, "matrix_real_issue"
        )
        assert taken == "matrix_real_issue"
        assert rows[0]["singles_from"] == "matrix_real_issue"
        assert rows[0]["against_sampling"]["agent-s"]["k"] == 2
        assert list(rows[0]["under_limits"]) == [60, 120]
        bench_report.report(
            out,
            ["matrix_real_team_issue"],
            draws=100,
            singles={"matrix_real_team_issue": "matrix_real_issue"},
        )
        text = capsys.readouterr().out
        assert (
            "-- the single agent's samples are those of matrix_real_issue, the same task"
            in text
        )
        rows, (*_, taken) = bench_report.matrix_rows(
            out, "matrix_real_team_issue", 100, "matrix_none"
        )
        assert (
            taken == "" and "against_sampling" not in rows[0]
        ), "a matrix that has no single agent either leaves the team alone"

    def test_a_single_agent_with_repair_rounds_is_a_method_of_its_own(self, tmp_path):
        out = tmp_path / "runs"

        def put(kind, index, result):
            run = out / "matrix_synth8" / kind / f"run-{index}"
            run.mkdir(parents=True)
            (run / "result.json").write_text(json.dumps(result), encoding="utf-8")

        for index in range(4):
            put("single", index, dict(_result(index < 2, 100), task="t"))
            put(
                "single-repair",
                index,
                dict(
                    _result(True, 50),
                    task="t",
                    agent_seconds=200,
                    wall_seconds=60,
                    rounds=[
                        {"seconds": 100, "timed_out": True},
                        {"seconds": 50},
                    ],
                ),
            )
        rows, (*_, taken) = bench_report.matrix_rows(out, "matrix_synth8", 100)
        kinds = {row["kind"]: row for row in rows}
        assert "against_sampling" not in kinds["single"]
        repair = kinds["single-repair"]["against_sampling"]
        assert repair["agent-s"]["k"] == 2, "it costs two single samples"
        assert repair["agent-s"]["C"] == 1.0, "and passes every time here"
        assert kinds["single-repair"]["stopped"] == 1.0
        assert taken == "", "the baseline is the matrix's own single agent"


class TestPlan:
    def _repo(self, tmp_path):
        (tmp_path / "pkg").mkdir()
        (tmp_path / "pkg" / "a.py").write_text("", encoding="utf-8")
        return tmp_path

    def test_a_plan_gives_every_writer_its_own_files(self, tmp_path):
        repo = self._repo(tmp_path)
        plan = {
            "subtasks": [
                {"name": "w0", "files": ["pkg/a.py"]},
                {"name": "w1", "files": ["pkg/new.py"], "brief": "the new module"},
            ]
        }
        checked = bench_team._check_plan(plan, repo, 2)
        assert [part["files"] for part in checked] == [["pkg/a.py"], ["pkg/new.py"]]
        assert [part["brief"] for part in checked] == ["", "the new module"]

    @pytest.mark.parametrize(
        "plan, reason",
        [
            (None, "no list of subtasks"),
            ({"subtasks": []}, "0 parts"),
            ({"subtasks": [{"name": "w0", "files": ["pkg/a.py"]}] * 3}, "3 parts"),
            (
                {
                    "subtasks": [
                        {"name": "w0", "files": ["pkg/a.py"]},
                        {"name": "w0", "files": []},
                    ]
                },
                "no name of its own",
            ),
            ({"subtasks": [{"name": "w0", "files": []}]}, "no files"),
            (
                {"subtasks": [{"name": "w0", "files": ["../elsewhere/a.py"]}]},
                "not in the repository",
            ),
            (
                {"subtasks": [{"name": "w0", "files": ["/etc/passwd"]}]},
                "not in the repository",
            ),
            (
                {"subtasks": [{"name": "w0", "files": ["pkg/nowhere/a.py"]}]},
                "not in the repository",
            ),
            ({"subtasks": [{"name": "w0", "files": [3]}]}, "not in the repository"),
        ],
    )
    def test_what_is_wrong_with_a_plan_is_said(self, tmp_path, plan, reason):
        with pytest.raises(ValueError, match=reason):
            bench_team._check_plan(plan, self._repo(tmp_path), 2)


class TestAttempt:
    """A whole attempt with the stand-in for Codex: every writer writes the reference
    implementation, so that what is under test is the runner and not the model."""

    @pytest.mark.asyncio
    async def test_an_isolated_team_is_judged_on_what_the_writers_merged(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        result = await bench_team.attempt(
            task, cfg, tmp_path / "runs", 0, 30, isolate=True, scope=True
        )
        assert [writer["merge"] for writer in result["workers"]] == ["clean"] * 3
        assert all(writer["scoped"] for writer in result["workers"])
        assert result["patch"], "the merged work is the submission, not HEAD's diff"
        assert bench_matrix.passed(result)
        assert not result["unfinished"]
        assert (
            result["tokens"]["input_tokens"],
            result["tokens"]["output_tokens"],
        ) == (
            3000,
            300,
        )
        assert result["items"]["command_execution"] == 6, "two files, three writers"
        assert not list((pathlib.Path(result["worktree"])).glob("tests/test_hidden*"))

    @pytest.mark.asyncio
    async def test_a_shared_worktree_team_needs_no_merge(self, tmp_path, monkeypatch):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        result = await bench_team.attempt(task, cfg, tmp_path / "runs", 0, 30)
        assert result["patch"] and bench_matrix.passed(result)
        assert "merge" not in result["workers"][0]

    @pytest.mark.asyncio
    async def test_a_planner_session_decides_what_the_writers_get(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        result = await bench_team.attempt(
            task, cfg, tmp_path / "runs", 0, 30, isolate=True, scope=True, planner=True
        )
        plan = result["planner"]
        assert "error" not in plan and [part["name"] for part in plan["subtasks"]] == [
            "w0",
            "w1",
            "w2",
        ]
        owned = sorted(path for part in plan["subtasks"] for path in part["files"])
        modules = sorted(
            path.name
            for path in (task / "repo" / "synthlib").glob("*.py")
            if path.name != "__init__.py"
        )
        assert owned == sorted(f"synthlib/{name}" for name in modules)
        assert all(
            writer["scoped"] and writer["merge"] == "clean"
            for writer in result["workers"]
        )
        assert bench_matrix.passed(result) and result["planned"]
        assert (
            result["tokens"]["input_tokens"] == 4000
        ), "the planner's cost is the team's"

    @pytest.mark.asyncio
    async def test_without_a_usable_plan_no_writer_starts(self, tmp_path, monkeypatch):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        # a stand-in that plans nothing: every session is told to write files it does not have
        cfg = dict(cfg, codex=str(_plannerless(tmp_path)))
        result = await bench_team.attempt(
            task, cfg, tmp_path / "runs", 0, 30, isolate=True, planner=True
        )
        assert "no list of subtasks" in result["planner"]["error"]
        assert result["workers"] == [] and not result["patch"]

    @pytest.mark.asyncio
    async def test_a_task_without_a_prepared_split_is_planned(
        self, tmp_path, monkeypatch
    ):
        """A real issue comes with no split: the plan is the only one there is."""
        task, cfg = _task(tmp_path, "none")
        (task / "split.json").unlink()
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        result = await bench_team.attempt(
            task, cfg, tmp_path / "runs", 0, 30, isolate=True, scope=True, planner=True
        )
        assert [writer["name"] for writer in result["workers"]] == [
            "w0",
            "w1",
            "w2",
            "w3",
        ], "a task without a split gets WRITERS writers"
        assert all(writer["merge"] == "clean" for writer in result["workers"])
        assert bench_matrix.passed(result)

        two = await bench_team.attempt(
            task, cfg, tmp_path / "runs-2", 2, 30, isolate=True, planner=True
        )
        assert [writer["name"] for writer in two["workers"]] == ["w0", "w1"]
        assert bench_matrix.passed(two)

    @pytest.mark.asyncio
    async def test_a_planner_can_hand_a_shared_file_to_every_writer(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "shared-init")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        result = await bench_team.attempt(
            task,
            cfg,
            tmp_path / "runs",
            0,
            30,
            isolate=True,
            scope=True,
            planner=True,
            union=True,
        )
        plan = result["planner"]
        assert "error" not in plan
        assert all("synthlib/__init__.py" in part["files"] for part in plan["subtasks"])
        assert result["conflicts"] == ["synthlib/__init__.py"]
        assert result["unresolved"] == [] and bench_matrix.passed(result)

    @pytest.mark.asyncio
    async def test_a_single_agent_is_judged_on_its_working_tree(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "shared-init")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        result = await bench_single.attempt(task, cfg, tmp_path / "runs", 30)
        assert bench_matrix.passed(result) and not result["unfinished"]
        assert (
            result["tokens"]["input_tokens"],
            result["items"]["command_execution"],
        ) == (
            1000,
            7,
        )

    @pytest.mark.asyncio
    async def test_a_shared_file_conflicts_until_it_is_resolved(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "shared-init")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        plain = await bench_team.attempt(
            task, cfg, tmp_path / "plain", 0, 30, isolate=True, scope=True
        )
        assert plain["conflicts"] == ["synthlib/__init__.py"]
        assert "synthlib/__init__.py" in plain["unresolved"]
        assert not bench_matrix.passed(plain), "the markers are left for the merger"

        resolved = await bench_team.attempt(
            task, cfg, tmp_path / "union", 0, 30, isolate=True, scope=True, union=True
        )
        assert resolved["conflicts"] == ["synthlib/__init__.py"]
        assert resolved["unresolved"] == []
        assert bench_matrix.passed(resolved)


class TestSample:
    """What counts as a sample of the matrix. A session stopped at its time limit got
    its answer from the model and used its budget: a sample, and a failed one unless
    what it wrote by then passes. What it had spent is read from its rollout. A session
    that the model never answered is no verdict on anything: it is repeated."""

    @pytest.mark.asyncio
    async def test_a_single_agent_stopped_at_its_time_limit_is_a_sample(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        monkeypatch.setenv("FAKE_HANG", "30")
        result = await bench_matrix.run_job(
            bench_matrix.parse_job("single:1"),
            task,
            cfg,
            tmp_path / "runs",
            2.0,
            asyncio.Semaphore(1),
        )
        assert result["timed_out"] and not result["unfinished"]
        assert result["retries"] == 0, "it is not repeated"
        assert bench_matrix.passed(result), "what it wrote by then is judged"
        assert 2.0 <= result["session_seconds"] < 5.0
        steps = result["items"]["command_execution"]
        assert (steps, result["untallied"]) == (
            7,
            0,
        ), "six modules and the package file"
        assert result["tokens"] == {
            "input_tokens": 250 * steps,
            "cached_input_tokens": 200 * steps,
            "output_tokens": 25 * steps,
            "total_tokens": 275 * steps,
        }, "counted from the rollout: a turn that did not end has no other record"
        row = bench_matrix.load(tmp_path / "runs")["single"]
        assert (row["n"], row["passes"], row["unfinished"], row["untallied"]) == (
            1,
            1,
            0,
            0.0,
        )
        assert (row["input_tokens"], row["output_tokens"]) == (
            250 * steps,
            25 * steps,
        )

    @pytest.mark.asyncio
    async def test_a_team_whose_writers_used_their_time_limit_is_a_sample(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        monkeypatch.setenv("FAKE_HANG", "30")
        result = await bench_matrix.run_job(
            bench_matrix.parse_job("team-iso-scope:1"),
            task,
            cfg,
            tmp_path / "runs",
            2.0,
            asyncio.Semaphore(1),
        )
        assert all(writer["timed_out"] for writer in result["workers"])
        assert all(
            writer["usage"]["source"] == "rollout" for writer in result["workers"]
        )
        assert not result["unfinished"] and result["retries"] == 0
        assert [writer["merge"] for writer in result["workers"]] == ["clean"] * 3
        assert bench_matrix.passed(result)
        assert result["tokens"]["input_tokens"] == 1500, "two steps per writer"
        assert result["untallied"] == 0

    @pytest.mark.asyncio
    async def test_a_stopped_session_without_a_rollout_is_a_sample_that_is_not_tallied(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        monkeypatch.setenv("FAKE_HANG", "30")
        monkeypatch.setenv("FAKE_NO_ROLLOUT", "1")
        result = await bench_matrix.run_job(
            bench_matrix.parse_job("single:1"),
            task,
            cfg,
            tmp_path / "runs",
            2.0,
            asyncio.Semaphore(1),
        )
        assert result["timed_out"] and not result["unfinished"], "the model did answer"
        assert result["tokens"] == {} and result["untallied"] == 1
        row = bench_matrix.load(tmp_path / "runs")["single"]
        assert (row["n"], row["passes"], row["untallied"]) == (1, 1, 1.0)

    @pytest.mark.asyncio
    async def test_a_session_stopped_before_the_model_answered_is_no_sample(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        # a stand-in that starts and then says nothing until it is stopped: a gateway
        # that takes the request and never answers
        slow = tmp_path / "codex-slow"
        slow.write_text(
            "#!/usr/bin/env python3\nimport time\n"
            'print(\'{"type": "thread.started", "thread_id": "fake"}\', flush=True)\n'
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        slow.chmod(0o755)
        monkeypatch.setattr(bench_matrix, "MAX_TRIES", 3)
        monkeypatch.setattr(bench_matrix, "BACKOFF", (0,))
        result = await bench_matrix.run_job(
            bench_matrix.parse_job("single:1"),
            task,
            dict(cfg, codex=str(slow)),
            tmp_path / "runs",
            2.0,
            asyncio.Semaphore(1),
        )
        assert result["timed_out"] and result["unfinished"] and result["retries"] == 2
        row = bench_matrix.load(tmp_path / "runs")["single"]
        assert (row["n"], row["passes"], row["unfinished"]) == (0, 0, 3)

    @pytest.mark.asyncio
    async def test_an_agent_whose_turn_failed_is_repeated(self, tmp_path, monkeypatch):
        task, cfg = _task(tmp_path, "none")
        # what a session looks like when the model gateway is not behind it: Codex
        # retries, reports the turn as failed, and exits
        dead = tmp_path / "codex-dead"
        dead.write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            "print(json.dumps({'type': 'thread.started', 'thread_id': 'fake'}), flush=True)\n"
            "print(json.dumps({'type': 'error', 'message': 'Reconnecting... 1/5'}), flush=True)\n"
            "print(json.dumps({'type': 'turn.failed', 'error': {'message': '502'}}), flush=True)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        dead.chmod(0o755)
        monkeypatch.setattr(bench_matrix, "MAX_TRIES", 3)
        monkeypatch.setattr(bench_matrix, "BACKOFF", (0,))
        result = await bench_matrix.run_job(
            bench_matrix.parse_job("single:1"),
            task,
            dict(cfg, codex=str(dead)),
            tmp_path / "runs",
            2.0,
            asyncio.Semaphore(1),
        )
        assert result["unfinished"] and result["retries"] == 2
        attempts = list((tmp_path / "runs" / "single").glob("*/result.json"))
        assert len(attempts) == 3, "every attempt stays on disk"
        row = bench_matrix.load(tmp_path / "runs")["single"]
        assert (row["n"], row["passes"], row["unfinished"]) == (0, 0, 3)


class TestRepair:
    """A single agent with repair rounds: after a round the project's visible tests are
    run, and a failing round is told what they reported. The hidden acceptance is the
    verdict at the end, and is never shown."""

    @pytest.mark.asyncio
    async def test_the_visible_tests_are_what_a_repair_round_hears(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        monkeypatch.setenv("FAKE_STUB", str(task / "repo"))
        monkeypatch.setenv("FAKE_REPAIR", "1")
        result = await bench_single.attempt(task, cfg, tmp_path / "runs", 30, rounds=2)
        assert [record["round"] for record in result["rounds"]] == [1, 2]
        assert result["feedback"]["exit_code"] not in (
            0,
            None,
        ), "the first round's stubs fail the visible tests"
        assert bench_matrix.passed(result), "the second round fixed what it was shown"
        assert result["tokens"]["input_tokens"] == 2000, "both rounds are the cost"
        assert (result["untallied"], result["unfinished"]) == (0, False)
        assert result["items"]["command_execution"] == 2 * 7, "seven files, two rounds"
        assert "test_hidden" not in json.dumps(
            result["feedback"]
        ), "the acceptance command's name is not what the agent was shown"
        assert bench_matrix.sessions_of(result) == [
            result["rounds"][0]["seconds"],
            result["rounds"][1]["seconds"],
        ], "the rounds are the sessions of the attempt"

    @pytest.mark.asyncio
    async def test_without_repair_rounds_there_is_one_session(
        self, tmp_path, monkeypatch
    ):
        task, cfg = _task(tmp_path, "none")
        monkeypatch.setenv("FAKE_GOLD", str(task / "gold"))
        result = await bench_single.attempt(task, cfg, tmp_path / "runs", 30)
        assert [record["round"] for record in result["rounds"]] == [1]
        assert result["feedback"] is None and bench_matrix.passed(result)


class TestPulsingTeam:
    """The write-review team -- mailboxes, reviewers, acceptance as the verdict -- in
    the matrix's shape, with scripted sessions: the plumbing, without a model."""

    @pytest.mark.asyncio
    async def test_the_pulsing_team_is_judged_and_costed(self, tmp_path):
        import pulsing as pul

        task, cfg = _task(tmp_path, "none")
        cfg = dict(cfg, settle_secs=0.05, poll_secs=0.02, board_tools=False)
        gold = task / "gold" / "synthlib"

        def script(handle):
            if handle.role == "writer":
                for path in sorted(gold.glob("*.py")):
                    (handle.worktree / "synthlib" / path.name).write_bytes(
                        path.read_bytes()
                    )
                return "done"
            return "CLEAN"

        await pul.init()
        try:
            result = await bench_pulsing.attempt(
                task,
                cfg,
                tmp_path / "runs" / "pulsing",
                sessions=lambda worktree: ScriptedSessions(worktree, script),
            )
        finally:
            await pul.shutdown()
            bench_pulsing._started["done"] = False
        assert result["pulsing"] and bench_matrix.passed(result), result["verdict"]
        assert result["verdict"] == "clean"
        assert not result["unfinished"], "a scripted session is answered by definition"
        assert [record["role"] for record in result["sessions"]].count("writer") == 1
        assert len(result["sessions"]) >= 8, "the writer and its reviewers"
        assert result["agent_seconds"] >= 0 and result["wall_seconds"] >= 0
        row = bench_matrix.load(tmp_path / "runs")["pulsing"]
        assert (row["n"], row["passes"], row["unfinished"]) == (1, 1, 0)
        assert bench_matrix.sessions_of(result) == [
            record["seconds"] for record in result["sessions"]
        ], "the team's cost is every session it ran"

    @pytest.mark.asyncio
    async def test_one_reviewer_is_a_team_of_its_own(self, tmp_path):
        import pulsing as pul

        task, cfg = _task(tmp_path, "none")
        cfg = dict(cfg, settle_secs=0.05, poll_secs=0.02, board_tools=False)
        gold = task / "gold" / "synthlib"

        def script(handle):
            if handle.role == "writer":
                for path in sorted(gold.glob("*.py")):
                    (handle.worktree / "synthlib" / path.name).write_bytes(
                        path.read_bytes()
                    )
                return "done"
            return "CLEAN"

        await pul.init()
        try:
            result = await bench_pulsing.attempt(
                task,
                cfg,
                tmp_path / "runs" / "pulsing",
                sessions=lambda worktree: ScriptedSessions(worktree, script),
                reviewers=1,
            )
        finally:
            await pul.shutdown()
            bench_pulsing._started["done"] = False
        reviews = [
            record
            for record in result["sessions"]
            if record["role"].startswith("review")
        ]
        assert len(reviews) == 1, "one review check, and its reply was enough"
        assert bench_matrix.passed(result)
