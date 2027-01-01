"""Phase 1 Wave 2-C tests for V5 motion grammar & WebScene linters.

Covers:
  - `lint_storyboard.py`: `_is_v5_motion_storyboard()`, tightened `L12` (`L12a`–`L12e`),
    `L13` transition continuity, `L14` anti-slide-deck cap, `L15` concrete-before-abstraction
    (first-intro scoping & rewrite/recap exemptions), and legacy V1–V4 backward compatibility.
  - `lint_scene.py`: `ParallaxDiorama`/`load_diorama` registration (`CTL005`/`CTL012`),
    `CTL017`–`CTL020`, `CTL018(b)` 1-beat exemption, and `--hook` dispatch on `scene.html`.
  - `lint_web_scene.py`: 100% stdlib top-level AST import guard, static rules
    `WCTL001`–`WCTL008`, and live Playwright runtime DOM Gate C (`run_dom_gate_c()`).
"""

from __future__ import annotations

import ast
import copy
import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
TESTS_DIR = REPO_ROOT / "tests"
LINT_SCENE_PY = SCRIPTS_DIR / "lint_scene.py"
LINT_WEB_PY = SCRIPTS_DIR / "lint_web_scene.py"
LINT_STORYBOARD_PY = SCRIPTS_DIR / "lint_storyboard.py"
HOOKS_JSON_PATH = REPO_ROOT / "hooks.json"

