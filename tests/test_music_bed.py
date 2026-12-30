"""Unit & real-FFmpeg stitching tests for skills/chapter-to-lecture/scripts/music_bed.py."""

from __future__ import annotations

import array
import base64
import io
import json
import math
import subprocess
import sys
import wave
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import music_bed
import schemas


def make_48k_stereo_wav_bytes(duration_s: float, *, freq_hz: float = 220.0) -> bytes:
    """Synthesize a valid 48 kHz stereo 16-bit PCM RIFF WAV stem."""
    sr = 48_000
    nframes = round(duration_s * sr)
    samples = array.array("h")
    amp = int(32767 * 0.15)
    for i in range(nframes):
        t = i / float(sr)
        left = int(amp * math.sin(2.0 * math.pi * freq_hz * t))
        right = int(amp * math.sin(2.0 * math.pi * (freq_hz * 1.25) * t))
        samples.append(left)
        samples.append(right)
    if sys.byteorder == "big":
        samples.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def make_two_act_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ch_music"
    ws.mkdir(parents=True)
    now = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)
    proj = schemas.ProjectManifest(
        book_id="open_stats",
        chapter_id="ch04_eval",
        chapter_title="Collaborative Evaluation",
        created_at=now,
        updated_at=now,
    )
    schemas.save_project_manifest(proj, ws / "project.json")

    sb = schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "open_stats",
            "chapter_id": "ch04_eval",
            "lesson_id": "ch04_lesson",
            "title": "Collaborative Evaluation",
            "running_example": "Trace #23",
            "target_duration_sec": 120,
            "is_vertical_slice": True,
            "scenes": [
                {
                    "scene_id": "scene_01_hook",
                    "scene_index": 1,
                    "act": "act1_hook",
                    "title": "Hook",
                    "chapter_marker_label": "Hook",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 6.0,
                    "active_palette_keys": ["BLUE"],
                    "source_grounding": {"source_pages": [1]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "shown",
                    "audio_manifest_ref": "03_audio/scene_01_hook_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s01_b01",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "hook",
                            "audio_track": {
                                "spoken_text": "Hook narration text here.",
                                "caption_text": "Hook narration text here.",
                                "estimated_speech_sec": 6.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 5,
                                "visual_events": [{"trigger": "beat_start", "action": "Show"}],
                            },
                        }
                    ],
                },
                {
                    "scene_id": "scene_02_build",
                    "scene_index": 2,
                    "act": "act3_visual_discovery",
                    "title": "Build",
                    "chapter_marker_label": "Build",
                    "music_mood": "build",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 6.0,
                    "active_palette_keys": ["TEAL"],
                    "source_grounding": {"source_pages": [2]},
                    "canvas_entry_state": "shown",
                    "canvas_exit_state": "done",
                    "audio_manifest_ref": "03_audio/scene_02_build_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s02_b01",
                            "tts_chunk_id": "s02_chunk_01",
                            "pedagogical_intent": "build",
                            "audio_track": {
                                "spoken_text": "Build narration text here.",
                                "caption_text": "Build narration text here.",
                                "estimated_speech_sec": 6.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 5,
                                "visual_events": [{"trigger": "beat_start", "action": "Show"}],
                            },
                        }
                    ],
                },
            ],
        }
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)
    return ws


# ---------------------------------------------------------------------------
# 1. Persistent Local App-Data Cache Resolution (Never Unguarded /music)
# ---------------------------------------------------------------------------


