"""Pure-stdlib unit & hook-protocol tests for ``lint_scene.py`` (`CTL001`–`CTL012`)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
LINT_SCRIPT = SCRIPTS_DIR / "lint_scene.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lint_scene

# ---------------------------------------------------------------------------
# Stdlib-Only Purity Check
# ---------------------------------------------------------------------------


def test_lint_scene_has_zero_third_party_imports() -> None:
    tree = ast.parse(LINT_SCRIPT.read_text(encoding="utf-8"))
    stdlib = sys.stdlib_module_names
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    non_stdlib = imported - stdlib
    assert not non_stdlib, f"lint_scene.py must be 100% stdlib, found: {non_stdlib}"


# ---------------------------------------------------------------------------
# Clean Baseline Scene
# ---------------------------------------------------------------------------


CLEAN_SCENE = """\
from manim import Create, FadeIn, LEFT, RIGHT
from lecture_kit import (
    DARK_INK,
    EQUATION_DOCK,
    Formula,
    LectureScene,
    MAIN_STAGE,
    ProseText,
    SafeAxes,
    SafeBarChart,
    SafeBraceLabel,
    SafeBullets,
    SafeDecimal,
    SafeGraph,
    SafeInteger,
    SafeLabeledDot,
    SafeMatrix,
    SafeNumberLine,
    SafeSampleSpace,
    SafeTitle,
    SafeTypstProse,
    SafeVariable,
    _C,
    card_group,
    fit_in_zone,
    morph_formula,
    swap_cards,
)


class CleanDemoScene(LectureScene):
    def construct(self):
        title = SafeTitle("Cohen's Kappa")
        eq1 = Formula(r"{{ \\kappa : k }} = \\frac{{{ P_o - P_e : num }}}{{{ 1 - P_e : den }}}")
        eq2 = Formula(r"{{ \\kappa : k }} = {{ 0.48 : val }}")
        pill = SafeTypstProse('#text(fill: rgb("#010101"))[Pass]', color=DARK_INK)
        card1 = self.load_card("trace_card", zone=MAIN_STAGE)
        card2 = self.load_card("diff_card", zone=MAIN_STAGE)
        grp = card_group(card1, pill)
        fit_in_zone(eq1, EQUATION_DOCK)
        self.play(FadeIn(title), Create(eq1), FadeIn(grp))
        self.play(morph_formula(eq1, eq2, key_map={"k": "k"}))
        self.play(swap_cards(card1, card2))
"""


def test_clean_scene_passes_zero_errors_zero_warnings() -> None:
    report = lint_scene.lint_source(CLEAN_SCENE)
    assert report.passed
    assert report.error_count == 0
    assert report.warning_count == 0


# ---------------------------------------------------------------------------
# CTL001: Banned ManimGL, Dead Plugins & Pi Creatures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        "import manimlib\n",
        "from manim_voiceover import VoiceoverScene\n",
        "import manim_dsa\n",
        "from manim import ShowCreation\n",
        "x = TexMobject('a')\n",
        "x = TextMobject('a')\n",
        "class S(GraphScene): pass\n",
        "anim = FadeInFromDown(m)\n",
        "p = PiCreature()\n",
        "w = FRAME_WIDTH\n",
        "g = axes.get_graph(lambda x: x)\n",
        "class S(LectureScene):\n    CONFIG = {'a': 1}\n",
        "c = Code(code='x = 1')\n",
    ],
)
def test_ctl001_banned_manimgl_and_plugins(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    assert any(d.rule_id == "CTL001" and d.severity == "ERROR" for d in rep.diagnostics), (
        rep.diagnostics
    )


# ---------------------------------------------------------------------------
# CTL002: All 10 Hidden TeX Classes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        "m = MathTex(r'x^2')\n",
        "m = Tex('hello')\n",
        "m = SingleStringMathTex(r'x')\n",
        "d = DecimalNumber(3.14)\n",
        "d = DecimalNumber(3.14, mob_class=Text, unit='%')\n",
        "d = Integer(5)\n",
        "nl = NumberLine(x_range=[0, 1, 0.2])\n",
        "ax = Axes(x_range=[0, 1, 0.2], y_range=[0, 1, 0.2])\n",
        "ax = NumberPlane()\n",
        "v = Variable(0.5, 'p')\n",
        "mt = Matrix([[1, 2], [3, 4]])\n",
        "mt = DecimalMatrix([[0.5, 0.5]])\n",
        "b = Brace(mob)\nlbl = b.get_text('hello')\n",
        "lbl = Brace(mob).get_tex(r'x')\n",
        "bl = BraceLabel(mob, 'x')\n",
        "bc = BarChart([1, 2, 3])\n",
        "ss = SampleSpace()\n",
        "t = Title('Hi')\n",
        "b = BulletedList('a', 'b')\n",
        "ld = LabeledDot('A')\n",
        "g = Graph([1, 2], [(1, 2)], labels=True)\n",
        "dg = DiGraph([1, 2], [(1, 2)], labels=True)\n",
        "anim = TransformMatchingTex(a, b)\n",
    ],
)
def test_ctl002_all_10_hidden_tex_classes_blocked_in_typst_mode(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet, math_engine="typst")
    assert any(d.rule_id == "CTL002" and d.severity == "ERROR" for d in rep.diagnostics), (
        rep.diagnostics
    )


def test_ctl002_allows_explicit_safe_overrides_and_latex_opt_in() -> None:
    safe_overrides = """\