for _p in (SCRIPTS_DIR, TESTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import lint_scene
import lint_storyboard
import lint_web_scene
from test_lint_storyboard import _make_clean_storyboard, _prose_with_words
from test_lint_storyboard import _setup_workspace as _write_workspace

# ---------------------------------------------------------------------------
# Helpers for V5 Storyboards & Clean WebScenes
# ---------------------------------------------------------------------------


def _make_v5_clean_storyboard() -> dict[str, Any]:
    """Build a clean V5 storyboard passing L01–L15 with 0 errors and 0 warnings."""
    sb = _make_clean_storyboard()

    # Scene 0 (act1_hook): 6 beats, editorial_plate + diverse shots/camera_moves + >=40% carry_morph
    sc0 = sb["scenes"][0]
    sc0["visual_modality"] = "manim_editorial"
    base_card_id = sc0["assets"][0]["asset_id"]
    base_anchors = list(sc0["assets"][0].get("expected_anchors") or [])
    if len(base_anchors) < 2:
        sc0["assets"][0]["expected_anchors"] = ["a1", "a2"]
        base_anchors = ["a1", "a2"]
    sc0["assets"].append(
        {
            "asset_id": "duplex_plate",
            "producer": "editorial_plate",
            "width_px": 1440,
            "dpr": 2,
            "expected_anchors": ["unit_left", "unit_right"],
            "spec": {
                "prompt": "Warm chalkboard architectural cutaway duplex house, zero text",
                "layers": 2,
            },
        }
    )

    def _make_beat(
        beat_id: str,
        chunk_id: str,
        anchor_id: str,
        *,
        speech_s: float = 15.6,
        hold_s: float = 1.2,
        ponder: bool = False,
        shot_type: str,
        transition_in: str,
        camera_move: str,
        carry_objects: list[str],
        asset_refs: list[str] | None = None,
        target_asset: str | None = None,
        target_anchor: str | None = None,
        action: str = "Reveal next concrete step smoothly",
        display_latex: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return {
            "beat_id": beat_id,
            "tts_chunk_id": chunk_id,
            "pedagogical_intent": "Advance the visual intuition continuously.",
            "audio_track": {
                "spoken_text": _prose_with_words(50, anchor_id=anchor_id),
                "caption_text": "We compare both reviewers directly on concrete examples.",
                "style_cue": "exposition",
                "visual_hold_s": hold_s,
                "pause_and_ponder": ponder,
                "estimated_speech_sec": speech_s,
            },
            "visual_track": {
                "layout_zones": {
                    "top_header": "Reviewer Agreement",
                    "main_stage": "Visual stage",
                    "bottom_caption_safe_zone": "RESERVED_EMPTY",
                },
                "on_screen_text_max_words": 10,
                "active_equation_lines": len(display_latex or []),
                "display_latex": display_latex or [],
                "asset_refs": asset_refs or [],
                "visual_events": [
                    {
                        "trigger": f"anchor:{anchor_id}",
                        "action": action,
                        "target_asset": target_asset,
                        "target_anchor": target_anchor,
                        "duration_hint_sec": 0.8,
                    }
                ],
                "shot_type": shot_type,
                "transition_in": transition_in,
                "camera_move": camera_move,
                "carry_objects": carry_objects,
            },
        }

    sc0["beats"] = [
        _make_beat(
            "s01_b01",
            "s01_chunk_01",
            "s01_a1",
            shot_type="FULL_BLEED_DIORAMA",
            transition_in="beat_cut",
            camera_move="micro_drift",
            carry_objects=["duplex_plate"],
            asset_refs=["duplex_plate"],
            target_asset="duplex_plate",
            target_anchor="unit_left",
            action="Establish full-bleed duplex diorama",
        ),
        _make_beat(
            "s01_b02",
            "s01_chunk_01",
            "s01_a2",
            shot_type="PARALLAX_PUSH",
            transition_in="carry_morph",
            camera_move="parallax_push",
            carry_objects=["duplex_plate"],
            asset_refs=["duplex_plate"],
            target_asset="duplex_plate",
            target_anchor="unit_right",
            action="Dolly and reveal layer_1 structural grid",
        ),
        _make_beat(
            "s01_b03",
            "s01_chunk_02",
            "s01_a3",
            shot_type="RACK_FOCUS_DETAIL",
            transition_in="rack_handoff",
            camera_move="dolly_push",
            carry_objects=["duplex_plate", base_card_id],
            asset_refs=[base_card_id],
            target_asset=base_card_id,
            target_anchor=base_anchors[0],
            action="Rack focus onto reviewer trace card",
        ),
        _make_beat(
            "s01_b04",
            "s01_chunk_02",
            "s01_a4",
            shot_type="SPLIT_STAGE_COMPARE",
            transition_in="carry_morph",
            camera_move="static",
            carry_objects=[base_card_id],
            asset_refs=[base_card_id],
            target_asset=base_card_id,
            target_anchor=base_anchors[1],
            action="Compare reviewer tags across two lanes",
        ),
        _make_beat(
            "s01_b05",
            "s01_chunk_03",
            "s01_a5",
            hold_s=4.2,
            ponder=True,
            shot_type="KINETIC_TYPO_BEAT",
            transition_in="match_cut",
            camera_move="static",
            carry_objects=[base_card_id],
            action="Morph highlighted verdict into reflection question",
        ),
        _make_beat(
            "s01_b06",
            "s01_chunk_03",
            "s01_a6",
            shot_type="LIVE_PARAM_EXPLORER",
            transition_in="carry_morph",
            camera_move="lateral_pan",
            carry_objects=[base_card_id],
            action="Sweep baseline chance slider across twenty examples",
        ),
    ]
    sc0["estimated_duration_sec"] = sum(
        b["audio_track"]["estimated_speech_sec"] + b["audio_track"]["visual_hold_s"]
        for b in sc0["beats"]
    )

    # Annotate scenes 1..4 (2 beats each) cleanly with valid V5 motion grammar
    for s_idx in range(1, len(sb["scenes"])):
        sc = sb["scenes"][s_idx]
        b0, b1 = sc["beats"][0], sc["beats"][1]
        # Move any initial display_latex to beat 1 so beat 0 is concrete and beat 1 morphs to symbol
        if b0["visual_track"]["display_latex"] and not b1["visual_track"]["display_latex"]:
            b1["visual_track"]["display_latex"] = b0["visual_track"]["display_latex"]
            b1["visual_track"]["active_equation_lines"] = len(b1["visual_track"]["display_latex"])
            b0["visual_track"]["display_latex"] = []
            b0["visual_track"]["active_equation_lines"] = 0

        obj_id = f"stage_obj_s{s_idx + 1}"
        b0["visual_track"]["shot_type"] = "FULL_BLEED_DIORAMA"
        b0["visual_track"]["transition_in"] = "beat_cut"
        b0["visual_track"]["camera_move"] = "micro_drift"
        b0["visual_track"]["carry_objects"] = [obj_id]

        if b1["visual_track"]["display_latex"]:
            b1["visual_track"]["shot_type"] = "CONCRETE_TO_SYMBOL_MORPH"
        else:
            b1["visual_track"]["shot_type"] = "PARALLAX_PUSH"
        b1["visual_track"]["transition_in"] = "carry_morph"
        b1["visual_track"]["camera_move"] = "dolly_push"
        b1["visual_track"]["carry_objects"] = [obj_id]

    return sb


CLEAN_WEB_SCENE_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <link rel="stylesheet" href="https://ctl.local/tokens.css" />
  <script src="https://ctl.local/vendor/ctl/web_lecture_kit.js"></script>
  <style>
    html, body {
      margin: 0;
      padding: 0;
      width: 1920px;
      height: 1080px;
      overflow: hidden;
      background: var(--ctl-bg-canvas, #19231F);
      color: var(--ctl-text-primary, #F2EDE2);
      font-family: var(--ctl-font-sans, sans-serif);
    }
    #scene-root {
      position: relative;
      width: 1920px;
      height: 1080px;
      overflow: hidden;
      background: linear-gradient(180deg, rgba(255, 255, 255, 0.04), transparent);
    }
    .title {
      position: absolute;
      left: 80px;
      top: 70px;
      font-size: 48px;
      margin: 0;
      color: #F2EDE2;
    }
    .ctl-body {
      position: absolute;
      left: 80px;
      top: 200px;
      font-size: 28px;
      color: #BCC2B7;
    }
    .code-box {
      position: absolute;
      left: 80px;
      top: 320px;
      background: #202D28;
      border: 1px solid #465C52;
      padding: 16px 24px;
    }
    code {
      font-size: 20px;
      color: #93D2EC;
    }
  </style>
</head>
<body>
  <div id="scene-root">
    <h1 class="title" data-no-overlap data-cue="intro_cue">Chance-Corrected Agreement</h1>
    <p class="ctl-body" data-no-overlap>When κ ≥ 0.60, reviewers align → strong consensus.</p>
    <div class="code-box" data-no-overlap>
      <code>if score &lt;= 0.50: flag_split() # raw -&gt; review</code>
    </div>
    <svg xmlns="http://www.w3.org/2000/svg" width="200" height="40" style="position:absolute;left:80px;top:460px;">
      <rect x="0" y="10" width="160" height="12" fill="#93D2EC" />
    </svg>
  </div>
  <script>
    const rng = ctl.mulberry32(42);
    const baseOpacity = 0.9 + rng() * 0.0;
    window.__ctlSetTime = (t) => {
      const p = ctl.progress(t, 0, 2.0, "out_cubic");
      const titleEl = document.querySelector(".title");
      titleEl.style.opacity = String(0.5 + 0.5 * p * baseOpacity);
      return true;
    };
  </script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 1. `lint_web_scene.py` 100% Stdlib Top-Level AST Import Guard
# ---------------------------------------------------------------------------


def test_lint_web_scene_top_level_imports_are_100_percent_stdlib() -> None:
    """AST guard: `lint_web_scene.py` top-level imports must be 100% stdlib for --no-project hooks."""
    tree = ast.parse(LINT_WEB_PY.read_text(encoding="utf-8"))
    stdlib = sys.stdlib_module_names
    allowed_local_stdlib = {"ctl_tokens"}

    top_level_imports: set[str] = set()
    non_gate_c_imports: set[str] = set()
    gate_c_imports: set[str] = set()

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level_imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level_imports.add(node.module.split(".")[0])
        elif isinstance(node, ast.FunctionDef) and node.name == "run_dom_gate_c":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Import):
                    for alias in sub.names:
                        gate_c_imports.add(alias.name.split(".")[0])
                elif isinstance(sub, ast.ImportFrom) and sub.module:
                    gate_c_imports.add(sub.module.split(".")[0])
        else:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Import):
                    for alias in sub.names:
                        non_gate_c_imports.add(alias.name.split(".")[0])
                elif isinstance(sub, ast.ImportFrom) and sub.module:
                    non_gate_c_imports.add(sub.module.split(".")[0])

    assert not (top_level_imports - stdlib - allowed_local_stdlib), (
        f"Non-stdlib top-level imports in lint_web_scene.py: {top_level_imports - stdlib}"
    )
    assert not (non_gate_c_imports - stdlib - allowed_local_stdlib), (
        f"Non-stdlib imports outside run_dom_gate_c(): {non_gate_c_imports - stdlib}"
    )
    assert {"numpy", "PIL"} <= gate_c_imports

    # Also verify ctl_tokens.py itself has zero non-stdlib imports
    ctl_tree = ast.parse((SCRIPTS_DIR / "ctl_tokens.py").read_text(encoding="utf-8"))
    ctl_imports: set[str] = set()
    for node in ast.walk(ctl_tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                ctl_imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            ctl_imports.add(node.module.split(".")[0])
    assert not (ctl_imports - stdlib), f"ctl_tokens.py must be 100% stdlib: {ctl_imports - stdlib}"


# ---------------------------------------------------------------------------
# 2. `lint_storyboard.py` V5 Mode, L12 Tightening & L13–L15
# ---------------------------------------------------------------------------


def test_is_v5_motion_storyboard_activation_and_legacy_isolation(tmp_path: Path) -> None:
    legacy_sb = _make_clean_storyboard()
    ws = _write_workspace(tmp_path, legacy_sb)

    # Legacy storyboard with all V5 fields None -> stays in legacy mode
    rep_legacy = lint_storyboard.lint_storyboard_data(legacy_sb, workspace=ws)
    assert rep_legacy.passed
    assert rep_legacy.metrics.v5_motion_mode is False

    # 1. Explicit strict_v5=True activates V5 mode
    rep_forced = lint_storyboard.lint_storyboard_data(legacy_sb, workspace=ws, strict_v5=True)
    assert rep_forced.metrics.v5_motion_mode is True
    assert any(f.rule_id == "L13" and f.severity == "ERROR" for f in rep_forced.findings)

    # 2. Any scene with scene_engine == "web" activates V5 mode
    web_sb = copy.deepcopy(legacy_sb)
    web_sb["scenes"][0]["scene_engine"] = "web"
    rep_web = lint_storyboard.lint_storyboard_data(web_sb, workspace=ws)
    assert rep_web.metrics.v5_motion_mode is True

    # 3. Any beat setting shot_type/transition_in/camera_move activates V5 mode
    for field_name, val in (
        ("shot_type", "FULL_BLEED_DIORAMA"),
        ("transition_in", "carry_morph"),
        ("camera_move", "dolly_push"),
    ):
        sb_one = copy.deepcopy(legacy_sb)
        sb_one["scenes"][0]["beats"][0]["visual_track"][field_name] = val
        rep_one = lint_storyboard.lint_storyboard_data(sb_one, workspace=ws)
        assert rep_one.metrics.v5_motion_mode is True, f"{field_name} did not activate V5 mode"


def test_v5_clean_storyboard_passes_all_rules_l01_through_l15(tmp_path: Path) -> None:
    sb = _make_v5_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)
    rep = lint_storyboard.lint_storyboard_data(sb, workspace=ws, strict=True, strict_v5=True)
    assert rep.metrics.v5_motion_mode is True
    assert rep.error_count == 0, rep.findings
    assert rep.warning_count == 0, rep.findings
    assert rep.passed


def test_l12_v5_tightening_static_20s_shot_diversity_and_editorial_plate(tmp_path: Path) -> None:
    sb = _make_v5_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    # 1. L12b tightened >20.0s static single-asset window (2 beats = 33.6s > 20s, 1 anchor, no layer reveal)
    sb_freeze = copy.deepcopy(sb)
    sb_freeze["scenes"][0]["beats"][1]["visual_track"]["visual_events"][0]["target_anchor"] = (
        "unit_left"
    )
    sb_freeze["scenes"][0]["beats"][1]["visual_track"]["visual_events"][0]["action"] = (
        "Hold wide view on duplex"
    )
    rep_freeze = lint_storyboard.lint_storyboard_data(sb_freeze, workspace=ws)
    l12b = [
        f
        for f in rep_freeze.findings
        if f.rule_id == "L12" and f.severity == "ERROR" and "[L12b]" in f.message
    ]
    assert len(l12b) == 1

    # Adding a layer reveal in beat 2 clears L12b even with same single anchor
    sb_layer = copy.deepcopy(sb_freeze)
    sb_layer["scenes"][0]["beats"][1]["visual_track"]["visual_events"][0]["action"] = (
        "Call reveal_layer on layer_1 cutaway"
    )
    rep_layer = lint_storyboard.lint_storyboard_data(sb_layer, workspace=ws)
    assert not [f for f in rep_layer.findings if f.rule_id == "L12" and "[L12b]" in f.message]

    # 2. L12d: >=4 beats require >=3 distinct shot_types & >=2 non-static camera_moves
    sb_flat = copy.deepcopy(sb)
    for b in sb_flat["scenes"][0]["beats"]:
        b["visual_track"]["shot_type"] = "PARALLAX_PUSH"
        b["visual_track"]["camera_move"] = "static"
    sb_flat["scenes"][0]["beats"][0]["visual_track"]["camera_move"] = "micro_drift"
    rep_flat = lint_storyboard.lint_storyboard_data(sb_flat, workspace=ws)
    l12d = [
        f
        for f in rep_flat.findings
        if f.rule_id == "L12" and f.severity == "ERROR" and "[L12d]" in f.message
    ]
    assert len(l12d) == 2  # both distinct shot_type (<3) and non-static camera_move (<2)

    # 3. L12e: editorial_plate must appear in >=1 PARALLAX_PUSH or RACK_FOCUS_DETAIL beat
    sb_static_plate = copy.deepcopy(sb)
    sb_static_plate["scenes"][0]["beats"][1]["visual_track"]["shot_type"] = "FULL_BLEED_DIORAMA"
    rep_sp = lint_storyboard.lint_storyboard_data(sb_static_plate, workspace=ws)
    l12e = [
        f
        for f in rep_sp.findings
        if f.rule_id == "L12" and f.severity == "ERROR" and "[L12e]" in f.message
    ]
    assert len(l12e) == 1


def test_l13_transition_continuity_and_object_permanence(tmp_path: Path) -> None:
    sb = _make_v5_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    # 1. carry_morph < 40%, fade_clear > 20%, and consecutive fade_clear
    sb_wipes = copy.deepcopy(sb)
    beats = sb_wipes["scenes"][0]["beats"]
    beats[1]["visual_track"]["transition_in"] = "fade_clear"
    beats[2]["visual_track"]["transition_in"] = "fade_clear"
    beats[3]["visual_track"]["transition_in"] = "beat_cut"
    beats[5]["visual_track"]["transition_in"] = "beat_cut"
    rep_wipes = lint_storyboard.lint_storyboard_data(sb_wipes, workspace=ws)
    l13 = [f for f in rep_wipes.findings if f.rule_id == "L13" and f.severity == "ERROR"]
    tags = {tag for f in l13 for tag in ("[L13a]", "[L13b]", "[L13c]") if tag in f.message}
    assert tags == {"[L13a]", "[L13b]", "[L13c]"}

    # 2. Empty carry_objects[] on carry_morph -> ERROR
    sb_empty = copy.deepcopy(sb)
    sb_empty["scenes"][0]["beats"][1]["visual_track"]["carry_objects"] = []
    rep_empty = lint_storyboard.lint_storyboard_data(sb_empty, workspace=ws)
    assert any(
        f.rule_id == "L13" and f.severity == "ERROR" and "[L13d]" in f.message
        for f in rep_empty.findings
    )

    # 3. Non-empty carry_objects[] referencing ID NOT in beat i-1 -> ERROR
    sb_dangling = copy.deepcopy(sb)
    sb_dangling["scenes"][0]["beats"][2]["visual_track"]["carry_objects"] = ["ghost_object_xyz"]
    rep_dangling = lint_storyboard.lint_storyboard_data(sb_dangling, workspace=ws)
    assert any(
        f.rule_id == "L13" and f.severity == "ERROR" and "[L13d]" in f.message
        for f in rep_dangling.findings
    )


def test_l14_anti_slide_deck_caps_and_act7_exception(tmp_path: Path) -> None:
    sb = _make_v5_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    # 1. SPLIT_STAGE_COMPARE > 20% and consecutive SPLIT_STAGE_COMPARE
    sb_split = copy.deepcopy(sb)
    sb_split["scenes"][0]["beats"][2]["visual_track"]["shot_type"] = "SPLIT_STAGE_COMPARE"
    sb_split["scenes"][0]["beats"][3]["visual_track"]["shot_type"] = "SPLIT_STAGE_COMPARE"
    rep_split = lint_storyboard.lint_storyboard_data(sb_split, workspace=ws)
    l14_msgs = [
        f.message for f in rep_split.findings if f.rule_id == "L14" and f.severity == "ERROR"
    ]
    assert any("[L14a]" in m for m in l14_msgs)
    assert any("[L14b]" in m for m in l14_msgs)

    # 2. >2 boxed assets per beat rejected on non-act7 scene
    sb_boxes = copy.deepcopy(sb)
    sc0 = sb_boxes["scenes"][0]
    base_card_id = sc0["assets"][0]["asset_id"]
    for k in (1, 2):
        card_copy = copy.deepcopy(sc0["assets"][0])
        card_copy["asset_id"] = f"card_extra_{k}"
        sc0["assets"].append(card_copy)
    sc0["beats"][3]["visual_track"]["asset_refs"] = [base_card_id, "card_extra_1", "card_extra_2"]
    rep_boxes = lint_storyboard.lint_storyboard_data(sb_boxes, workspace=ws)
    assert any(
        f.rule_id == "L14" and f.severity == "ERROR" and "[L14c]" in f.message
        for f in rep_boxes.findings
    )

    # 3. Single synthesis-grid exception allowed on act7_synthesis_callback, 2nd beat rejected
    sb_act7 = copy.deepcopy(sb)
    sc_last = sb_act7["scenes"][-1]
    assert sc_last["act"] == "act7_synthesis_callback"
    sc_last["beats"][0]["visual_track"]["layout_zones"]["main_stage"] = (
        "3 GlassCards synthesis summary"
    )
    rep_act7_one = lint_storyboard.lint_storyboard_data(sb_act7, workspace=ws)
    assert not [f for f in rep_act7_one.findings if f.rule_id == "L14" and "[L14c]" in f.message]

    sc_last["beats"][1]["visual_track"]["layout_zones"]["main_stage"] = (
        "4 cards follow-up breakdown"
    )
    rep_act7_two = lint_storyboard.lint_storyboard_data(sb_act7, workspace=ws)
    assert any(
        f.rule_id == "L14" and f.severity == "ERROR" and "[L14c]" in f.message
        for f in rep_act7_two.findings
    )


def test_l15_concrete_before_abstraction_first_intro_vs_rewrites_and_strict(tmp_path: Path) -> None:
    sb = _make_v5_clean_storyboard()
    ws = _write_workspace(tmp_path, sb)

    # Scene 3 (index 3) beat 1 introduces primary eq_id="eq_kappa"
    sb_cold = copy.deepcopy(sb)
    sc3 = sb_cold["scenes"][3]
    sc3["beats"][1]["visual_track"]["shot_type"] = "KINETIC_TYPO_BEAT"
    sc3["beats"][1]["visual_track"]["carry_objects"] = []
    sc3["beats"][1]["visual_track"]["transition_in"] = "beat_cut"

    # Non-strict -> WARNING
    rep_warn = lint_storyboard.lint_storyboard_data(sb_cold, workspace=ws, strict=False)
    l15_warn = [f for f in rep_warn.findings if f.rule_id == "L15"]
    assert len(l15_warn) == 1
    assert l15_warn[0].severity == "WARNING"

    # Strict -> ERROR
    rep_strict = lint_storyboard.lint_storyboard_data(sb_cold, workspace=ws, strict=True)
    l15_err = [f for f in rep_strict.findings if f.rule_id == "L15"]
    assert len(l15_err) == 1
    assert l15_err[0].severity == "ERROR"

    # Satisfied by preceding concrete beat sharing carry_objects[] even with shot_type=RACK_FOCUS_DETAIL
    sb_carry = copy.deepcopy(sb_cold)
    sb_carry["scenes"][3]["beats"][0]["visual_track"]["carry_objects"] = ["twenty_tiles"]
    sb_carry["scenes"][3]["beats"][1]["visual_track"]["shot_type"] = "RACK_FOCUS_DETAIL"
    sb_carry["scenes"][3]["beats"][1]["visual_track"]["transition_in"] = "carry_morph"
    sb_carry["scenes"][3]["beats"][1]["visual_track"]["carry_objects"] = ["twenty_tiles"]
    rep_carry = lint_storyboard.lint_storyboard_data(sb_carry, workspace=ws, strict=True)
    assert not [f for f in rep_carry.findings if f.rule_id == "L15"]

    # Algebraic rewrite (repeated eq_id="eq_kappa") & act7 recap are EXEMPT from L15
    sb_rewrite = copy.deepcopy(sb)
    sb_rewrite["scenes"][4]["beats"][0]["visual_track"]["shot_type"] = "KINETIC_TYPO_BEAT"
    sb_rewrite["scenes"][4]["beats"][0]["visual_track"]["display_latex"] = [
        {"eq_id": "eq_kappa", "latex": r"\kappa = 1 - \frac{1 - P_o}{1 - P_e}"}
    ]
    sb_rewrite["scenes"][4]["beats"][1]["visual_track"]["shot_type"] = "KINETIC_TYPO_BEAT"
    sb_rewrite["scenes"][4]["beats"][1]["visual_track"]["display_latex"] = [
        {"eq_id": "eq_recap_only", "latex": r"P_o = 0.85"}
    ]
    rep_rw = lint_storyboard.lint_storyboard_data(sb_rewrite, workspace=ws, strict=True)
    assert not [f for f in rep_rw.findings if f.rule_id == "L15"]


# ---------------------------------------------------------------------------
# 3. `lint_scene.py` V5 Rules (`ParallaxDiorama`, `CTL017`–`CTL020`)
# ---------------------------------------------------------------------------


def test_parallax_diorama_and_load_diorama_registered_for_ctl005_and_ctl012(tmp_path: Path) -> None:
    scene_dir = tmp_path / "04_scenes" / "scene_01_diorama"
    assets_dir = scene_dir / "assets"
    assets_dir.mkdir(parents=True)
    (assets_dir / "asset_index.json").write_text(
        json.dumps({"assets": {"hero_iso": {"anchors_path": "hero_iso.anchors.json"}}}),
        encoding="utf-8",
    )
    (assets_dir / "hero_iso.anchors.json").write_text(
        json.dumps({"anchors": {"roof": {"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.3}}, "routes": {}}),
        encoding="utf-8",
    )

    bad_src = """\
class S(LectureScene):
    def construct(self):
        d1 = ParallaxDiorama("plate.png")
        d2 = self.load_diorama("missing_iso")
        bad1 = VGroup(d1)
        bad2 = VGroup(d2)
"""
    rep = lint_scene.lint_source(bad_src, path=scene_dir / "scene.py")
    assert len([d for d in rep.diagnostics if d.rule_id == "CTL005"]) == 2
    assert len([d for d in rep.diagnostics if d.rule_id == "CTL012"]) == 1

    good_src = """\
class S(LectureScene):
    def construct(self):
        d = self.load_diorama("hero_iso")
        grp = Group(d)
        self.play(d.dolly_to("roof"))
"""
    good_rep = lint_scene.lint_source(good_src, path=scene_dir / "scene.py")
    assert good_rep.error_count == 0
    assert good_rep.warning_count == 0


def test_ctl017_double_bezel_multilayer_cage_card_header_churn_and_morph_ratio(
    tmp_path: Path,
) -> None:
    scene_dir = tmp_path / "04_scenes" / "scene_01_hygiene"
    assets_dir = scene_dir / "assets"
    audio_dir = tmp_path / "03_audio"
    assets_dir.mkdir(parents=True)
    audio_dir.mkdir(parents=True)

    (assets_dir / "multi_plate.anchors.json").write_text(
        json.dumps(
            {
                "producer": "editorial_plate",
                "anchors": {"subject": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}},
                "routes": {},
                "layers": {"layer_0": "l0.png", "layer_1": "l1.png"},
            }
        ),
        encoding="utf-8",
    )
    (assets_dir / "wide_clip.anchors.json").write_text(
        json.dumps(
            {
                "producer": "html_motion",
                "canvas_px": {"width": 1920, "height": 1080},
                "anchors": {},
                "routes": {},
            }
        ),
        encoding="utf-8",
    )
    (assets_dir / "asset_index.json").write_text(
        json.dumps(
            {
                "assets": {
                    "multi_plate": {"anchors_path": "multi_plate.anchors.json"},
                    "wide_clip": {"anchors_path": "wide_clip.anchors.json"},
                    "act_stinger_01": {"anchors_path": "act_stinger_01.anchors.json"},
                }
            }
        ),
        encoding="utf-8",
    )
    manifest_path = audio_dir / "scene_01_hygiene_audio_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "total_scene_duration_s": 65.0,
                "beats": [
                    {"beat_id": f"s01_b0{i}", "timeline_end_s": float(i * 13), "cues": {}}
                    for i in range(1, 6)
                ],
            }
        ),
        encoding="utf-8",
    )

    bad_src = """\
class S(LectureScene):
    def construct(self):
        self.mount_video_slot("act_stinger_01", duration_s=1.8)
        self.mount_video_slot("wide_clip", duration_s=2.0)
        self.mount_video_slot("wide_clip", duration_s=2.0, zone=FULL_BLEED, bezel=True)
        f = self.load_editorial_frame("multi_plate", zone=LEFT_ZONE)
        self.swap_header("H1")
        self.swap_header("H2")
        self.swap_header("H3")
        c1 = GlassCard("A")
        c2 = GlassCard("B")
        c3 = GlassCard("C")
        c4 = MetricStatCard("1", "D")
        c5 = MetricStatCard("2", "E")
        c6 = CalloutBanner("F")
        self.play(FadeOut(c1))
"""
    rep = lint_scene.lint_source(bad_src, path=scene_dir / "scene.py", audio_manifest=manifest_path)
    errs = [d for d in rep.diagnostics if d.rule_id == "CTL017" and d.severity == "ERROR"]
    warns = [d for d in rep.diagnostics if d.rule_id == "CTL017" and d.severity == "WARNING"]
    assert len(errs) == 6  # 3 bezel + 1 multi_plate LEFT_ZONE + 1 card density + 1 swap_header
    assert len(warns) == 1  # >60s with 0 transforms/updaters

    # FadeOut-to-morph ratio > 12:1 warning (13 FadeOuts : 1 Transform)
    ratio_src = (
        "class S(LectureScene):\n    def construct(self):\n"
        "        self.play(ReplacementTransform(a, b))\n" + "        self.play(FadeOut(x))\n" * 13
    )
    ratio_rep = lint_scene.lint_source(ratio_src)
    assert any(
        d.rule_id == "CTL017" and d.severity == "WARNING" and "12:1" in d.message
        for d in ratio_rep.diagnostics
    )

    # Clean version passes with 0 errors and 0 warnings
    clean_src = """\
class S(LectureScene):
    def construct(self):
        self.mount_video_slot("act_stinger_01", duration_s=1.8, bezel=False, zone=FULL_BLEED)
        self.mount_video_slot("wide_clip", duration_s=2.0, bezel=False, zone=FULL_BLEED)
        d = self.load_diorama("multi_plate")
        self.play(d.reveal_layer("layer_1"))
        self.swap_header("H1")
        self.swap_header("H2")
        c1 = GlassCard("A")
        c2 = GlassCard("B")
        self.play(ReplacementTransform(c1, c2))
"""
    clean_rep = lint_scene.lint_source(
        clean_src, path=scene_dir / "scene.py", audio_manifest=manifest_path
    )
    assert clean_rep.error_count == 0, clean_rep.diagnostics
    assert clean_rep.warning_count == 0, clean_rep.diagnostics


def test_ctl018_micro_drift_math_ban_and_static_plate_scoping(tmp_path: Path) -> None:
    # 1. CTL018(a) ERROR: start_micro_drift active during Formula / MathTypst / morph_formula / SafeAxes
    for math_call in (
        'Formula(r"\\kappa = 0.5")',
        'MathTypst(r"\\kappa = 0.5")',
        "morph_formula(eq1, eq2)",
        "SafeAxes()",
    ):
        bad_drift = f"""\
class S(LectureScene):
    def construct(self):
        d = self.load_diorama("plate_1")
        d.start_micro_drift()
        x = {math_call}
"""
        rep = lint_scene.lint_source(bad_drift)
        assert any(d.rule_id == "CTL018" and d.severity == "ERROR" for d in rep.diagnostics), (
            f"Expected CTL018 ERROR for {math_call}, got {rep.diagnostics}"
        )

    # Camera-frame updater active during math -> CTL018 ERROR
    bad_cam_upd = """\
class S(LectureScene):
    def construct(self):
        self.camera.frame.add_updater(lambda m, dt: m)
        eq = Formula(r"\\kappa = 0.5")
"""
    rep_cam = lint_scene.lint_source(bad_cam_upd)
    assert any(d.rule_id == "CTL018" and d.severity == "ERROR" for d in rep_cam.diagnostics)

    # Stopping drift before math -> clean (0 errors, 0 warnings)
    clean_drift = """\
class S(LectureScene):
    def construct(self):
        d = self.load_diorama("plate_1")
        d.start_micro_drift()
        self.wait(2.0)
        d.stop_micro_drift()
        eq = Formula(r"\\kappa = 0.5")
"""
    rep_clean = lint_scene.lint_source(clean_drift)
    assert rep_clean.error_count == 0
    assert rep_clean.warning_count == 0

    # 2. CTL018(b) WARNING: static ParallaxDiorama warns immediately; 1-beat load_editorial_frame stays 0 warnings
    static_diorama = """\
class S(LectureScene):
    def construct(self):
        d = self.load_diorama("plate_1")
        self.add(d)
"""
    rep_sd = lint_scene.lint_source(static_diorama)
    assert rep_sd.error_count == 0
    assert any(d.rule_id == "CTL018" and d.severity == "WARNING" for d in rep_sd.diagnostics)

    short_1beat_editorial = """\
class S(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        f = self.load_editorial_frame("plate_1")
        f.card.spotlight("subject")
"""
    rep_short = lint_scene.lint_source(short_1beat_editorial)
    assert rep_short.error_count == 0
    assert rep_short.warning_count == 0

    long_2beat_editorial = """\
class S(LectureScene):
    def construct(self):
        self.timeline.begin_beat("s01_b01")
        f = self.load_editorial_frame("plate_1")
        self.timeline.begin_beat("s01_b02")
        self.wait(5.0)
"""
    rep_long = lint_scene.lint_source(long_2beat_editorial)
    assert any(d.rule_id == "CTL018" and d.severity == "WARNING" for d in rep_long.diagnostics)


def test_ctl019_hud_pin_enforcement_on_camera_zooms() -> None:
    for zoom_stmt in (
        "self.play(self.camera_push(scale=0.6))",
        'self.play(d.dolly_to("roof"))',
        'self.play(card.camera_zoom_to("box"))',
        "self.play(self.camera.frame.animate.set(width=8.5))",
    ):
        bad_src = f"""\
class S(LectureScene):
    def construct(self):
        hdr = HeaderBar("Title", hud_pinned=False)
        {zoom_stmt}
"""
        rep = lint_scene.lint_source(bad_src)
        assert any(d.rule_id == "CTL019" and d.severity == "ERROR" for d in rep.diagnostics), (
            f"Expected CTL019 on {zoom_stmt}"
        )

    # Cleared via hide_header(), FadeOut(hdr), or default hud_pinned=True
    clean_src = """\
class S(LectureScene):
    def construct(self):
        hdr1 = HeaderBar("Pinned By Default")
        self.play(self.camera_push(scale=0.6))
        hdr2 = HeaderBar("Unpinned", hud_pinned=False)
        self.play(FadeOut(hdr2))
        self.play(self.camera_push(scale=0.65))
        self.swap_header("Unpinned Swap", hud_pinned=False)
        self.play(self.hide_header())
        self.play(self.camera.frame.animate.set(width=8.0))
"""
    rep_clean = lint_scene.lint_source(clean_src)
    assert not any(d.rule_id == "CTL019" for d in rep_clean.diagnostics)


@pytest.mark.parametrize(
    "bad_call",
    [
        'ProseText("Score <= 0.5", font="Inter")',
        'Text("Score >= 0.8")',
        'SafeTitle("A != B")',
        'HeaderBar("Input -> Output", font="Inter")',
        'self.swap_header("Left <- Right", font="Inter")',
        'GlassCard("Comparison", body="A <-> B")',
        'MetricStatCard("0.42 -> 0.94", "Delta")',
        'CalloutBanner("A => B")',
        'SafeBullets("Step 1 -> Step 2")',
        'SafeBraceLabel(mob, "x <= 1")',
        'd.add_hud_callout("roof", "Rent -> $2,400")',
    ],
)
def test_ctl020_catches_raw_ascii_ops_in_display_text(bad_call: str) -> None:
    src = f"class S(LectureScene):\n    def construct(self):\n        x = {bad_call}\n"
    rep = lint_scene.lint_source(src)
    assert any(d.rule_id == "CTL020" and d.severity == "ERROR" for d in rep.diagnostics), (
        rep.diagnostics
    )


def test_ctl020_exempts_mono_formula_unicode_and_asset_arg0() -> None:
    safe_src = """\
class S(LectureScene):
    def construct(self):
        c1 = MonoText("if x <= 5 and a != b: return p -> q")
        eq1 = Formula(r"x <= 5 \\Rightarrow y >= 0")
        eq2 = MathTypst(r"a -> b")
        p1 = ProseText("Score ≤ 0.5, A ≠ B, Input → Output, A ↔ B, P ⇒ Q", font="Inter")
        e1 = EditorialFrame("dir/a->b/plate<=1.png", caption="Clean Unicode → label")
        e2 = self.load_editorial_frame("a->b_plate", eyebrow="Clean")
        d1 = self.load_diorama("a<=b_iso")
        d1.add_hud_callout("a->b_anchor", "Clean → callout")
        self.play(d1.dolly_to("a->b_anchor"))
"""
    rep = lint_scene.lint_source(safe_src)
    assert not any(d.rule_id == "CTL020" for d in rep.diagnostics), rep.diagnostics


# ---------------------------------------------------------------------------
# 4. `lint_web_scene.py` Static Rules (`WCTL001`–`WCTL008`) & `--hook` Dispatch
# ---------------------------------------------------------------------------


def test_wctl_clean_web_scene_passes_zero_errors_zero_warnings(tmp_path: Path) -> None:
    manifest = tmp_path / "scene_01_audio_manifest.json"
    manifest.write_text(
        json.dumps({"beats": [{"beat_id": "s01_b01", "cues": {"intro_cue": 0.5}}]}),
        encoding="utf-8",
    )
    rep = lint_web_scene.lint_web_source(CLEAN_WEB_SCENE_HTML, audio_manifest=manifest)
    assert rep.passed
    assert rep.error_count == 0, rep.diagnostics
    assert rep.warning_count == 0, rep.diagnostics


@pytest.mark.parametrize(
    ("rule_id", "mutated_html"),
    [
        (
            "WCTL001",
            CLEAN_WEB_SCENE_HTML.replace("ctl.mulberry32(42)", "() => Math.random()"),
        ),
        (
            "WCTL001",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "const ts = Date.now(); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL001",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "const d = new Date(); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL001",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "const p0 = performance.now(); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL001",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "crypto.getRandomValues(new Uint8Array(4)); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL001",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "const rc = rough.svg(document.querySelector('svg')); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL002",
            CLEAN_WEB_SCENE_HTML.replace(
                "https://ctl.local/vendor/ctl/web_lecture_kit.js",
                "https://cdn.jsdelivr.net/npm/d3@7",
            ),
        ),
        (
            "WCTL002",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "fetch('https://example.com/api'); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL002",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "new WebSocket('wss://example.com/ws'); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL003",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "requestAnimationFrame(() => {}); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL003",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "setInterval(() => {}, 16); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL003",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "d3.select('#scene-root').transition().duration(300); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL003",
            CLEAN_WEB_SCENE_HTML.replace(
                "</style>",
                "@keyframes pulse { from { opacity: 0; } to { opacity: 1; } }\n.title { transition: opacity 0.3s; }\n</style>",
            ),
        ),
        (
            "WCTL004",
            CLEAN_WEB_SCENE_HTML.replace("window.__ctlSetTime =", "window.notSetTime ="),
        ),
        (
            "WCTL004",
            CLEAN_WEB_SCENE_HTML.replace('id="scene-root"', 'id="wrong-root"'),
        ),
        (
            "WCTL004",
            CLEAN_WEB_SCENE_HTML.replace(
                "https://ctl.local/tokens.css", "https://ctl.local/other.css"
            ).replace("--ctl-bg-canvas", "--other-bg"),
        ),
        (
            "WCTL005",
            CLEAN_WEB_SCENE_HTML.replace(
                "background: var(--ctl-bg-canvas, #19231F);", "background: #ffffff;"
            ),
        ),
        (
            "WCTL005",
            CLEAN_WEB_SCENE_HTML.replace(
                "background: var(--ctl-bg-canvas, #19231F);", "background-color: white;"
            ),
        ),
        (
            "WCTL005",
            CLEAN_WEB_SCENE_HTML.replace(
                "</head>",
                '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter" />\n</head>',
            ),
        ),
        (
            "WCTL006",
            CLEAN_WEB_SCENE_HTML.replace(
                "Chance-Corrected Agreement", "Chapter 4 Figure 4 Overview"
            ),
        ),
        (
            "WCTL006",
            CLEAN_WEB_SCENE_HTML.replace(
                "When κ ≥ 0.60, reviewers align → strong consensus.",
                "See page 67 and Further Reading study sheet.",
            ),
        ),
        (
            "WCTL006",
            CLEAN_WEB_SCENE_HTML.replace(
                "When κ ≥ 0.60, reviewers align → strong consensus.",
                "When score &lt;= 0.60, output -&gt; fail.",
            ),
        ),
        (
            "WCTL008",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "const r = new THREE.WebGLRenderer({ antialias: true, alpha: true }); const rng = ctl.mulberry32(42);",
            ),
        ),
        (
            "WCTL008",
            CLEAN_WEB_SCENE_HTML.replace(
                "const rng = ctl.mulberry32(42);",
                "const bloom = new UnrealBloomPass(); const rng = ctl.mulberry32(42);",
            ),
        ),
    ],
)
def test_wctl001_through_wctl008_catch_violations(rule_id: str, mutated_html: str) -> None:
    rep = lint_web_scene.lint_web_source(mutated_html)
    assert any(d.rule_id == rule_id and d.severity == "ERROR" for d in rep.diagnostics), (
        f"Expected {rule_id} ERROR, got {rep.diagnostics}"
    )