def test_resolve_music_cache_dir_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin_data = tmp_path / "plugin_data"
    xdg_data = tmp_path / "xdg_data"

    monkeypatch.setenv("PLUGIN_DATA", str(plugin_data))
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg_data))
    assert music_bed.resolve_music_cache_dir() == plugin_data / "music"

    # Empty PLUGIN_DATA must NEVER resolve to "/music"!
    monkeypatch.setenv("PLUGIN_DATA", "")
    resolved = music_bed.resolve_music_cache_dir()
    assert resolved == xdg_data / "chapter-to-lecture" / "music"
    assert str(resolved) != "/music"

    monkeypatch.delenv("PLUGIN_DATA", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    resolved_default = music_bed.resolve_music_cache_dir()
    assert resolved_default.name == "music"
    assert "chapter-to-lecture" in resolved_default.parts


# ---------------------------------------------------------------------------
# 2. Lyria-4 API Contract (v1beta, 300s timeout, WAV override, no system_instruction)
# ---------------------------------------------------------------------------


def test_make_lyria_client_pins_v1beta_and_300s_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class FakeClient:
        def __init__(self, *, api_key: str, http_options: Any) -> None:
            captured["api_key"] = api_key
            captured["http_options"] = http_options

    from google import genai

    monkeypatch.setenv("GEMINI_API_KEY", "lyria-key")
    monkeypatch.setattr(genai, "Client", FakeClient)

    music_bed.make_lyria_client()
    assert captured["http_options"].api_version == "v1beta"
    assert captured["http_options"].timeout == 300_000


def test_lyria_generate_once_style_conditioning_and_cache_hit_zero_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "app_data"
    monkeypatch.setenv("PLUGIN_DATA", str(cache_root))
    ws = make_two_act_workspace(tmp_path)

    # 9-second synthetic 48 kHz stereo stems (long enough for 5.0s crossfade)
    stem_wavs = {
        "curiosity": make_48k_stereo_wav_bytes(9.0, freq_hz=220.0),
        "build": make_48k_stereo_wav_bytes(9.0, freq_hz=293.66),
        "derivation": make_48k_stereo_wav_bytes(9.0, freq_hz=174.61),
        "resolution": make_48k_stereo_wav_bytes(9.0, freq_hz=261.63),
    }
    recorded_calls: list[dict[str, Any]] = []
    mood_order = list(music_bed.MOOD_STEMS)

    class FakeInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            idx = len(recorded_calls)
            recorded_calls.append(kwargs)
            mood = mood_order[idx]
            return SimpleNamespace(
                output_audio=SimpleNamespace(
                    type="audio",
                    data=base64.b64encode(stem_wavs[mood]).decode("ascii"),
                    mime_type="audio/wav",
                ),
                steps=[],
            )

    fake_client = SimpleNamespace(interactions=FakeInteractions())

    # Run 1: generates all 4 stems once + stitches 12.0s music_bed_48k.wav via REAL FFmpeg
    rc1 = music_bed.main(["--workspace", str(ws)], client=fake_client)
    assert rc1 == 0
    assert len(recorded_calls) == 4

    for idx, call in enumerate(recorded_calls):
        assert call["model"] == "lyria-4"
        assert call["response_format"] == {"type": "audio", "mime_type": "audio/wav"}
        assert "system_instruction" not in call
        if idx == 0:
            # curiosity generated from text prompt
            assert isinstance(call["input"], str)
        else:
            # stems 2-4 style-conditioned with inline base64 curiosity.wav reference
            assert isinstance(call["input"], list) and len(call["input"]) == 2
            assert call["input"][0]["type"] == "text"
            assert call["input"][1]["type"] == "audio"
            assert call["input"][1]["mime_type"] == "audio/wav"
            assert base64.b64decode(call["input"][1]["data"]) == stem_wavs["curiosity"]

    music_cache = cache_root / "music"
    for mood in music_bed.MOOD_STEMS:
        assert (music_cache / f"{mood}.wav").is_file()
    manifest = json.loads((music_cache / "music_manifest.json").read_text(encoding="utf-8"))
    assert manifest["model"] == "lyria-4"
    assert manifest["synthid_c2pa"] is True
    assert set(manifest["stems"].keys()) == set(music_bed.MOOD_STEMS)

    # Verify real FFmpeg stitched output exact sample length: 12.0s * 48000 = 576,000 samples!
    bed_path = ws / "03_audio" / "music_bed_48k.wav"
    assert bed_path.is_file()
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_streams",
                str(bed_path),
            ],
            text=True,
        )
    )
    a_stream = probe["streams"][0]
    assert int(a_stream["sample_rate"]) == 48_000
    assert int(a_stream["channels"]) == 2
    assert a_stream["codec_name"] == "pcm_s24le"
    assert int(a_stream["duration_ts"]) == 12 * 30 * 1600  # exact 576,000 samples!

    # Run 2: Cache hit at $0.00 (works even with GEMINI_API_KEY unset and zero API calls!)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    rc2 = music_bed.main(["--workspace", str(ws)])
    assert rc2 == 0
    assert len(recorded_calls) == 4  # zero new API calls!

    proj = schemas.load_project_manifest(ws / "project.json")
    assert proj.telemetry.music_tracks_generated == 4
    assert abs(proj.telemetry.estimated_api_cost_usd - 0.40) < 1e-6


