"""V5 Milestone 2C tests for phase-locked vertical lyria-4 stems & pure-NumPy FFT sync."""

from __future__ import annotations

import ast
import base64
import io
import json
import subprocess
import sys
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import music_bed
import schemas

SR = music_bed.MUSIC_SAMPLE_RATE


# ---------------------------------------------------------------------------
# Synthetic 48 kHz Musical Stem Generators (Pure NumPy + stdlib wave)
# ---------------------------------------------------------------------------


def _encode_pcm16_wav(stereo_f32: np.ndarray, *, sr: int = SR) -> bytes:
    clipped = np.clip(stereo_f32, -1.0, 1.0)
    i16 = np.rint(clipped * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(i16.tobytes())
    return buf.getvalue()


def _encode_pcm24_wav(stereo_f32: np.ndarray, *, sr: int = SR) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(3)
        wf.setframerate(sr)
        wf.writeframes(music_bed._encode_float32_to_pcm24_bytes(stereo_f32))
    return buf.getvalue()


def _shift_stereo(stereo: np.ndarray, lag_samples: int) -> np.ndarray:
    """Shift stereo audio so positive ``lag_samples`` delays it (starts late)."""
    n = stereo.shape[0]
    out = np.zeros_like(stereo)
    if lag_samples > 0:
        if lag_samples < n:
            out[lag_samples:] = stereo[: n - lag_samples]
    elif lag_samples < 0:
        lead = -lag_samples
        if lead < n:
            out[: n - lead] = stereo[lead:]
    else:
        out[:] = stereo
    return out


def synthesize_80bpm_vertical_kit(
    duration_s: float = 10.0,
) -> dict[str, np.ndarray]:
    """Synthesize a realistic 4-stem 80 BPM D-minor vertical arrangement in pure NumPy.

    Every stem shares identical felt-piano rhythmic note attacks (750 ms quarter-note
    grid @ 80 BPM with D minor arpeggio tones), while removing/swapping secondary stems
    (warm cello, subtle marimba pulse, low pizzicato bass).
    """
    n = round(duration_s * SR)
    t = np.arange(n, dtype=np.float64) / float(SR)
    beat_s = 60.0 / 80.0  # 0.75s exact per beat @ 80 BPM

    # 1. Shared felt piano: crisp percussive attack + exponential decay on 8th-note arpeggio
    d_minor_freqs = [293.66, 349.23, 440.00, 587.33, 523.25, 440.00, 349.23, 329.63]
    piano_l = np.zeros(n, dtype=np.float64)
    piano_r = np.zeros(n, dtype=np.float64)
    step_s = beat_s * 0.5  # 375 ms 8th notes
    n_notes = int(duration_s / step_s)
    for idx in range(n_notes):
        onset_s = 0.20 + idx * step_s
        i0 = round(onset_s * SR)
        note_len = min(round(0.36 * SR), n - i0)
        if note_len <= 0:
            break
        nt = np.arange(note_len, dtype=np.float64) / float(SR)
        # Sharp 4 ms attack, 140 ms warm felt decay; accented on downbeats
        accent = 1.0 if (idx % 4 == 0) else (0.75 if (idx % 2 == 0) else 0.55)
        env = accent * np.minimum(1.0, nt / 0.004) * np.exp(-nt / 0.14)
        f0 = d_minor_freqs[idx % len(d_minor_freqs)]
        tone = (
            0.70 * np.sin(2.0 * np.pi * f0 * nt)
            + 0.22 * np.sin(2.0 * np.pi * (2.0 * f0) * nt)
            + 0.08 * np.sin(2.0 * np.pi * (3.0 * f0) * nt)
        )
        piano_l[i0 : i0 + note_len] += 0.28 * env * tone
        piano_r[i0 : i0 + note_len] += 0.26 * env * tone

    # 2. Warm cello: sustained low D2/A2 swell (slow modulation, does not obscure attacks)
    cello_env = 0.08 * (0.6 + 0.4 * np.sin(2.0 * np.pi * t / (4.0 * beat_s)))
    cello = cello_env * (
        0.75 * np.sin(2.0 * np.pi * 73.42 * t) + 0.25 * np.sin(2.0 * np.pi * 146.83 * t)
    )

    # 3. Subtle marimba pulse: woody short pluck on beats 1 & 3 (removed in derivation)
    marimba = np.zeros(n, dtype=np.float64)
    for idx in range(0, n_notes, 2):
        onset_s = 0.20 + idx * step_s
        i0 = round(onset_s * SR)
        mlen = min(round(0.12 * SR), n - i0)
        if mlen <= 0:
            break
        nt = np.arange(mlen, dtype=np.float64) / float(SR)
        env = np.minimum(1.0, nt / 0.003) * np.exp(-nt / 0.045)
        marimba[i0 : i0 + mlen] += 0.07 * env * np.sin(2.0 * np.pi * 880.0 * nt)

    # 4. Subtle low pizzicato bass: replaces marimba in stem_tension
    pizz = np.zeros(n, dtype=np.float64)
    for idx in range(0, n_notes, 2):
        onset_s = 0.20 + idx * step_s
        i0 = round(onset_s * SR)
        plen = min(round(0.18 * SR), n - i0)
        if plen <= 0:
            break
        nt = np.arange(plen, dtype=np.float64) / float(SR)
        env = np.minimum(1.0, nt / 0.005) * np.exp(-nt / 0.08)
        pizz[i0 : i0 + plen] += 0.09 * env * np.sin(2.0 * np.pi * 110.0 * nt)

    def _stereo(left: np.ndarray, right: np.ndarray) -> np.ndarray:
        return np.stack([left, right], axis=1).astype(np.float32)

    return {
        "full_arrangement": _stereo(piano_l + cello + marimba, piano_r + cello + marimba),
        "stem_derivation": _stereo(piano_l + cello, piano_r + cello),
        "stem_pause_bed": _stereo(piano_l, piano_r),
        "stem_tension": _stereo(piano_l + cello + pizz, piano_r + cello + pizz),
    }


def make_vertical_lecture_workspace(
    book_dir: Path,
    chapter_slug: str,
    *,
    music_mode_in_config: str | None = None,
) -> Path:
    """Create a multi-act, multi-beat workspace exercising all 4 vertical stems."""
    ws = book_dir / chapter_slug
    ws.mkdir(parents=True, exist_ok=True)
    now = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)

    proj = schemas.ProjectManifest(
        book_id="ai_evals_book",
        chapter_id=chapter_slug,
        chapter_title="Collaborative Evaluation",
        created_at=now,
        updated_at=now,
    )
    proj_path = ws / "project.json"
    schemas.save_project_manifest(proj, proj_path)
    if music_mode_in_config is not None:
        raw_proj = json.loads(proj_path.read_text(encoding="utf-8"))
        raw_proj["config"]["music_mode"] = music_mode_in_config
        schemas.save_json_atomic(proj_path, raw_proj)

    sb = schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "ai_evals_book",
            "chapter_id": chapter_slug,
            "lesson_id": f"{chapter_slug}_lesson",
            "title": "Collaborative Evaluation",
            "running_example": "Investor Duplex",
            "target_duration_sec": 120,
            "is_vertical_slice": True,
            "scenes": [
                {
                    "scene_id": "scene_01_cold_open",
                    "scene_index": 1,
                    "act": "act1_hook",
                    "title": "Cold Open & Pause",
                    "chapter_marker_label": "Cold Open",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 9.0,
                    "active_palette_keys": ["BLUE"],
                    "source_grounding": {"source_pages": [1]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "hooked",
                    "audio_manifest_ref": "03_audio/scene_01_cold_open_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s01_b01",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "hook",
                            "audio_track": {
                                "spoken_text": "Three reviewers disagree on the same trace.",
                                "caption_text": "Three reviewers disagree on the same trace.",
                                "estimated_speech_sec": 3.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 6,
                                "visual_events": [{"trigger": "beat_start", "action": "Show"}],
                            },
                        },
                        {
                            "beat_id": "s01_b02",
                            "tts_chunk_id": "s01_chunk_02",
                            "pedagogical_intent": "pause_question",
                            "audio_track": {
                                "spoken_text": "Pause and ponder: how much agreement is pure chance?",
                                "caption_text": "Pause and ponder: how much agreement is pure chance?",
                                "pause_and_ponder": True,
                                "visual_hold_s": 1.0,
                                "estimated_speech_sec": 2.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 6,
                                "visual_events": [{"trigger": "beat_start", "action": "Hold"}],
                            },
                        },
                        {
                            "beat_id": "s01_b03",
                            "tts_chunk_id": "s01_chunk_03",
                            "pedagogical_intent": "resolve_hook",
                            "audio_track": {
                                "spoken_text": "Let us measure chance agreement directly.",
                                "caption_text": "Let us measure chance agreement directly.",
                                "estimated_speech_sec": 3.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 6,
                                "visual_events": [{"trigger": "beat_start", "action": "Reveal"}],
                            },
                        },
                    ],
                },
                {
                    "scene_id": "scene_02_formalism",
                    "scene_index": 2,
                    "act": "act4_formalism_reveal",
                    "title": "Kappa Derivation",
                    "chapter_marker_label": "Kappa Formula",
                    "music_mood": "curiosity",  # default; act4 must still map to stem_derivation!
                    "visual_modality": "manim",
                    "estimated_duration_sec": 4.0,
                    "active_palette_keys": ["TEAL"],
                    "source_grounding": {"source_pages": [4]},
                    "canvas_entry_state": "hooked",
                    "canvas_exit_state": "derived",
                    "audio_manifest_ref": "03_audio/scene_02_formalism_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s02_b01",
                            "tts_chunk_id": "s02_chunk_01",
                            "pedagogical_intent": "formal_derivation",
                            "audio_track": {
                                "spoken_text": "Subtract chance agreement and normalize by headroom.",
                                "caption_text": "Subtract chance agreement and normalize by headroom.",
                                "estimated_speech_sec": 4.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 5,
                                "visual_events": [{"trigger": "beat_start", "action": "Derive"}],
                            },
                        }
                    ],
                },
                {
                    "scene_id": "scene_03_caveats",
                    "scene_index": 3,
                    "act": "act6_caveats_misconceptions",
                    "title": "Skew & Collusion Traps",
                    "chapter_marker_label": "Traps",
                    "music_mood": "resolution",  # act6 must map to stem_tension!
                    "visual_modality": "manim",
                    "estimated_duration_sec": 4.0,
                    "active_palette_keys": ["RED"],
                    "source_grounding": {"source_pages": [8]},
                    "canvas_entry_state": "derived",
                    "canvas_exit_state": "warned",
                    "audio_manifest_ref": "03_audio/scene_03_caveats_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s03_b01",
                            "tts_chunk_id": "s03_chunk_01",
                            "pedagogical_intent": "caveat_skew_trap",
                            "audio_track": {
                                "spoken_text": "Beware skewed base rates collapsing kappa.",
                                "caption_text": "Beware skewed base rates collapsing kappa.",
                                "estimated_speech_sec": 4.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 5,
                                "visual_events": [{"trigger": "beat_start", "action": "Alert"}],
                            },
                        }
                    ],
                },
                {
                    "scene_id": "scene_04_synthesis",
                    "scene_index": 4,
                    "act": "act7_synthesis_callback",
                    "title": "Synthesis",
                    "chapter_marker_label": "Synthesis",
                    "music_mood": "resolution",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 4.0,
                    "active_palette_keys": ["GREEN"],
                    "source_grounding": {"source_pages": [10]},
                    "canvas_entry_state": "warned",
                    "canvas_exit_state": "complete",
                    "audio_manifest_ref": "03_audio/scene_04_synthesis_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s04_b01",
                            "tts_chunk_id": "s04_chunk_01",
                            "pedagogical_intent": "synthesis",
                            "audio_track": {
                                "spoken_text": "Calibrate the rubric before scaling automation.",
                                "caption_text": "Calibrate the rubric before scaling automation.",
                                "estimated_speech_sec": 4.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 5,
                                "visual_events": [{"trigger": "beat_start", "action": "Close"}],
                            },
                        }
                    ],
                },
            ],
        }
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)
    return ws