d = DecimalNumber(1.2, mob_class=Text)
nl = NumberLine(x_range=[0, 1], label_constructor=ProseText)
ax = Axes(axis_config={"label_constructor": ProseText})
g = Graph([1, 2], [(1, 2)], labels={1: ProseText("1"), 2: ProseText("2")})
"""
    rep_typst = lint_scene.lint_source(safe_overrides, math_engine="typst")
    assert not any(d.rule_id == "CTL002" for d in rep_typst.diagnostics), rep_typst.diagnostics

    rep_latex = lint_scene.lint_source("m = MathTex(r'x^2')\n", math_engine="latex")
    assert not any(d.rule_id == "CTL002" for d in rep_latex.diagnostics)


# ---------------------------------------------------------------------------
# CTL003: Non-Raw LaTeX Strings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        'f = Formula("\\frac{1}{2}")\n',
        'f = Formula("\x0crac{1}{2}")\n',  # literal \f from unescaped \frac
        'f = Formula("\\tau + \\beta")\n',
        'f = MathTypst("\\kappa")\n',
    ],
)
def test_ctl003_non_raw_latex_rejected(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    assert any(d.rule_id == "CTL003" and d.severity == "ERROR" for d in rep.diagnostics), (
        rep.diagnostics
    )


def test_ctl003_raw_and_plain_typst_accepted() -> None:
    src = (
        'a = Formula(r"\\frac{P_o - P_e}{1 - P_e}")\nb = Formula("kappa = (P_o - P_e)/(1 - P_e)")\n'
    )
    rep = lint_scene.lint_source(src)
    assert not any(d.rule_id == "CTL003" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL004: LANCZOS Resampling Ban
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        'card.set_resampling_algorithm("lanczos")\n',
        'card.set_resampling_algorithm("ANTIALIAS")\n',
        'card.set_resampling_algorithm(RESAMPLING_ALGORITHMS["lanczos"])\n',
        "card.set_resampling_algorithm(Image.Resampling.LANCZOS)\n",
        "card.set_resampling_algorithm(Image.LANCZOS)\n",
        "card.set_resampling_algorithm(1)\n",
        'c = AnchorOverlayCard("x.png", resampling_algorithm="lanczos")\n',
    ],
)
def test_ctl004_lanczos_banned(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    assert any(d.rule_id == "CTL004" and d.severity == "ERROR" for d in rep.diagnostics)


def test_ctl004_bicubic_allowed() -> None:
    rep = lint_scene.lint_source('card.set_resampling_algorithm("bicubic")\n')
    assert not any(d.rule_id == "CTL004" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL005: VGroup Wrapping Image/Card & Unsafe Transform
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        'card = self.load_card("trace")\ng = VGroup(card)\n',
        'self.card = AnchorOverlayCard("a.png")\ng = VGroup(self.card)\n',
        'g = VGroup(ImageMobject("a.png"))\n',
        'card = self.load_card("trace")\nvg = VGroup()\nvg.add(card)\n',
        'c1 = self.load_card("a")\nc2 = self.load_card("b")\nanim = Transform(c1, c2)\n',
        'c1 = AnchorOverlayCard("a.png")\nanim = ReplacementTransform(c1, other)\n',
    ],
)
def test_ctl005_vgroup_and_transform_on_cards_rejected(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    assert any(d.rule_id == "CTL005" and d.severity == "ERROR" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL006: External SVGMobject Ban
# ---------------------------------------------------------------------------


def test_ctl006_svgmobject_banned() -> None:
    rep = lint_scene.lint_source('s = SVGMobject("diagram.svg")\n')
    assert any(d.rule_id == "CTL006" and d.severity == "ERROR" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL007: v0.30.0 Forward-Compat
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        "mob.points += RIGHT\n",
        "mob.points[0] = ORIGIN\n",
        "import manim.camera.camera\n",
        "from manim.camera.moving_camera import MovingCamera\n",
    ],
)
def test_ctl007_points_mutation_and_camera_imports_banned(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    assert any(d.rule_id == "CTL007" and d.severity == "ERROR" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL008: Unsafe OS / Subprocess / Network / Destructive Calls
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        "import subprocess\n",
        "import requests\n",
        "from urllib.request import urlopen\n",
        "import http.client\n",
        "import shutil\nshutil.rmtree('/tmp/x')\n",
        "import os\nos.system('ls')\n",
        "from os import system\n",
        "eval('1+1')\n",
        "open('out.txt', 'w')\n",
        "Path('x').write_text('hi')\n",
    ],
)
def test_ctl008_unsafe_io_and_network_banned(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    assert any(d.rule_id == "CTL008" and d.severity == "ERROR" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL009: Audio Cue & Beat ID Parity
# ---------------------------------------------------------------------------


def test_ctl009_audio_manifest_parity(tmp_path: Path) -> None:
    manifest_path = tmp_path / "03_audio" / "scene_01_demo_audio_manifest.json"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scene_id": "scene_01_demo",
                "fps": 30,
                "sample_rate": 24000,
                "total_frames": 300,
                "total_scene_duration_s": 10.0,
                "beats": [
                    {
                        "beat_id": "s01_b01",
                        "tts_chunk_id": "s01_chunk_01",
                        "audio_file": "03_audio/scene_01_demo/abc.wav",
                        "timeline_start_s": 0.0,
                        "speech_start_s": 0.0,
                        "speech_end_s": 8.0,
                        "visual_hold_s": 2.0,
                        "timeline_end_s": 10.0,
                        "spoken_text": "hello",
                        "caption_text": "hello",
                        "cues": {"show_card": 1.0, "reveal_kappa": 5.0},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    scene_path = tmp_path / "04_scenes" / "scene_01_demo" / "scene.py"
    scene_path.parent.mkdir(parents=True)
    scene_path.write_text(
        """\