# ---------------------------------------------------------------------------
# 3. `--no-music` Clean Toggle & Seamless Stem Looping + `"none"` Silence Span
# ---------------------------------------------------------------------------


def test_no_music_skips_generation_and_cleans_bed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    ws = make_two_act_workspace(tmp_path)
    stale_bed = ws / "03_audio" / "music_bed_48k.wav"
    stale_bed.parent.mkdir(parents=True, exist_ok=True)
    stale_bed.write_bytes(b"stale")

    rc = music_bed.main(["--workspace", str(ws), "--no-music"])
    assert rc == 0
    assert not stale_bed.exists()
    proj = schemas.load_project_manifest(ws / "project.json")
    assert proj.config.music_enabled is False


def test_stem_looping_and_none_mood_exact_sample_count(tmp_path: Path) -> None:
    # Short 3.0s stem stretched across an 8.0s span (requires qsin self-looping)
    # followed by a 3.0s "none" silence span -> total 11.0s = 330 frames = 528,000 samples
    stem_path = tmp_path / "curiosity.wav"
    stem_path.write_bytes(make_48k_stereo_wav_bytes(3.0, freq_hz=220.0))
    out_bed = tmp_path / "bed.wav"

    spans = [
        music_bed.MoodSpan(mood="curiosity", frames=240),  # 8.0s
        music_bed.MoodSpan(mood="none", frames=90),  # 3.0s
    ]
    total_samples, crossfades = music_bed.build_music_bed_filter_and_stitch(
        spans,
        {"curiosity": stem_path},
        out_bed,
    )
    assert total_samples == 330 * 1600
    assert len(crossfades) == 1
    assert out_bed.is_file()

    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(out_bed)],
            text=True,
        )
    )
    assert int(probe["streams"][0]["duration_ts"]) == 330 * 1600


def test_act0_stage_setting_mood_and_interactions_error_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from google.genai import _interactions_errors as ie

    # 1. ACT_TO_DEFAULT_MOOD covers act0_stage_setting and every act in schemas.ACT_ORDER
    assert music_bed.ACT_TO_DEFAULT_MOOD["act0_stage_setting"] == "curiosity"
    assert set(music_bed.ACT_TO_DEFAULT_MOOD.keys()) == set(schemas.ACT_ORDER)

    ws = make_two_act_workspace(tmp_path)
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    sb_data = json.loads(sb_path.read_text(encoding="utf-8"))
    sb_data["scenes"][0]["act"] = "act0_stage_setting"
    sb_path.write_text(json.dumps(sb_data, indent=2), encoding="utf-8")

    sb = schemas.DirectorStoryboard.model_validate(sb_data)
    rows = music_bed.resolve_scene_frames_and_moods(ws, sb)
    assert rows[0][2] == "curiosity"

    # 2. _interactions_errors.APIError subclasses map cleanly to EXIT_RUNTIME_ERROR
    cache_root = tmp_path / "empty_cache"
    monkeypatch.setenv("PLUGIN_DATA", str(cache_root))

    fake_req = SimpleNamespace(
        method="POST", url="https://generativelanguage.googleapis.com/v1beta/interactions"
    )

    class FailingInteractions:
        def create(self, **_kwargs: Any) -> Any:
            raise ie.APITimeoutError(request=fake_req)  # type: ignore[arg-type]

    fake_client = SimpleNamespace(interactions=FailingInteractions())
    rc = music_bed.main(["--workspace", str(ws)], client=fake_client)
    assert rc == music_bed.EXIT_RUNTIME_ERROR
    captured = capsys.readouterr()
    assert "GEMINI API ERROR" in captured.err