def _ffprobe_audio_stream(wav_path: Path) -> dict[str, Any]:
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_streams",
                str(wav_path),
            ],
            text=True,
        )
    )
    return probe["streams"][0]


# ---------------------------------------------------------------------------
# 1. Zero `scipy` Import AST Rule (Spec 2 §7.2)
# ---------------------------------------------------------------------------


def test_zero_scipy_imports_in_music_bed_ast() -> None:
    src_path = SCRIPTS_DIR / "music_bed.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
    found_scipy: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "scipy" or alias.name.startswith("scipy."):
                    found_scipy.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "scipy" or mod.startswith("scipy."):
                found_scipy.append(f"from {mod} import ...")
        elif isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id == "__import__" and node.args:
                arg0 = node.args[0]
                if (
                    isinstance(arg0, ast.Constant)
                    and isinstance(arg0.value, str)
                    and (arg0.value == "scipy" or arg0.value.startswith("scipy."))
                ):
                    found_scipy.append(f"__import__({arg0.value!r})")

    assert found_scipy == [], f"music_bed.py MUST NOT import scipy; found: {found_scipy}"


# ---------------------------------------------------------------------------
# 2. Strictly 1-Stem-Per-Turn Programmatic Enforcement
# ---------------------------------------------------------------------------


def test_vertical_stem_files_and_single_stem_turn_guard() -> None:
    assert music_bed.VERTICAL_STEM_FILES == (
        "full_arrangement.wav",
        "stem_derivation.wav",
        "stem_pause_bed.wav",
        "stem_tension.wav",
    )

    # Valid single-stem edits
    assert (
        music_bed.validate_single_stem_turn_edit(
            {"felt_piano", "warm_cello", "marimba_pulse"},
            {"felt_piano", "warm_cello"},
            "remove",
        )
        == 1
    )
    assert (
        music_bed.validate_single_stem_turn_edit(
            {"felt_piano", "warm_cello"},
            {"felt_piano"},
            "remove",
        )
        == 1
    )
    assert (
        music_bed.validate_single_stem_turn_edit(
            {"felt_piano", "warm_cello", "marimba_pulse"},
            {"felt_piano", "warm_cello", "pizzicato_bass"},
            "swap",
        )
        == 1
    )

    # Multi-stem removal in a single turn MUST raise ValueError!
    with pytest.raises(ValueError, match="strictly 1 stem"):
        music_bed.validate_single_stem_turn_edit(
            {"felt_piano", "warm_cello", "marimba_pulse"},
            {"felt_piano"},
            "remove",
        )

    # No-op edit (0 stems changed) MUST raise ValueError!
    with pytest.raises(ValueError, match="strictly 1 stem"):
        music_bed.validate_single_stem_turn_edit(
            {"felt_piano", "warm_cello"},
            {"felt_piano", "warm_cello"},
            "remove",
        )

    # Multi-stem swap MUST raise ValueError!
    with pytest.raises(ValueError, match="strictly 1 stem"):
        music_bed.validate_single_stem_turn_edit(
            {"felt_piano", "warm_cello", "marimba_pulse"},
            {"felt_piano", "pizzicato_bass", "synth_pad"},
            "swap",
        )

    # Direct request builder enforces single-stem guard even for custom specs
    bad_spec = music_bed.VerticalStemSpec(
        stem_key="bad_two_stem_remove",
        filename="bad.wav",
        parent_stem="full_arrangement",
        edit_operation="remove",
        instruments=frozenset({"felt_piano"}),
        prompt="Remove both cello and marimba at once.",
    )
    with pytest.raises(ValueError, match="strictly 1 stem"):
        music_bed.build_vertical_lyria_request_kwargs(
            "bad_two_stem_remove",
            parent_interaction_id="int_master",
            stem_spec=bad_spec,
        )


