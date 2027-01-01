"""Tests for Stage 2 deterministic storyboard linter (`scripts/lint_storyboard.py`, L01-L11)."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
LINT_PY = SCRIPTS_DIR / "lint_storyboard.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lint_storyboard


def _prose_with_words(count: int, *, anchor_id: str | None = None, end_q: bool = False) -> str:
    """Generate clean, non-condescending synthetic educational prose of exact word count."""
    vocab = [
        "imagine",
        "two",
        "reviewers",
        "reading",
        "each",
        "short",
        "summary",
        "carefully",
        "and",
        "marking",
        "every",
        "example",
        "with",
        "either",
        "pass",
        "or",
        "fail",
        "before",
        "comparing",
        "their",
        "notes",
        "together",
        "to",
        "check",
        "how",
        "much",
        "genuine",
        "agreement",
        "exists",
        "beyond",
        "random",
        "chance",
        "when",
        "almost",
        "every",
        "sample",
        "looks",
        "strong",
        "on",
        "paper",
    ]
    words = [vocab[i % len(vocab)] for i in range(count)]
    if anchor_id:
        mid = max(1, count // 2)
        left = " ".join(words[:mid])
        right = " ".join(words[mid:])
        text = f'{left} <anchor id="{anchor_id}"/> {right}'
    else:
        text = " ".join(words)
    return (text + "?") if end_q else (text + ".")


def _make_clean_chapter_knowledge() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "book_id": "open_stats_primer",
        "book_title": "Open Statistics Primer",
        "chapter_id": "ch02_agreement",
        "chapter_number": 2,
        "chapter_title": "Measuring Rater Agreement",
        "domain": "cs_ml_engineering",
        "source_provenance": {
            "input_type": "phone_photos",
            "raw_file_count": 2,
            "normalized_page_count": 3,
            "printed_page_range": [10, 12],
            "missing_printed_pages": [],
        },
        "source_pages": [
            {
                "page_index": 1,
                "printed_page": 10,
                "normalized_image_path": "inputs/normalized/p001_single.png",
                "source_raw_file": "inputs/raw/photo-1.jpg",
                "spread_side": "single",
                "blur_score": 140.0,
            }
        ],
        "sections": [
            {
                "section_id": "sec_intro",
                "title": "Chance-Corrected Agreement",
                "printed_page_span": [10, 12],
                "blocks": [
                    {
                        "block_id": "blk_001",
                        "type": "definition",
                        "markdown": "Kappa corrects raw agreement for chance.",
                        "equations": [
                            {
                                "eq_id": "eq_kappa",
                                "latex": r"\kappa = \frac{P_o - P_e}{1 - P_e}",
                            }
                        ],
                        "figure_refs": ["fig_workflow"],
                        "provenance": {"printed_pages": [10]},
                    }
                ],
            }
        ],
        "figures": [
            {
                "fig_id": "fig_workflow",
                "label": "Figure 2-1",
                "caption": "Three-stage review workflow",
                "figure_type": "swimlane_workflow",
                "figure_policy": "redraw_first",
                "visual_strategy": "RECONSTRUCT_IN_D2",
                "copyright_source_asset": True,
                "semantic_summary": "Three-stage diagram with feedback loop.",
                "provenance": {"printed_pages": [11]},
            }
        ],
        "concept_dag": {
            "nodes": [
                {
                    "id": "c_raw",
                    "label": "Raw agreement",
                    "node_type": "concept",
                    "source_blocks": ["blk_001"],
                    "complexity": 1,
                    "visualizability": 5,
                },
                {
                    "id": "c_kappa",
                    "label": "Cohen kappa",
                    "node_type": "definition",
                    "source_blocks": ["blk_001"],
                    "complexity": 3,
                    "visualizability": 5,
                },
            ],
            "edges": [{"source": "c_raw", "target": "c_kappa", "relation": "motivates"}],
        },
    }


def _make_clean_storyboard() -> dict[str, Any]:
    """Construct a clean 5-scene full lecture passing ALL 11 v3 rules L01-L11 with 0 errors/warnings.

    Pacing math (5 scenes x 2 beats x 50 words = 500 words, 10 beats total):
      - Speech time: 10 * 15.6s = 156.0s -> active WPM = 500 / (156/60) = 192.31 WPM (in [175, 205])
      - Holds:
          beats[0] = 1.2s across all 5 scenes (5 beats)
          s02_b02 = 1.2s (6/10 = 60% <= 1.2s >= 50%)
          s01_b02 = 4.2s (pause_and_ponder=True >= 3.0s)
          s03_b02 / s04_b02 / s05_b02 = 2.0s (<= 2.0s non-ponder cap)
      - Silence time: 5*1.2 + 4.2 + 1.2 + 3*2.0 = 17.4s -> total = 173.4s
      - Silence ratio: 17.4 / 173.4 = 0.1003 (in [0.08, 0.14])
      - Overall WPM: 500 / (173.4/60) = 173.01 WPM (in [165, 185])
      - New terms: 3 total -> 500 / 3 = 166.7 words/term (>= 150)
      - Formalism first arrives in scene 4 (60.3% of runtime >= 30%)
      - Chunks: 5 multi-beat chunks of 100 words each (2 x 50w, in [75, 150])
      - manim_card runtime share: 36.6 / 173.4 = 21.1% (<= 40%)
    """

    def _scene(
        idx: int,
        sid: str,
        act: str,
        *,
        anchor: str,
        formalism: bool = False,
        terms: list[str] | None = None,
        ponder: bool = False,
        b2_hold_s: float = 2.0,
        display_latex: list[dict[str, Any]] | None = None,
        assets: list[dict[str, Any]] | None = None,
        target_asset: str | None = None,
        target_anchor: str | None = None,
        caption_extra: str = "",
    ) -> dict[str, Any]:
        spoken_b1 = _prose_with_words(50, anchor_id=anchor)
        caption_b1 = _prose_with_words(50) + caption_extra
        spoken_b2 = _prose_with_words(50)
        caption_b2 = _prose_with_words(50)
        ev_anchor: dict[str, Any] = {
            "trigger": f"anchor:{anchor}",
            "action": f"Highlight {anchor}",
            "duration_hint_sec": 0.6,
        }
        if target_asset:
            ev_anchor["target_asset"] = target_asset
        if target_anchor:
            ev_anchor["target_anchor"] = target_anchor

        style = "puzzle" if idx == 1 else "exposition"
        b1_hold_s = 1.2
        est_dur = round(15.6 + b1_hold_s + 15.6 + b2_hold_s, 2)

        return {
            "scene_id": sid,
            "scene_index": idx,
            "act": act,
            "title": f"Scene {idx}",
            "chapter_marker_label": f"{idx}. Scene {idx}",
            "music_mood": "curiosity",
            "visual_modality": "manim_card" if assets else "manim",
            "estimated_duration_sec": est_dur,
            "introduces_formalism": formalism,
            "new_technical_terms": terms or [],
            "active_palette_keys": ["P_o", "P_e"],
            "source_grounding": {
                "blocks": ["blk_001"],
                "figures": ["fig_workflow"] if idx == 3 else [],
                "equations": ["eq_kappa"] if formalism else [],
                "source_pages": [10],
            },
            "canvas_entry_state": "Clean dark canvas",
            "canvas_exit_state": "Resolved visual frame",
            "assets": assets or [],
            "audio_manifest_ref": f"03_audio/{sid}_audio_manifest.json",
            "beats": [
                {
                    "beat_id": f"s{idx:02d}_b01",
                    "tts_chunk_id": f"s{idx:02d}_chunk_01",
                    "pedagogical_intent": f"Teach step {idx} part A",
                    "audio_track": {
                        "spoken_text": spoken_b1,
                        "caption_text": caption_b1,
                        "style_cue": style,
                        "visual_hold_s": b1_hold_s,
                        "pause_and_ponder": False,
                        "estimated_speech_sec": 15.6,
                    },
                    "visual_track": {
                        "layout_zones": {
                            "top_header": f"Part {idx}",
                            "main_stage": target_asset or "Unit square visual",
                            "bottom_caption_safe_zone": "RESERVED_EMPTY",
                        },
                        "on_screen_text_max_words": 10,
                        "active_equation_lines": len(display_latex or []),
                        "display_latex": display_latex or [],
                        "asset_refs": [target_asset] if target_asset else [],
                        "visual_events": [
                            {"trigger": "beat_start", "action": "Introduce frame"},
                            ev_anchor,
                        ],
                    },
                },
                {
                    "beat_id": f"s{idx:02d}_b02",
                    "tts_chunk_id": f"s{idx:02d}_chunk_01",
                    "pedagogical_intent": f"Teach step {idx} part B",
                    "audio_track": {
                        "spoken_text": spoken_b2,
                        "caption_text": caption_b2,
                        "style_cue": style,
                        "visual_hold_s": b2_hold_s,
                        "pause_and_ponder": ponder,
                        "estimated_speech_sec": 15.6,
                    },
                    "visual_track": {
                        "layout_zones": {
                            "top_header": f"Part {idx}",
                            "main_stage": target_asset or "Unit square visual",
                            "bottom_caption_safe_zone": "RESERVED_EMPTY",
                        },
                        "on_screen_text_max_words": 10,
                        "active_equation_lines": 0,
                        "display_latex": [],
                        "asset_refs": [target_asset] if target_asset else [],
                        "visual_events": [
                            {"trigger": "beat_start", "action": "Advance visual"},
                        ],
                    },
                },
            ],
        }

    return {
        "schema_version": "1.0",
        "book_id": "open_stats_primer",
        "chapter_id": "ch02_agreement",
        "lesson_id": "ch02_full",
        "title": "Why Raw Agreement Lies",
        "running_example": "Two reviewers grading 100 concise summaries",
        "target_duration_sec": 200,
        "is_vertical_slice": False,
        "symbol_palette": {
            "P_o": {
                "hex": "#8DD4A0",
                "color_name": "GREEN",
                "meaning": "Observed agreement",
                "spoken_as": "P observed",
            },
            "P_e": {
                "hex": "#93D2EC",
                "color_name": "BLUE",
                "meaning": "Chance agreement",
                "spoken_as": "P expected",
            },
            "\\kappa": {
                "hex": "#F2CF6D",
                "color_name": "YELLOW",
                "meaning": "Cohen kappa",
                "spoken_as": "kappa",
            },
        },
        "scenes": [
            _scene(
                1,
                "scene_01_hook",
                "act1_hook",
                anchor="spot_card",
                ponder=True,
                b2_hold_s=4.2,
                assets=[
                    {
                        "asset_id": "review_card",
                        "producer": "html_card",
                        "template": "trace_review_card",
                        "spec": {"title": "Sample Review"},
                        "expected_anchors": ["rater_a", "rater_b"],
                    }
                ],
                target_asset="review_card",
                target_anchor="rater_a",
            ),
            _scene(
                2,
                "scene_02_sandbox",
                "act2_toy_sandbox",
                anchor="coin_flip",
                b2_hold_s=1.2,
                terms=["marginal rate"],
            ),
            _scene(
                3,
                "scene_03_visual",
                "act3_visual_discovery",
                anchor="unit_square",
                b2_hold_s=2.0,
                terms=["chance area"],
            ),
            _scene(
                4,
                "scene_04_formalism",
                "act4_formalism_reveal",
                anchor="reveal_eq",
                formalism=True,
                b2_hold_s=2.0,
                terms=["Cohen kappa"],
                display_latex=[
                    {
                        "eq_id": "eq_kappa",
                        "latex": r"\kappa = \frac{P_o - P_e}{1 - P_e}",
                        "color_map": {"P_o": "#8DD4A0"},
                    }
                ],
                caption_extra=" Notice κ < 0.6 signals moderate reliability.",
            ),
            _scene(
                5,
                "scene_05_callback",
                "act7_synthesis_callback",
                anchor="wrap_up",
                b2_hold_s=2.0,
            ),
        ],
    }


def _setup_workspace(tmp_path: Path, storyboard: dict[str, Any]) -> Path:
    ws = tmp_path / "lectures" / "open_stats_primer" / "ch02_agreement"
    (ws / "01_ingested").mkdir(parents=True, exist_ok=True)
    (ws / "02_pedagogy").mkdir(parents=True, exist_ok=True)
    (ws / "01_ingested" / "chapter_knowledge.json").write_text(
        json.dumps(_make_clean_chapter_knowledge(), indent=2), encoding="utf-8"
    )
    (ws / "02_pedagogy" / "director_storyboard.json").write_text(
        json.dumps(storyboard, indent=2), encoding="utf-8"
    )
    return ws


def _error_rules(report: lint_storyboard.StoryboardLintReport) -> set[str]:
    return {f.rule_id for f in report.findings if f.severity == "ERROR"}


def _warning_rules(report: lint_storyboard.StoryboardLintReport) -> set[str]:
    return {f.rule_id for f in report.findings if f.severity == "WARNING"}


# ---------------------------------------------------------------------------
# Positive Baseline (Clean Storyboard Passes Strictly With 0 Errors, 0 Warnings)
# ---------------------------------------------------------------------------


def test_clean_storyboard_passes_strict_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, _make_clean_storyboard())

    env = dict(os.environ)
    env["PATH"] = ""  # Prove L10 Typst dry-run is 100% TeX-free
    proc = subprocess.run(
        [sys.executable, str(LINT_PY), "--workspace", str(ws), "--strict", "--json"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["passed"] is True
    assert payload["error_count"] == 0
    assert payload["warning_count"] == 0
    assert payload["metrics"]["omitted_topic_count"] == 0
    assert payload["metrics"]["standalone_leak_count"] == 0
    assert 165.0 <= payload["metrics"]["overall_wpm"] <= 185.0
    assert 175.0 <= payload["metrics"]["active_wpm"] <= 205.0
    assert 0.08 <= payload["metrics"]["silence_ratio"] <= 0.14

    # Written report matches stdout
    report_file = ws / "02_pedagogy" / "storyboard_lint_report.json"
    assert report_file.is_file()
    assert json.loads(report_file.read_text(encoding="utf-8")) == payload


# ---------------------------------------------------------------------------
# Targeted Negative Tests Covering Every Rule L01 - L10
# ---------------------------------------------------------------------------


def test_l01_dangling_block_ref_and_bad_scene_index(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    sb["scenes"][0]["source_grounding"]["blocks"] = ["blk_999"]
    sb["scenes"][1]["scene_index"] = 9
    sb["scenes"][2]["audio_manifest_ref"] = "03_audio/wrong_name.json"
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    assert "L01" in _error_rules(report)
    msgs = " | ".join(f.message for f in report.findings if f.rule_id == "L01")
    assert "blk_999" in msgs
    assert "contiguous" in msgs
    assert "audio_manifest_ref" in msgs


def test_l02_wpm_silence_and_pause_and_ponder_failures(tmp_path: Path) -> None:
    # Fast speech & insufficient silence + pause_and_ponder < 3.0s
    sb = _make_clean_storyboard()
    for s in sb["scenes"]:
        for b in s["beats"]:
            b["audio_track"]["estimated_speech_sec"] = 9.0  # 333 active WPM > 225
            b["audio_track"]["visual_hold_s"] = 0.2  # 2.2% silence < 6% + ponder < 3s
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    l02_errors = [
        f.message for f in report.findings if f.rule_id == "L02" and f.severity == "ERROR"
    ]
    assert any("Overall WPM" in m for m in l02_errors)
    assert any("Active WPM" in m for m in l02_errors)
    assert any("Silence ratio" in m for m in l02_errors)
    assert any("pause_and_ponder=True" in m for m in l02_errors)


def test_l03_raw_latex_unicode_long_pause_ssml_and_caption_leak(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    sb["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(45, anchor_id="spot_card") + r" compute \frac{a}{b} now."
    )
    sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(45, anchor_id="coin_flip") + " notice κ stays low."
    )
    sb["scenes"][2]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(45, anchor_id="unit_square") + " wait <long pause> right here."
    )
    sb["scenes"][3]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(45, anchor_id="reveal_eq") + ' <break time="1s"/> pause now.'
    )
    sb["scenes"][4]["beats"][0]["audio_track"]["caption_text"] = (
        'Clean text <anchor id="wrap_up"/> leaked tag.'
    )
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    l03_msgs = [f.message for f in report.findings if f.rule_id == "L03" and f.severity == "ERROR"]
    assert any(r"\frac" in m for m in l03_msgs)
    assert any("κ" in m for m in l03_msgs)
    assert any("<long pause>" in m for m in l03_msgs)
    assert any("<break" in m for m in l03_msgs)
    assert any("caption_text" in m for m in l03_msgs)


def test_l04_forbidden_condescending_words(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        "Obviously " + sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"]
    )
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    assert "L04" in _error_rules(report)
    assert any("Obviously" in f.message for f in report.findings if f.rule_id == "L04")


def test_l05_term_budget_and_act1_jargon(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    sb["scenes"][0]["new_technical_terms"] = [
        "inter-annotator reliability",
        "Cohen kappa",
        "marginal entropy",
    ]
    sb["scenes"][1]["new_technical_terms"] = ["t1", "t2", "t3", "t4", "t5"]  # 500w / 10 terms < 130
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    l05_msgs = [f.message for f in report.findings if f.rule_id == "L05" and f.severity == "ERROR"]
    assert any("Term budget too dense" in m for m in l05_msgs)
    assert any("within the first 150 spoken words" in m for m in l05_msgs)


def test_l06_act1_formalism_early_arrival_and_out_of_order_acts(tmp_path: Path) -> None:
    # 1. Act-1 formalism & display_latex
    sb1 = _make_clean_storyboard()
    sb1["scenes"][0]["introduces_formalism"] = True
    sb1["scenes"][0]["beats"][0]["visual_track"]["display_latex"] = [{"latex": r"x = 1"}]
    ws1 = _setup_workspace(tmp_path / "case1", sb1)
    r1 = lint_storyboard.lint_storyboard_data(sb1, workspace=ws1)
    l06_1 = [f.message for f in r1.findings if f.rule_id == "L06" and f.severity == "ERROR"]
    assert any("introduces_formalism=False" in m for m in l06_1)
    assert any("zero display_latex" in m for m in l06_1)

    # 2. Early formalism arrival (< 30%) + out-of-order acts
    sb2 = _make_clean_storyboard()
    sb2["scenes"][1]["introduces_formalism"] = True  # arrives at 21.1% < 30%
    sb2["scenes"][2]["act"] = "act4_formalism_reveal"
    sb2["scenes"][3]["act"] = "act3_visual_discovery"  # out of order!
    ws2 = _setup_workspace(tmp_path / "case2", sb2)
    r2 = lint_storyboard.lint_storyboard_data(sb2, workspace=ws2)
    l06_2 = [f.message for f in r2.findings if f.rule_id == "L06" and f.severity == "ERROR"]
    assert any("too early" in m for m in l06_2)
    assert any("Out-of-order act" in m for m in l06_2)


def test_l07_chunk_bounds_mixed_style_contiguity_rpd_and_question_guard(tmp_path: Path) -> None:
    # 1. Chunk < 45w, chunk > 175w, mixed style_cue, closing `?` with < 1.5s hold
    sb = _make_clean_storyboard()
    sb["scenes"][1]["beats"] = [sb["scenes"][1]["beats"][0]]
    sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        30, anchor_id="coin_flip"
    )
    sb["scenes"][2]["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        185, anchor_id="unit_square"
    )
    # Add third beat in scene 4 sharing chunk_01 with different style_cue & closing `?`
    beat3 = copy.deepcopy(sb["scenes"][3]["beats"][0])
    beat3["beat_id"] = "s04_b03"
    beat3["audio_track"]["style_cue"] = "wonder"
    beat3["audio_track"]["spoken_text"] = _prose_with_words(20, anchor_id="second_eq", end_q=True)
    beat3["audio_track"]["visual_hold_s"] = 0.5
    beat3["visual_track"]["visual_events"] = [
        {"trigger": "beat_start", "action": "Continue"},
        {"trigger": "anchor:second_eq", "action": "Point"},
    ]
    sb["scenes"][3]["beats"].append(beat3)
    ws = _setup_workspace(tmp_path / "chunks", sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    l07_errs = [f.message for f in report.findings if f.rule_id == "L07" and f.severity == "ERROR"]
    l07_warns = [
        f.message for f in report.findings if f.rule_id == "L07" and f.severity == "WARNING"
    ]
    assert any("< 45" in m for m in l07_errs)
    assert any("> 175" in m for m in l07_errs)
    assert any("mixes multiple style_cue" in m for m in l07_errs)
    assert any("ends with '?'" in m for m in l07_warns)

    # 2. > 90 total chunks RPD ceiling
    sb_many = _make_clean_storyboard()
    sb_many["is_vertical_slice"] = True
    scene0 = sb_many["scenes"][0]
    scene0["beats"] = []
    for k in range(1, 92):
        b = copy.deepcopy(_make_clean_storyboard()["scenes"][1]["beats"][0])
        b["beat_id"] = f"s01_b{k:02d}"
        b["tts_chunk_id"] = f"s01_chunk_{k:02d}"
        b["audio_track"]["spoken_text"] = _prose_with_words(80, anchor_id=f"anc_{k}")
        b["visual_track"]["visual_events"] = [
            {"trigger": "beat_start", "action": "Show"},
            {"trigger": f"anchor:anc_{k}", "action": "Highlight"},
        ]
        scene0["beats"].append(b)
    sb_many["scenes"] = [scene0]
    ws_many = _setup_workspace(tmp_path / "rpd", sb_many)
    r_many = lint_storyboard.lint_storyboard_data(sb_many, workspace=ws_many)
    assert any(
        f.rule_id == "L07" and "90-chunk" in f.message and f.severity == "ERROR"
        for f in r_many.findings
    )


def test_l08_dangling_orphan_anchors_and_unknown_asset_anchor(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    # Orphan <anchor id="unused_cue"/> in spoken_text + dangling anchor:missing_cue + unknown asset anchor
    sb["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] = (
        sb["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] + ' <anchor id="unused_cue"/>'
    )
    sb["scenes"][0]["beats"][0]["visual_track"]["visual_events"].append(
        {
            "trigger": "anchor:missing_cue",
            "action": "Bad trigger",
            "target_asset": "review_card",
            "target_anchor": "nonexistent_anchor",
        }
    )
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    l08_errs = [f.message for f in report.findings if f.rule_id == "L08" and f.severity == "ERROR"]
    assert any("unused_cue" in m for m in l08_errs)
    assert any("missing_cue" in m for m in l08_errs)
    assert any("nonexistent_anchor" in m for m in l08_errs)


def test_l09_palette_caption_zone_redraw_first_and_redundancy(tmp_path: Path) -> None:
    # 1. Missing palette key + redraw_first copyright violation + redundant layout prose
    sb = _make_clean_storyboard()
    sb["scenes"][2]["active_palette_keys"] = ["P_o", "UNKNOWN_KEY"]
    sb["scenes"][2]["visual_modality"] = "manim_figure_overlay"
    # Copy spoken_text into layout_zones.main_stage to trigger > 70% Jaccard redundancy warning
    sb["scenes"][1]["beats"][0]["visual_track"]["layout_zones"]["main_stage"] = (
        lint_storyboard.strip_spoken_tags(sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"])
    )
    ws = _setup_workspace(tmp_path / "l09a", sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    l09_errs = [f.message for f in report.findings if f.rule_id == "L09" and f.severity == "ERROR"]
    assert any("UNKNOWN_KEY" in m for m in l09_errs)
    assert any("redraw_first" in m for m in l09_errs)
    assert "L09" in _warning_rules(report)

    # 2. > 4 colors & caption zone violation caught and tagged L09 even during schema validation
    sb_raw = _make_clean_storyboard()
    sb_raw["scenes"][0]["active_palette_keys"] = ["a", "b", "c", "d", "e"]
    sb_raw["scenes"][0]["beats"][0]["visual_track"]["layout_zones"]["bottom_caption_safe_zone"] = (
        "OCCUPIED"
    )
    ws_raw = _setup_workspace(tmp_path / "l09b", sb_raw)
    report_raw = lint_storyboard.lint_storyboard_data(sb_raw, workspace=ws_raw)
    assert "L09" in _error_rules(report_raw)
    l09_raw_msgs = [f.message for f in report_raw.findings if f.rule_id == "L09"]
    assert any("active_palette_keys" in m for m in l09_raw_msgs)
    assert any("bottom_caption_safe_zone" in m for m in l09_raw_msgs)


def test_l10_broken_latex_dry_run_without_tex_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    sb = _make_clean_storyboard()
    sb["scenes"][3]["beats"][0]["visual_track"]["display_latex"] = [
        {"eq_id": "eq_broken", "latex": r"\frac{P_o - P_e}{"}
    ]
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    assert "L10" in _error_rules(report)
    assert any("eq_broken" in f.message for f in report.findings if f.rule_id == "L10")


def test_cli_exit_codes_for_missing_malformed_and_strict_warnings(tmp_path: Path) -> None:
    # Missing file -> exit 2
    empty_ws = tmp_path / "empty_ws"
    empty_ws.mkdir()
    p_missing = subprocess.run(
        [sys.executable, str(LINT_PY), "--workspace", str(empty_ws), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_missing.returncode == 2

    # Malformed JSON -> exit 2
    (empty_ws / "02_pedagogy").mkdir(parents=True)
    (empty_ws / "02_pedagogy" / "director_storyboard.json").write_text(
        "{bad json", encoding="utf-8"
    )
    p_bad_json = subprocess.run(
        [sys.executable, str(LINT_PY), "--workspace", str(empty_ws), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_bad_json.returncode == 2

    # Warning-only storyboard passes without --strict (exit 0) and fails with --strict (exit 1)
    sb_warn = _make_clean_storyboard()
    sb_warn["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] = (
        sb_warn["scenes"][0]["beats"][0]["audio_track"]["spoken_text"]
        + " Notice the subscript here."
    )
    ws_warn = _setup_workspace(tmp_path / "warn_ws", sb_warn)

    p_non_strict = subprocess.run(
        [sys.executable, str(LINT_PY), "--workspace", str(ws_warn), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_non_strict.returncode == 0
    assert json.loads(p_non_strict.stdout)["warning_count"] >= 1

    p_strict = subprocess.run(
        [sys.executable, str(LINT_PY), "--workspace", str(ws_warn), "--strict", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_strict.returncode == 1
    assert json.loads(p_strict.stdout)["passed"] is False


# ---------------------------------------------------------------------------
# V2 Pedagogy, Spoken-Craft & Anti-Slide-Deck Rules (L01, L02, L03/L04, L05, L06, L07, L09)
# ---------------------------------------------------------------------------


def _setup_workspace_with_ck(
    tmp_path: Path, storyboard: dict[str, Any], ck: dict[str, Any]
) -> Path:
    ws = tmp_path / "lectures" / "open_stats_primer" / "ch02_agreement"
    (ws / "01_ingested").mkdir(parents=True, exist_ok=True)
    (ws / "02_pedagogy").mkdir(parents=True, exist_ok=True)
    (ws / "01_ingested" / "chapter_knowledge.json").write_text(
        json.dumps(ck, indent=2), encoding="utf-8"
    )
    (ws / "02_pedagogy" / "director_storyboard.json").write_text(
        json.dumps(storyboard, indent=2), encoding="utf-8"
    )
    return ws


def _make_ten_block_knowledge() -> dict[str, Any]:
    ck = _make_clean_chapter_knowledge()
    ck["source_provenance"]["printed_page_range"] = [10, 20]
    ck["sections"][0]["printed_page_span"] = [10, 20]
    blocks = list(ck["sections"][0]["blocks"])
    for idx in range(2, 11):
        blocks.append(
            {
                "block_id": f"blk_{idx:03d}",
                "type": "body",
                "markdown": f"Chapter block {idx} content.",
                "equations": [],
                "figure_refs": [],
                "provenance": {"printed_pages": [10 + idx - 1]},
            }
        )
    ck["sections"][0]["blocks"] = blocks
    return ck


def test_l01_v3_omitted_topics_and_no_70_30_penalty(tmp_path: Path) -> None:
    ck = _make_ten_block_knowledge()

    # 1. 100% block coverage (10/10) with empty omitted_topics -> 0 L01 findings (no deferral penalty!)
    sb_full = _make_clean_storyboard()
    sb_full["scenes"][0]["source_grounding"]["blocks"] = ["blk_001", "blk_002"]
    sb_full["scenes"][1]["source_grounding"]["blocks"] = ["blk_003", "blk_004"]
    sb_full["scenes"][2]["source_grounding"]["blocks"] = ["blk_005", "blk_006"]
    sb_full["scenes"][3]["source_grounding"]["blocks"] = ["blk_007", "blk_008"]
    sb_full["scenes"][4]["source_grounding"]["blocks"] = ["blk_009", "blk_010"]
    ws_full = _setup_workspace_with_ck(tmp_path / "full_empty_omitted", sb_full, ck)
    r_full = lint_storyboard.lint_storyboard_data(sb_full, workspace=ws_full)
    assert not any(f.rule_id == "L01" for f in r_full.findings)
    assert r_full.metrics.block_coverage_ratio == 1.0
    assert r_full.metrics.omitted_topic_count == 0

    # 2. Valid silent omitted_topics entry -> 0 L01 findings, omitted_topic_count == 1
    valid_omitted = [
        {
            "topic": "Routine Python collections.Counter listing",
            "source_blocks": ["blk_009", "blk_010"],
            "source_pages": [18, 19],
            "reason": "routine_code_or_drill",
        }
    ]
    sb_clean = copy.deepcopy(sb_full)
    sb_clean["scenes"][4]["source_grounding"]["blocks"] = ["blk_008"]
    sb_clean["omitted_topics"] = valid_omitted
    ws_clean = _setup_workspace_with_ck(tmp_path / "clean_omitted", sb_clean, ck)
    r_clean = lint_storyboard.lint_storyboard_data(sb_clean, workspace=ws_clean)
    assert not any(f.rule_id == "L01" for f in r_clean.findings)
    assert r_clean.metrics.block_coverage_ratio == 0.8
    assert r_clean.metrics.omitted_topic_count == 1

    # 3. Dangling source_blocks and out-of-range source_pages -> L01 ERRORs
    sb_bad = copy.deepcopy(sb_clean)
    sb_bad["omitted_topics"] = [
        {
            "topic": "Broken omitted entry",
            "source_blocks": ["blk_999"],
            "source_pages": [99],
            "reason": "sop_or_checklist",
        }
    ]
    ws_bad = _setup_workspace_with_ck(tmp_path / "bad_omitted", sb_bad, ck)
    r_bad = lint_storyboard.lint_storyboard_data(sb_bad, workspace=ws_bad)
    l01_errs = [f.message for f in r_bad.findings if f.rule_id == "L01" and f.severity == "ERROR"]
    assert any("blk_999" in m for m in l01_errs)
    assert any("99" in m and "printed_page_range" in m for m in l01_errs)

    # 4. Legacy v2 deferral key fails fast via StrictModel as L01 ERROR
    sb_legacy = copy.deepcopy(sb_clean)
    legacy_key = "deferred_" + "to_book"
    sb_legacy[legacy_key] = valid_omitted
    ws_legacy = _setup_workspace_with_ck(tmp_path / "legacy_key", sb_legacy, ck)
    r_legacy = lint_storyboard.lint_storyboard_data(sb_legacy, workspace=ws_legacy)
    assert "L01" in _error_rules(r_legacy)
    assert any(legacy_key in f.message for f in r_legacy.findings if f.rule_id == "L01")


def test_l02_v2_non_ponder_hold_caps_pause_variety_beat_wpm_and_silence_band(
    tmp_path: Path,
) -> None:
    # 1. Non-ponder 2.5s -> WARNING; 3.5s -> ERROR
    sb_hold = _make_clean_storyboard()
    sb_hold["scenes"][2]["beats"][1]["audio_track"]["visual_hold_s"] = 2.5
    sb_hold["scenes"][3]["beats"][1]["audio_track"]["visual_hold_s"] = 3.5
    ws_hold = _setup_workspace(tmp_path / "holds", sb_hold)
    r_hold = lint_storyboard.lint_storyboard_data(sb_hold, workspace=ws_hold)
    assert any(
        f.rule_id == "L02" and f.severity == "WARNING" and "2.0s" in f.message
        for f in r_hold.findings
    )
    assert any(
        f.rule_id == "L02" and f.severity == "ERROR" and "3.0s hard cap" in f.message
        for f in r_hold.findings
    )

    # 2. Pause-tier variety (< 50% beats <= 1.2s) -> WARNING on full lecture, exempt on vertical slice
    sb_flat = _make_clean_storyboard()
    for s in sb_flat["scenes"]:
        for b in s["beats"]:
            if not b["audio_track"]["pause_and_ponder"]:
                b["audio_track"]["visual_hold_s"] = 1.8
    ws_flat = _setup_workspace(tmp_path / "flat", sb_flat)
    r_flat = lint_storyboard.lint_storyboard_data(sb_flat, workspace=ws_flat)
    assert any(
        f.rule_id == "L02" and f.severity == "WARNING" and "Pause-tier variety" in f.message
        for f in r_flat.findings
    )
    assert r_flat.metrics.short_hold_beat_ratio == 0.0

    sb_flat_slice = copy.deepcopy(sb_flat)
    sb_flat_slice["is_vertical_slice"] = True
    ws_flat_slice = _setup_workspace(tmp_path / "flat_slice", sb_flat_slice)
    r_flat_slice = lint_storyboard.lint_storyboard_data(sb_flat_slice, workspace=ws_flat_slice)
    assert not any("Pause-tier variety" in f.message for f in r_flat_slice.findings)

    # 3. Per-beat WPM: 120 / 220 -> WARNING, 100 / 260 -> ERROR, < 15w beat exempt
    sb_wpm = _make_clean_storyboard()
    # 50w / 25.0s = 120 WPM (warn), 50w / 13.636s = 220 WPM (warn)
    sb_wpm["scenes"][1]["beats"][0]["audio_track"]["estimated_speech_sec"] = 25.0
    sb_wpm["scenes"][1]["beats"][1]["audio_track"]["estimated_speech_sec"] = 13.636
    # 50w / 30.0s = 100 WPM (err), 50w / 11.538s = 260 WPM (err)
    sb_wpm["scenes"][2]["beats"][0]["audio_track"]["estimated_speech_sec"] = 30.0
    sb_wpm["scenes"][2]["beats"][1]["audio_track"]["estimated_speech_sec"] = 11.538
    # Short < 15w beat (10w in 2.3s = 261 WPM) MUST be exempt from per-beat WPM error
    sb_wpm["scenes"][4]["beats"][1]["audio_track"]["spoken_text"] = _prose_with_words(10)
    sb_wpm["scenes"][4]["beats"][1]["audio_track"]["estimated_speech_sec"] = 2.3
    ws_wpm = _setup_workspace(tmp_path / "beat_wpm", sb_wpm)
    r_wpm = lint_storyboard.lint_storyboard_data(sb_wpm, workspace=ws_wpm)
    beat_warns = [
        f for f in r_wpm.findings if f.rule_id == "L02" and f.severity == "WARNING" and f.beat_id
    ]
    beat_errs = [
        f for f in r_wpm.findings if f.rule_id == "L02" and f.severity == "ERROR" and f.beat_id
    ]
    assert {f.beat_id for f in beat_warns} >= {"s02_b01", "s02_b02"}
    assert {f.beat_id for f in beat_errs} >= {"s03_b01", "s03_b02"}
    assert "s05_b02" not in {f.beat_id for f in beat_errs}
    assert "s05_b02" not in {f.beat_id for f in beat_warns}

    # 4. Silence bands: 0.07 & 0.15 -> WARNING, 0.05 & 0.21 -> ERROR, 0.15 + dense_math -> 0 warns
    def _sb_with_silence(target_ratio: float, *, dense_math: bool = False) -> dict[str, Any]:
        sb_s = _make_clean_storyboard()
        sb_s["pacing_profile"] = {"dense_math_mode": dense_math}
        # Keep speech = 156.0s -> total_silence = 156 * r / (1 - r)
        total_sil = 156.0 * target_ratio / (1.0 - target_ratio)
        ponder_hold = 3.2
        rem_hold = max(0.1, (total_sil - ponder_hold) / 9.0)
        for s in sb_s["scenes"]:
            for b in s["beats"]:
                if b["audio_track"]["pause_and_ponder"]:
                    b["audio_track"]["visual_hold_s"] = ponder_hold
                else:
                    b["audio_track"]["visual_hold_s"] = round(rem_hold, 4)
        return sb_s

    for ratio, exp_sev in ((0.07, "WARNING"), (0.15, "WARNING"), (0.05, "ERROR"), (0.21, "ERROR")):
        sb_r = _sb_with_silence(ratio)
        ws_r = _setup_workspace(tmp_path / f"sil_{ratio}", sb_r)
        rep = lint_storyboard.lint_storyboard_data(sb_r, workspace=ws_r)
        assert any(
            f.rule_id == "L02" and f.severity == exp_sev and "Silence ratio" in f.message
            for f in rep.findings
        ), f"Expected {exp_sev} for silence ratio {ratio}, got {rep.findings}"

    sb_dense = _sb_with_silence(0.15, dense_math=True)
    ws_dense = _setup_workspace(tmp_path / "sil_dense", sb_dense)
    rep_dense = lint_storyboard.lint_storyboard_data(sb_dense, workspace=ws_dense)
    assert not any("Silence ratio" in f.message for f in rep_dense.findings)


def test_l03_l04_v2_positive_spoken_craft_full_lecture_and_exemptions(tmp_path: Path) -> None:
    # Build a >= 1,000-word full lecture (5 scenes x 2 chunks x 2 beats x 55w = 1,100 words)
    def _build_1100w_lecture(*, conversational: bool, tag_spam: bool = False) -> dict[str, Any]:
        sb = _make_clean_storyboard()
        if conversational:
            # 11-word crisp sentences, contractions, vocal tags, and direct `?`
            sent_a = "Let's check why it's tricky when reviewers split on one trace?"
            sent_b = "We don't guess <short pause> because you'll see the pattern fast."
            sent_c = "That's why raw scores mislead us <breath> before we measure chance."
            sent_d = "Can we isolate real skill from lucky guesses right here?"
            sent_e = "Here's our clean visual map showing both rates side by side."
            base_55 = f"{sent_a} {sent_b} {sent_c} {sent_d} {sent_e}"
        else:
            # Stiff academic 28-word sentences, 0 real contractions (only possessives!), 0 tags, 0 `?`
            stiff_sentence = (
                "Cohen's coefficient and Fleiss's generalization measure agreement across "
                "independent reviewers examining structured summaries while comparing observed "
                "proportions against random chance baselines under heavily imbalanced binary "
                "classification distributions throughout evaluation."
            )
            base_55 = f"{stiff_sentence} {stiff_sentence}"

        if tag_spam:
            base_55 = (
                "Let's <short pause> check <breath> why <short pause> it's <chuckle> "
                "tricky <short pause> here <breath> today <short pause> right now? " + base_55
            )

        for idx, scene in enumerate(sb["scenes"], start=1):
            anchor = f"anc_{idx}"
            b1_template = copy.deepcopy(scene["beats"][0])
            b2_template = copy.deepcopy(scene["beats"][1])
            beats = []
            for c_idx in (1, 2):
                for b_sub in (1, 2):
                    b_num = (c_idx - 1) * 2 + b_sub
                    bt = copy.deepcopy(b1_template if b_num == 1 else b2_template)
                    bt["beat_id"] = f"s{idx:02d}_b{b_num:02d}"
                    bt["tts_chunk_id"] = f"s{idx:02d}_chunk_{c_idx:02d}"
                    spoken = base_55
                    if b_num == 1:
                        spoken = f'{base_55} <anchor id="{anchor}"/>'
                        bt["visual_track"]["visual_events"] = [
                            {"trigger": "beat_start", "action": "Show"},
                            {"trigger": f"anchor:{anchor}", "action": "Highlight"},
                        ]
                    else:
                        bt["visual_track"]["visual_events"] = [
                            {"trigger": "beat_start", "action": "Advance"}
                        ]
                    bt["audio_track"]["spoken_text"] = spoken
                    bt["audio_track"]["caption_text"] = lint_storyboard.strip_spoken_tags(spoken)
                    w_cnt = lint_storyboard.count_spoken_words(spoken)
                    bt["audio_track"]["estimated_speech_sec"] = round(w_cnt / (190.0 / 60.0), 2)
                    is_ponder = idx == 1 and b_num == 4
                    bt["audio_track"]["pause_and_ponder"] = is_ponder
                    if is_ponder:
                        bt["audio_track"]["visual_hold_s"] = 3.6
                    elif b_num in (1, 3):
                        bt["audio_track"]["visual_hold_s"] = 1.0
                    else:
                        bt["audio_track"]["visual_hold_s"] = 1.8
                    beats.append(bt)
            scene["beats"] = beats
            scene["estimated_duration_sec"] = round(
                sum(
                    b["audio_track"]["estimated_speech_sec"] + b["audio_track"]["visual_hold_s"]
                    for b in beats
                ),
                2,
            )
        return sb

    # 1. Stiff >= 1,000w lecture triggers all 4 spoken-craft warnings (possessives don't count!)
    sb_stiff = _build_1100w_lecture(conversational=False)
    ws_stiff = _setup_workspace(tmp_path / "stiff", sb_stiff)
    r_stiff = lint_storyboard.lint_storyboard_data(sb_stiff, workspace=ws_stiff)
    assert r_stiff.metrics.total_words >= 1000
    assert r_stiff.metrics.contractions_per_100w == 0.0  # Cohen's / Fleiss's excluded!
    assert r_stiff.metrics.vocal_tag_count == 0
    assert r_stiff.metrics.avg_sentence_words > 19.0
    assert r_stiff.metrics.direct_questions_per_4min == 0.0

    l03_warns = [
        f.message for f in r_stiff.findings if f.rule_id == "L03" and f.severity == "WARNING"
    ]
    l04_warns = [
        f.message for f in r_stiff.findings if f.rule_id == "L04" and f.severity == "WARNING"
    ]
    assert any("0 allowlisted vocal tags" in m for m in l03_warns)
    assert any("contractions/100 words" in m for m in l04_warns)
    assert any("Average spoken sentence length" in m for m in l04_warns)
    assert any("questions per 4 min" in m for m in l04_warns)

    # 2. Conversational >= 1,000w lecture passes with 0 L03/L04 warnings
    sb_conv = _build_1100w_lecture(conversational=True)
    ws_conv = _setup_workspace(tmp_path / "conv", sb_conv)
    r_conv = lint_storyboard.lint_storyboard_data(sb_conv, workspace=ws_conv)
    assert r_conv.metrics.total_words >= 1000
    assert r_conv.metrics.contractions_per_100w >= 0.5
    assert r_conv.metrics.vocal_tag_count > 0
    assert r_conv.metrics.avg_sentence_words <= 19.0
    assert r_conv.metrics.direct_questions_per_4min >= 1.0
    assert "L03" not in _warning_rules(r_conv)
    assert "L04" not in _warning_rules(r_conv)

    # 3. Vocal-tag spam (> 6/100w) triggers L03 WARNING
    sb_spam = _build_1100w_lecture(conversational=True, tag_spam=True)
    ws_spam = _setup_workspace(tmp_path / "spam", sb_spam)
    r_spam = lint_storyboard.lint_storyboard_data(sb_spam, workspace=ws_spam)
    assert any(
        f.rule_id == "L03"
        and f.severity == "WARNING"
        and "Excessive vocal tag density" in f.message
        for f in r_spam.findings
    )

    # 4. Vertical slice >= 1,000w is exempt from all 4 spoken-craft warnings
    sb_slice = copy.deepcopy(sb_stiff)
    sb_slice["is_vertical_slice"] = True
    ws_slice = _setup_workspace(tmp_path / "stiff_slice", sb_slice)
    r_slice = lint_storyboard.lint_storyboard_data(sb_slice, workspace=ws_slice)
    assert "L03" not in _warning_rules(r_slice)
    assert "L04" not in _warning_rules(r_slice)


def test_l05_v2_opening_framing_terms_cap(tmp_path: Path) -> None:
    # 1 or 2 framing terms in act0_stage_setting / act1_hook -> 0 L05 errors
    sb_ok = _make_clean_storyboard()
    sb_ok["scenes"][0]["act"] = "act0_stage_setting"
    sb_ok["scenes"][0]["new_technical_terms"] = ["criteria drift", "rater agreement"]
    sb_ok["scenes"][1]["new_technical_terms"] = []
    sb_ok["scenes"][2]["new_technical_terms"] = []
    ws_ok = _setup_workspace(tmp_path / "two_terms", sb_ok)
    r_ok = lint_storyboard.lint_storyboard_data(sb_ok, workspace=ws_ok)
    assert "L05" not in _error_rules(r_ok)

    # 3 framing terms within first 150w across opening acts -> L05 ERROR
    sb_bad = copy.deepcopy(sb_ok)
    sb_bad["scenes"][0]["new_technical_terms"] = ["term one", "term two", "term three"]
    ws_bad = _setup_workspace(tmp_path / "three_terms", sb_bad)
    r_bad = lint_storyboard.lint_storyboard_data(sb_bad, workspace=ws_bad)
    assert any(
        f.rule_id == "L05"
        and f.severity == "ERROR"
        and "within the first 150 spoken words" in f.message
        for f in r_bad.findings
    )


def test_l06_v2_act0_stage_setting_monotonic_and_opening_equivalence(tmp_path: Path) -> None:
    # 1. Merged opening: act0_stage_setting -> act2 -> act3 -> act4 -> act7 -> 0 L06 errors
    sb_merged = _make_clean_storyboard()
    sb_merged["scenes"][0]["act"] = "act0_stage_setting"
    ws_merged = _setup_workspace(tmp_path / "merged", sb_merged)
    r_merged = lint_storyboard.lint_storyboard_data(sb_merged, workspace=ws_merged)
    assert "L06" not in _error_rules(r_merged)

    # 2. Dedicated opening: act0 -> act1 -> act2 -> act3 -> act4 -> act7 -> 0 L06 errors
    sb_ded = _make_clean_storyboard()
    scene_act0 = copy.deepcopy(sb_ded["scenes"][0])
    scene_act0["scene_id"] = "scene_01_stage"
    scene_act0["act"] = "act0_stage_setting"
    scene_act0["audio_manifest_ref"] = "03_audio/scene_01_stage_audio_manifest.json"
    scene_act0["assets"] = []
    scene_act0["visual_modality"] = "manim"
    scene_act0["beats"][0]["visual_track"]["asset_refs"] = []
    scene_act0["beats"][1]["visual_track"]["asset_refs"] = []
    scene_act0["beats"][0]["visual_track"]["visual_events"] = [
        {"trigger": "beat_start", "action": "Welcome"},
        {"trigger": "anchor:stage_open", "action": "Roadmap"},
    ]
    scene_act0["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        50, anchor_id="stage_open"
    )
    scene_act0["beats"][0]["beat_id"] = "s00_b01"
    scene_act0["beats"][1]["beat_id"] = "s00_b02"
    scene_act0["beats"][0]["tts_chunk_id"] = "s00_chunk_01"
    scene_act0["beats"][1]["tts_chunk_id"] = "s00_chunk_01"
    sb_ded["scenes"].insert(0, scene_act0)
    for idx, s in enumerate(sb_ded["scenes"], start=1):
        s["scene_index"] = idx
    ws_ded = _setup_workspace(tmp_path / "dedicated", sb_ded)
    r_ded = lint_storyboard.lint_storyboard_data(sb_ded, workspace=ws_ded)
    assert "L06" not in _error_rules(r_ded)

    # 3. act1 -> act0 fails out-of-order
    sb_ooo = copy.deepcopy(sb_ded)
    sb_ooo["scenes"][0]["act"] = "act1_hook"
    sb_ooo["scenes"][1]["act"] = "act0_stage_setting"
    ws_ooo = _setup_workspace(tmp_path / "ooo", sb_ooo)
    r_ooo = lint_storyboard.lint_storyboard_data(sb_ooo, workspace=ws_ooo)
    assert any(
        f.rule_id == "L06" and f.severity == "ERROR" and "Out-of-order act" in f.message
        for f in r_ooo.findings
    )

    # 4. act0_stage_setting with introduces_formalism=True or display_latex -> L06 ERROR
    sb_form = _make_clean_storyboard()
    sb_form["scenes"][0]["act"] = "act0_stage_setting"
    sb_form["scenes"][0]["introduces_formalism"] = True
    sb_form["scenes"][0]["beats"][0]["visual_track"]["display_latex"] = [{"latex": r"y = 2"}]
    ws_form = _setup_workspace(tmp_path / "act0_form", sb_form)
    r_form = lint_storyboard.lint_storyboard_data(sb_form, workspace=ws_form)
    l06_errs = [f.message for f in r_form.findings if f.rule_id == "L06" and f.severity == "ERROR"]
    assert any("introduces_formalism=False" in m for m in l06_errs)
    assert any("zero display_latex" in m for m in l06_errs)


def test_l07_v2_monolithic_single_beat_chunk_warning(tmp_path: Path) -> None:
    # Monolithic single-beat chunk of 105w -> L07 WARNING
    sb_mono = _make_clean_storyboard()
    sb_mono["scenes"][1]["beats"] = [sb_mono["scenes"][1]["beats"][0]]
    sb_mono["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        105, anchor_id="coin_flip"
    )
    sb_mono["scenes"][1]["beats"][0]["audio_track"]["estimated_speech_sec"] = 33.0
    ws_mono = _setup_workspace(tmp_path / "mono", sb_mono)
    r_mono = lint_storyboard.lint_storyboard_data(sb_mono, workspace=ws_mono)
    assert any(
        f.rule_id == "L07" and f.severity == "WARNING" and "monolithic single beat" in f.message
        for f in r_mono.findings
    )

    # 2-beat chunk of 55w + 55w = 110w -> 0 L07 warnings
    sb_split = _make_clean_storyboard()
    sb_split["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        55, anchor_id="coin_flip"
    )
    sb_split["scenes"][1]["beats"][1]["audio_track"]["spoken_text"] = _prose_with_words(55)
    ws_split = _setup_workspace(tmp_path / "split", sb_split)
    r_split = lint_storyboard.lint_storyboard_data(sb_split, workspace=ws_split)
    assert "L07" not in _warning_rules(r_split)


def test_l09_v2_anti_slide_deck_card_words_overlap_runtime_and_consecutive(
    tmp_path: Path,
) -> None:
    # Unique domain vocab distinct from _prose_with_words() to isolate card word count vs overlap
    card_vocab = [f"metric{i}alpha" for i in range(1, 130)]

    # 1. Card word cap: 80w -> WARNING (metadata keys excluded), 110w -> ERROR
    sb_80 = _make_clean_storyboard()
    sb_80["scenes"][0]["assets"][0]["spec"] = {
        "title": " ".join(card_vocab[:80]),
        "anchor_id": "ignored_anchor_key_not_counted",
        "highlight_spans": [
            {"substring": " ".join(card_vocab[:40]), "tone": "warn", "anchor_id": "hl1"}
        ],
    }
    ws_80 = _setup_workspace(tmp_path / "card80", sb_80)
    r_80 = lint_storyboard.lint_storyboard_data(sb_80, workspace=ws_80)
    assert r_80.metrics.max_html_card_words == 80
    assert any(
        f.rule_id == "L09" and f.severity == "WARNING" and "80 rendered words" in f.message
        for f in r_80.findings
    )
    assert "L09" not in _error_rules(r_80)

    sb_110 = _make_clean_storyboard()
    sb_110["scenes"][0]["assets"][0]["spec"] = {"title": " ".join(card_vocab[:110])}
    ws_110 = _setup_workspace(tmp_path / "card110", sb_110)
    r_110 = lint_storyboard.lint_storyboard_data(sb_110, workspace=ws_110)
    assert r_110.metrics.max_html_card_words == 110
    assert any(
        f.rule_id == "L09" and f.severity == "ERROR" and "110 rendered words" in f.message
        for f in r_110.findings
    )

    # 2. Two-tier speech-vs-card overlap:
    # (a) Dense card (70w > 65w) at ~51% overlap (> 45%) -> L09 WARNING
    dense_tokens = card_vocab[:70]
    sb_dense_ov = _make_clean_storyboard()
    sb_dense_ov["scenes"][0]["assets"][0]["spec"] = {"body": " ".join(dense_tokens)}
    # Put 36 of the 70 tokens (~51.4%) into Beat 1+2 speech
    sb_dense_ov["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] = (
        " ".join(dense_tokens[:18]) + ' <anchor id="spot_card"/> ' + _prose_with_words(32)
    )
    sb_dense_ov["scenes"][0]["beats"][1]["audio_track"]["spoken_text"] = (
        " ".join(dense_tokens[18:36]) + " " + _prose_with_words(32)
    )
    ws_dense_ov = _setup_workspace(tmp_path / "dense_ov", sb_dense_ov)
    r_dense_ov = lint_storyboard.lint_storyboard_data(sb_dense_ov, workspace=ws_dense_ov)
    assert any(
        f.rule_id == "L09" and f.severity == "WARNING" and "content-word overlap" in f.message
        for f in r_dense_ov.findings
    )

    # (b) Slim card (50w <= 65w, >= 12 content tokens) at 56% overlap (<= 65%) -> 0 overlap warnings!
    slim_tokens = card_vocab[:50]
    sb_slim_ok = _make_clean_storyboard()
    sb_slim_ok["scenes"][0]["assets"][0]["spec"] = {"body": " ".join(slim_tokens)}
    sb_slim_ok["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] = (
        " ".join(slim_tokens[:14]) + ' <anchor id="spot_card"/> ' + _prose_with_words(36)
    )
    sb_slim_ok["scenes"][0]["beats"][1]["audio_track"]["spoken_text"] = (
        " ".join(slim_tokens[14:28]) + " " + _prose_with_words(36)
    )
    ws_slim_ok = _setup_workspace(tmp_path / "slim_ok", sb_slim_ok)
    r_slim_ok = lint_storyboard.lint_storyboard_data(sb_slim_ok, workspace=ws_slim_ok)
    assert not any("content-word overlap" in f.message for f in r_slim_ok.findings)

    # (c) Slim card (50w <= 65w) at 76% overlap (> 65%) -> L09 WARNING
    sb_slim_bad = copy.deepcopy(sb_slim_ok)
    sb_slim_bad["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] = (
        " ".join(slim_tokens[:19]) + ' <anchor id="spot_card"/> ' + _prose_with_words(31)
    )
    sb_slim_bad["scenes"][0]["beats"][1]["audio_track"]["spoken_text"] = (
        " ".join(slim_tokens[19:38]) + " " + _prose_with_words(31)
    )
    ws_slim_bad = _setup_workspace(tmp_path / "slim_bad", sb_slim_bad)
    r_slim_bad = lint_storyboard.lint_storyboard_data(sb_slim_bad, workspace=ws_slim_bad)
    assert any(
        f.rule_id == "L09" and f.severity == "WARNING" and "content-word overlap" in f.message
        for f in r_slim_bad.findings
    )

    # 3. manim_card runtime share: 2/5 (~41%) -> WARNING, 3/5 (~61%) -> ERROR; exempt on slice
    sb_rt_warn = _make_clean_storyboard()
    sb_rt_warn["scenes"][2]["visual_modality"] = "manim_card"  # non-consecutive (scenes 0 and 2)
    sb_rt_warn["scenes"][0]["estimated_duration_sec"] = 40.0
    sb_rt_warn["scenes"][2]["estimated_duration_sec"] = 40.0
    ws_rt_warn = _setup_workspace(tmp_path / "rt_warn", sb_rt_warn)
    r_rt_warn = lint_storyboard.lint_storyboard_data(sb_rt_warn, workspace=ws_rt_warn)
    assert 0.40 < r_rt_warn.metrics.manim_card_runtime_ratio <= 0.55
    assert any(
        f.rule_id == "L09" and f.severity == "WARNING" and "manim_card scenes account" in f.message
        for f in r_rt_warn.findings
    )
    assert r_rt_warn.metrics.max_consecutive_card_scenes == 1

    sb_rt_err = copy.deepcopy(sb_rt_warn)
    sb_rt_err["scenes"][4]["visual_modality"] = (
        "manim_card"  # scenes 0, 2, 4 (~62% runtime, max run 1)
    )
    sb_rt_err["scenes"][4]["estimated_duration_sec"] = 40.0
    ws_rt_err = _setup_workspace(tmp_path / "rt_err", sb_rt_err)
    r_rt_err = lint_storyboard.lint_storyboard_data(sb_rt_err, workspace=ws_rt_err)
    assert r_rt_err.metrics.manim_card_runtime_ratio > 0.55
    assert any(
        f.rule_id == "L09" and f.severity == "ERROR" and "manim_card scenes account" in f.message
        for f in r_rt_err.findings
    )

    sb_rt_slice = copy.deepcopy(sb_rt_err)
    sb_rt_slice["is_vertical_slice"] = True
    ws_rt_slice = _setup_workspace(tmp_path / "rt_slice", sb_rt_slice)
    r_rt_slice = lint_storyboard.lint_storyboard_data(sb_rt_slice, workspace=ws_rt_slice)
    assert not any("manim_card scenes account" in f.message for f in r_rt_slice.findings)

    # 4. Consecutive manim_card scenes: 2 -> 0 errors, 3 -> L09 ERROR
    sb_consec2 = _make_clean_storyboard()
    sb_consec2["scenes"][1]["visual_modality"] = "manim_card"  # scenes 0, 1
    sb_consec2["is_vertical_slice"] = True
    ws_c2 = _setup_workspace(tmp_path / "consec2", sb_consec2)
    r_c2 = lint_storyboard.lint_storyboard_data(sb_consec2, workspace=ws_c2)
    assert r_c2.metrics.max_consecutive_card_scenes == 2
    assert not any("consecutive manim_card" in f.message for f in r_c2.findings)

    sb_consec3 = copy.deepcopy(sb_consec2)
    sb_consec3["scenes"][2]["visual_modality"] = "manim_card"  # scenes 0, 1, 2
    ws_c3 = _setup_workspace(tmp_path / "consec3", sb_consec3)
    r_c3 = lint_storyboard.lint_storyboard_data(sb_consec3, workspace=ws_c3)
    assert r_c3.metrics.max_consecutive_card_scenes == 3
    assert any(
        f.rule_id == "L09" and f.severity == "ERROR" and "consecutive manim_card" in f.message
        for f in r_c3.findings
    )

    # 5. d2_diagram with > 100w D2 source is NOT penalized by HTML card word cap
    sb_d2 = _make_clean_storyboard()
    sb_d2["scenes"][1]["assets"] = [
        {
            "asset_id": "big_flow",
            "producer": "d2_diagram",
            "spec": {"d2_source": " ".join(card_vocab[:120])},
            "expected_anchors": ["node_a"],
        }
    ]
    ws_d2 = _setup_workspace(tmp_path / "d2_exempt", sb_d2)
    r_d2 = lint_storyboard.lint_storyboard_data(sb_d2, workspace=ws_d2)
    assert not any("rendered words" in f.message for f in r_d2.findings)


# ---------------------------------------------------------------------------
# V3 Standalone YouTube Self-Containment Gate (L11a-L11g)
# ---------------------------------------------------------------------------


def test_l11_v3_standalone_self_containment_gate(tmp_path: Path) -> None:
    # 1. L11a: study/cheat sheet mentions are ERROR everywhere (mid-lecture, final beat & source_citation)
    sb_a = _make_clean_storyboard()
    legacy_md = "companion_" + "study" + "_sheet.md"
    sb_a["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(40, anchor_id="coin_flip") + f" Grab the study sheet and {legacy_md}."
    )
    sb_a["scenes"][4]["beats"][1]["audio_track"]["spoken_text"] = (
        _prose_with_words(40) + " Download the cheat sheet afterwards."
    )
    sb_a["scenes"][0]["assets"][0]["spec"] = {
        "title": "Investor Duplex",
        "source_citation": "See companion study sheet, p. 67",
    }
    ws_a = _setup_workspace(tmp_path / "l11a", sb_a)
    r_a = lint_storyboard.lint_storyboard_data(sb_a, workspace=ws_a)
    l11a_errs = [
        f
        for f in r_a.findings
        if f.rule_id == "L11" and f.severity == "ERROR" and "[L11a]" in f.message
    ]
    assert len(l11a_errs) >= 4
    assert any(f.beat_id == "s02_b01" and "study sheet" in f.message for f in l11a_errs)
    assert any(f.beat_id == "s02_b01" and legacy_md in f.message for f in l11a_errs)
    assert any(f.beat_id == "s05_b02" and "cheat sheet" in f.message for f in l11a_errs)
    assert any("source_citation" in f.message for f in l11a_errs)
    assert r_a.metrics.standalone_leak_count == sum(1 for f in r_a.findings if f.rule_id == "L11")

    # 2. L11b: page & book/author/further-reading plugs -> ERROR everywhere (INCLUDING final beat!)
    sb_b_bad = _make_clean_storyboard()
    sb_b_bad["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(35, anchor_id="coin_flip")
        + " See pages sixty-three and sixty-four in the textbook, check out pages, or go look at the book."
    )
    sb_b_bad["scenes"][4]["beats"][1]["audio_track"]["spoken_text"] = (
        _prose_with_words(35) + " Turn to page 67 and pp. 68-70 for extra practice."
    )
    ws_b_bad = _setup_workspace(tmp_path / "l11b_bad", sb_b_bad)
    r_b_bad = lint_storyboard.lint_storyboard_data(sb_b_bad, workspace=ws_b_bad)
    l11b_errs = [
        f
        for f in r_b_bad.findings
        if f.rule_id == "L11" and f.severity == "ERROR" and "[L11b]" in f.message
    ]
    assert any(f.beat_id == "s02_b01" and "pages sixty-three" in f.message for f in l11b_errs)
    assert any(f.beat_id == "s02_b01" and "check out pages" in f.message for f in l11b_errs)
    assert any(f.beat_id == "s02_b01" and "in the textbook" in f.message for f in l11b_errs)
    assert any(f.beat_id == "s02_b01" and "go look at the book" in f.message for f in l11b_errs)
    assert any(f.beat_id == "s05_b02" and "page 67" in f.message for f in l11b_errs)
    assert any(f.beat_id == "s05_b02" and "pp. 68" in f.message for f in l11b_errs)

    # Final-beat book/author plugs, "for more examples ... book", and "further reading" are REJECTED
    for case_name, closing_tail in (
        (
            "closing_book_plug",
            " If you'd like to explore more examples, check out the book Evals for AI Engineers by Shreya Shankar and Hamel Husain.",
        ),
        (
            "closing_author_plug_no_book_word",
            " Check out Evals for AI Engineers by Shreya Shankar and Hamel Husain.",
        ),
        (
            "closing_for_more_examples_book",
            " For more examples and exercises, browse Shankar's book.",
        ),
        (
            "closing_further_reading_spoken",
            " For further reading, pause on this closing slide.",
        ),
    ):
        sb_b_closing = _make_clean_storyboard()
        closing_text = _prose_with_words(30) + closing_tail
        sb_b_closing["scenes"][4]["beats"][1]["audio_track"]["spoken_text"] = closing_text
        sb_b_closing["scenes"][4]["beats"][1]["audio_track"]["caption_text"] = closing_text
        ws_b_closing = _setup_workspace(tmp_path / case_name, sb_b_closing)
        r_b_closing = lint_storyboard.lint_storyboard_data(sb_b_closing, workspace=ws_b_closing)
        l11b_closing = [
            f
            for f in r_b_closing.findings
            if f.rule_id == "L11"
            and f.severity == "ERROR"
            and "[L11b]" in f.message
            and f.beat_id == "s05_b02"
        ]
        assert l11b_closing, f"Expected L11b ERROR on final beat for {case_name}: {r_b_closing}"

    # 3. L11c: chapter framing ERROR everywhere (titles/markers/charts/all beats incl. final beat)
    sb_c = _make_clean_storyboard()
    sb_c["title"] = "Chapter 4: Collaborative Evaluation"
    sb_c["scenes"][0]["chapter_marker_label"] = "1. Ch. 4 Overview"
    sb_c["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(35, anchor_id="coin_flip")
        + " Welcome to Chapter Four; last chapter we reviewed traces."
    )
    sb_c["scenes"][4]["beats"][1]["audio_track"]["spoken_text"] = (
        _prose_with_words(35)
        + " Everything in this chapter connects back to Chapter 4 and the next chapter."
    )
    sb_c["scenes"][2]["assets"] = [
        {
            "asset_id": "skew_chart",
            "producer": "mpl_chart",
            "spec": {"title": "Chapter 4 Skew Heatmap", "xlabel": "Pass Rate"},
        }
    ]
    ws_c = _setup_workspace(tmp_path / "l11c", sb_c)
    r_c = lint_storyboard.lint_storyboard_data(sb_c, workspace=ws_c)
    l11c_errs = [
        f
        for f in r_c.findings
        if f.rule_id == "L11" and f.severity == "ERROR" and "[L11c]" in f.message
    ]
    assert any("storyboard.title" in f.message for f in l11c_errs)
    assert any("scene.chapter_marker_label" in f.message for f in l11c_errs)
    assert any(f.beat_id == "s02_b01" and "Welcome to Chapter" in f.message for f in l11c_errs)
    assert any(f.beat_id == "s02_b01" and "last chapter" in f.message for f in l11c_errs)
    assert any(f.beat_id == "s05_b02" and "this chapter" in f.message for f in l11c_errs)
    assert any(f.beat_id == "s05_b02" and "Chapter 4" in f.message for f in l11c_errs)
    assert any(f.beat_id == "s05_b02" and "next chapter" in f.message for f in l11c_errs)
    assert any("asset['skew_chart']" in f.message for f in l11c_errs)

    # 4. L11d & L11e: figure/table numbering & visual banner / "Further Reading" leaks across speech, D2, layout_zones & cards
    sb_de = _make_clean_storyboard()
    sb_de["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(35, anchor_id="coin_flip")
        + " Look at Figure 4-1 and Table four-two in Section 4.3."
    )
    sb_de["scenes"][1]["beats"][0]["visual_track"]["layout_zones"]["top_header"] = (
        "Book Signpost — Companion Reading"
    )
    sb_de["scenes"][4]["beats"][1]["visual_track"]["layout_zones"]["top_header"] = "Further Reading"
    sb_de["scenes"][4]["assets"] = [
        {
            "asset_id": "closing_further_reading_card",
            "producer": "html_card",
            "template": "checklist_card",
            "spec": {
                "title": "Further Reading",
                "subtitle": "Evals for AI Engineers — Shreya Shankar & Hamel Husain",
            },
        }
    ]
    sb_de["scenes"][2]["assets"] = [
        {
            "asset_id": "workflow_d2",
            "producer": "d2_diagram",
            "spec": {
                "d2_source": (
                    'phase_1.step_4: "4. Label Blindly"\nhdr: "Figure 4-1 — Book Pointer"\n'
                )
            },
        }
    ]
    ws_de = _setup_workspace(tmp_path / "l11de", sb_de)
    r_de = lint_storyboard.lint_storyboard_data(sb_de, workspace=ws_de)
    l11d_errs = [
        f
        for f in r_de.findings
        if f.rule_id == "L11" and f.severity == "ERROR" and "[L11d]" in f.message
    ]
    l11e_errs = [
        f
        for f in r_de.findings
        if f.rule_id == "L11" and f.severity == "ERROR" and "[L11e]" in f.message
    ]
    l11b_de_errs = [
        f
        for f in r_de.findings
        if f.rule_id == "L11" and f.severity == "ERROR" and "[L11b]" in f.message
    ]
    assert any(f.beat_id == "s02_b01" and "Figure 4-1" in f.message for f in l11d_errs)
    assert any(f.beat_id == "s02_b01" and "Table four-two" in f.message for f in l11d_errs)
    assert any(f.beat_id == "s02_b01" and "Section 4.3" in f.message for f in l11d_errs)
    assert any("asset['workflow_d2']" in f.message and "Figure 4-1" in f.message for f in l11d_errs)
    assert any(
        "layout_zones.top_header" in f.message and "Book Signpost" in f.message for f in l11e_errs
    )
    assert any(
        "layout_zones.top_header" in f.message and "Companion Reading" in f.message
        for f in l11e_errs
    )
    assert any(
        "asset['workflow_d2']" in f.message and "Book Pointer" in f.message for f in l11e_errs
    )
    assert any(
        f.beat_id == "s05_b02"
        and "layout_zones.top_header" in f.message
        and "Further Reading" in f.message
        for f in l11e_errs
    )
    assert any(
        "asset['closing_further_reading_card']" in f.message and "Further Reading" in f.message
        for f in l11e_errs
    )
    assert any(
        "asset['closing_further_reading_card']" in f.message and "Further Reading" in f.message
        for f in l11b_de_errs
    )

    # Clean D2 diagram with dotted node IDs (phase_1.step_4) produces 0 L11 findings
    sb_d2_ok = _make_clean_storyboard()
    sb_d2_ok["scenes"][2]["assets"] = [
        {
            "asset_id": "alignment_loop_v3",
            "producer": "d2_diagram",
            "spec": {
                "d2_source": 'phase_1.step_4: "4. Label Blindly"\nphase_2.step_5: "5. Measure"'
            },
        }
    ]
    ws_d2_ok = _setup_workspace(tmp_path / "l11_d2_ok", sb_d2_ok)
    r_d2_ok = lint_storyboard.lint_storyboard_data(sb_d2_ok, workspace=ws_d2_ok)
    assert r_d2_ok.metrics.standalone_leak_count == 0

    # 5. L11f: unexplained book-internal IDs -> WARNING (not ERROR!)
    sb_f = _make_clean_storyboard()
    sb_f["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(40, anchor_id="coin_flip") + " Revisit Trace twenty-three right now."
    )
    sb_f["scenes"][0]["assets"][0]["spec"] = {"title": "Trace #23 — Duplex Review"}
    sb_f["scenes"][2]["beats"][0]["visual_track"]["layout_zones"]["top_header"] = "Example 4-2"
    ws_f = _setup_workspace(tmp_path / "l11f", sb_f)
    r_f = lint_storyboard.lint_storyboard_data(sb_f, workspace=ws_f)
    l11f_warns = [
        f
        for f in r_f.findings
        if f.rule_id == "L11" and f.severity == "WARNING" and "[L11f]" in f.message
    ]
    assert "L11" not in _error_rules(r_f)
    assert any(f.beat_id == "s02_b01" and "Trace twenty-three" in f.message for f in l11f_warns)
    assert any("asset['review_card']" in f.message and "Trace #23" in f.message for f in l11f_warns)
    assert any(
        "layout_zones.top_header" in f.message and "Example 4-2" in f.message for f in l11f_warns
    )

    # 6. L11g: unclosed sibling crowding -> WARNING when >= 3 terms have < 100 w/term or < 40 s/term
    sb_g_bad = _make_clean_storyboard()
    sb_g_bad["scenes"][2]["new_technical_terms"] = [
        "Fleiss kappa",
        "Weighted kappa",
        "Krippendorff alpha",
    ]
    ws_g_bad = _setup_workspace(tmp_path / "l11g_bad", sb_g_bad)
    r_g_bad = lint_storyboard.lint_storyboard_data(sb_g_bad, workspace=ws_g_bad)
    assert any(
        f.rule_id == "L11" and f.severity == "WARNING" and "[L11g]" in f.message
        for f in r_g_bad.findings
    )

    sb_g_ok = _make_clean_storyboard()
    sb_g_ok["scenes"][2]["new_technical_terms"] = [
        "Fleiss kappa",
        "Weighted kappa",
        "Krippendorff alpha",
    ]
    sb_g_ok["scenes"][2]["estimated_duration_sec"] = 135.0  # 45s/term >= 40s
    sb_g_ok["scenes"][2]["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        165, anchor_id="unit_square"
    )
    sb_g_ok["scenes"][2]["beats"][1]["audio_track"]["spoken_text"] = _prose_with_words(165)
    ws_g_ok = _setup_workspace(tmp_path / "l11g_ok", sb_g_ok)
    r_g_ok = lint_storyboard.lint_storyboard_data(sb_g_ok, workspace=ws_g_ok)
    assert not any("[L11g]" in f.message for f in r_g_ok.findings)

    # 7. Muted spec.source_citation is exempt from L11b-f AND excluded from L09 word count
    sb_cit = _make_clean_storyboard()
    sb_cit["scenes"][0]["assets"][0]["spec"] = {
        "title": "Investor Duplex Pitch",
        "source_citation": (
            "Shankar & Husain, Evals for AI Engineers, Ch. 4, p. 67 · Trace #23 (Fig. 4-1)"
        ),
    }
    ws_cit = _setup_workspace(tmp_path / "l11_citation_ok", sb_cit)
    r_cit = lint_storyboard.lint_storyboard_data(sb_cit, workspace=ws_cit)
    assert r_cit.metrics.standalone_leak_count == 0
    assert not any(f.rule_id == "L11" for f in r_cit.findings)
    assert r_cit.metrics.max_html_card_words == 3  # Only "Investor Duplex Pitch" counted!

    # 8. False-positive guardrails: natural whiteboard prose stays 100% clean under L11
    sb_fp = _make_clean_storyboard()
    fp_lines = [
        (
            'Let us get on the same page before we dive into Case 1 <anchor id="spot_card"/> '
            "so every reviewer aligns clearly on the duplex scenario."
        ),
        (
            "Let us walk through Example 1 as a quick example of how raw scores behave "
            "when labels skew heavily toward pass."
        ),
        (
            'That is a textbook example <anchor id="coin_flip"/> we will revisit in the next '
            "section of our walkthrough once we test extreme skew."
        ),
        (
            "This opens a new chapter in AI reliability, so go look at this curve closely "
            "and check out this matrix by comparing both columns before we derive kappa."
        ),
        (
            "Check out this matrix right here, and check out the trace graded by Alice "
            "so we can diagnose where reviewers actually disagreed."
        ),
    ]
    sb_fp["scenes"][0]["beats"][0]["audio_track"]["spoken_text"] = fp_lines[0]
    sb_fp["scenes"][0]["beats"][0]["audio_track"]["caption_text"] = (
        lint_storyboard.strip_spoken_tags(fp_lines[0])
    )
    sb_fp["scenes"][0]["beats"][1]["audio_track"]["spoken_text"] = fp_lines[1]
    sb_fp["scenes"][0]["beats"][1]["audio_track"]["caption_text"] = fp_lines[1]
    sb_fp["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = fp_lines[2]
    sb_fp["scenes"][1]["beats"][0]["audio_track"]["caption_text"] = (
        lint_storyboard.strip_spoken_tags(fp_lines[2])
    )
    sb_fp["scenes"][1]["beats"][1]["audio_track"]["spoken_text"] = fp_lines[3]
    sb_fp["scenes"][1]["beats"][1]["audio_track"]["caption_text"] = fp_lines[3]
    sb_fp["scenes"][4]["beats"][1]["audio_track"]["spoken_text"] = fp_lines[4]
    sb_fp["scenes"][4]["beats"][1]["audio_track"]["caption_text"] = fp_lines[4]
    ws_fp = _setup_workspace(tmp_path / "l11_fp_safe", sb_fp)
    r_fp = lint_storyboard.lint_storyboard_data(sb_fp, workspace=ws_fp)
    assert r_fp.metrics.standalone_leak_count == 0, (
        f"Unexpected L11 false positives: {r_fp.findings}"
    )
    assert not any(f.rule_id == "L11" for f in r_fp.findings)


def test_l03_unicode_math_covers_full_greek_alphabet(tmp_path: Path) -> None:
    # Previously missed common Greek letters + polytonic Greek are all matched
    for glyph in "δεηνξρτφψωΔΣΠΦΨΛΘαβγκλσθμπΩἀ":
        assert lint_storyboard._UNICODE_MATH_RE.search(glyph) is not None, f"Missed glyph {glyph!r}"
    # Standard English prose & typographic punctuation stay unaffected
    assert lint_storyboard._UNICODE_MATH_RE.search("Cohen's kappa — score 0.48!") is None

    sb = _make_clean_storyboard()
    sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(35, anchor_id="coin_flip") + " Notice how Δ and δ change here."
    )
    ws = _setup_workspace(tmp_path / "greek_l03", sb)
    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    assert any(
        f.rule_id == "L03" and f.severity == "ERROR" and "Unicode math" in f.message
        for f in report.findings
    )


def test_l11_d2_diagram_catches_l11b_page_ref_and_l11c_chapter_framing(tmp_path: Path) -> None:
    sb = _make_clean_storyboard()
    sb["scenes"][2]["assets"] = [
        {
            "asset_id": "leaky_d2",
            "producer": "d2_diagram",
            "spec": {
                "d2_source": (
                    'step_a: "See page 67 for details"\nstep_b: "Chapter 4 Pipeline Overview"\n'
                )
            },
        }
    ]
    ws = _setup_workspace(tmp_path / "d2_l11bc", sb)
    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    assert any(
        f.rule_id == "L11"
        and f.severity == "ERROR"
        and "[L11b]" in f.message
        and "asset['leaky_d2']" in f.message
        for f in report.findings
    )
    assert any(
        f.rule_id == "L11"
        and f.severity == "ERROR"
        and "[L11c]" in f.message
        and "asset['leaky_d2']" in f.message
        for f in report.findings
    )


def test_lint_workspace_binary_invalid_utf8_exits_2_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "binary_sb_ws"
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    sb_path.parent.mkdir(parents=True, exist_ok=True)
    sb_path.write_bytes(b"\xff\xfe\x00\x80not-utf8")

    rc = lint_storyboard.main(["--workspace", str(ws), "--json"])
    assert rc == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert "Failed to read/parse storyboard JSON" in payload["error"]