from lecture_kit import LectureScene
class S(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b99")
        self.timeline.wait_until("missing_cue")
        self.timeline.wait_until("show_card")
        self.timeline.finish_beat("s01_b01")
""",
        encoding="utf-8",
    )
    rep = lint_scene.lint_file(scene_path)
    ctl009_errs = [d for d in rep.diagnostics if d.rule_id == "CTL009" and d.severity == "ERROR"]
    ctl009_warns = [d for d in rep.diagnostics if d.rule_id == "CTL009" and d.severity == "WARNING"]
    assert len(ctl009_errs) == 2
    assert any("s01_b99" in d.message for d in ctl009_errs)
    assert any("missing_cue" in d.message for d in ctl009_errs)
    assert any("reveal_kappa" in d.message for d in ctl009_warns)


# ---------------------------------------------------------------------------
# CTL010: Typst Pure-Black Ink Guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        't = Typst("#set text(fill: black)\\nHi")\n',
        't = SafeTypstProse("#text(fill: rgb(\\"#000000\\"))[Hi]")\n',
        't = SafeTypstProse("Hi", color="#000000")\n',
        'f = Formula(r"{{ x : a }}", color_map={"a": BLACK})\n',
    ],
)
def test_ctl010_pure_black_typst_rejected(snippet: str) -> None:
    rep = lint_scene.lint_source(snippet)
    assert any(d.rule_id == "CTL010" and d.severity == "ERROR" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL011: Fragile Native Primitives (WARNING only)
# ---------------------------------------------------------------------------


def test_ctl011_fragile_primitives_warn_only() -> None:
    src = """\
class RawScene(Scene):
    def construct(self):
        a = MarkupText("hi")
        b = Table([["1", "2"]])
        g = DiGraph([1, 2], [(1, 2)], edge_config={"path_arc": 0.4})
"""
    rep = lint_scene.lint_source(src)
    assert rep.error_count == 0
    assert rep.warning_count >= 4
    assert all(d.rule_id == "CTL011" and d.severity == "WARNING" for d in rep.diagnostics)


# ---------------------------------------------------------------------------
# CTL012: Asset ID & Anchor/Route Key Parity
# ---------------------------------------------------------------------------


def test_ctl012_asset_and_anchor_route_parity(tmp_path: Path) -> None:
    scene_dir = tmp_path / "04_scenes" / "scene_02_fig41"
    assets_dir = scene_dir / "assets"
    assets_dir.mkdir(parents=True)
    (assets_dir / "fig41.anchors.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "asset_id": "fig41",
                "producer": "d2_diagram",
                "spec_hash": "sha256:" + "a" * 64,
                "canvas_px": {
                    "width": 1000,
                    "height": 500,
                    "dpr": 3,
                    "physical_width": 3000,
                    "physical_height": 1500,
                },
                "anchors": {"phase_1": {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}},
                "routes": {"loop_back_fail": [[0.2, 0.2], [0.8, 0.8]]},
            }
        ),
        encoding="utf-8",
    )
    (assets_dir / "asset_index.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "scene_id": "scene_02_fig41",
                "assets_bundle_hash": "sha256:" + "b" * 64,
                "assets": {
                    "fig41": {
                        "asset_id": "fig41",
                        "anchors_path": "04_scenes/scene_02_fig41/assets/fig41.anchors.json",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    scene_py = scene_dir / "scene.py"
    scene_py.write_text(
        """\
from lecture_kit import LectureScene
class S(LectureScene):
    def construct(self):
        bad = self.load_card("nonexistent_card")
        card = self.load_card("fig41")
        r_ok = card.anchor_rect("phase_1")
        r_bad = card.anchor_rect("phase_99")
        rt_ok = card.route_mobject("loop_back_fail")
        rt_bad = card.route_mobject("typo_route")
""",
        encoding="utf-8",
    )
    rep = lint_scene.lint_file(scene_py)
    errs = [d for d in rep.diagnostics if d.rule_id == "CTL012" and d.severity == "ERROR"]
    assert len(errs) == 3
    assert any("nonexistent_card" in d.message for d in errs)
    assert any("phase_99" in d.message for d in errs)
    assert any("typo_route" in d.message for d in errs)


# ---------------------------------------------------------------------------
# Antigravity PostToolUse `--hook` Protojson Contract Tests
# ---------------------------------------------------------------------------


def _run_hook_cli(payload: dict) -> tuple[int, dict, float]:
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(LINT_SCRIPT), "--hook"],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=str(REPO_ROOT),
        check=False,
    )
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    return proc.returncode, json.loads(proc.stdout), elapsed_ms


def test_hook_fast_exit_non_scene_and_errored_calls(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# hi\n", encoding="utf-8")

    rc, out, ms = _run_hook_cli(
        {
            "cwd": str(tmp_path),
            "toolCall": {"name": "write_to_file", "args": {"TargetFile": "README.md"}},
        }
    )
    assert rc == 0
    assert out == {}
    assert ms < 500.0

    # Errored tool call always returns {}
    rc2, out2, _ = _run_hook_cli(
        {
            "cwd": str(tmp_path),
            "error": "Disk full",
            "toolCall": {"name": "write_file", "args": {"Path": "04_scenes/scene_01_a/scene.py"}},
        }
    )
    assert rc2 == 0
    assert out2 == {}


def test_hook_warnings_only_never_overwrites_tool_result(tmp_path: Path) -> None:
    scene_py = tmp_path / "04_scenes" / "scene_01_warn" / "scene.py"
    scene_py.parent.mkdir(parents=True)
    scene_py.write_text(
        "class Raw(Scene):\n    def construct(self):\n        x = MarkupText('hi')\n",
        encoding="utf-8",
    )

    rc, out, _ = _run_hook_cli(
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": "04_scenes/scene_01_warn/scene.py"},
            },
        }
    )
    assert rc == 0
    assert out == {}, "Warnings-only scenes MUST emit {} without overwriteResult"


@pytest.mark.parametrize(
    "tool_name,arg_key",
    [
        ("write_to_file", "TargetFile"),
        ("replace_file_content", "TargetFile"),
        ("multi_replace_file_content", "TargetFile"),
        ("write_file", "Path"),
        ("edit_file", "file_path"),
        ("edit_file", "path"),
    ],
)
def test_hook_resolves_relative_against_stdin_cwd_and_emits_single_key(
    tmp_path: Path,
    tool_name: str,
    arg_key: str,
) -> None:
    scene_py = tmp_path / "04_scenes" / "scene_03_bad" / "scene.py"
    scene_py.parent.mkdir(parents=True, exist_ok=True)
    scene_py.write_text(
        "class Bad(Scene):\n    def construct(self):\n        m = MathTex(r'x')\n",
        encoding="utf-8",
    )

    rc, out, _ = _run_hook_cli(
        {
            "cwd": str(tmp_path),
            "toolCall": {
                "name": tool_name,
                "args": {arg_key: "04_scenes/scene_03_bad/scene.py"},
            },
        }
    )
    assert rc == 0
    assert list(out.keys()) == ["overwriteResult"]
    assert "CTL002" in out["overwriteResult"]
    assert "CTL011" in out["overwriteResult"]  # warnings surfaced alongside errors


def test_standalone_cli_exit_codes(tmp_path: Path) -> None:
    bad_scene = tmp_path / "bad.py"
    bad_scene.write_text("m = MathTex(r'x')\n", encoding="utf-8")
    p_err = subprocess.run(
        [sys.executable, str(LINT_SCRIPT), str(bad_scene), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_err.returncode == 1
    assert json.loads(p_err.stdout)["error_count"] >= 1

    syn_scene = tmp_path / "syn.py"
    syn_scene.write_text("def broken(:\n", encoding="utf-8")
    p_syn = subprocess.run(
        [sys.executable, str(LINT_SCRIPT), str(syn_scene), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_syn.returncode == 2
