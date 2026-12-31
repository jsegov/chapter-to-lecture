"""End-to-end subprocess protocol tests for the root `hooks.json` PostToolUse hook.

Executes the EXACT `command` string parsed from `<PLUGIN_ROOT>/hooks.json` with
`cwd=<PLUGIN_ROOT>` and `PLUGIN_ROOT` exported in env, matching Antigravity's live
native plugin hook runner across all 5 verbatim matcher tools.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOKS_JSON_PATH = REPO_ROOT / "hooks.json"

ALL_FIVE_MATCHER_TOOLS: tuple[tuple[str, str], ...] = (
    ("write_file", "Path"),
    ("edit_file", "Path"),
    ("write_to_file", "TargetFile"),
    ("replace_file_content", "TargetFile"),
    ("multi_replace_file_content", "TargetFile"),
)

CLEAN_SCENE_CODE = """\
from lecture_kit import Formula, LectureScene, SafeTitle, _C


class SceneHookClean(LectureScene):
    def construct(self) -> None:
        title = SafeTitle("Clean Hook Scene")
        eq = Formula(r"\\kappa = \\frac{P_o - P_e}{1 - P_e}", color=_C.YELLOW)
        self.add(title, eq)
        self.wait(0.2)
"""

WARNINGS_ONLY_SCENE_CODE = """\
from manim import MarkupText, Scene


class SceneWarningsOnly(Scene):
    def construct(self) -> None:
        txt = MarkupText("Advisory warning only")
        self.add(txt)
"""

VIOLATING_SCENE_CODE = """\
import subprocess
from manim import ImageMobject, MathTex, ShowCreation, VGroup
from lecture_kit import LectureScene


class SceneViolations(LectureScene):
    def construct(self) -> None:
        eq = MathTex(r"\\kappa")
        card = ImageMobject("card.png")
        card.set_resampling_algorithm("lanczos")
        bad_group = VGroup(card)
        self.play(ShowCreation(eq))
        self.add(bad_group)
