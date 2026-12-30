"""Opt-in live Gemini 3.8 Flash TTS + gemini-transcribe-1 smoke test (~$0.02).

Automatically skipped in default offline test runs unless BOTH:
  1. ``pytest`` is invoked with ``-m live_gemini``, AND
  2. ``GEMINI_API_KEY`` is set in the environment.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import schemas
import tts_align

pytestmark = pytest.mark.live_gemini


@pytest.fixture(autouse=True)
def _require_live_gemini_opt_in(request: pytest.FixtureRequest) -> None:
    markexpr = str(request.config.getoption("-m") or "")
    if "live_gemini" not in markexpr or "not live_gemini" in markexpr:
        pytest.skip("Opt-in live Gemini test: pass `-m live_gemini` explicitly to execute.")
    if not os.environ.get("GEMINI_API_KEY", "").strip():
        pytest.skip("GEMINI_API_KEY environment variable is unset.")


def test_live_gemini_38_flash_tts_and_transcribe_smoke(tmp_path: Path) -> None:
    """Synthesize and align 1 ~85-word Chapter 4 chunk via live Gemini 3.8 Flash TTS + Transcribe."""
    ws = tmp_path / "live_ch04_smoke"
    ws.mkdir(parents=True)

    spoken = (
        "Suppose ninety-five percent of your production traces pass every check. "
        '<short pause> <anchor id="show_grid"/> '
        "A lazy evaluator that rubber-stamps every trace as pass without reading a single word "
        "still scores ninety-five percent raw agreement. "
        "To measure whether two engineers using EvalGen or DocWrangler truly agree beyond dumb luck, "
        "we compare observed agreement against the chance baseline using Cohen's kappa. "
        "Once we subtract what biased coin flips get for free, a seemingly impressive "
        "eighty-five percent agreement drops to a surprisingly modest score."
    )
    caption = (
        "Suppose 95% of your production traces pass every check. "
        "A lazy evaluator that rubber-stamps every trace as Pass without reading a single word "
        "still scores 95% raw agreement. "
        "To measure whether two engineers using EvalGen or DocWrangler truly agree beyond dumb luck, "
        "we compare observed agreement against the chance baseline using Cohen's κ. "
        "Once we subtract what biased coin flips get for free, a seemingly impressive "
        "85% agreement drops to a surprisingly modest score."
    )

    sb = schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "evals_for_ai_engineers",
            "chapter_id": "ch04_live_smoke",
            "lesson_id": "ch04_live_smoke",
            "title": "Chapter 4 Live TTS Smoke",
            "running_example": "Trace #23",
            "target_duration_sec": 60,
            "is_vertical_slice": True,
            "custom_vocabulary": ["Cohen's kappa", "EvalGen", "DocWrangler"],
            "scenes": [
                {
                    "scene_id": "scene_01_live_smoke",
                    "scene_index": 1,
                    "act": "act4_formalism_reveal",
                    "title": "Skewed-Label Trap Smoke",
                    "chapter_marker_label": "Skewed-Label Trap Smoke",
                    "music_mood": "derivation",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 30.0,
                    "active_palette_keys": ["BLUE", "YELLOW"],
                    "source_grounding": {"source_pages": [62]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "grid",
                    "audio_manifest_ref": "03_audio/scene_01_live_smoke_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s01_b01",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "Live Gemini 3.8 TTS + Transcribe smoke",
                            "audio_track": {
                                "spoken_text": spoken,
                                "caption_text": caption,
                                "style_cue": "exposition",
                                "visual_hold_s": 1.0,
                                "pause_and_ponder": False,
                                "estimated_speech_sec": 28.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 8,
                                "visual_events": [
                                    {"trigger": "anchor:show_grid", "action": "FadeIn grid"}
                                ],
                            },
                        }
                    ],
                }
            ],
        }
    )

    voice_cfg = tts_align.bootstrap_voice(ws, voice_preset="Sadaltager", language="en-US")
    manifests = asyncio.run(
        tts_align.run_tts_pipeline(
            ws,
            sb,
            sb.scenes,
            voice_cfg,
            mode="standard",
            aligner="gemini-transcribe-1",
        )
    )

    manifest = manifests["scene_01_live_smoke"]
    assert manifest.fps == 30
    assert manifest.sample_rate == 24_000
    assert manifest.pacing_summary is not None
    assert 140.0 <= manifest.pacing_summary.active_wpm <= 255.0

    beat = manifest.beats[0]
    assert "show_grid" in beat.cues
    assert beat.speech_start_s < beat.cues["show_grid"] < beat.speech_end_s

    wav_path = ws / beat.audio_file
    assert wav_path.is_file()
    raw = wav_path.read_bytes()
    assert raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
    assert raw.count(b"RIFF") == 1


def test_live_designed_voice_adopt_synth_and_check4b_smoke(tmp_path: Path) -> None:
    """Adopt retained Whiteboard Peer Educator ($0 creation), synthesize 1 chunk, verify Check #4b."""
    import json

    book_dir = tmp_path / "live_designed_book"
    ws = book_dir / "ch04_live_designed"
    ws.mkdir(parents=True)
    schemas.save_book_memory(
        schemas.BookMemory(book_id="live_designed_book", book_title="Live Designed Smoke"),
        book_dir / "book_memory.json",
    )

    target_voice_id = os.environ.get("CTL_LIVE_ADOPT_VOICE_ID", "voice_8r0ck3rv1fyy")
    try:
        voice_cfg = tts_align.adopt_voice(ws, voice_id=target_voice_id, language="en-US")
    except tts_align.ConfigError as exc:
        pytest.skip(f"Retained stored voice {target_voice_id!r} unavailable in project: {exc}")

    assert voice_cfg.mode == "designed"
    assert voice_cfg.voice_id == target_voice_id.removeprefix("voices/")
    assert voice_cfg.resolve_style("exposition") == ""
    assert (book_dir / "voice_config.json").is_file()
    assert (ws / "03_audio" / "voice_config.json").is_file()

    spoken = (
        "Here's the puzzle hiding inside almost every production evaluation team. "
        '<short pause> <anchor id="show_puzzle"/> '
        "When ninety-five percent of your traces already pass, two reviewers can agree "
        "eighty-five percent of the time without actually sharing the same mental rubric. "
        "Once we subtract what biased coin flips get purely by chance, Cohen's kappa "
        "drops straight down to zero point four eight. That's why raw percent agreement "
        "can fool you right when your product looks healthiest."
    )
    caption = (
        "Here's the puzzle hiding inside almost every production evaluation team. "
        "When 95% of your traces already pass, two reviewers can agree "
        "85% of the time without actually sharing the same mental rubric. "
        "Once we subtract what biased coin flips get purely by chance, Cohen's κ "
        "drops straight down to 0.48. That's why raw percent agreement "
        "can fool you right when your product looks healthiest."
    )

    sb = schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "live_designed_book",
            "chapter_id": "ch04_live_designed",
            "lesson_id": "ch04_live_designed",
            "title": "Live Designed Voice Smoke",
            "running_example": "Trace #23",
            "target_duration_sec": 60,
            "is_vertical_slice": True,
            "custom_vocabulary": ["Cohen's kappa"],
            "scenes": [
                {
                    "scene_id": "scene_01_live_designed",
                    "scene_index": 1,
                    "act": "act1_hook",
                    "title": "Whiteboard Peer Smoke",
                    "chapter_marker_label": "Whiteboard Peer Smoke",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 28.0,
                    "active_palette_keys": ["BLUE", "YELLOW"],
                    "source_grounding": {"source_pages": [62]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "puzzle",
                    "audio_manifest_ref": "03_audio/scene_01_live_designed_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s01_b01",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "Live designed voice adopt + Check #4b smoke",
                            "audio_track": {
                                "spoken_text": spoken,
                                "caption_text": caption,
                                "style_cue": "exposition",
                                "visual_hold_s": 1.0,
                                "pause_and_ponder": False,
                                "estimated_speech_sec": 26.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 8,
                                "visual_events": [
                                    {"trigger": "anchor:show_puzzle", "action": "FadeIn puzzle"}
                                ],
                            },
                        }
                    ],
                }
            ],
        }
    )

    manifests = asyncio.run(
        tts_align.run_tts_pipeline(
            ws,
            sb,
            sb.scenes,
            voice_cfg,
            mode="standard",
            aligner="gemini-transcribe-1",
        )
    )
    manifest = manifests["scene_01_live_designed"]
    beat = manifest.beats[0]
    wav_path = ws / beat.audio_file
    qa_path = wav_path.with_suffix(".qa.json")
    assert wav_path.is_file() and qa_path.is_file()

    raw = wav_path.read_bytes()
    assert raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"
    assert raw.count(b"RIFF") == 1

    qa_data = json.loads(qa_path.read_text(encoding="utf-8"))
    metrics = qa_data["metrics"]
    assert qa_data["qa_passed"] is True
    assert 150.0 <= metrics["active_wpm"] <= 255.0
    assert metrics["wer"] <= 0.08
    assert metrics["tail_active_speech_s"] <= 0.60
    assert metrics["head_active_speech_s"] <= 0.60