# ---------------------------------------------------------------------------
# 3. Mocked Lyria-4 Vertical Chain ($0.40 Once/Book) + Book-Level Cache Reuse
# ---------------------------------------------------------------------------


def test_vertical_lyria_chain_cost_accounting_and_book_cache_reuse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    book_dir = tmp_path / "ai_evals_book"
    book_dir.mkdir(parents=True)
    # Presence of book_memory.json activates <BOOK_DIR>/music_vertical/ book-level cache
    (book_dir / "book_memory.json").write_text("{}", encoding="utf-8")

    ch01 = make_vertical_lecture_workspace(book_dir, "ch01_intro")
    ch02 = make_vertical_lecture_workspace(
        book_dir,
        "ch02_deep",
        music_mode_in_config="vertical_stems",
    )

    raw_kit = synthesize_80bpm_vertical_kit(duration_s=10.0)
    # Introduce realistic +/-120 ms and fractional-hop lags on the derived stems
    stem_wav_bytes = {
        "full_arrangement": _encode_pcm16_wav(raw_kit["full_arrangement"]),
        "stem_derivation": _encode_pcm16_wav(_shift_stereo(raw_kit["stem_derivation"], +5760)),
        "stem_pause_bed": _encode_pcm24_wav(_shift_stereo(raw_kit["stem_pause_bed"], -5760)),
        "stem_tension": _encode_pcm16_wav(_shift_stereo(raw_kit["stem_tension"], +5928)),
    }
    stem_order = list(music_bed.VERTICAL_STEM_KEYS)
    fake_ids = {
        "full_arrangement": "int_master_001",
        "stem_derivation": "int_deriv_002",
        "stem_pause_bed": "int_pause_003",
        "stem_tension": "int_tension_004",
    }
    recorded_calls: list[dict[str, Any]] = []

    class FakeVerticalInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            idx = len(recorded_calls)
            recorded_calls.append(kwargs)
            key = stem_order[idx]
            return SimpleNamespace(
                id=fake_ids[key],
                output_audio=SimpleNamespace(
                    type="audio",
                    data=base64.b64encode(stem_wav_bytes[key]).decode("ascii"),
                    mime_type="audio/wav",
                ),
                steps=[],
            )

    fake_client = SimpleNamespace(interactions=FakeVerticalInteractions())

    # Chapter 1: --music-mode vertical_stems generates 4 stems once ($0.40)
    rc1 = music_bed.main(
        ["--workspace", str(ch01), "--music-mode", "vertical_stems"],
        client=fake_client,
    )
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["music_mode"] == "vertical_stems"
    assert out1["phase_locked"] is True
    assert out1["fallback_used"] is False
    assert out1["render_strategy"] == "vertical_crossfade"
    assert out1["lyria_tracks_generated"] == 4
    assert out1["estimated_cost_usd"] == pytest.approx(0.40)

    # Verify exact 1-stem-per-turn interaction chain
    assert len(recorded_calls) == 4
    for call in recorded_calls:
        assert call["model"] == "lyria-4"
        assert call["store"] is True
        assert call["response_format"] == {"type": "audio", "mime_type": "audio/wav"}
        assert "system_instruction" not in call
        assert isinstance(call["input"], str)

    assert "previous_interaction_id" not in recorded_calls[0]
    assert "D minor" in recorded_calls[0]["input"] and "80 BPM" in recorded_calls[0]["input"]

    assert recorded_calls[1]["previous_interaction_id"] == "int_master_001"
    assert "Remove only the marimba pulse" in recorded_calls[1]["input"]

    assert recorded_calls[2]["previous_interaction_id"] == "int_deriv_002"
    assert "Remove only the warm cello" in recorded_calls[2]["input"]

    assert recorded_calls[3]["previous_interaction_id"] == "int_master_001"
    assert "Swap only the marimba pulse" in recorded_calls[3]["input"]

    # Verify book-level cache layout under <BOOK_DIR>/music_vertical/
    v_cache = book_dir / "music_vertical"
    for fname in music_bed.VERTICAL_STEM_FILES:
        assert (v_cache / fname).is_file()
    manifest_path = v_cache / "vertical_manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["master_interaction_id"] == "int_master_001"
    assert manifest["phase_locked"] is True
    assert manifest["fallback_used"] is False
    assert manifest["estimated_kit_cost_usd"] == pytest.approx(0.40)
    assert manifest["warnings"] == []

    # Verify FFT alignment metrics recorded in vertical_manifest.json (< 1 ms accuracy!)
    assert abs(manifest["stems"]["stem_derivation"]["onset_lag_ms"] - 120.0) < 1.0
    assert abs(manifest["stems"]["stem_pause_bed"]["onset_lag_ms"] - (-120.0)) < 1.0
    assert abs(manifest["stems"]["stem_tension"]["onset_lag_ms"] - 123.5) < 1.0
    for key in music_bed.VERTICAL_STEM_KEYS:
        assert manifest["stems"][key]["onset_correlation"] >= 0.70
        assert manifest["stems"][key]["phase_locked"] is True

    # Verify Ch01 project.json Pydantic config & telemetry ($0.40)
    proj1 = schemas.load_project_manifest(ch01 / "project.json")
    assert proj1.config.music_mode == "vertical_stems"
    assert proj1.telemetry.music_tracks_generated == 4
    assert proj1.telemetry.estimated_api_cost_usd == pytest.approx(0.40)

    # Verify Ch01 output WAV via real ffprobe: 21.0s = 630 frames = 1,008,000 samples exact!
    bed1 = ch01 / "03_audio" / "music_bed_48k.wav"
    assert bed1.is_file()
    stream1 = _ffprobe_audio_stream(bed1)
    assert int(stream1["sample_rate"]) == 48_000
    assert int(stream1["channels"]) == 2
    assert stream1["codec_name"] == "pcm_s24le"
    assert int(stream1["duration_ts"]) == 21 * 30 * 1600

    # Chapter 2: project.config.music_mode == "vertical_stems" (no CLI flag, no API key!)
    # Must reuse <BOOK_DIR>/music_vertical/ at $0.00 with 0 new API calls!
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    rc2 = music_bed.main(["--workspace", str(ch02)])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["music_mode"] == "vertical_stems"
    assert out2["lyria_tracks_generated"] == 0
    assert out2["estimated_cost_usd"] == 0.0
    assert out2["phase_locked"] is True
    assert len(recorded_calls) == 4  # ZERO new lyria-4 calls!
    bed2 = ch02 / "03_audio" / "music_bed_48k.wav"
    assert int(_ffprobe_audio_stream(bed2)["duration_ts"]) == 21 * 30 * 1600