def test_wctl005_off_palette_warning_and_wctl007_cue_validation(tmp_path: Path) -> None:
    # Off-palette hex triggers WARNING only (still passed=True)
    off_palette = CLEAN_WEB_SCENE_HTML.replace("color: #BCC2B7;", "color: #123456;")
    rep_warn = lint_web_scene.lint_web_source(off_palette)
    assert rep_warn.passed
    assert any(d.rule_id == "WCTL005" and d.severity == "WARNING" for d in rep_warn.diagnostics)

    # Seeded rough.svg and opaque WebGLRenderer pass cleanly
    seeded_ok = CLEAN_WEB_SCENE_HTML.replace(
        "const rng = ctl.mulberry32(42);",
        "const rc = rough.svg(document.querySelector('svg'), { options: { seed: 42 } });"
        "const r = new THREE.WebGLRenderer({ antialias: true, alpha: false });"
        "const rng = ctl.mulberry32(42);",
    )
    rep_ok = lint_web_scene.lint_web_source(seeded_ok)
    assert rep_ok.error_count == 0, rep_ok.diagnostics

    # WCTL007 validates both ctl.at("...") and data-cue="..." against audio manifest
    manifest = tmp_path / "scene_01_audio_manifest.json"
    manifest.write_text(
        json.dumps({"beats": [{"beat_id": "s01_b01", "cues": {"intro_cue": 0.5}}]}),
        encoding="utf-8",
    )
    bad_cue_html = CLEAN_WEB_SCENE_HTML.replace(
        'data-cue="intro_cue"', 'data-cue="missing_dom_cue"'
    ).replace(
        "const rng = ctl.mulberry32(42);",
        "const t0 = ctl.at('missing_js_cue', 0); const rng = ctl.mulberry32(42);",
    )
    rep_cue = lint_web_scene.lint_web_source(bad_cue_html, audio_manifest=manifest)
    wctl007 = [d for d in rep_cue.diagnostics if d.rule_id == "WCTL007" and d.severity == "ERROR"]
    assert len(wctl007) == 2


