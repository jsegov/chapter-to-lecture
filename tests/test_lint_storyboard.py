"""Tests for Stage 2 deterministic storyboard linter (`scripts/lint_storyboard.py`, L01-L10)."""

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
    """Construct a clean 5-scene full lecture passing ALL 10 rules L01-L10 with 0 errors/warnings.

    Pacing math (5 scenes x 100 words = 500 words):
      - Speech time: 5 * 31.2s = 156.0s -> active WPM = 500 / (156/60) = 192.3 WPM (in [185, 200])
      - Silence time: 4.5 + 4.5 + 4.5 + 4.5 + 4.5 = 22.5s -> total = 178.5s
      - Silence ratio: 22.5 / 178.5 = 0.1261 (in [0.10, 0.15])
      - Overall WPM: 500 / (178.5/60) = 168.1 WPM (in [165, 185])
      - New terms: 3 total -> 500 / 3 = 166.7 words/term (>= 150)
      - Formalism first arrives in scene 4 (60% of runtime >= 30%)
      - Chunks: 5 chunks of 100 words each (in [75, 150])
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
        display_latex: list[dict[str, Any]] | None = None,
        assets: list[dict[str, Any]] | None = None,
        target_asset: str | None = None,
        target_anchor: str | None = None,
        caption_extra: str = "",
    ) -> dict[str, Any]:
        spoken = _prose_with_words(100, anchor_id=anchor)
        caption = _prose_with_words(100) + caption_extra
        ev_anchor: dict[str, Any] = {
            "trigger": f"anchor:{anchor}",
            "action": f"Highlight {anchor}",
            "duration_hint_sec": 0.6,
        }
        if target_asset:
            ev_anchor["target_asset"] = target_asset
        if target_anchor:
            ev_anchor["target_anchor"] = target_anchor

        return {
            "scene_id": sid,
            "scene_index": idx,
            "act": act,
            "title": f"Scene {idx}",
            "chapter_marker_label": f"{idx}. Scene {idx}",
            "music_mood": "curiosity",
            "visual_modality": "manim_card" if assets else "manim",
            "estimated_duration_sec": 35.7,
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
                    "pedagogical_intent": f"Teach step {idx}",
                    "audio_track": {
                        "spoken_text": spoken,
                        "caption_text": caption,
                        "style_cue": "puzzle" if idx == 1 else "exposition",
                        "visual_hold_s": 4.5,
                        "pause_and_ponder": ponder,
                        "estimated_speech_sec": 31.2,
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
                }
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
                "hex": "#83C167",
                "color_name": "GREEN",
                "meaning": "Observed agreement",
                "spoken_as": "P observed",
            },
            "P_e": {
                "hex": "#58C4DD",
                "color_name": "BLUE",
                "meaning": "Chance agreement",
                "spoken_as": "P expected",
            },
            "\\kappa": {
                "hex": "#FFFF00",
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
                terms=["marginal rate"],
            ),
            _scene(
                3,
                "scene_03_visual",
                "act3_visual_discovery",
                anchor="unit_square",
                terms=["chance area"],
            ),
            _scene(
                4,
                "scene_04_formalism",
                "act4_formalism_reveal",
                anchor="reveal_eq",
                formalism=True,
                terms=["Cohen kappa"],
                display_latex=[
                    {
                        "eq_id": "eq_kappa",
                        "latex": r"\kappa = \frac{P_o - P_e}{1 - P_e}",
                        "color_map": {"P_o": "#83C167"},
                    }
                ],
                caption_extra=" Notice κ < 0.6 signals moderate reliability.",
            ),
            _scene(
                5,
                "scene_05_callback",
                "act7_synthesis_callback",
                anchor="wrap_up",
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
    assert 165.0 <= payload["metrics"]["overall_wpm"] <= 185.0
    assert 185.0 <= payload["metrics"]["active_wpm"] <= 200.0
    assert 0.10 <= payload["metrics"]["silence_ratio"] <= 0.15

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
        s["beats"][0]["audio_track"]["estimated_speech_sec"] = 20.0  # 300 active WPM
        s["beats"][0]["audio_track"]["visual_hold_s"] = 0.5  # 2.4% silence + ponder < 3s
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
        _prose_with_words(95, anchor_id="spot_card") + r" compute \frac{a}{b} now."
    )
    sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(95, anchor_id="coin_flip") + " notice κ stays low."
    )
    sb["scenes"][2]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(95, anchor_id="unit_square") + " wait <long pause> right here."
    )
    sb["scenes"][3]["beats"][0]["audio_track"]["spoken_text"] = (
        _prose_with_words(95, anchor_id="reveal_eq") + ' <break time="1s"/> pause now.'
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
    sb["scenes"][0]["new_technical_terms"] = ["inter-annotator reliability"]
    sb["scenes"][1]["new_technical_terms"] = ["t1", "t2", "t3", "t4", "t5"]  # 500w / 8 terms < 130
    ws = _setup_workspace(tmp_path, sb)

    report = lint_storyboard.lint_storyboard_data(sb, workspace=ws)
    l05_msgs = [f.message for f in report.findings if f.rule_id == "L05" and f.severity == "ERROR"]
    assert any("Term budget too dense" in m for m in l05_msgs)
    assert any("act1_hook introduces technical terms" in m for m in l05_msgs)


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
    sb2["scenes"][1]["introduces_formalism"] = True  # arrives at 20% < 30%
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
    sb["scenes"][1]["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        30, anchor_id="coin_flip"
    )
    sb["scenes"][2]["beats"][0]["audio_track"]["spoken_text"] = _prose_with_words(
        185, anchor_id="unit_square"
    )
    # Add second beat in scene 4 sharing chunk_01 with different style_cue & closing `?`
    beat2 = copy.deepcopy(sb["scenes"][3]["beats"][0])
    beat2["beat_id"] = "s04_b02"
    beat2["audio_track"]["style_cue"] = "wonder"
    beat2["audio_track"]["spoken_text"] = _prose_with_words(20, anchor_id="second_eq", end_q=True)
    beat2["audio_track"]["visual_hold_s"] = 0.5
    beat2["visual_track"]["visual_events"] = [
        {"trigger": "beat_start", "action": "Continue"},
        {"trigger": "anchor:second_eq", "action": "Point"},
    ]
    sb["scenes"][3]["beats"].append(beat2)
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