"""


def _load_hook_entry() -> tuple[set[str], str, int]:
    data = json.loads(HOOKS_JSON_PATH.read_text(encoding="utf-8"))
    group = data["chapter-to-lecture-scene-ast-lint"]
    assert group["enabled"] is True
    entry = group["PostToolUse"][0]
    matcher_tools = set(entry["matcher"].split("|"))
    hook = entry["hooks"][0]
    assert hook["type"] == "command"
    return matcher_tools, str(hook["command"]), int(hook["timeout"])


def _run_hook_command(
    stdin_text: str,
    *,
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], float]:
    _, command, timeout = _load_hook_entry()
    env = {
        **os.environ,
        "PLUGIN_ROOT": str(REPO_ROOT),
        "PLUGIN_DATA": str(REPO_ROOT / ".tmp-plugin-data-unused"),
    }
    if extra_env:
        env.update(extra_env)

    # Execute the exact command parsed from hooks.json with cwd=<PLUGIN_ROOT>
    argv = shlex.split(command)
    t0 = time.monotonic()
    proc = subprocess.run(
        argv,
        input=stdin_text,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    return proc, elapsed_ms


def _make_post_tool_use_payload(
    *,
    tool_name: str,
    arg_key: str,
    target_path: str,
    cwd: Path,
    error: str = "",
) -> str:
    payload: dict[str, Any] = {
        "conversationId": "conv-hook-protocol-test",
        "workspacePaths": [str(cwd)],
        "transcriptPath": str(cwd / "transcript.jsonl"),
        "artifactDirectoryPath": str(cwd / "artifacts"),
        "modelName": "auto",
        "lastUserInput": "Write Scene 1",
        "hookEventName": "PostToolUse",
        "cwd": str(cwd),
        "stepIdx": 7,
        "error": error,
        "toolCall": {
            "id": "toolu_test_01",
            "name": tool_name,
            "args": {arg_key: target_path},
        },
    }
    return json.dumps(payload)


def test_hooks_json_matcher_covers_all_five_tools() -> None:
    matcher_tools, command, timeout = _load_hook_entry()
    expected = {tool for tool, _ in ALL_FIVE_MATCHER_TOOLS}
    assert matcher_tools == expected
    assert "uv run --no-project" in command
    assert timeout <= 10


@pytest.mark.parametrize(
    "unrelated_rel",
    [
        "README.md",
        "foo/bar.py",
        "04_scenes/helper.py",
        "04_scenes/scene_01_trace23_hook/notes.txt",
    ],
)
def test_hook_fast_exits_on_unrelated_edits_under_500ms(
    tmp_path: Path,
    unrelated_rel: str,
) -> None:
    # Warm up uv once before strict timing assertion so OS page-cache jitter doesn't flake
    warm_payload = _make_post_tool_use_payload(
        tool_name="write_file",
        arg_key="Path",
        target_path="README.md",
        cwd=tmp_path,
    )
    _run_hook_command(warm_payload)

    payload = _make_post_tool_use_payload(
        tool_name="write_to_file",
        arg_key="TargetFile",
        target_path=unrelated_rel,
        cwd=tmp_path,
    )
    proc, elapsed_ms = _run_hook_command(payload)

    assert proc.returncode == 0, f"stderr={proc.stderr}"
    assert json.loads(proc.stdout) == {}
    assert elapsed_ms < 500.0, f"Fast-exit took {elapsed_ms:.1f}ms (budget < 500ms)"
    assert not (REPO_ROOT / ".venv").exists(), "Hook must never create .venv inside repo root"


def test_hook_skips_when_tool_call_errored(tmp_path: Path) -> None:
    scene_file = (
        tmp_path / "lectures" / "book" / "ch04" / "04_scenes" / "scene_01_trace23_hook" / "scene.py"
    )
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text(VIOLATING_SCENE_CODE, encoding="utf-8")

    payload = _make_post_tool_use_payload(
        tool_name="write_file",
        arg_key="Path",
        target_path="lectures/book/ch04/04_scenes/scene_01_trace23_hook/scene.py",
        cwd=tmp_path,
        error="EACCES: permission denied",
    )
    proc, _ = _run_hook_command(payload)
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {}


@pytest.mark.parametrize(("tool_name", "arg_key"), ALL_FIVE_MATCHER_TOOLS)
def test_hook_clean_scene_relative_cwd_across_all_five_tools(
    tmp_path: Path,
    tool_name: str,
    arg_key: str,
) -> None:
    rel_path = "lectures/evals_for_ai_engineers/ch04_vertical_slice/04_scenes/scene_01_trace23_hook/scene.py"
    scene_file = tmp_path / rel_path
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text(CLEAN_SCENE_CODE, encoding="utf-8")

    payload = _make_post_tool_use_payload(
        tool_name=tool_name,
        arg_key=arg_key,
        target_path=rel_path,
        cwd=tmp_path,
    )
    proc, _ = _run_hook_command(payload)
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    assert json.loads(proc.stdout) == {}


def test_hook_warnings_only_never_overwrites_tool_result(tmp_path: Path) -> None:
    rel_path = "04_scenes/scene_02_fig41_workflow/scene.py"
    scene_file = tmp_path / rel_path
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text(WARNINGS_ONLY_SCENE_CODE, encoding="utf-8")

    payload = _make_post_tool_use_payload(
        tool_name="replace_file_content",
        arg_key="TargetFile",
        target_path=rel_path,
        cwd=tmp_path,
    )
    proc, _ = _run_hook_command(payload)
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    assert json.loads(proc.stdout) == {}, "Warnings-only scene must emit {} without overwriteResult"


@pytest.mark.parametrize(("tool_name", "arg_key"), ALL_FIVE_MATCHER_TOOLS)
def test_hook_violating_scene_returns_strict_single_key_overwrite_result(
    tmp_path: Path,
    tool_name: str,
    arg_key: str,
) -> None:
    rel_path = "lectures/book/ch04/04_scenes/scene_03_skewed_trap_kappa/scene.py"
    scene_file = tmp_path / rel_path
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text(VIOLATING_SCENE_CODE, encoding="utf-8")

    payload = _make_post_tool_use_payload(
        tool_name=tool_name,
        arg_key=arg_key,
        target_path=rel_path,
        cwd=tmp_path,
    )
    proc, _ = _run_hook_command(payload)
    assert proc.returncode == 0, f"Hook must always fail-open with exit 0; stderr={proc.stderr}"

    parsed = json.loads(proc.stdout)
    # Strict Antigravity camelCase protojson contract: ONLY `overwriteResult` is permitted
    assert set(parsed.keys()) == {"overwriteResult"}, f"Unexpected protojson keys: {parsed.keys()}"
    msg = parsed["overwriteResult"]
    assert isinstance(msg, str) and len(msg) > 20

    # Verify all injected violations surfaced with rule IDs & line numbers
    for expected_rule in ("CTL001", "CTL002", "CTL004", "CTL005", "CTL008"):
        assert expected_rule in msg, f"Missing {expected_rule} in overwriteResult:\n{msg}"
    assert "L1 " in msg or "L8 " in msg or "L10 " in msg, f"Expected line numbers in:\n{msg}"


def test_hook_fail_open_on_malformed_json_and_missing_file(tmp_path: Path) -> None:
    # 1. Malformed JSON on stdin -> exit 0, stdout {}
    bad_proc, _ = _run_hook_command("{not valid json")
    assert bad_proc.returncode == 0
    assert json.loads(bad_proc.stdout) == {}

    # 2. Missing target scene.py on disk -> exit 0, stdout {}
    missing_payload = _make_post_tool_use_payload(
        tool_name="edit_file",
        arg_key="Path",
        target_path="04_scenes/scene_99_missing/scene.py",
        cwd=tmp_path,
    )
    miss_proc, _ = _run_hook_command(missing_payload)
    assert miss_proc.returncode == 0
    assert json.loads(miss_proc.stdout) == {}


def test_hook_surfaces_ctl013_through_ctl016_violations(tmp_path: Path) -> None:
    rel_path = "lectures/book/ch04/04_scenes/scene_09_v100_rules/scene.py"
    scene_file = tmp_path / rel_path
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text(
        """\
