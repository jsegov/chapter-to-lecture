"""Comprehensive unit & subprocess tests for skills/chapter-to-lecture/scripts/schemas.py."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
SCHEMAS_PY = SCRIPTS_DIR / "schemas.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import schemas

SAMPLE_SHA_A = "sha256:" + "a" * 64
SAMPLE_SHA_B = "sha256:" + "b" * 64
SAMPLE_SHA_C = "sha256:" + "0123456789abcdef" * 4
SAMPLE_TS = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Synthetic OER Fixture Builders (All 9 Locked Schemas)
# ---------------------------------------------------------------------------


def make_project_manifest_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "book_id": "open_stats_primer",
        "chapter_id": "ch02_agreement",
        "chapter_title": "Measuring Rater Agreement",
        "created_at": SAMPLE_TS.isoformat(),
        "updated_at": SAMPLE_TS.isoformat(),
        "book_memory_path": "../book_memory.json",
        "config": {
            "fps": 30,
            "resolution": [1920, 1080],
            "figure_policy": "redraw_first",
            "math_engine": "typst",
            "card_renderer": "playwright",
            "tts_model": "gemini-3.8-flash-tts",
            "tts_mode": "standard",
            "saturation_boost": 1.30,
            "target_lufs": -14.0,
            "music_enabled": True,
        },
        "checkpoints": {
            "cp0_capture_approved": True,
            "cp1_outline_approved": True,
            "cp2_draft_approved": False,
            "cp3_post_watch_notes": ["Tighten pause in beat 2"],
        },
        "stages": {
            "prep": {
                "status": "done",
                "input_hash": SAMPLE_SHA_A,
                "output_hash": SAMPLE_SHA_B,
                "artifact_path": "inputs/normalized/prep_report.json",
                "updated_at": SAMPLE_TS.isoformat(),
                "error_message": None,
            },
            "ingestion": {"status": "pending"},
            "pedagogy_outline": {"status": "pending"},
            "storyboard": {"status": "pending"},
            "assembly_draft": {"status": "pending"},
            "assembly_final": {"status": "pending"},
        },
        "scenes": {
            "scene_01_coin_puzzle": {
                "scene_id": "scene_01_coin_puzzle",
                "scene_index": 1,
                "status": "audio_ready",
                "storyboard_scene_hash": SAMPLE_SHA_A,
                "audio_input_hash": SAMPLE_SHA_B,
                "tts_chunks": {
                    "s01_chunk_01": {
                        "tts_chunk_id": "s01_chunk_01",
                        "chunk_hash": SAMPLE_SHA_C,
                        "wav_path": "03_audio/scene_01_coin_puzzle/0123456789abcdef.wav",
                        "qa_json_path": "03_audio/scene_01_coin_puzzle/0123456789abcdef.qa.json",
                        "qa_passed": True,
                        "duration_s": 31.2,
                        "active_wpm": 191.5,
                        "wer": 0.02,
                        "attempts": 1,
                    }
                },
                "audio_manifest_path": "03_audio/scene_01_coin_puzzle_audio_manifest.json",
                "audio_manifest_hash": SAMPLE_SHA_A,
                "assets": {
                    "coin_card": {
                        "asset_id": "coin_card",
                        "producer": "html_card",
                        "spec_hash": SAMPLE_SHA_B,
                        "png_path": "04_scenes/scene_01_coin_puzzle/assets/coin_card.png",
                        "anchors_path": (
                            "04_scenes/scene_01_coin_puzzle/assets/coin_card.anchors.json"
                        ),
                        "png_sha256": SAMPLE_SHA_A,
                        "anchors_sha256": SAMPLE_SHA_C,
                        "status": "done",
                    }
                },
                "assets_bundle_hash": SAMPLE_SHA_C,
                "code_path": "04_scenes/scene_01_coin_puzzle/scene.py",
                "code_hash": SAMPLE_SHA_A,
                "render_input_hash": SAMPLE_SHA_B,
                "draft_mp4_path": "04_scenes/scene_01_coin_puzzle/draft_480p15.mp4",
                "draft_render_hash": SAMPLE_SHA_A,
                "final_mp4_path": "04_scenes/scene_01_coin_puzzle/final_1080p30.mp4",
                "final_render_hash": SAMPLE_SHA_B,
                "final_mp4_sha256": SAMPLE_SHA_C,
                "duration_s": 35.1,
                "geometry_passed": True,
                "vlm_qa_passed": True,
                "qa_attempts": 1,
            }
        },
        "telemetry": {
            "tts_requests_sent": 4,
            "tts_audio_seconds_billed": 120.5,
            "transcribe_audio_seconds_billed": 120.5,
            "music_tracks_generated": 4,
            "estimated_api_cost_usd": 0.45,
        },
    }


def make_book_memory_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "book_id": "open_stats_primer",
        "book_title": "Open Statistics Primer",
        "authors": ["A. Author", "B. Coauthor"],
        "voice_config_ref": "ch01_intro/03_audio/voice_config.json",
        "learner_profile": {
            "background_level": "practitioner_engineer",
            "goal": "deep_intuition",
            "preferred_runtime_band_min": [18, 28],
            "figure_policy": "redraw_first",
            "known_concepts": ["conditional_probability"],
            "focus_requests": ["visual proofs"],
        },
        "global_symbol_color_ledger": {
            "P_o": {
                "hex": "#8DD4A0",
                "color_name": "GREEN",
                "meaning": "Observed agreement",
                "spoken_as": "P observed",
                "first_chapter": "ch02_agreement",
            },
            "\\kappa": {
                "hex": "#F2CF6D",
                "color_name": "YELLOW",
                "meaning": "Chance-corrected agreement",
                "spoken_as": "kappa",
                "first_chapter": "ch02_agreement",
            },
        },
        "notation_collisions": [
            {
                "symbol": "\\alpha",
                "prior_chapter": "ch01_intro",
                "prior_meaning": "Significance level",
                "new_chapter": "ch02_agreement",
                "new_meaning": "Krippendorff alpha",
                "assigned_hex": "#FF862F",
                "disambiguation_note": "Use orange for reliability alpha",
            }
        ],
        "completed_chapters": [
            {
                "chapter_id": "ch01_intro",
                "chapter_title": "Foundations",
                "completed_at": SAMPLE_TS.isoformat(),
                "mastered_concepts": ["c_probability_basics"],
                "established_visual_metaphors": {"unit_square": "joint probability area"},
                "reusable_scene_refs": ["scene_01_intro_hook"],
                "exported_mp4_path": "ch01_intro/05_output/lecture_final.mp4",
            }
        ],
    }


def make_prep_report_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "input_hash": SAMPLE_SHA_A,
        "raw_file_count": 2,
        "normalized_page_count": 3,
        "spreads_split_count": 1,
        "has_critical_warnings": False,
        "pages": [
            {
                "page_index": 1,
                "normalized_path": "inputs/normalized/p001_single.png",
                "source_raw_file": "inputs/raw/photo-1.jpg",
                "spread_side": "single",
                "width_px": 768,
                "height_px": 1024,
                "original_aspect_ratio": 0.75,
                "blur_score": 142.5,
                "glare_fraction": 0.002,
                "warnings": [],
            },
            {
                "page_index": 2,
                "normalized_path": "inputs/normalized/p002_left.png",
                "source_raw_file": "inputs/raw/photo-2.jpg",
                "spread_side": "left",
                "width_px": 553,
                "height_px": 768,
                "original_aspect_ratio": 1.333,
                "blur_score": 98.4,
                "glare_fraction": 0.004,
                "warnings": [
                    {
                        "page_file": "inputs/normalized/p002_left.png",
                        "severity": "info",
                        "code": "margin_obstruction",
                        "metric_value": 0.06,
                        "message": "Dark thumb region detected near outer edge.",
                        "retake_recommended": False,
                    }
                ],
            },
            {
                "page_index": 3,
                "normalized_path": "inputs/normalized/p002_right.png",
                "source_raw_file": "inputs/raw/photo-2.jpg",
                "spread_side": "right",
                "width_px": 553,
                "height_px": 768,
                "original_aspect_ratio": 1.333,
                "blur_score": 110.2,
                "glare_fraction": 0.001,
                "warnings": [],
            },
        ],
        "warnings": [],
    }


def make_chapter_knowledge_dict() -> dict[str, Any]:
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
            "extraction_method": "host_agent_vision",
            "quality_warnings": [],
        },
        "source_pages": [
            {
                "page_index": 1,
                "printed_page": 10,
                "normalized_image_path": "inputs/normalized/p001_single.png",
                "source_raw_file": "inputs/raw/photo-1.jpg",
                "spread_side": "single",
                "blur_score": 142.5,
                "warnings": [],
            }
        ],
        "sections": [
            {
                "section_id": "sec_chance_correction",
                "title": "Chance-Corrected Agreement",
                "printed_page_span": [10, 12],
                "blocks": [
                    {
                        "block_id": "blk_001",
                        "type": "definition",
                        "title": "Cohen's Kappa",
                        "markdown": "Kappa adjusts raw agreement by chance expectation.",
                        "equations": [
                            {
                                "eq_id": "eq_kappa",
                                "label": "(2.1)",
                                "latex": r"\kappa = \frac{P_o - P_e}{1 - P_e}",
                                "typst_preview": "kappa = (P_o - P_e)/(1 - P_e)",
                                "latex_verified": True,
                                "typst_verified": True,
                                "symbols_used": ["\\kappa", "P_o", "P_e"],
                            }
                        ],
                        "figure_refs": ["fig_unit_square"],
                        "cross_refs": ["sec_chance_correction", "eq_kappa", "Chapter 1"],
                        "user_highlighted": True,
                        "provenance": {
                            "printed_pages": [10, 11],
                            "normalized_pages": ["inputs/normalized/p001_single.png"],
                            "bbox_norm": [0.1, 0.2, 0.9, 0.6],
                        },
                    }
                ],
            }
        ],
        "figures": [
            {
                "fig_id": "fig_unit_square",
                "label": "Figure 2-1",
                "caption": "Unit square partitioning chance and observed agreement.",
                "figure_type": "geometric_diagram",
                "figure_policy": "redraw_first",
                "visual_strategy": "RECONSTRUCT_IN_MANIM",
                "redrawable": True,
                "copyright_source_asset": True,
                "reference_crop_path": None,
                "semantic_summary": "A 1x1 square subdivided by marginal rater proportions.",
                "regions": [
                    {
                        "region_id": "agree_pass",
                        "label": "Both Pass",
                        "bbox_norm": [0.0, 0.0, 0.8, 0.85],
                    }
                ],
                "extracted_data_or_spec": {"cells": [[75, 10], [5, 10]]},
                "provenance": {
                    "printed_pages": [11],
                    "normalized_pages": ["inputs/normalized/p001_single.png"],
                },
            }
        ],
        "concept_dag": {
            "nodes": [
                {
                    "id": "c_raw_agreement",
                    "label": "Raw Percentage Agreement",
                    "node_type": "concept",
                    "source_blocks": ["blk_001"],
                    "is_implicit_prereq": False,
                    "is_core_pillar": False,
                    "complexity": 1,
                    "visualizability": 5,
                },
                {
                    "id": "c_cohens_kappa",
                    "label": "Cohen's Kappa",
                    "node_type": "definition",
                    "source_blocks": ["blk_001"],
                    "is_implicit_prereq": False,
                    "is_core_pillar": True,
                    "complexity": 3,
                    "visualizability": 5,
                },
            ],
            "edges": [
                {
                    "source": "c_raw_agreement",
                    "target": "c_cohens_kappa",
                    "relation": "motivates",
                }
            ],
        },
        "implicit_prerequisites": [
            {
                "concept_id": "c_marginal_prob",
                "name": "Marginal Probability",
                "reason_needed": "Used to compute chance agreement P_e.",
                "source_chapter_hint": "Chapter 1: Probability Review",
                "recommended_treatment": "RECAP_INLINE",
                "est_recap_sec": 30,
            }
        ],
    }


def make_storyboard_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "book_id": "open_stats_primer",
        "chapter_id": "ch02_agreement",
        "lesson_id": "ch02_vertical_slice",
        "title": "Why Raw Agreement Lies",
        "running_example": "Two reviewers grading 100 concise summaries",
        "target_duration_sec": 240,
        "is_vertical_slice": True,
        "pacing_profile": {
            "target_overall_wpm_range": [165, 185],
            "target_active_wpm_range": [185, 200],
            "target_silence_ratio_range": [0.10, 0.15],
            "dense_math_mode": False,
            "tts_chunk_word_range": [75, 150],
            "min_words_per_new_term": 150,
            "fps": 30,
        },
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
        },
        "pronunciation_glossary": {"kappa": "kappa"},
        "custom_vocabulary": ["Cohen's kappa", "Landis"],
        "scenes": [
            {
                "scene_id": "scene_01_coin_puzzle",
                "scene_index": 1,
                "act": "act1_hook",
                "title": "The Ninety-Five Percent Trap",
                "chapter_marker_label": "1. The 95% Agreement Trap",
                "music_mood": "curiosity",
                "visual_modality": "manim_card",
                "estimated_duration_sec": 55.0,
                "introduces_formalism": False,
                "new_technical_terms": [],
                "active_palette_keys": ["P_o", "P_e"],
                "source_grounding": {
                    "blocks": ["blk_001"],
                    "figures": ["fig_unit_square"],
                    "equations": ["eq_kappa"],
                    "source_pages": [10, 11],
                },
                "canvas_entry_state": "Empty black stage",
                "canvas_exit_state": "Highlighted reviewer card",
                "assets": [
                    {
                        "asset_id": "reviewer_card",
                        "producer": "html_card",
                        "template": "trace_review_card",
                        "spec": {"title": "Sample Review"},
                        "expected_anchors": ["rater_a", "rater_b"],
                        "expected_routes": [],
                        "width_px": 1200,
                        "dpr": 3,
                    }
                ],
                "audio_manifest_ref": "03_audio/scene_01_coin_puzzle_audio_manifest.json",
                "beats": [
                    {
                        "beat_id": "s01_b01",
                        "tts_chunk_id": "s01_chunk_01",
                        "pedagogical_intent": "Introduce concrete reviewer split",
                        "audio_track": {
                            "spoken_text": (
                                'Look at this first example. <anchor id="spot_a"/> '
                                "Two reviewers score the exact same item differently."
                            ),
                            "caption_text": (
                                "Look at this first example. "
                                "Two reviewers score the exact same item differently."
                            ),
                            "style_cue": "puzzle",
                            "visual_hold_s": 3.0,
                            "pause_and_ponder": True,
                            "estimated_speech_sec": 5.5,
                        },
                        "visual_track": {
                            "layout_zones": {
                                "top_header": "Sample Review",
                                "main_stage": "reviewer_card",
                                "bottom_caption_safe_zone": "RESERVED_EMPTY",
                            },
                            "on_screen_text_max_words": 12,
                            "active_equation_lines": 0,
                            "display_latex": [],
                            "asset_refs": ["reviewer_card"],
                            "visual_events": [
                                {
                                    "trigger": "beat_start",
                                    "action": "Fade in reviewer_card",
                                    "target_asset": "reviewer_card",
                                    "duration_hint_sec": 0.8,
                                },
                                {
                                    "trigger": "anchor:spot_a",
                                    "action": "Spotlight rater A verdict",
                                    "target_asset": "reviewer_card",
                                    "target_anchor": "rater_a",
                                    "duration_hint_sec": 0.6,
                                },
                            ],
                        },
                    }
                ],
            }
        ],
    }


def make_audio_manifest_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "scene_id": "scene_03_skewed_trap_kappa",
        "fps": 30,
        "sample_rate": 24000,
        "total_frames": 1053,
        "total_scene_duration_s": 35.1,
        "pacing_summary": {
            "spoken_words": 96,
            "active_speech_s": 30.1,
            "silence_s": 5.0,
            "silence_ratio": 0.1425,
            "overall_wpm": 164.1,
            "active_wpm": 191.4,
        },
        "beats": [
            {
                "beat_id": "s03_b01",
                "tts_chunk_id": "s03_chunk_01",
                "audio_file": "03_audio/scene_03_skewed_trap_kappa/a4f9c210e8b13d07.wav",
                "style_cue": "puzzle",
                "chunk_audio_start_s": 0.0,
                "chunk_audio_end_s": 14.3,
                "chunk_rms_dbfs": -20.8,
                "timeline_start_s": 0.0,
                "speech_start_s": 0.0,
                "speech_end_s": 14.3,
                "visual_hold_s": 1.5,
                "pause_and_ponder": False,
                "timeline_end_s": 15.8,
                "spoken_text": 'Suppose ninety-five percent pass. <anchor id="show_grid"/>',
                "caption_text": "Suppose 95% pass.",
                "cues": {"show_grid": 3.2},
                "words": [
                    {"word": "Suppose", "start_s": 0.033333, "end_s": 0.433333},
                    {"word": "ninety-five", "start_s": 0.433333, "end_s": 1.066667},
                ],
                "caption_words": [
                    {"text": "Suppose", "start_s": 0.033333, "end_s": 0.433333},
                    {"text": "95%", "start_s": 0.433333, "end_s": 1.466667},
                ],
            }
        ],
    }


def make_asset_anchors_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "asset_id": "workflow_diagram",
        "producer": "d2_diagram",
        "spec_hash": SAMPLE_SHA_A,
        "canvas_px": {
            "width": 1440,
            "height": 760,
            "dpr": 3,
            "physical_width": 4320,
            "physical_height": 2280,
        },
        "anchors": {
            "phase_1": {"x": 0.024, "y": 0.045, "w": 0.295, "h": 0.720},
            "decision_kappa": {"x": 0.560, "y": 0.410, "w": 0.140, "h": 0.160},
        },
        "routes": {
            "loop_back_fail": [
                [0.630, 0.570],
                [0.630, 0.910],
                [0.172, 0.910],
                [0.172, 0.765],
            ]
        },
        "qa_checks": {
            "overflow_x_px": 0,
            "overflow_y_px": 0,
            "missing_expected_anchors": [],
            "missing_expected_routes": [],
        },
    }


def make_actual_beat_offsets_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "scene_id": "scene_03_skewed_trap_kappa",
        "fps": 30,
        "planned_total_s": 88.5,
        "actual_total_s": 88.5,
        "has_overrun": False,
        "total_overrun_s": 0.0,
        "max_overrun_s": 0.0,
        "beats": [
            {
                "beat_id": "s03_b01",
                "planned_start_s": 0.0,
                "planned_end_s": 14.5,
                "actual_start_s": 0.0,
                "actual_end_s": 14.5,
                "overrun_s": 0.0,
                "cue_misses": [
                    {
                        "cue_id": "show_grid",
                        "planned_s": 3.2,
                        "actual_s": 3.233333,
                        "late_s": 0.033333,
                    }
                ],
            }
        ],
    }


def make_render_meta_dict() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "scene_id": "scene_03_skewed_trap_kappa",
        "quality": "final_1080p30",
        "artifact_path": "04_scenes/scene_03_skewed_trap_kappa/final_1080p30.mp4",
        "code_hash": SAMPLE_SHA_A,
        "render_input_hash": SAMPLE_SHA_B,
        "mp4_sha256": SAMPLE_SHA_C,
        "color_graded": True,
        "saturation": 1.30,
        "stream_spec": {
            "codec": "h264",
            "profile": "High",
            "level": 41,
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "pix_fmt": "yuv420p",
            "video_track_timescale": 30000,
            "color_space": "bt709",
            "has_audio": False,
            "duration_s": 88.5,
            "frame_count": 2655,
        },
        "geometry_passed": True,
        "geometry_error_count": 0,
        "has_timing_overrun": False,
        "max_overrun_s": 0.0,
        "contact_sheet_paths": ["04_scenes/scene_03_skewed_trap_kappa/qa_contact_sheet.png"],
        "render_wall_s": 42.3,
    }


ALL_MODEL_CASES = [
    ("project", schemas.ProjectManifest, make_project_manifest_dict),
    ("book_memory", schemas.BookMemory, make_book_memory_dict),
    ("prep_report", schemas.PrepReport, make_prep_report_dict),
    ("chapter_knowledge", schemas.ChapterKnowledge, make_chapter_knowledge_dict),
    ("storyboard", schemas.DirectorStoryboard, make_storyboard_dict),
    ("audio_manifest", schemas.SceneAudioManifest, make_audio_manifest_dict),
    ("anchors", schemas.AssetAnchorsManifest, make_asset_anchors_dict),
    ("actual_beat_offsets", schemas.ActualBeatOffsets, make_actual_beat_offsets_dict),
    ("render_meta", schemas.RenderMeta, make_render_meta_dict),
]


# ---------------------------------------------------------------------------
# 1. Palette & Locked Constants Tests
# ---------------------------------------------------------------------------


def test_canonical_theme_palette_locked_tokens() -> None:
    chalk = schemas.canonical_theme_palette("warm_chalkboard")
    expected_subset = {
        "CANVAS_BG": "#19231F",
        "DARK_INK": "#010101",
        "CARD_BG": "#202D28",
        "CARD_BG_ELEVATED": "#25342E",
        "CARD_BORDER": "#465C52",
        "BLUE": "#93D2EC",
        "YELLOW": "#F2CF6D",
        "TEAL": "#7AD8C5",
        "GREEN": "#8DD4A0",
        "RED": "#FAA99B",
        "ORANGE": "#F5B878",
        "PURPLE": "#CBB3EB",
        "WHITE": "#FFFFFF",
        "GREY_B": "#BCC2B7",
        "GREY_D": "#465C52",
    }
    for key, val in expected_subset.items():
        assert chalk[key] == val, f"warm_chalkboard[{key}]={chalk.get(key)!r} != {val!r}"
    assert "GREY_LIGHT" not in chalk
    assert "GREY_DIM" not in chalk
    assert schemas.canonical_theme_palette("engineering_vellum")["CANVAS_BG"] == "#F3EFE6"
    assert schemas.canonical_theme_palette("editorial_broadsheet")["CANVAS_BG"] == "#F6F3EC"
    assert set(schemas.STYLE_CUE_TO_GEMINI_STYLE) == {"exposition", "puzzle", "wonder", "recap"}


# ---------------------------------------------------------------------------
# 2. All 9 Models: Round-Trip Serialization, extra="forbid", Assignment Checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "model_cls", "factory"),
    ALL_MODEL_CASES,
    ids=[case[0] for case in ALL_MODEL_CASES],
)
def test_model_round_trip_and_extra_forbid(
    kind: str,
    model_cls: type[schemas.StrictModel],
    factory: Any,
) -> None:
    assert schemas.SCHEMA_REGISTRY[kind] is model_cls

    payload = factory()
    instance = model_cls.model_validate(payload)
    json_blob = instance.model_dump_json()
    reloaded = model_cls.model_validate_json(json_blob)
    assert reloaded == instance

    bad_payload = dict(payload)
    bad_payload["unexpected_extra_key"] = "boom"
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        model_cls.model_validate(bad_payload)


def test_nested_models_forbid_extra_fields() -> None:
    # PacingSummary
    with pytest.raises(ValidationError):
        schemas.PacingSummary(
            spoken_words=100,
            active_speech_s=30.0,
            silence_s=4.0,
            silence_ratio=0.118,
            overall_wpm=176.5,
            active_wpm=200.0,
            bogus_field=1,  # type: ignore[call-arg]
        )

    # CaptionWordTiming (reconciled `text` field, not `word`)
    cwt = schemas.CaptionWordTiming(text="95%", start_s=0.1, end_s=0.5)
    assert cwt.text == "95%"
    with pytest.raises(ValidationError):
        schemas.CaptionWordTiming.model_validate({"word": "95%", "start_s": 0.1, "end_s": 0.5})

    # StreamSpec (reconciled `level: int`)
    rm = make_render_meta_dict()
    rm["stream_spec"]["level"] = "4.1"
    with pytest.raises(ValidationError):
        schemas.RenderMeta.model_validate(rm)

    # RenderMeta quality enum (reconciled `draft_480p15` / `final_1080p30`, not `"final"`)
    rm_bad_q = make_render_meta_dict()
    rm_bad_q["quality"] = "final"
    with pytest.raises(ValidationError):
        schemas.RenderMeta.model_validate(rm_bad_q)

    # CanvasPx requires physical_width & physical_height
    anchors = make_asset_anchors_dict()
    del anchors["canvas_px"]["physical_width"]
    with pytest.raises(ValidationError):
        schemas.AssetAnchorsManifest.model_validate(anchors)

    # AssetAnchorsManifest uses spec_hash, not asset_hash
    anchors_bad = make_asset_anchors_dict()
    anchors_bad["asset_hash"] = anchors_bad.pop("spec_hash")
    with pytest.raises(ValidationError):
        schemas.AssetAnchorsManifest.model_validate(anchors_bad)

    # ActualBeatOffsets optional schema_version defaults to "1.0"
    offsets = make_actual_beat_offsets_dict()
    del offsets["schema_version"]
    parsed_offsets = schemas.ActualBeatOffsets.model_validate(offsets)
    assert parsed_offsets.schema_version == "1.0"


def test_validate_assignment_enforced() -> None:
    cfg = schemas.ProjectConfig()
    with pytest.raises(ValidationError):
        cfg.saturation_boost = 2.5
    with pytest.raises(ValidationError):
        cfg.fps = 60  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# 3. Locked Regex & Constraint Rejections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_scene_id",
    [
        "s01",
        "scene_1_hook",
        "scene_001_hook",
        "scene_01_UpperCase",
        "scene_01_bad-hyphen",
        "scene_01_",
        "01_scene_hook",
    ],
)
def test_scene_id_regex_rejects_invalid_ids(bad_scene_id: str) -> None:
    payload = make_render_meta_dict()
    payload["scene_id"] = bad_scene_id
    with pytest.raises(ValidationError):
        schemas.RenderMeta.model_validate(payload)

    proj = make_project_manifest_dict()
    entry = proj["scenes"].pop("scene_01_coin_puzzle")
    entry["scene_id"] = bad_scene_id
    proj["scenes"][bad_scene_id] = entry
    with pytest.raises(ValidationError):
        schemas.ProjectManifest.model_validate(proj)


@pytest.mark.parametrize(
    "bad_sha",
    [
        "a" * 64,
        "sha256:" + "A" * 64,
        "sha256:" + "a" * 16,
        "sha256:" + "a" * 63,
        "sha256:" + "a" * 65,
        "md5:" + "a" * 64,
        "sha256:" + "g" * 64,
    ],
)
def test_sha256_regex_rejects_invalid_digests(bad_sha: str) -> None:
    payload = make_prep_report_dict()
    payload["input_hash"] = bad_sha
    with pytest.raises(ValidationError):
        schemas.PrepReport.model_validate(payload)


def test_storyboard_hard_constraints() -> None:
    # Bottom caption zone MUST stay RESERVED_EMPTY
    sb = make_storyboard_dict()
    sb["scenes"][0]["beats"][0]["visual_track"]["layout_zones"]["bottom_caption_safe_zone"] = "TEXT"
    with pytest.raises(ValidationError):
        schemas.DirectorStoryboard.model_validate(sb)

    # Max 4 active palette keys
    sb2 = make_storyboard_dict()
    sb2["scenes"][0]["active_palette_keys"] = ["a", "b", "c", "d", "e"]
    with pytest.raises(ValidationError):
        schemas.DirectorStoryboard.model_validate(sb2)

    # Max 25 on-screen words
    sb3 = make_storyboard_dict()
    sb3["scenes"][0]["beats"][0]["visual_track"]["on_screen_text_max_words"] = 26
    with pytest.raises(ValidationError):
        schemas.DirectorStoryboard.model_validate(sb3)

    # VisualEvent trigger regex
    sb4 = make_storyboard_dict()
    sb4["scenes"][0]["beats"][0]["visual_track"]["visual_events"][0]["trigger"] = "anchor:BAD-ID"
    with pytest.raises(ValidationError):
        schemas.DirectorStoryboard.model_validate(sb4)

    # NormalizedBox bounds [0, 1]
    with pytest.raises(ValidationError):
        schemas.NormalizedBox(x=0.1, y=0.1, w=1.2, h=0.2)

    # BlockProvenance inverted bbox_norm
    with pytest.raises(ValidationError):
        schemas.BlockProvenance(bbox_norm=(0.8, 0.2, 0.3, 0.6))


# ---------------------------------------------------------------------------
# 4. Kahn's Algorithm DAG Acyclicity Validator
# ---------------------------------------------------------------------------


def _node(node_id: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "label": node_id,
        "node_type": "concept",
        "complexity": 2,
        "visualizability": 4,
    }


def test_concept_dag_accepts_diamond_and_topological_order() -> None:
    dag = schemas.ConceptDAG.model_validate(
        {
            "nodes": [_node("c_a"), _node("c_b"), _node("c_c"), _node("c_d")],
            "edges": [
                {"source": "c_a", "target": "c_b", "relation": "depends_on"},
                {"source": "c_a", "target": "c_c", "relation": "motivates"},
                {"source": "c_b", "target": "c_d", "relation": "proves"},
                {"source": "c_c", "target": "c_d", "relation": "illustrates"},
            ],
        }
    )
    order = dag.topological_order()
    assert order == ["c_a", "c_b", "c_c", "c_d"]


def test_concept_dag_rejects_cycles_self_loops_and_dangling_edges() -> None:
    # 2-node cycle
    with pytest.raises(ValidationError, match="cycle"):
        schemas.ConceptDAG.model_validate(
            {
                "nodes": [_node("c_a"), _node("c_b")],
                "edges": [
                    {"source": "c_a", "target": "c_b", "relation": "depends_on"},
                    {"source": "c_b", "target": "c_a", "relation": "depends_on"},
                ],
            }
        )

    # 3-node cycle in disconnected subgraph
    with pytest.raises(ValidationError, match="cycle"):
        schemas.ConceptDAG.model_validate(
            {
                "nodes": [_node("c_root"), _node("c_x"), _node("c_y"), _node("c_z")],
                "edges": [
                    {"source": "c_x", "target": "c_y", "relation": "motivates"},
                    {"source": "c_y", "target": "c_z", "relation": "motivates"},
                    {"source": "c_z", "target": "c_x", "relation": "motivates"},
                ],
            }
        )

    # Self-loop
    with pytest.raises(ValidationError, match="self-loop"):
        schemas.ConceptDAG.model_validate(
            {
                "nodes": [_node("c_a")],
                "edges": [{"source": "c_a", "target": "c_a", "relation": "depends_on"}],
            }
        )

    # Dangling edge target
    with pytest.raises(ValidationError, match="unknown target node"):
        schemas.ConceptDAG.model_validate(
            {
                "nodes": [_node("c_a")],
                "edges": [{"source": "c_a", "target": "c_missing", "relation": "depends_on"}],
            }
        )

    # Duplicate node IDs
    with pytest.raises(ValidationError, match="Duplicate concept node id"):
        schemas.ConceptDAG.model_validate({"nodes": [_node("c_a"), _node("c_a")], "edges": []})


# ---------------------------------------------------------------------------
# 5. Deterministic SHA-256 Hashing & Atomic Persistence
# ---------------------------------------------------------------------------


def test_canonical_sha256_determinism_and_short_hash() -> None:
    obj1 = {"b": 2, "a": {"y": "κ", "x": [1, 2, 3]}}
    obj2 = {"a": {"x": [1, 2, 3], "y": "κ"}, "b": 2}
    h1 = schemas.canonical_sha256(obj1)
    h2 = schemas.canonical_sha256(obj2)
    assert h1 == h2
    assert h1.startswith("sha256:")
    assert len(h1) == 71

    sh = schemas.short_hash(h1)
    assert len(sh) == 16
    assert sh == h1[7:23]

    with pytest.raises(ValueError, match="Expected canonical sha256"):
        schemas.short_hash("not-a-sha256")

    # Works directly on StrictModel instances too
    cfg = schemas.ProjectConfig()
    assert schemas.canonical_sha256(cfg) == schemas.canonical_sha256(cfg.model_dump(mode="json"))


def test_file_sha256_multichunk(tmp_path: Path) -> None:
    blob = b"chapter-to-lecture-test-payload-" * 5000  # > 150 KiB (multi-chunk)
    target = tmp_path / "payload.bin"
    target.write_bytes(blob)

    expected = "sha256:" + hashlib.sha256(blob).hexdigest()
    assert schemas.file_sha256(target) == expected


def test_compute_tts_chunk_hash_contract() -> None:
    h1 = schemas.compute_tts_chunk_hash(
        model="gemini-3.8-flash-tts",
        voice_id="Charon",
        language="en-US",
        style=schemas.STYLE_CUE_TO_GEMINI_STYLE["exposition"],
        tts_text_clean="Suppose ninety-five percent of traces pass.",
    )
    manual = schemas.canonical_sha256(
        {
            "schema": "tts_chunk_v1",
            "model": "gemini-3.8-flash-tts",
            "voice_id": "Charon",
            "language": "en-US",
            "style": (
                "warm, brisk, conversational college lecturer explaining clearly at a whiteboard, "
                "natural lively cadence"
            ),
            "tts_text_clean": "Suppose ninety-five percent of traces pass.",
        }
    )
    assert h1 == manual
    assert len(schemas.short_hash(h1)) == 16

    # Changing style or prose changes hash
    h_diff_style = schemas.compute_tts_chunk_hash(
        model="gemini-3.8-flash-tts",
        voice_id="Charon",
        language="en-US",
        style=schemas.STYLE_CUE_TO_GEMINI_STYLE["puzzle"],
        tts_text_clean="Suppose ninety-five percent of traces pass.",
    )
    assert h_diff_style != h1


def test_atomic_persistence_and_crash_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chapter_dir = tmp_path / "lectures" / "open_stats_primer" / "ch02_agreement"
    manifest = schemas.ProjectManifest.model_validate(make_project_manifest_dict())

    fsync_calls: list[int] = []
    real_fsync = os.fsync

    def spy_fsync(fd: int) -> None:
        fsync_calls.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy_fsync)

    saved_path = schemas.save_project_manifest(manifest, chapter_dir / "project.json")
    assert saved_path == chapter_dir / "project.json"
    assert len(fsync_calls) == 1
    assert list(chapter_dir.glob("*.tmp.*")) == []

    # Load by file path and by directory path
    assert schemas.load_project_manifest(saved_path) == manifest
    assert schemas.load_project_manifest(chapter_dir) == manifest

    # Simulate crash during os.replace: existing project.json must remain intact with no temp files
    original_bytes = saved_path.read_bytes()

    def boom_replace(src: Any, dst: Any) -> None:
        raise OSError("Simulated disk replace failure")

    monkeypatch.setattr(os, "replace", boom_replace)

    updated = manifest.model_copy(update={"chapter_title": "Corrupted Update"})
    with pytest.raises(OSError, match="Simulated disk replace failure"):
        schemas.save_project_manifest(updated, saved_path)

    assert saved_path.read_bytes() == original_bytes
    assert list(chapter_dir.glob("*.tmp.*")) == []

    # Book memory helper round-trip
    monkeypatch.undo()
    book_mem = schemas.BookMemory.model_validate(make_book_memory_dict())
    mem_path = schemas.save_book_memory(book_mem, tmp_path / "book_memory.json")
    assert schemas.load_book_memory(mem_path) == book_mem


# ---------------------------------------------------------------------------
# 6. TeX-Free Math Dry-Run (`tex2typst` + `typst.compile()`)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "latex_expr",
    [
        r"\kappa = \frac{P_o - P_e}{1 - P_e}",
        r"\alpha = 1 - \frac{D_o}{D_e}",
        r"\kappa_w = 1 - \frac{\sum_{i,j} w_{ij} O_{ij}}{\sum_{i,j} w_{ij} E_{ij}}",
        r"P_e = 0.85 \times 0.80 + 0.15 \times 0.20 = 0.71",
        r"\begin{bmatrix} 75 & 10 \\ 5 & 10 \end{bmatrix}",
        r"{{ \kappa : k }} = \frac{ {{ P_o - P_e : num }} }{ {{ 1 - P_e : den }} }",
        r"\kappa = \frac{{{ P_o - P_e : num }}}{{{ 1 - P_e : den }}}",
    ],
)
def test_verify_math_expr_positive_without_tex_live(
    latex_expr: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Strip PATH completely so no external `latex` binary could ever be invoked
    monkeypatch.setenv("PATH", "")
    ok, typst_out = schemas.verify_math_expr(latex_expr)
    assert ok is True, f"Expected valid math for {latex_expr!r}, got error: {typst_out}"
    assert isinstance(typst_out, str) and len(typst_out) > 0


@pytest.mark.parametrize(
    "bad_expr",
    [
        "",
        "   ",
        r"\frac{1}{",
        r"\frac{1}{2}}",
        r"\begin{bmatrix} 1 & 2",
        r"\nonexistentcommand{x}",
        r"$$$",
    ],
)
def test_verify_math_expr_rejects_malformed_syntax(
    bad_expr: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    ok, err_msg = schemas.verify_math_expr(bad_expr)
    assert ok is False
    assert isinstance(err_msg, str) and len(err_msg) > 0


# ---------------------------------------------------------------------------
# 7. CLI `schemas.py validate <kind> <path> [--json]` Subprocess Checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "_model_cls", "factory"),
    ALL_MODEL_CASES,
    ids=[case[0] for case in ALL_MODEL_CASES],
)
def test_cli_validate_all_nine_kinds_success(
    kind: str,
    _model_cls: type[schemas.StrictModel],
    factory: Any,
    tmp_path: Path,
) -> None:
    artifact = tmp_path / f"{kind}.json"
    artifact.write_text(json.dumps(factory(), indent=2), encoding="utf-8")

    # Run with PATH stripped to confirm TeX-free execution in subprocess too
    env = dict(os.environ)
    env["PATH"] = ""

    proc = subprocess.run(
        [sys.executable, str(SCHEMAS_PY), "validate", kind, str(artifact), "--json"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"CLI failed for {kind}: stdout={proc.stdout} stderr={proc.stderr}"
    report = json.loads(proc.stdout)
    assert report["valid"] is True
    assert report["kind"] == kind
    assert report["errors"] == []
    if kind == "chapter_knowledge":
        assert report["equations_checked"] == 1


def test_cli_validate_human_output_and_failure_modes(tmp_path: Path) -> None:
    # Human-readable success
    proj_file = tmp_path / "project.json"
    proj_file.write_text(json.dumps(make_project_manifest_dict()), encoding="utf-8")
    ok_proc = subprocess.run(
        [sys.executable, str(SCHEMAS_PY), "validate", "project", str(proj_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_proc.returncode == 0
    assert "OK: project valid" in ok_proc.stdout

    # Extra key failure -> exit 1
    bad_proj = make_project_manifest_dict()
    bad_proj["typo_field"] = 123
    bad_proj_file = tmp_path / "bad_project.json"
    bad_proj_file.write_text(json.dumps(bad_proj), encoding="utf-8")
    fail_proc = subprocess.run(
        [sys.executable, str(SCHEMAS_PY), "validate", "project", str(bad_proj_file), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert fail_proc.returncode == 1
    fail_report = json.loads(fail_proc.stdout)
    assert fail_report["valid"] is False
    assert any("typo_field" in err for err in fail_report["errors"])

    # ChapterKnowledge broken equation -> exit 1
    bad_math_ck = make_chapter_knowledge_dict()
    bad_math_ck["sections"][0]["blocks"][0]["equations"][0]["latex"] = r"\frac{P_o}{"
    bad_math_file = tmp_path / "bad_math_ck.json"
    bad_math_file.write_text(json.dumps(bad_math_ck), encoding="utf-8")
    math_proc = subprocess.run(
        [
            sys.executable,
            str(SCHEMAS_PY),
            "validate",
            "chapter_knowledge",
            str(bad_math_file),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert math_proc.returncode == 1
    math_report = json.loads(math_proc.stdout)
    assert math_report["valid"] is False
    assert any("math dry-run" in err for err in math_report["errors"])

    # ChapterKnowledge dangling figure_ref -> exit 1
    bad_ref_ck = make_chapter_knowledge_dict()
    bad_ref_ck["sections"][0]["blocks"][0]["figure_refs"] = ["fig_does_not_exist"]
    bad_ref_file = tmp_path / "bad_ref_ck.json"
    bad_ref_file.write_text(json.dumps(bad_ref_ck), encoding="utf-8")
    ref_proc = subprocess.run(
        [
            sys.executable,
            str(SCHEMAS_PY),
            "validate",
            "chapter_knowledge",
            str(bad_ref_file),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ref_proc.returncode == 1
    ref_report = json.loads(ref_proc.stdout)
    assert any("fig_does_not_exist" in err for err in ref_report["errors"])

    # ChapterKnowledge DAG cycle -> exit 1
    cycle_ck = make_chapter_knowledge_dict()
    cycle_ck["concept_dag"]["edges"].append(
        {"source": "c_cohens_kappa", "target": "c_raw_agreement", "relation": "depends_on"}
    )
    cycle_file = tmp_path / "cycle_ck.json"
    cycle_file.write_text(json.dumps(cycle_ck), encoding="utf-8")
    cycle_proc = subprocess.run(
        [
            sys.executable,
            str(SCHEMAS_PY),
            "validate",
            "chapter_knowledge",
            str(cycle_file),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cycle_proc.returncode == 1
    cycle_report = json.loads(cycle_proc.stdout)
    assert any("cycle" in err.lower() for err in cycle_report["errors"])

    # Missing file -> exit 2
    missing_proc = subprocess.run(
        [
            sys.executable,
            str(SCHEMAS_PY),
            "validate",
            "project",
            str(tmp_path / "missing.json"),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_proc.returncode == 2

    # Malformed JSON -> exit 2
    malformed_file = tmp_path / "broken.json"
    malformed_file.write_text("{not valid json", encoding="utf-8")
    malformed_proc = subprocess.run(
        [
            sys.executable,
            str(SCHEMAS_PY),
            "validate",
            "project",
            str(malformed_file),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert malformed_proc.returncode == 2

    # Unknown kind -> argparse exit 2
    unknown_proc = subprocess.run(
        [sys.executable, str(SCHEMAS_PY), "validate", "unknown_kind", str(proj_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert unknown_proc.returncode == 2


# ---------------------------------------------------------------------------
# 8. V2/V3 Schema Contracts (Styles, act0_stage_setting, OmittedTopic, Defaults)
# ---------------------------------------------------------------------------


def test_v2_style_cues_ban_tempo_dragging_adjectives() -> None:
    expected = {
        "exposition": (
            "warm, brisk, conversational college lecturer explaining clearly at a whiteboard, "
            "natural lively cadence"
        ),
        "puzzle": (
            "engaged, curious, upbeat peer posing an intriguing puzzle, crisp conversational pace"
        ),
        "wonder": "warm, bright realization, expressive and clear without dragging",
        "recap": "crisp, energetic, confident synthesis with warm forward momentum",
    }
    assert schemas.STYLE_CUE_TO_GEMINI_STYLE == expected

    banned = ("calm", "slightly slower", "steady", "unhurried", "measured")
    for cue, prompt in schemas.STYLE_CUE_TO_GEMINI_STYLE.items():
        low = prompt.lower()
        for word in banned:
            assert word not in low, f"Banned tempo-dragging phrase {word!r} in cue {cue!r}"


def test_act0_stage_setting_in_act_order_and_storyboard() -> None:
    assert schemas.ACT_ORDER[0] == "act0_stage_setting"
    assert len(schemas.ACT_ORDER) == 8
    assert schemas.OPENING_ACTS == frozenset({"act0_stage_setting", "act1_hook"})

    sb = make_storyboard_dict()
    sb["scenes"][0]["act"] = "act0_stage_setting"
    parsed = schemas.DirectorStoryboard.model_validate(sb)
    assert parsed.scenes[0].act == "act0_stage_setting"

    bad_sb = make_storyboard_dict()
    bad_sb["scenes"][0]["act"] = "act9_nonexistent"
    with pytest.raises(ValidationError):
        schemas.DirectorStoryboard.model_validate(bad_sb)


def test_omitted_topic_validation_and_round_trip() -> None:
    # Omitting omitted_topics defaults cleanly to []
    sb_no_omit = make_storyboard_dict()
    sb_no_omit.pop("omitted_topics", None)
    parsed_empty = schemas.DirectorStoryboard.model_validate(sb_no_omit)
    assert parsed_empty.omitted_topics == []

    # Round-trip with populated silent omitted_topics
    item_payload = {
        "topic": "Python collections.Counter boilerplate for cohens_kappa",
        "source_blocks": ["blk_001"],
        "source_pages": [63, 64],
        "reason": "routine_code_or_drill",
    }
    sb = make_storyboard_dict()
    sb["omitted_topics"] = [item_payload]
    parsed = schemas.DirectorStoryboard.model_validate(sb)
    assert len(parsed.omitted_topics) == 1
    assert parsed.omitted_topics[0].reason == "routine_code_or_drill"
    re_parsed = schemas.DirectorStoryboard.model_validate_json(parsed.model_dump_json())
    assert re_parsed == parsed

    # Reject empty source_pages
    with pytest.raises(ValidationError):
        schemas.OmittedTopic.model_validate({**item_payload, "source_pages": []})

    # Reject non-positive page number
    with pytest.raises(ValidationError):
        schemas.OmittedTopic.model_validate({**item_payload, "source_pages": [0]})

    # Reject invalid reason literal
    with pytest.raises(ValidationError):
        schemas.OmittedTopic.model_validate({**item_payload, "reason": "unknown_reason"})

    # Reject extra key under StrictModel
    with pytest.raises(ValidationError):
        schemas.OmittedTopic.model_validate({**item_payload, "unexpected_key": True})

    # Verify deleted v2 deferral classes and legacy keys fail fast under StrictModel
    assert not hasattr(schemas, "Deferred" + "BookItem")
    assert not hasattr(schemas, "Deferred" + "Reason")

    def _legacy_tok(*parts: str) -> str:
        return "_".join(parts)

    legacy_sb_key = _legacy_tok("deferred", "to", "book")
    legacy_signpost_key = _legacy_tok("spoken", "signpost", "scene", "id")
    legacy_sheet_key = _legacy_tok("in", "study", "sheet")
    legacy_reason = _legacy_tok("offloaded", "to", "study", "sheet")

    sb_legacy = make_storyboard_dict()
    sb_legacy[legacy_sb_key] = [item_payload]
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        schemas.DirectorStoryboard.model_validate(sb_legacy)

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        schemas.OmittedTopic.model_validate(
            {**item_payload, legacy_signpost_key: "scene_01_coin_puzzle"}
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        schemas.OmittedTopic.model_validate({**item_payload, legacy_sheet_key: True})

    with pytest.raises(ValidationError):
        schemas.OmittedTopic.model_validate({**item_payload, "reason": legacy_reason})


def test_pacing_and_learner_profile_v3_defaults() -> None:
    pacing = schemas.PacingProfile()
    assert pacing.target_overall_wpm_range == (165, 185)
    assert pacing.target_active_wpm_range == (175, 205)
    assert pacing.target_silence_ratio_range == (0.08, 0.14)

    learner = schemas.LearnerProfile()
    assert learner.preferred_runtime_band_min == (18, 26)


def test_validate_artifact_and_cli_binary_invalid_utf8_exit_2_cleanly(tmp_path: Path) -> None:
    binary_file = tmp_path / "corrupt_binary.json"
    binary_file.write_bytes(b"\xff\xfe\x00\x80invalid-utf8")

    rc, report = schemas.validate_artifact("project", binary_file)
    assert rc == 2
    assert report["valid"] is False
    assert any("Failed to read/parse JSON" in err for err in report["errors"])

    proc = subprocess.run(
        [
            sys.executable,
            str(SCHEMAS_PY),
            "validate",
            "project",
            str(binary_file),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    cli_report = json.loads(proc.stdout)
    assert cli_report["valid"] is False
    assert any("Failed to read/parse JSON" in err for err in cli_report["errors"])