def test_lint_scene_hook_dispatches_scene_html_under_no_project(tmp_path: Path) -> None:
    """Verify exact hooks.json command (`uv run --no-project ... lint_scene.py --hook`) on scene.html."""
    hooks_data = json.loads(HOOKS_JSON_PATH.read_text(encoding="utf-8"))
    cmd_str = hooks_data["chapter-to-lecture-scene-ast-lint"]["PostToolUse"][0]["hooks"][0][
        "command"
    ]
    assert "uv run --no-project" in cmd_str

    rel_html = "lectures/demo/ch04/04_scenes/scene_08_web_demo/scene.html"
    scene_html = tmp_path / rel_html
    scene_html.parent.mkdir(parents=True, exist_ok=True)

    # 1. Clean scene.html -> {}
    scene_html.write_text(CLEAN_WEB_SCENE_HTML, encoding="utf-8")
    payload = json.dumps(
        {
            "hookEventName": "PostToolUse",
            "cwd": str(tmp_path),
            "error": "",
            "toolCall": {
                "id": "toolu_web_01",
                "name": "write_to_file",
                "args": {"TargetFile": rel_html},
            },
        }
    )
    proc_clean = subprocess.run(
        shlex.split(cmd_str),
        input=payload,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc_clean.returncode == 0, f"stderr={proc_clean.stderr}"
    assert json.loads(proc_clean.stdout) == {}

    # 2. Violating scene.html -> single-key {"overwriteResult": "..."} with WCTL rule IDs
    bad_html = CLEAN_WEB_SCENE_HTML.replace("ctl.mulberry32(42)", "() => Math.random()").replace(
        "Chance-Corrected Agreement", "Chapter 4 Overview"
    )
    scene_html.write_text(bad_html, encoding="utf-8")
    proc_bad = subprocess.run(
        shlex.split(cmd_str),
        input=payload,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc_bad.returncode == 0, f"stderr={proc_bad.stderr}"
    parsed = json.loads(proc_bad.stdout)
    assert set(parsed.keys()) == {"overwriteResult"}
    msg = parsed["overwriteResult"]
    assert "[lint_web_scene.py]" in msg
    assert "WCTL001" in msg
    assert "WCTL006" in msg


# ---------------------------------------------------------------------------
# 5. Runtime DOM Gate C (`run_dom_gate_c()`) Live Playwright Verification
# ---------------------------------------------------------------------------


def _run_gate_c_on_html(
    html: str,
    *,
    width_px: int = 1920,
    height_px: int = 1080,
    duration_s: float = 4.0,
    cues: dict[str, float] | None = None,
) -> dict[str, Any]:
    import render_assets as ra

    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        ctx = browser.new_context(
            viewport={"width": width_px, "height": height_px},
            device_scale_factor=1,
        )
        page = ctx.new_page()
        try:
            page.set_content(html, wait_until="load")
            return lint_web_scene.run_dom_gate_c(
                page,
                cues={"c1": 1.0} if cues is None else cues,
                duration_s=duration_s,
                width_px=width_px,
                height_px=height_px,
                scene_id="scene_01_gate_c_test",
            )
        finally:
            ctx.close()
    finally:
        renderer.close()


def test_run_dom_gate_c_passes_clean_deterministic_webscene() -> None:
    html = """\
<!DOCTYPE html>
<html>
<head>
<style>
  html, body { margin: 0; padding: 0; width: 1920px; height: 1080px; overflow: hidden; background: #19231F; color: #F2EDE2; font-family: sans-serif; }
  #scene-root { position: relative; width: 1920px; height: 1080px; overflow: hidden; }
  h1 { position: absolute; left: 80px; top: 64px; margin: 0; font-size: 48px; }
  .ctl-body { position: absolute; left: 80px; top: 180px; margin: 0; font-size: 28px; }
  .code-panel { position: absolute; left: 80px; top: 300px; padding: 16px; background: #202D28; }
  code { font-size: 20px; font-family: monospace; color: #93D2EC; }
</style>
</head>
<body>
  <div id="scene-root">
    <h1 data-no-overlap>Deterministic Stage</h1>
    <p class="ctl-body" data-no-overlap>Clean body copy well above the caption safe zone.</p>
    <div class="code-panel" data-no-overlap><code>kappa = 0.72</code></div>
  </div>
  <script>
    window.__ctlSetTime = (t) => {
      const h1 = document.querySelector("h1");
      h1.style.transform = `translateY(${Math.round(Math.min(1, t / 4.0) * 20)}px)`;
      return true;
    };
  </script>
</body>
</html>
"""
    result = _run_gate_c_on_html(html)
    assert result["passed"] is True, result
    assert result["error_count"] == 0
    assert result["checks"]["overflow"]["passed"] is True
    assert result["checks"]["caption_safe_zone"]["passed"] is True
    assert result["checks"]["overlap"]["passed"] is True
    assert result["checks"]["typography"]["passed"] is True
    assert result["checks"]["determinism"]["passed"] is True
    assert result["checks"]["determinism"]["p99_9_diff"] <= 2
    assert result["checks"]["determinism"]["mean_diff"] <= 0.15


def test_run_dom_gate_c_catches_overflow_caption_overlap_typography_and_nondeterminism() -> None:
    # 1. Inject overflow + caption zone intrusion (>925px) + overlap + typography floor violation
    bad_layout_html = """\
<!DOCTYPE html>
<html>
<head>
<style>
  html, body { margin: 0; padding: 0; width: 1920px; height: 1080px; background: #19231F; color: #F2EDE2; font-family: sans-serif; }
  #scene-root { position: relative; width: 1920px; height: 1080px; }
  .overflow-box { position: absolute; left: 1850px; top: 100px; width: 250px; height: 40px; }
  .box-a { position: absolute; left: 100px; top: 100px; width: 320px; height: 100px; background: #202D28; }
  .box-b { position: absolute; left: 140px; top: 120px; width: 320px; height: 100px; background: #25342E; }
  .too-low { position: absolute; left: 100px; top: 900px; height: 60px; font-size: 32px; }
  .tiny-body { position: absolute; left: 100px; top: 340px; font-size: 16px; }
  code { position: absolute; left: 100px; top: 420px; font-size: 12px; }
</style>
</head>
<body>
  <div id="scene-root">
    <div class="overflow-box">Overflow</div>
    <div class="box-a" data-no-overlap>Box A</div>
    <div class="box-b" data-no-overlap>Box B</div>
    <div class="too-low" data-hud>Intrudes Into Captions</div>
    <p class="ctl-body tiny-body">Too small body</p>
    <code>tiny_mono()</code>
  </div>
  <script>
    window.__ctlSetTime = (t) => true;
  </script>
</body>
</html>
"""
    res_layout = _run_gate_c_on_html(bad_layout_html)
    assert res_layout["passed"] is False
    assert res_layout["checks"]["overflow"]["passed"] is False
    assert res_layout["checks"]["caption_safe_zone"]["passed"] is False
    assert res_layout["checks"]["overlap"]["passed"] is False
    assert res_layout["checks"]["typography"]["passed"] is False
    typo_kinds = {v["kind"] for v in res_layout["checks"]["typography"]["violations"]}
    assert typo_kinds == {"body", "mono"}

    # 2. Inject stateful seek non-determinism (page mutates background color on every seek)
    nondet_html = """\
<!DOCTYPE html>
<html>
<head>
<style>
  html, body { margin: 0; padding: 0; width: 1920px; height: 1080px; overflow: hidden; background: #19231F; color: #F2EDE2; }
  #scene-root { position: relative; width: 1920px; height: 1080px; overflow: hidden; }
  #drift { position: absolute; left: 100px; top: 100px; width: 600px; height: 400px; }
</style>
</head>
<body>
  <div id="scene-root">
    <div id="drift"></div>
  </div>
  <script>
    let seekCount = 0;
    window.__ctlSetTime = (t) => {
      seekCount += 1;
      document.getElementById("drift").style.background =
        seekCount % 2 === 0 ? "#93D2EC" : "#FAA99B";
      return true;
    };
  </script>
</body>
</html>
"""
    res_nondet = _run_gate_c_on_html(nondet_html, cues={})
    assert res_nondet["passed"] is False
    assert res_nondet["checks"]["determinism"]["passed"] is False
    assert res_nondet["checks"]["determinism"]["p99_9_diff"] > 2