from manim import Dot, Indicate, MoveAlongPath, RoundedRectangle, TracedPath
from lecture_kit import LectureScene, ProseText, SafeTitle, _C


class SceneV100Violations(LectureScene):
    def construct(self) -> None:
        title = SafeTitle("Cohen's κ — Chapter 4")
        card = self.load_card("flow")
        route = card.route_mobject("loop_back")
        dot = Dot(route.get_start())
        trail = TracedPath(dot.get_center, stroke_width=4.5)
        box = RoundedRectangle(width=4.0, height=2.0, fill_opacity=0.92)
        self.add(title, trail, dot, box)
        self.play(MoveAlongPath(dot, route), Indicate(box))
""",
        encoding="utf-8",
    )

    payload = _make_post_tool_use_payload(
        tool_name="write_to_file",
        arg_key="TargetFile",
        target_path=rel_path,
        cwd=tmp_path,
    )
    proc, _ = _run_hook_command(payload)
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    parsed = json.loads(proc.stdout)
    assert set(parsed.keys()) == {"overwriteResult"}
    msg = parsed["overwriteResult"]
    for rule in ("CTL013", "CTL014", "CTL015", "CTL016"):
        assert rule in msg, f"Missing {rule} in hook overwriteResult:\n{msg}"


def test_hook_handles_null_bytes_and_invalid_utf8_safely(tmp_path: Path) -> None:
    # 1. Null-byte scene.py -> syntax error surfaced in overwriteResult, exit 0
    null_rel = "04_scenes/scene_97_null/scene.py"
    null_file = tmp_path / null_rel
    null_file.parent.mkdir(parents=True, exist_ok=True)
    null_file.write_bytes(b"x = 1\x00\n")

    null_payload = _make_post_tool_use_payload(
        tool_name="write_file",
        arg_key="Path",
        target_path=null_rel,
        cwd=tmp_path,
    )
    null_proc, _ = _run_hook_command(null_payload)
    assert null_proc.returncode == 0
    null_parsed = json.loads(null_proc.stdout)
    assert set(null_parsed.keys()) == {"overwriteResult"}
    assert "SYNTAX ERROR" in null_parsed["overwriteResult"]

    # 2. Invalid UTF-8 bytes in scene.py -> fail-open {}, exit 0
    bin_rel = "04_scenes/scene_98_binary/scene.py"
    bin_file = tmp_path / bin_rel
    bin_file.parent.mkdir(parents=True, exist_ok=True)
    bin_file.write_bytes(b"\xff\xfe\x80\x81not-utf8")

    bin_payload = _make_post_tool_use_payload(
        tool_name="edit_file",
        arg_key="Path",
        target_path=bin_rel,
        cwd=tmp_path,
    )
    bin_proc, _ = _run_hook_command(bin_payload)
    assert bin_proc.returncode == 0
    assert json.loads(bin_proc.stdout) == {}