def test_expired_interaction_id_falls_back_to_inline_audio_bytes(tmp_path: Path) -> None:
    cache_dir = tmp_path / "music_vertical"
    cache_dir.mkdir(parents=True)
    raw_kit = synthesize_80bpm_vertical_kit(duration_s=4.0)
    master_bytes = _encode_pcm16_wav(raw_kit["full_arrangement"])
    deriv_bytes = _encode_pcm16_wav(raw_kit["stem_derivation"])
    pause_bytes = _encode_pcm16_wav(raw_kit["stem_pause_bed"])
    tension_bytes = _encode_pcm16_wav(raw_kit["stem_tension"])

    # Cache first 3 stems, omit stem_tension.wav, mark master interaction_id > 55 days old
    (cache_dir / "full_arrangement.wav").write_bytes(master_bytes)
    (cache_dir / "stem_derivation.wav").write_bytes(deriv_bytes)
    (cache_dir / "stem_pause_bed.wav").write_bytes(pause_bytes)

    expired_ts = (datetime.now(UTC) - timedelta(days=60)).isoformat()
    (cache_dir / "vertical_manifest.json").write_text(
        json.dumps(
            {
                "stems": {
                    "full_arrangement": {
                        "interaction_id": "int_expired_master",
                        "interaction_created_at": expired_ts,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    recorded: list[dict[str, Any]] = []

    class FakeClientInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            recorded.append(kwargs)
            return SimpleNamespace(
                id="int_fresh_tension",
                output_audio=SimpleNamespace(
                    type="audio",
                    data=base64.b64encode(tension_bytes).decode("ascii"),
                    mime_type="audio/wav",
                ),
            )

    _paths, generated, _meta = music_bed.ensure_cached_vertical_lyria_stems(
        cache_dir,
        client=SimpleNamespace(interactions=FakeClientInteractions()),
    )
    assert generated == 1
    assert len(recorded) == 1
    call = recorded[0]
    assert "previous_interaction_id" not in call
    assert isinstance(call["input"], list) and len(call["input"]) == 2
    assert call["input"][0]["type"] == "text"
    assert call["input"][1]["type"] == "audio"
    assert call["input"][1]["mime_type"] == "audio/wav"
    assert base64.b64decode(call["input"][1]["data"]) == master_bytes


# ---------------------------------------------------------------------------
# 4. Real Synthetic 48 kHz Pure-NumPy FFT Alignment (< 1 ms) & Vertical Crossfades
# ---------------------------------------------------------------------------


def test_pure_numpy_fft_aligns_plus_minus_120ms_and_residual_lag_is_sub_ms(
    tmp_path: Path,
) -> None:
    kit = synthesize_80bpm_vertical_kit(duration_s=10.0)
    master_path = tmp_path / "full_arrangement.wav"
    deriv_path = tmp_path / "stem_derivation.wav"
    pause_path = tmp_path / "stem_pause_bed.wav"
    tension_path = tmp_path / "stem_tension.wav"

    master_path.write_bytes(_encode_pcm16_wav(kit["full_arrangement"]))
    # +120 ms (+5760 samples), -120 ms (-5760 samples, 24-bit PCM!), +123.5 ms (+5928 samples)
    deriv_path.write_bytes(_encode_pcm16_wav(_shift_stereo(kit["stem_derivation"], +5760)))
    pause_path.write_bytes(_encode_pcm24_wav(_shift_stereo(kit["stem_pause_bed"], -5760)))
    tension_path.write_bytes(_encode_pcm16_wav(_shift_stereo(kit["stem_tension"], +5928)))

    res = music_bed.verify_and_align_vertical_stems(
        master_path,
        {
            "stem_derivation": deriv_path,
            "stem_pause_bed": pause_path,
            "stem_tension": tension_path,
        },
        aligned_dir=tmp_path / "aligned",
    )

    assert res["phase_locked"] is True
    assert res["fallback_used"] is False
    assert res["render_strategy"] == "vertical_crossfade"
    assert res["warnings"] == []

    # Verify < 1 ms alignment accuracy (and < 48 samples error!) across all 3 lags
    assert abs(res["stems"]["stem_derivation"]["onset_lag_ms"] - 120.0) < 1.0
    assert abs(res["stems"]["stem_derivation"]["onset_lag_samples"] - 5760) < 48
    assert res["stems"]["stem_derivation"]["onset_correlation"] >= 0.70

    assert abs(res["stems"]["stem_pause_bed"]["onset_lag_ms"] - (-120.0)) < 1.0
    assert abs(res["stems"]["stem_pause_bed"]["onset_lag_samples"] - (-5760)) < 48
    assert res["stems"]["stem_pause_bed"]["onset_correlation"] >= 0.70

    assert abs(res["stems"]["stem_tension"]["onset_lag_ms"] - 123.5) < 1.0
    assert abs(res["stems"]["stem_tension"]["onset_lag_samples"] - 5928) < 48
    assert res["stems"]["stem_tension"]["onset_correlation"] >= 0.70

    # Re-verify on aligned outputs: residual lag must be < 1 ms!
    res_post = music_bed.verify_and_align_vertical_stems(
        res["aligned_paths"]["full_arrangement"],
        {
            "stem_derivation": res["aligned_paths"]["stem_derivation"],
            "stem_pause_bed": res["aligned_paths"]["stem_pause_bed"],
            "stem_tension": res["aligned_paths"]["stem_tension"],
        },
        aligned_dir=tmp_path / "aligned_check",
    )
    assert res_post["phase_locked"] is True
    for key in ("stem_derivation", "stem_pause_bed", "stem_tension"):
        assert abs(res_post["stems"][key]["onset_lag_ms"]) < 1.0
        assert res_post["stems"][key]["onset_correlation"] >= 0.70


def test_vertical_span_planning_and_equal_power_cos_sin_crossfades(tmp_path: Path) -> None:
    book_dir = tmp_path / "book_xf"
    ws = make_vertical_lecture_workspace(book_dir, "ch04_eval")
    sb = schemas.DirectorStoryboard.model_validate_json(
        (ws / "02_pedagogy" / "director_storyboard.json").read_text(encoding="utf-8")
    )

    spans = music_bed.resolve_vertical_spans(ws, sb)
    assert [(s.stem, s.frames) for s in spans] == [
        ("full_arrangement", 90),  # 3.0s cold open beat 1
        ("stem_pause_bed", 90),  # 3.0s pause_and_ponder=True beat 2
        ("full_arrangement", 90),  # 3.0s cold open beat 3
        ("stem_derivation", 120),  # 4.0s act4_formalism_reveal
        ("stem_tension", 120),  # 4.0s act6_caveats_misconceptions
        ("full_arrangement", 120),  # 4.0s act7_synthesis_callback
    ]
    assert sum(s.frames for s in spans) == 630

    # Create 4 distinct pure-tone aligned stems (6.0s < 21.0s to also verify synced looping!)
    dur_s = 6.0
    n = round(dur_s * SR)
    t = np.arange(n, dtype=np.float64) / float(SR)
    freqs = {
        "full_arrangement": 440.0,
        "stem_pause_bed": 220.0,
        "stem_derivation": 330.0,
        "stem_tension": 165.0,
    }
    amp = 0.25
    aligned_paths: dict[str, Path] = {}
    for key, f_hz in freqs.items():
        sig = (amp * np.sin(2.0 * np.pi * f_hz * t)).astype(np.float32)
        stereo = np.stack([sig, sig], axis=1)
        p = tmp_path / f"{key}.wav"
        music_bed._write_wav_pcm24(p, stereo, sample_rate=SR)
        aligned_paths[key] = p

    out_bed = ws / "03_audio" / "music_bed_48k.wav"
    total_samples, xfs = music_bed.render_vertical_music_bed(spans, aligned_paths, out_bed)

    assert total_samples == 630 * 1600
    # Every vertical crossfade must lie in [0.5, 1.5] seconds
    assert len(xfs) == len(spans) - 1
    assert all(0.5 <= d <= 1.5 for d in xfs)
    assert xfs[0] == pytest.approx(0.75)  # into pause_and_ponder
    assert xfs[1] == pytest.approx(0.75)  # out of pause_and_ponder
    assert xfs[2] == pytest.approx(1.25)  # into act4_formalism_reveal
    assert xfs[3] == pytest.approx(1.25)  # into act6_caveats_misconceptions
    assert xfs[4] == pytest.approx(1.25)  # into act7_synthesis_callback

    # Verify real ffprobe spec
    a_stream = _ffprobe_audio_stream(out_bed)
    assert int(a_stream["sample_rate"]) == 48_000
    assert int(a_stream["channels"]) == 2
    assert a_stream["codec_name"] == "pcm_s24le"
    assert int(a_stream["duration_ts"]) == 630 * 1600

    # Verify spectral dominance in each span interior & equal-power blend at midpoint
    rendered, _sr = music_bed._read_wav_pcm_float32(out_bed)
    mono = rendered[:, 0]

    def _band_mag(center_s: float, target_hz: float, win_s: float = 0.25) -> float:
        i0 = round((center_s - win_s * 0.5) * SR)
        i1 = round((center_s + win_s * 0.5) * SR)
        seg = mono[i0:i1] * np.hanning(i1 - i0)
        spec = np.abs(np.fft.rfft(seg))
        f_bins = np.fft.rfftfreq(seg.size, d=1.0 / SR)
        idx = int(np.argmin(np.abs(f_bins - target_hz)))
        return float(spec[idx])

    # Interior of pause_and_ponder (4.5s): 220 Hz dominates over 440 Hz
    assert _band_mag(4.5, 220.0) > 10.0 * _band_mag(4.5, 440.0)
    # Interior of act4_formalism_reveal (11.0s): 330 Hz dominates over 440 Hz
    assert _band_mag(11.0, 330.0) > 10.0 * _band_mag(11.0, 440.0)
    # Interior of act6_caveats_misconceptions (15.0s): 165 Hz dominates over 330 Hz
    assert _band_mag(15.0, 165.0) > 10.0 * _band_mag(15.0, 330.0)

    # Exact midpoint of boundary 0 (t=3.0s, full_arrangement 440Hz -> stem_pause_bed 220Hz):
    # cos(pi/4) == sin(pi/4) -> both tones present at near-equal amplitude!
    mid_440 = _band_mag(3.0, 440.0, win_s=0.10)
    mid_220 = _band_mag(3.0, 220.0, win_s=0.10)
    ratio = min(mid_440, mid_220) / max(mid_440, mid_220)
    assert ratio > 0.85, f"Expected equal-power midpoint blend, got ratio={ratio:.3f}"


# ---------------------------------------------------------------------------
# 5. Uncorrelated Noise Fallback (< 0.70 -> 5.0s Equal-Power acrossfade + Warning)
# ---------------------------------------------------------------------------


def test_uncorrelated_noise_triggers_acrossfade_fallback_and_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    book_dir = tmp_path / "book_noise"
    book_dir.mkdir(parents=True)
    (book_dir / "book_memory.json").write_text("{}", encoding="utf-8")
    ws = make_vertical_lecture_workspace(book_dir, "ch04_noise")

    kit = synthesize_80bpm_vertical_kit(duration_s=8.0)
    rng = np.random.default_rng(12345)
    uncorrelated_noise = (0.18 * rng.standard_normal(kit["full_arrangement"].shape)).astype(
        np.float32
    )

    stem_wav_bytes = {
        "full_arrangement": _encode_pcm16_wav(kit["full_arrangement"]),
        "stem_derivation": _encode_pcm16_wav(kit["stem_derivation"]),
        "stem_pause_bed": _encode_pcm16_wav(kit["stem_pause_bed"]),
        "stem_tension": _encode_pcm16_wav(uncorrelated_noise),
    }
    stem_order = list(music_bed.VERTICAL_STEM_KEYS)
    call_idx = 0

    class FakeNoiseInteractions:
        def create(self, **_kwargs: Any) -> SimpleNamespace:
            nonlocal call_idx
            key = stem_order[call_idx]
            call_idx += 1
            return SimpleNamespace(
                id=f"int_noise_{call_idx}",
                output_audio=SimpleNamespace(
                    type="audio",
                    data=base64.b64encode(stem_wav_bytes[key]).decode("ascii"),
                    mime_type="audio/wav",
                ),
            )

    observed_ffmpeg_cmds: list[list[str]] = []
    real_run = music_bed.subprocess.run

    def _spy_run(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        observed_ffmpeg_cmds.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(music_bed.subprocess, "run", _spy_run)

    rc = music_bed.main(
        ["--workspace", str(ws), "--mode", "vertical"],
        client=SimpleNamespace(interactions=FakeNoiseInteractions()),
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["phase_locked"] is False
    assert payload["fallback_used"] is True
    assert payload["render_strategy"] == "acrossfade_fallback"
    assert len(payload["warnings"]) >= 1

    # Verify vertical_manifest.json records onset_correlation < 0.70 and diagnostic warning
    manifest_path = book_dir / "music_vertical" / "vertical_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["phase_locked"] is False
    assert manifest["fallback_used"] is True
    assert manifest["render_strategy"] == "acrossfade_fallback"
    assert manifest["stems"]["stem_tension"]["onset_correlation"] < 0.70
    assert manifest["stems"]["stem_tension"]["phase_locked"] is False
    assert manifest["stems"]["stem_tension"]["warning"] is not None
    assert "acrossfade" in manifest["stems"]["stem_tension"]["warning"].lower()
    assert any("stem_tension" in w for w in manifest["warnings"])

    # Verify real FFmpeg acrossfade filtergraph was invoked and produced exact sample count
    assert any(
        "-filter_complex" in cmd and "acrossfade=" in cmd[cmd.index("-filter_complex") + 1]
        for cmd in observed_ffmpeg_cmds
    )
    out_bed = ws / "03_audio" / "music_bed_48k.wav"
    stream = _ffprobe_audio_stream(out_bed)
    assert int(stream["sample_rate"]) == 48_000
    assert int(stream["channels"]) == 2
    assert stream["codec_name"] == "pcm_s24le"
    assert int(stream["duration_ts"]) == 21 * 30 * 1600


# ---------------------------------------------------------------------------
# 6. Reconciled Beat Offsets, Cache Resolution & Legacy Backward Compatibility
# ---------------------------------------------------------------------------


def test_reconciled_actual_beat_offsets_drive_pause_and_ponder_frames(tmp_path: Path) -> None:
    book_dir = tmp_path / "book_offsets"
    ws = make_vertical_lecture_workspace(book_dir, "ch04_offsets")
    sb = schemas.DirectorStoryboard.model_validate_json(
        (ws / "02_pedagogy" / "director_storyboard.json").read_text(encoding="utf-8")
    )

    # Write reconciled actual_beat_offsets.json for scene_01_cold_open (total 10.0s = 300 frames)
    offs = schemas.ActualBeatOffsets(
        scene_id="scene_01_cold_open",
        fps=30,
        planned_total_s=9.0,
        actual_total_s=10.0,
        has_overrun=True,
        total_overrun_s=1.0,
        max_overrun_s=1.0,
        beats=[
            schemas.ActualBeatOffsetEntry(
                beat_id="s01_b01",
                planned_start_s=0.0,
                planned_end_s=3.0,
                actual_start_s=0.0,
                actual_end_s=2.5,
                overrun_s=0.0,
            ),
            schemas.ActualBeatOffsetEntry(
                beat_id="s01_b02",
                planned_start_s=3.0,
                planned_end_s=6.0,
                actual_start_s=2.5,
                actual_end_s=7.0,
                overrun_s=1.0,
            ),
            schemas.ActualBeatOffsetEntry(
                beat_id="s01_b03",
                planned_start_s=6.0,
                planned_end_s=9.0,
                actual_start_s=7.0,
                actual_end_s=10.0,
                overrun_s=0.0,
            ),
        ],
    )
    schemas.save_json_atomic(
        ws / "04_scenes" / "scene_01_cold_open" / "actual_beat_offsets.json",
        offs,
    )

    spans = music_bed.resolve_vertical_spans(ws, sb)
    assert spans[0] == music_bed.VerticalSpan(stem="full_arrangement", frames=75, trigger="act")
    assert spans[1] == music_bed.VerticalSpan(
        stem="stem_pause_bed", frames=135, trigger="pause_and_ponder"
    )
    assert spans[2] == music_bed.VerticalSpan(stem="full_arrangement", frames=90, trigger="act")
    assert sum(s.frames for s in spans) == 660  # 300 + 120 + 120 + 120 exact


def test_default_mode_stays_legacy_and_vertical_dry_run_makes_zero_api_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    book_dir = tmp_path / "book_dry"
    ws = make_vertical_lecture_workspace(book_dir, "ch01_dry")
    plugin_data = tmp_path / "plugin_data"
    monkeypatch.setenv("PLUGIN_DATA", str(plugin_data))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # Default mode without CLI flag or project.config.music_mode is legacy_crossfade
    assert music_bed.resolve_music_mode(ws, None) == "legacy_crossfade"

    # Without book_memory.json / visual_bible.json, falls back to app-data vertical book cache
    resolved_cache = music_bed.resolve_vertical_music_cache_dir(ws, book_id="ai_evals_book")
    assert resolved_cache == plugin_data / "music" / "vertical" / "ai_evals_book"

    # --music-mode vertical_stems --dry-run succeeds with 0 API calls and no output WAV
    rc = music_bed.main(["--workspace", str(ws), "--music-mode", "vertical_stems", "--dry-run"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is True
    assert out["music_mode"] == "vertical_stems"
    assert any(s["stem"] == "stem_pause_bed" for s in out["spans"])
    assert any(s["stem"] == "stem_derivation" for s in out["spans"])
    assert any(s["stem"] == "stem_tension" for s in out["spans"])
    assert not (ws / "03_audio" / "music_bed_48k.wav").exists()
