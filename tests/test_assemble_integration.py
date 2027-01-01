"""Real local FFmpeg end-to-end integration tests for scripts/assemble.py ($0 API spend)."""

from __future__ import annotations

import array
import json
import math
import re
import subprocess
import sys
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import assemble
import schemas

SAMPLE_SHA = "sha256:" + "a" * 64


def _make_canonical_scene_mp4(
    out_path: Path,
    *,
    duration_s: float,
    color: str = "0x102030",
    fps: int = 30,
    width: int = 1920,
    height: int = 1080,
) -> Path:
    """Synthesize a canonical silent H.264 scene MP4 matching render_scene.py's stream spec."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    timescale = 30000 if fps == 30 else 15000
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:s={width}x{height}:r={fps}:d={duration_s:.6f}",
        "-vf",
        "format=yuv420p",
        "-r",
        str(fps),
        "-fps_mode",
        "cfr",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "23",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-g",
        str(fps * 2),
        "-keyint_min",
        str(fps * 2),
        "-sc_threshold",
        "0",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-video_track_timescale",
        str(timescale),
        "-an",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return out_path


def _make_speech_wav_24k(
    out_path: Path,
    *,
    duration_s: float,
    amplitude: float = 0.25,
    base_freq: float = 190.0,
) -> Path:
    """Write a realistic multi-harmonic 24 kHz mono 16-bit speech-like RIFF WAV."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sr = 24_000
    nframes = round(duration_s * sr)
    samples = array.array("h")
    peak = int(32767 * amplitude)
    for i in range(nframes):
        t = i / float(sr)
        # Syllabic amplitude envelope + harmonic voice-band tones (190..1140 Hz)
        env = 0.65 + 0.35 * math.sin(2.0 * math.pi * 3.5 * t)
        sig = (
            0.55 * math.sin(2.0 * math.pi * base_freq * t)
            + 0.30 * math.sin(2.0 * math.pi * (base_freq * 2.0) * t)
            + 0.15 * math.sin(2.0 * math.pi * (base_freq * 3.5) * t)
        )
        samples.append(int(max(-32767, min(32767, peak * env * sig))))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return out_path


def _make_music_bed_48k(out_path: Path, *, duration_s: float) -> Path:
    """Write a 48 kHz stereo ambient pad WAV for sidechain ducking integration."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sr = 48_000
    nframes = round(duration_s * sr)
    samples = array.array("h")
    amp = int(32767 * 0.12)
    for i in range(nframes):
        t = i / float(sr)
        left = int(
            amp
            * (0.6 * math.sin(2 * math.pi * 220.0 * t) + 0.4 * math.sin(2 * math.pi * 329.63 * t))
        )
        right = int(
            amp
            * (0.6 * math.sin(2 * math.pi * 261.63 * t) + 0.4 * math.sin(2 * math.pi * 392.0 * t))
        )
        samples.append(left)
        samples.append(right)
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return out_path


def _caption_words(text: str, start_s: float, end_s: float) -> list[dict[str, Any]]:
    toks = text.split()
    step = (end_s - start_s) / max(1, len(toks))
    return [
        {
            "text": tok,
            "start_s": round(start_s + i * step, 6),
            "end_s": round(start_s + (i + 1) * step, 6),
        }
        for i, tok in enumerate(toks)
    ]


def _word_timings(text: str, start_s: float, end_s: float) -> list[dict[str, Any]]:
    toks = text.split()
    step = (end_s - start_s) / max(1, len(toks))
    return [
        {
            "word": tok,
            "start_s": round(start_s + i * step, 6),
            "end_s": round(start_s + (i + 1) * step, 6),
        }
        for i, tok in enumerate(toks)
    ]


def _build_two_scene_workspace(
    tmp_path: Path,
    *,
    overrun_s: float = 0.5,
    scene2_color_graded: bool = True,
) -> Path:
    """Build a complete 2-scene synthetic workspace: 5.0s (+overrun) + 5.0s = 10.5s total."""
    ws = tmp_path / "ch04_integration"
    ws.mkdir(parents=True)
    now = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)
    schemas.save_project_manifest(
        schemas.ProjectManifest(
            book_id="evals_for_ai_engineers",
            chapter_id="ch04_eval",
            chapter_title="Collaborative Evaluation Practices",
            created_at=now,
            updated_at=now,
        ),
        ws / "project.json",
    )

    s1_id = "scene_01_trace23_hook"
    s2_id = "scene_02_kappa_trap"

    s1_spoken_b1 = "Trace twenty three splits three expert engineers on a duplex pitch."
    s1_cap_b1 = "Trace #23 splits three expert engineers on a duplex pitch."
    s1_spoken_b2 = "Two say pass <short pause> and one says fail, so who is right?"
    s1_cap_b2 = "Two say Pass and one says Fail, so who is right?"

    s2_spoken_b1 = (
        "Now suppose ninety-five percent pass: Cohens kappa exposes how much agreement "
        "comes purely from chance."
    )
    s2_cap_b1 = (
        "Now suppose 95% pass: Cohen's κ exposes how much agreement comes purely from chance."
    )

    sb = schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "evals_for_ai_engineers",
            "chapter_id": "ch04_eval",
            "lesson_id": "ch04_vertical_slice",
            "title": "Chapter 4: Collaborative Evaluation Practices",
            "running_example": "Trace #23",
            "target_duration_sec": 120,
            "is_vertical_slice": True,
            "scenes": [
                {
                    "scene_id": s1_id,
                    "scene_index": 1,
                    "act": "act1_hook",
                    "title": "Trace #23 Hook",
                    "chapter_marker_label": "Trace #23: Why Engineers Disagree",
                    "music_mood": "curiosity",
                    "visual_modality": "manim_card",
                    "estimated_duration_sec": 5.0,
                    "active_palette_keys": ["BLUE", "RED"],
                    "source_grounding": {"source_pages": [56]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "trace_card",
                    "audio_manifest_ref": f"03_audio/{s1_id}_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s01_b01",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "Introduce Trace #23",
                            "audio_track": {
                                "spoken_text": s1_spoken_b1,
                                "caption_text": s1_cap_b1,
                                "style_cue": "puzzle",
                                "visual_hold_s": 0.5,
                                "pause_and_ponder": False,
                                "estimated_speech_sec": 2.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 8,
                                "visual_events": [{"trigger": "beat_start", "action": "FadeIn"}],
                            },
                        },
                        {
                            "beat_id": "s01_b02",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "Pose disagreement",
                            "audio_track": {
                                "spoken_text": s1_spoken_b2,
                                "caption_text": s1_cap_b2,
                                "style_cue": "puzzle",
                                "visual_hold_s": 0.5,
                                "pause_and_ponder": False,
                                "estimated_speech_sec": 2.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 8,
                                "visual_events": [{"trigger": "beat_start", "action": "Highlight"}],
                            },
                        },
                    ],
                },
                {
                    "scene_id": s2_id,
                    "scene_index": 2,
                    "act": "act4_formalism_reveal",
                    "title": "Cohen's Kappa",
                    "chapter_marker_label": "The Skewed-Label Trap & Cohen's Kappa",
                    "music_mood": "derivation",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 5.0,
                    "active_palette_keys": ["YELLOW", "TEAL"],
                    "source_grounding": {"source_pages": [62]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "kappa_formula",
                    "audio_manifest_ref": f"03_audio/{s2_id}_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s02_b01",
                            "tts_chunk_id": "s02_chunk_01",
                            "pedagogical_intent": "Reveal kappa with Pause & Ponder",
                            "audio_track": {
                                "spoken_text": s2_spoken_b1,
                                "caption_text": s2_cap_b1,
                                "style_cue": "wonder",
                                "visual_hold_s": 1.5,
                                "pause_and_ponder": True,
                                "estimated_speech_sec": 3.5,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 10,
                                "visual_events": [
                                    {"trigger": "beat_start", "action": "Write formula"}
                                ],
                            },
                        }
                    ],
                },
            ],
        }
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)

    # Synthesize 24 kHz mono speech WAVs with intentionally different amplitudes (-16 vs -22 dBFS)
    s1_wav_rel = f"03_audio/{s1_id}/aaaa1111bbbb2222.wav"
    s2_wav_rel = f"03_audio/{s2_id}/cccc3333dddd4444.wav"
    _make_speech_wav_24k(ws / s1_wav_rel, duration_s=4.0, amplitude=0.30, base_freq=185.0)
    _make_speech_wav_24k(ws / s2_wav_rel, duration_s=3.5, amplitude=0.14, base_freq=210.0)

    # Scene 1 audio manifest (planned 5.0s = 150 frames; 2 beats sharing 1 WAV with 0.5s hold after b1)
    s1_manifest = schemas.SceneAudioManifest.model_validate(
        {
            "schema_version": "1.0",
            "scene_id": s1_id,
            "fps": 30,
            "sample_rate": 24000,
            "total_frames": 150,
            "total_scene_duration_s": 5.0,
            "beats": [
                {
                    "beat_id": "s01_b01",
                    "tts_chunk_id": "s01_chunk_01",
                    "audio_file": s1_wav_rel,
                    "style_cue": "puzzle",
                    "chunk_audio_start_s": 0.0,
                    "chunk_audio_end_s": 2.0,
                    "chunk_rms_dbfs": -16.0,
                    "timeline_start_s": 0.0,
                    "speech_start_s": 0.0,
                    "speech_end_s": 2.0,
                    "visual_hold_s": 0.5,
                    "pause_and_ponder": False,
                    "timeline_end_s": 2.5,
                    "spoken_text": s1_spoken_b1,
                    "caption_text": s1_cap_b1,
                    "cues": {},
                    "words": _word_timings(s1_spoken_b1, 0.0, 2.0),
                    "caption_words": _caption_words(s1_cap_b1, 0.0, 2.0),
                },
                {
                    "beat_id": "s01_b02",
                    "tts_chunk_id": "s01_chunk_01",
                    "audio_file": s1_wav_rel,
                    "style_cue": "puzzle",
                    "chunk_audio_start_s": 2.0,
                    "chunk_audio_end_s": 4.0,
                    "chunk_rms_dbfs": -16.0,
                    "timeline_start_s": 2.5,
                    "speech_start_s": 2.5,
                    "speech_end_s": 4.5,
                    "visual_hold_s": 0.5,
                    "pause_and_ponder": False,
                    "timeline_end_s": 5.0,
                    "spoken_text": s1_spoken_b2,
                    "caption_text": s1_cap_b2,
                    "cues": {},
                    "words": _word_timings(s1_spoken_b2.replace("<short pause> ", ""), 2.5, 4.5),
                    "caption_words": _caption_words(s1_cap_b2, 2.5, 4.5),
                },
            ],
        }
    )
    schemas.save_json_atomic(ws / "03_audio" / f"{s1_id}_audio_manifest.json", s1_manifest)

    # Scene 2 audio manifest (5.0s = 150 frames; 3.5s speech + 1.5s pause_and_ponder hold)
    s2_manifest = schemas.SceneAudioManifest.model_validate(
        {
            "schema_version": "1.0",
            "scene_id": s2_id,
            "fps": 30,
            "sample_rate": 24000,
            "total_frames": 150,
            "total_scene_duration_s": 5.0,
            "beats": [
                {
                    "beat_id": "s02_b01",
                    "tts_chunk_id": "s02_chunk_01",
                    "audio_file": s2_wav_rel,
                    "style_cue": "wonder",
                    "chunk_audio_start_s": 0.0,
                    "chunk_audio_end_s": 3.5,
                    "chunk_rms_dbfs": -22.5,
                    "timeline_start_s": 0.0,
                    "speech_start_s": 0.0,
                    "speech_end_s": 3.5,
                    "visual_hold_s": 1.5,
                    "pause_and_ponder": True,
                    "timeline_end_s": 5.0,
                    "spoken_text": s2_spoken_b1,
                    "caption_text": s2_cap_b1,
                    "cues": {},
                    "words": _word_timings(s2_spoken_b1, 0.0, 3.5),
                    "caption_words": _caption_words(s2_cap_b1, 0.0, 3.5),
                }
            ],
        }
    )
    schemas.save_json_atomic(ws / "03_audio" / f"{s2_id}_audio_manifest.json", s2_manifest)

    # Render canonical 1080p30 scene clips: Scene 1 is 5.0 + overrun_s (5.5s), Scene 2 is 5.0s
    s1_actual_dur = 5.0 + overrun_s
    s1_mp4 = _make_canonical_scene_mp4(
        ws / "04_scenes" / s1_id / "final_1080p30.mp4",
        duration_s=s1_actual_dur,
        color="0x12263A",
    )
    s2_mp4 = _make_canonical_scene_mp4(
        ws / "04_scenes" / s2_id / "final_1080p30.mp4",
        duration_s=5.0,
        color="0x1E1B3A",
    )

    # RenderMeta for both scenes
    for sid, mp4_path, dur_s, graded in (
        (s1_id, s1_mp4, s1_actual_dur, True),
        (s2_id, s2_mp4, 5.0, scene2_color_graded),
    ):
        rm = schemas.RenderMeta.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": sid,
                "quality": "final_1080p30",
                "artifact_path": f"04_scenes/{sid}/final_1080p30.mp4",
                "code_hash": SAMPLE_SHA,
                "render_input_hash": SAMPLE_SHA,
                "mp4_sha256": schemas.file_sha256(mp4_path),
                "color_graded": graded,
                "saturation": 1.04 if graded else 1.0,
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
                    "duration_s": dur_s,
                    "frame_count": round(dur_s * 30),
                },
                "geometry_passed": True,
                "geometry_error_count": 0,
                "has_timing_overrun": sid == s1_id and overrun_s > 0.0,
                "max_overrun_s": overrun_s if sid == s1_id else 0.0,
                "contact_sheet_paths": [],
                "render_wall_s": 1.2,
            }
        )
        schemas.save_json_atomic(ws / "04_scenes" / sid / "render_meta.json", rm)

    # ActualBeatOffsets for Scene 1: beat 1 overruns by `overrun_s`, shifting beat 2 by +overrun_s!
    if overrun_s > 0.0:
        offsets = schemas.ActualBeatOffsets.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": s1_id,
                "fps": 30,
                "planned_total_s": 5.0,
                "actual_total_s": s1_actual_dur,
                "has_overrun": True,
                "total_overrun_s": overrun_s,
                "max_overrun_s": overrun_s,
                "beats": [
                    {
                        "beat_id": "s01_b01",
                        "planned_start_s": 0.0,
                        "planned_end_s": 2.5,
                        "actual_start_s": 0.0,
                        "actual_end_s": 2.5 + overrun_s,
                        "overrun_s": overrun_s,
                        "cue_misses": [],
                    },
                    {
                        "beat_id": "s01_b02",
                        "planned_start_s": 2.5,
                        "planned_end_s": 5.0,
                        "actual_start_s": 2.5 + overrun_s,
                        "actual_end_s": 5.0 + overrun_s,
                        "overrun_s": 0.0,
                        "cue_misses": [],
                    },
                ],
            }
        )
        schemas.save_json_atomic(ws / "04_scenes" / s1_id / "actual_beat_offsets.json", offsets)

    # 48 kHz stereo ambient music bed matching total 10.5s duration
    _make_music_bed_48k(ws / "03_audio" / "music_bed_48k.wav", duration_s=s1_actual_dur + 5.0)
    return ws


def _measure_mp4_loudness(mp4_path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-af",
            "loudnorm=I=-14:TP=-1.0:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return assemble.parse_loudnorm_json(proc.stderr)


def _parse_srt_cues(srt_text: str) -> list[tuple[float, float, list[str]]]:
    def _ts_to_s(ts: str) -> float:
        h, m, rest = ts.split(":")
        s, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0

    blocks = [b.strip() for b in re.split(r"\n\s*\n", srt_text.strip()) if b.strip()]
    out: list[tuple[float, float, list[str]]] = []
    for blk in blocks:
        lines = blk.splitlines()
        assert len(lines) >= 3
        start_str, end_str = [p.strip() for p in lines[1].split("-->")]
        out.append((_ts_to_s(start_str), _ts_to_s(end_str), lines[2:]))
    return out


# ---------------------------------------------------------------------------
# 1. Full 10.5s Mastered 1080p30 MP4 Integration Test (Real FFmpeg, $0)
# ---------------------------------------------------------------------------


def test_assemble_end_to_end_10_5s_mastered_mp4(tmp_path: Path) -> None:
    ws = _build_two_scene_workspace(tmp_path, overrun_s=0.5, scene2_color_graded=True)

    rc = assemble.main(["--workspace", str(ws), "--quality", "final"])
    assert rc == 0

    out_mp4 = ws / "05_output" / "lecture_final.mp4"
    srt_path = ws / "05_output" / "captions.srt"
    vtt_path = ws / "05_output" / "captions.vtt"
    ffmeta_path = ws / "05_output" / "chapters.ffmetadata"
    report_path = ws / "05_output" / "assembly_report.json"

    assert out_mp4.is_file()
    assert srt_path.is_file()
    assert vtt_path.is_file()
    assert ffmeta_path.is_file()
    assert report_path.is_file()

    report = json.loads(report_path.read_text(encoding="utf-8"))
    # Lossless -c:v copy fast path MUST be taken!
    assert report["used_stream_copy"] is True
    assert report["fallback_reasons"] == []
    assert report["music_enabled"] is True
    assert report["total_frames"] == 315  # 165 + 150 = 315 frames @ 30fps = 10.5s
    assert abs(report["total_duration_s"] - 10.5) < 1e-4

    # Verify sample-exact adelay=<N>S:all=1 for shifted Beat 2 in Scene 1!
    # Beat 2 planned start = 2.5s, shifted by +0.5s overrun -> 3.0s = frame 90 -> 90 * 1600 = 144000S
    s1_placements = report["voice_placements"][0]["placements"]
    assert len(s1_placements) == 2
    assert s1_placements[0]["adelay_expr"] == "0S:all=1"
    assert s1_placements[1]["start_frame"] == 90
    assert s1_placements[1]["adelay_expr"] == "144000S:all=1"

    # Verify real ffprobe streams & embedded chapters
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_streams",
                "-show_chapters",
                "-show_format",
                str(out_mp4),
            ],
            text=True,
        )
    )
    streams = probe["streams"]
    v_stream = next(s for s in streams if s["codec_type"] == "video")
    a_stream = next(s for s in streams if s["codec_type"] == "audio")
    s_stream = next(s for s in streams if s["codec_type"] == "subtitle")

    assert v_stream["codec_name"] == "h264"
    assert int(v_stream["width"]) == 1920
    assert int(v_stream["height"]) == 1080
    assert v_stream["r_frame_rate"] == "30/1"
    assert v_stream["pix_fmt"] == "yuv420p"
    assert abs(float(v_stream["duration"]) - 10.5) <= 0.05

    assert a_stream["codec_name"] == "aac"
    assert int(a_stream["sample_rate"]) == 48_000
    assert int(a_stream["channels"]) == 2
    assert abs(float(v_stream["duration"]) - float(a_stream["duration"])) <= 0.15

    assert s_stream["codec_name"] == "mov_text"

    # 2 embedded chapters shifted accurately by Scene 1's 0.5s overrun (0..5.5s, 5.5..10.5s)
    chapters = probe["chapters"]
    assert len(chapters) == 2
    assert abs(float(chapters[0]["start_time"]) - 0.0) <= 1e-3
    assert abs(float(chapters[0]["end_time"]) - 5.5) <= 1e-3
    assert abs(float(chapters[1]["start_time"]) - 5.5) <= 1e-3
    assert abs(float(chapters[1]["end_time"]) - 10.5) <= 1e-3
    assert chapters[0]["tags"]["title"] == "Trace #23: Why Engineers Disagree"
    assert chapters[1]["tags"]["title"] == "The Skewed-Label Trap & Cohen's Kappa"

    # Verify loudness via real FFmpeg EBU R128 measurement: -14 +- 1.0 LUFS, TP <= -1.0 dBTP!
    loudness = _measure_mp4_loudness(out_mp4)
    measured_i = float(loudness["input_i"])
    measured_tp = float(loudness["input_tp"])
    assert -15.0 <= measured_i <= -13.0, f"Measured LUFS {measured_i} outside [-15, -13]"
    assert measured_tp <= -0.9, f"Measured True Peak {measured_tp} > -0.9 dBTP"

    # Verify clean captions (.srt and .vtt): <=42 chars/line, <=2 lines, zero scene-cut straddling
    srt_text = srt_path.read_text(encoding="utf-8")
    vtt_text = vtt_path.read_text(encoding="utf-8")
    assert vtt_text.startswith("WEBVTT\n\n")
    assert "<short pause>" not in srt_text
    assert "Cohens" not in srt_text
    assert "Trace #23" in srt_text
    assert "95%" in srt_text
    assert "κ" in srt_text

    parsed_cues = _parse_srt_cues(srt_text)
    assert len(parsed_cues) >= 3
    for start_s, end_s, lines in parsed_cues:
        assert 1 <= len(lines) <= 2
        for line in lines:
            assert len(line) <= 42, f"Caption line exceeds 42 chars: {line!r}"
        # Must NEVER straddle Scene 1 -> Scene 2 cut at t = 5.5s!
        assert not (start_s < 5.5 < end_s), f"Cue straddles scene cut at 5.5s: {start_s}..{end_s}"

    # Verify project.json was updated with assembly_final stage record
    proj = schemas.load_project_manifest(ws / "project.json")
    assert proj.stages.assembly_final.status == "done"
    assert proj.stages.assembly_final.artifact_path == "05_output/lecture_final.mp4"


# ---------------------------------------------------------------------------
# 2. `--strict-timing` Rejects Severe Overrun (> 2.0s)
# ---------------------------------------------------------------------------


def test_assemble_strict_timing_rejects_severe_overrun(tmp_path: Path) -> None:
    ws = _build_two_scene_workspace(tmp_path, overrun_s=2.5)
    rc = assemble.main(["--workspace", str(ws), "--quality", "final", "--strict-timing"])
    assert rc == assemble.EXIT_VALIDATION_ERROR


# ---------------------------------------------------------------------------
# 3. `--no-music` & `--no-ponder-chime` Clean Voice-Only Path + Defensive Fallback
# ---------------------------------------------------------------------------


def test_assemble_voice_only_and_ungraded_fallback(tmp_path: Path) -> None:
    ws = _build_two_scene_workspace(tmp_path, overrun_s=0.0, scene2_color_graded=False)
    rc = assemble.main(
        ["--workspace", str(ws), "--quality", "final", "--no-music", "--no-ponder-chime"]
    )
    assert rc == 0

    report = json.loads((ws / "05_output" / "assembly_report.json").read_text(encoding="utf-8"))
    assert report["music_enabled"] is False
    assert report["ponder_chime_enabled"] is False
    # Scene 2 had color_graded=False -> defensive single-pass normalizing fallback triggered
    assert report["used_stream_copy"] is False
    assert any("color_graded" in r for r in report["fallback_reasons"])
    assert (ws / "05_output" / "lecture_final.mp4").is_file()


# ---------------------------------------------------------------------------
# 4. Runtime `soxr` Resampler Probe & `swr` Fallback (macOS Homebrew FFmpeg)
# ---------------------------------------------------------------------------


def test_detect_soxr_support_and_swr_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fake_fail(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["ffmpeg"],
            returncode=234,
            stdout="",
            stderr="[SWR] Requested resampling engine is unavailable",
        )

    monkeypatch.setattr(assemble.subprocess, "run", _fake_fail)
    assert assemble.detect_soxr_support() is False

    def _fake_ok(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=["ffmpeg"], returncode=0, stdout="", stderr="")

    monkeypatch.setattr(assemble.subprocess, "run", _fake_ok)
    assert assemble.detect_soxr_support() is True

    placement = assemble.VoicePlacement(
        audio_path=tmp_path / "chunk.wav",
        trim_start_s=0.0,
        trim_end_s=2.0,
        gain_db=0.0,
        start_frame=30,
        delay_samples=48_000,
        beat_ids=("s01_b01",),
    )
    fg_swr = assemble.build_scene_voice_filtergraph(
        [placement],
        target_samples=144_000,
        use_soxr=False,
    )
    assert "aresample=48000," in fg_swr
    assert "resampler=soxr" not in fg_swr
    assert "adelay=48000S:all=1" in fg_swr

    fg_soxr = assemble.build_scene_voice_filtergraph(
        [placement],
        target_samples=144_000,
        use_soxr=True,
    )
    assert "aresample=48000:resampler=soxr," in fg_soxr


def test_multi_beat_none_chunk_spans_slice_sequentially(tmp_path: Path) -> None:
    """Beats sharing one WAV with None chunk_audio_start_s/end_s must slice sequentially."""
    ws = _build_two_scene_workspace(tmp_path, overrun_s=0.0)
    s1_manifest_path = ws / "03_audio" / "scene_01_trace23_hook_audio_manifest.json"
    data = json.loads(s1_manifest_path.read_text(encoding="utf-8"))
    for beat in data["beats"]:
        beat["chunk_audio_start_s"] = None
        beat["chunk_audio_end_s"] = None
    s1_manifest_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    sb = schemas.DirectorStoryboard.model_validate_json(
        (ws / "02_pedagogy" / "director_storyboard.json").read_text(encoding="utf-8")
    )
    tl = assemble.build_reconciled_timeline(ws, sb, quality="final")
    s1_beats = tl.scenes[0].beats
    assert s1_beats[0].chunk_audio_start_s == 0.0
    assert s1_beats[0].chunk_audio_end_s == 2.0
    assert s1_beats[1].chunk_audio_start_s == 2.0
    assert s1_beats[1].chunk_audio_end_s == 4.0


# ---------------------------------------------------------------------------
# 5. V2 4-Beat Shared-Chunk Varied Holds & Strict Caption Boundary Clamp
# ---------------------------------------------------------------------------


def test_assemble_four_beat_shared_chunk_varied_holds_and_captions(tmp_path: Path) -> None:
    """Real FFmpeg assembly of 4 beats sharing 1 WAV (0.8/1.2/0.8/3.2s holds) + caption clamp."""
    ws = tmp_path / "ch04_four_beat"
    ws.mkdir(parents=True)
    now = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)
    schemas.save_project_manifest(
        schemas.ProjectManifest(
            book_id="evals_for_ai_engineers",
            chapter_id="ch04_four_beat",
            chapter_title="Collaborative Evaluation Practices",
            created_at=now,
            updated_at=now,
        ),
        ws / "project.json",
    )

    s1_id = "scene_01_stage_and_hook"
    s2_id = "scene_02_wrap"

    beat_specs = [
        ("s01_b01", 0.0, 2.0, 0.0, 2.0, 0.8, 2.8, False, "Welcome back to chapter four today."),
        ("s01_b02", 2.0, 4.0, 2.8, 4.8, 1.2, 6.0, False, "We map three big evaluation questions."),
        ("s01_b03", 4.0, 6.0, 6.0, 8.0, 0.8, 8.8, False, "Here is Trace twenty three right now."),
        ("s01_b04", 6.0, 8.0, 8.8, 10.8, 3.2, 14.0, True, "So why did two experts disagree here?"),
    ]

    sb_s1_beats = [
        {
            "beat_id": bid,
            "tts_chunk_id": "s01_chunk_01",
            "pedagogical_intent": f"Step {idx + 1}",
            "audio_track": {
                "spoken_text": txt,
                "caption_text": txt,
                "style_cue": "puzzle",
                "visual_hold_s": hold,
                "pause_and_ponder": ponder,
                "estimated_speech_sec": 2.0,
            },
            "visual_track": {
                "on_screen_text_max_words": 8,
                "visual_events": [{"trigger": "beat_start", "action": "Animate"}],
            },
        }
        for idx, (bid, _cs, _ce, _ss, _se, hold, _te, ponder, txt) in enumerate(beat_specs)
    ]

    # Scene 2 ends with a 1-word final caption starting 0.02s before scene end (visual_hold_s=0.0)
    s2_text = "This first phrase wraps cleanly before the very final word."
    sb = schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "evals_for_ai_engineers",
            "chapter_id": "ch04_four_beat",
            "lesson_id": "ch04_four_beat_v2",
            "title": "Chapter 4 V2 Four-Beat Test",
            "running_example": "Trace #23",
            "target_duration_sec": 120,
            "is_vertical_slice": True,
            "scenes": [
                {
                    "scene_id": s1_id,
                    "scene_index": 1,
                    "act": "act0_stage_setting",
                    "title": "Stage Setting & Trace #23",
                    "chapter_marker_label": "Stage Setting & Trace #23",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 14.0,
                    "active_palette_keys": ["BLUE"],
                    "source_grounding": {"source_pages": [55]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "trace_split",
                    "audio_manifest_ref": f"03_audio/{s1_id}_audio_manifest.json",
                    "beats": sb_s1_beats,
                },
                {
                    "scene_id": s2_id,
                    "scene_index": 2,
                    "act": "act2_toy_sandbox",
                    "title": "Sandbox Wrap",
                    "chapter_marker_label": "Sandbox Wrap",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 3.0,
                    "active_palette_keys": ["TEAL"],
                    "source_grounding": {"source_pages": [56]},
                    "canvas_entry_state": "trace_split",
                    "canvas_exit_state": "resolved",
                    "audio_manifest_ref": f"03_audio/{s2_id}_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s02_b01",
                            "tts_chunk_id": "s02_chunk_01",
                            "pedagogical_intent": "Verify strict caption clamp at zero-hold end",
                            "audio_track": {
                                "spoken_text": s2_text,
                                "caption_text": s2_text,
                                "style_cue": "exposition",
                                "visual_hold_s": 0.0,
                                "pause_and_ponder": False,
                                "estimated_speech_sec": 3.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 8,
                                "visual_events": [{"trigger": "beat_start", "action": "Resolve"}],
                            },
                        }
                    ],
                },
            ],
        }
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)

    s1_wav_rel = f"03_audio/{s1_id}/1111222233334444.wav"
    s2_wav_rel = f"03_audio/{s2_id}/5555666677778888.wav"
    _make_speech_wav_24k(ws / s1_wav_rel, duration_s=8.0, amplitude=0.25, base_freq=195.0)
    _make_speech_wav_24k(ws / s2_wav_rel, duration_s=3.0, amplitude=0.25, base_freq=205.0)

    s1_manifest = schemas.SceneAudioManifest.model_validate(
        {
            "schema_version": "1.0",
            "scene_id": s1_id,
            "fps": 30,
            "sample_rate": 24000,
            "total_frames": 420,
            "total_scene_duration_s": 14.0,
            "beats": [
                {
                    "beat_id": bid,
                    "tts_chunk_id": "s01_chunk_01",
                    "audio_file": s1_wav_rel,
                    "style_cue": "puzzle",
                    "chunk_audio_start_s": cs,
                    "chunk_audio_end_s": ce,
                    "chunk_rms_dbfs": -18.0,
                    "timeline_start_s": ss,
                    "speech_start_s": ss,
                    "speech_end_s": se,
                    "visual_hold_s": hold,
                    "pause_and_ponder": ponder,
                    "timeline_end_s": te,
                    "spoken_text": txt,
                    "caption_text": txt,
                    "cues": {},
                    "words": _word_timings(txt, ss, se),
                    "caption_words": _caption_words(txt, ss, se),
                }
                for bid, cs, ce, ss, se, hold, te, ponder, txt in beat_specs
            ],
        }
    )
    schemas.save_json_atomic(ws / "03_audio" / f"{s1_id}_audio_manifest.json", s1_manifest)

    # Craft Scene 2 caption_words so the last token starts at 2.98s (< 0.05s from 3.00s end)
    # after a > CAPTION_GAP_SPLIT_S gap to force a flush of a 1-word cue right at beat_sp_end.
    s2_toks = s2_text.split()
    s2_cap_words = [
        {"text": tok, "start_s": round(0.1 * i, 4), "end_s": round(0.1 * (i + 1), 4)}
        for i, tok in enumerate(s2_toks[:-1])
    ]
    s2_cap_words.append({"text": s2_toks[-1], "start_s": 2.98, "end_s": 3.0})

    s2_manifest = schemas.SceneAudioManifest.model_validate(
        {
            "schema_version": "1.0",
            "scene_id": s2_id,
            "fps": 30,
            "sample_rate": 24000,
            "total_frames": 90,
            "total_scene_duration_s": 3.0,
            "beats": [
                {
                    "beat_id": "s02_b01",
                    "tts_chunk_id": "s02_chunk_01",
                    "audio_file": s2_wav_rel,
                    "style_cue": "exposition",
                    "chunk_audio_start_s": 0.0,
                    "chunk_audio_end_s": 3.0,
                    "chunk_rms_dbfs": -18.0,
                    "timeline_start_s": 0.0,
                    "speech_start_s": 0.0,
                    "speech_end_s": 3.0,
                    "visual_hold_s": 0.0,
                    "pause_and_ponder": False,
                    "timeline_end_s": 3.0,
                    "spoken_text": s2_text,
                    "caption_text": s2_text,
                    "cues": {},
                    "words": _word_timings(s2_text, 0.0, 3.0),
                    "caption_words": s2_cap_words,
                }
            ],
        }
    )
    schemas.save_json_atomic(ws / "03_audio" / f"{s2_id}_audio_manifest.json", s2_manifest)

    for sid, dur_s, color in ((s1_id, 14.0, "0x12263A"), (s2_id, 3.0, "0x1E1B3A")):
        mp4_path = _make_canonical_scene_mp4(
            ws / "04_scenes" / sid / "final_1080p30.mp4",
            duration_s=dur_s,
            color=color,
        )
        rm = schemas.RenderMeta.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": sid,
                "quality": "final_1080p30",
                "artifact_path": f"04_scenes/{sid}/final_1080p30.mp4",
                "code_hash": SAMPLE_SHA,
                "render_input_hash": SAMPLE_SHA,
                "mp4_sha256": schemas.file_sha256(mp4_path),
                "color_graded": True,
                "saturation": 1.04,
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
                    "duration_s": dur_s,
                    "frame_count": round(dur_s * 30),
                },
                "geometry_passed": True,
                "geometry_error_count": 0,
                "has_timing_overrun": False,
                "max_overrun_s": 0.0,
                "contact_sheet_paths": [],
                "render_wall_s": 1.0,
            }
        )
        schemas.save_json_atomic(ws / "04_scenes" / sid / "render_meta.json", rm)

    _make_music_bed_48k(ws / "03_audio" / "music_bed_48k.wav", duration_s=17.0)

    rc = assemble.main(["--workspace", str(ws), "--quality", "final"])
    assert rc == 0

    report = json.loads((ws / "05_output" / "assembly_report.json").read_text(encoding="utf-8"))
    assert report["used_stream_copy"] is True
    assert report["total_frames"] == 510  # 420 + 90
    assert abs(report["total_duration_s"] - 17.0) < 1e-4

    # Scene 1 MUST emit 4 independent sample-exact adelay placements (frames 0, 84, 180, 264)
    s1_placements = report["voice_placements"][0]["placements"]
    assert len(s1_placements) == 4
    expected_frames = [0, 84, 180, 264]
    for placement, exp_frame in zip(s1_placements, expected_frames, strict=True):
        assert placement["start_frame"] == exp_frame
        assert placement["adelay_expr"] == f"{exp_frame * 1600}S:all=1"
    # Shared WAV -> identical gain_db across all 4 beat slices
    assert len({p["gain_db"] for p in s1_placements}) == 1

    # Verify strict caption window clamping: zero bleed into holds and zero overshoot past 17.0s
    srt_cues = _parse_srt_cues((ws / "05_output" / "captions.srt").read_text(encoding="utf-8"))
    assert len(srt_cues) >= 6
    hold_windows = [(2.0, 2.8), (4.8, 6.0), (8.0, 8.8), (10.8, 14.0)]
    for start_s, end_s, _lines in srt_cues:
        assert start_s < end_s
        assert end_s <= 17.0 + 1e-6, f"Caption cue overshot beat/scene end: {start_s}..{end_s}"
        assert not (start_s < 14.0 < end_s), f"Cue straddles scene cut: {start_s}..{end_s}"
        for h_lo, h_hi in hold_windows:
            assert end_s <= h_lo + 1e-3 or start_s >= h_hi - 1e-3, (
                f"Cue {start_s}..{end_s} bled into hold window {h_lo}..{h_hi}"
            )
    # Final 1-word cue in Scene 2 was pulled back to [16.95, 17.00] instead of overshooting 17.03!
    assert abs(srt_cues[-1][1] - 17.0) <= 1e-3
    assert srt_cues[-1][0] >= 16.949

    # Real FFmpeg loudness measurement
    loudness = _measure_mp4_loudness(ws / "05_output" / "lecture_final.mp4")
    measured_i = float(loudness["input_i"])
    measured_tp = float(loudness["input_tp"])
    assert -15.0 <= measured_i <= -13.0, f"Measured LUFS {measured_i} outside [-15, -13]"
    assert measured_tp <= -0.9, f"Measured True Peak {measured_tp} > -0.9 dBTP"


# ---------------------------------------------------------------------------
# 6. v1.0.0 Regression Tests (P0-4 Mixed Grading / Atomic Output & P1-6 Guards)
# ---------------------------------------------------------------------------


def _sample_frame_rgb_chroma(mp4_path: Path, timestamp_s: float) -> float:
    """Extract one PNG frame via FFmpeg and return its median RGB chroma (max-min)."""
    import io

    from PIL import Image

    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{timestamp_s:.3f}",
            "-i",
            str(mp4_path),
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    with Image.open(io.BytesIO(proc.stdout)) as im:
        rgb = im.convert("RGB")
        r, g, b = rgb.getpixel((rgb.width // 2, rgb.height // 2))
    return float(max(r, g, b) - min(r, g, b))


def test_parity_fallback_mixed_grading_avoids_double_saturation(tmp_path: Path) -> None:
    """Mixed graded/ungraded fallback must grade ONLY ungraded clips using active theme saturation."""
    ws = _build_two_scene_workspace(tmp_path, overrun_s=0.0, scene2_color_graded=False)
    s1_id = "scene_01_trace23_hook"
    s2_id = "scene_02_kappa_trap"

    # Re-render both scenes with high-chroma blue (0x1050D8) so the subtle V6 1.04x
    # saturation boost is directly measurable above bt709 yuv420p quantization.
    s1_mp4 = _make_canonical_scene_mp4(
        ws / "04_scenes" / s1_id / "final_1080p30.mp4",
        duration_s=5.0,
        color="0x1050D8",
    )
    s2_mp4 = _make_canonical_scene_mp4(
        ws / "04_scenes" / s2_id / "final_1080p30.mp4",
        duration_s=5.0,
        color="0x1050D8",
    )
    in_s1_chroma = _sample_frame_rgb_chroma(s1_mp4, 1.0)
    in_s2_chroma = _sample_frame_rgb_chroma(s2_mp4, 1.0)
    assert abs(in_s1_chroma - in_s2_chroma) <= 2.0

    sb = schemas.DirectorStoryboard.model_validate_json(
        (ws / "02_pedagogy" / "director_storyboard.json").read_text(encoding="utf-8")
    )
    tl = assemble.build_reconciled_timeline(ws, sb, quality="final")

    # Filtergraph contract: Scene 1 (graded) omits eq=saturation=1.04; Scene 2 (ungraded) applies it
    fg_mixed = assemble.build_fallback_video_filtergraph(tl, workspace=ws)
    seg0, seg1, _concat = fg_mixed.split(";")
    assert "eq=saturation=1.04" not in seg0
    assert "eq=saturation=1.04" in seg1

    # Light-paper themes apply postprod.saturation_boost == 1.02
    fg_vellum = assemble.build_fallback_video_filtergraph(tl, theme="engineering_vellum")
    v_seg0, v_seg1, _v_concat = fg_vellum.split(";")
    assert "eq=saturation=1.02" not in v_seg0
    assert "eq=saturation=1.02" in v_seg1

    # Also verify all-ungraded and none-ungraded filtergraph cases
    assert tl.scenes[0].render_meta is not None and tl.scenes[1].render_meta is not None
    tl.scenes[0].render_meta.color_graded = False
    fg_all_ungraded = assemble.build_fallback_video_filtergraph(tl, workspace=ws)
    assert fg_all_ungraded.count("eq=saturation=1.04") == 2
    tl.scenes[0].render_meta.color_graded = True
    tl.scenes[1].render_meta.color_graded = True
    fg_none_ungraded = assemble.build_fallback_video_filtergraph(tl, workspace=ws)
    assert "eq=saturation=1.04" not in fg_none_ungraded
    tl.scenes[1].render_meta.color_graded = False

    rc = assemble.main(["--workspace", str(ws), "--quality", "final", "--no-music"])
    assert rc == 0

    out_mp4 = ws / "05_output" / "lecture_final.mp4"
    out_s1_chroma = _sample_frame_rgb_chroma(out_mp4, 1.5)
    out_s2_chroma = _sample_frame_rgb_chroma(out_mp4, 7.0)

    # Scene 1 (already graded) must keep original chroma (NO double-saturation)
    assert abs(out_s1_chroma - in_s1_chroma) <= 4.0, (
        f"Already-graded Scene 1 was double-saturated: input chroma={in_s1_chroma}, "
        f"output chroma={out_s1_chroma}"
    )
    # Scene 2 (ungraded) MUST receive the active warm_chalkboard 1.04x saturation boost
    assert out_s2_chroma > out_s1_chroma + 3.0, (
        f"Ungraded Scene 2 was not graded relative to Scene 1: s1={out_s1_chroma}, s2={out_s2_chroma}"
    )


def test_assemble_atomic_output_preserves_existing_mp4_on_verify_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If post-mux verification fails, prior lecture_final.mp4 must survive untouched."""
    ws = _build_two_scene_workspace(tmp_path, overrun_s=0.0, scene2_color_graded=True)
    out_dir = ws / "05_output"
    out_dir.mkdir(parents=True, exist_ok=True)
    existing_mp4 = out_dir / "lecture_final.mp4"
    sentinel = b"PRIOR_VALID_LECTURE_FINAL_MP4_SENTINEL"
    existing_mp4.write_bytes(sentinel)

    def _fail_verify(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("simulated post-mux verification failure")

    monkeypatch.setattr(assemble, "verify_muxed_output", _fail_verify)

    sb = schemas.DirectorStoryboard.model_validate_json(
        (ws / "02_pedagogy" / "director_storyboard.json").read_text(encoding="utf-8")
    )
    with pytest.raises(RuntimeError, match="simulated post-mux verification failure"):
        assemble.assemble_lecture(ws, sb, quality="final", no_music=True, no_ponder_chime=True)

    assert existing_mp4.read_bytes() == sentinel
    leftover_tmps = list(out_dir.glob("lecture_final.tmp.*.mp4"))
    assert leftover_tmps == [], f"Leftover temp MP4(s) not cleaned up: {leftover_tmps}"


def test_cross_tier_metadata_and_offsets_guard_plus_header_only_wav_duration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify tier-scoped render_meta, cross-tier guards, header-only WAV dur & stereo RMS."""
    ws = _build_two_scene_workspace(tmp_path, overrun_s=0.0, scene2_color_graded=True)
    s1_id = "scene_01_trace23_hook"
    s2_id = "scene_02_kappa_trap"
    s1_dir = ws / "04_scenes" / s1_id
    s2_dir = ws / "04_scenes" / s2_id

    sb = schemas.DirectorStoryboard.model_validate_json(
        (ws / "02_pedagogy" / "director_storyboard.json").read_text(encoding="utf-8")
    )

    # Case 1: Scene 1 has tier-scoped render_meta_final.json + stale draft legacy render_meta.json
    final_meta_text = (s1_dir / "render_meta.json").read_text(encoding="utf-8")
    (s1_dir / "render_meta_final.json").write_text(final_meta_text, encoding="utf-8")
    draft_meta_s1 = json.loads(final_meta_text)
    draft_meta_s1["quality"] = "draft_480p15"
    draft_meta_s1["mp4_sha256"] = "sha256:" + "d" * 64
    draft_meta_s1["color_graded"] = False
    (s1_dir / "render_meta.json").write_text(json.dumps(draft_meta_s1), encoding="utf-8")

    # Case 2: Scene 2 has ONLY cross-tier draft render_meta.json (no render_meta_final.json)
    # AND stale 15fps actual_beat_offsets.json with fake overrun!
    draft_meta_s2 = json.loads((s2_dir / "render_meta.json").read_text(encoding="utf-8"))
    draft_meta_s2["quality"] = "draft_480p15"
    draft_meta_s2["mp4_sha256"] = "sha256:" + "e" * 64
    draft_meta_s2["color_graded"] = False
    (s2_dir / "render_meta.json").write_text(json.dumps(draft_meta_s2), encoding="utf-8")

    stale_draft_offsets = schemas.ActualBeatOffsets.model_validate(
        {
            "schema_version": "1.0",
            "scene_id": s2_id,
            "fps": 15,
            "planned_total_s": 5.0,
            "actual_total_s": 6.2,
            "has_overrun": True,
            "total_overrun_s": 1.2,
            "max_overrun_s": 1.2,
            "beats": [
                {
                    "beat_id": "s02_b01",
                    "planned_start_s": 0.0,
                    "planned_end_s": 5.0,
                    "actual_start_s": 0.0,
                    "actual_end_s": 6.2,
                    "overrun_s": 1.2,
                    "cue_misses": [],
                }
            ],
        }
    )
    schemas.save_json_atomic(s2_dir / "actual_beat_offsets.json", stale_draft_offsets)

    # Guard: build_reconciled_timeline must NEVER invoke full-WAV RMS sample loop!
    def _forbid_rms(_path: Path) -> tuple[float, float]:
        raise AssertionError(
            "_wav_duration_and_rms_dbfs must NOT be called in build_reconciled_timeline"
        )

    monkeypatch.setattr(assemble, "_wav_duration_and_rms_dbfs", _forbid_rms)
    wav_dur_calls: list[Path] = []
    real_wav_dur = assemble._wav_duration_s

    def _spy_wav_dur(path: Path) -> float:
        wav_dur_calls.append(path)
        return real_wav_dur(path)

    monkeypatch.setattr(assemble, "_wav_duration_s", _spy_wav_dur)

    tl = assemble.build_reconciled_timeline(ws, sb, quality="final")

    # All beats had chunk_audio_start_s/end_s -> ZERO WAV opens!
    assert wav_dur_calls == []

    # Scene 1 resolved tier-scoped render_meta_final.json cleanly
    assert tl.scenes[0].render_meta is not None
    assert tl.scenes[0].render_meta.quality == "final_1080p30"

    # Scene 2 ignored cross-tier render_meta.json AND stale 15fps actual_beat_offsets.json
    assert tl.scenes[1].render_meta is None
    assert tl.scenes[1].has_overrun is False
    assert any("cross-tier render_meta.json" in w and s2_id in w for w in tl.warnings)
    assert any("actual_beat_offsets.json" in w and "fps=15" in w for w in tl.warnings)

    # Also verify same-fps stale offsets whose actual_total_s mismatches video nb_frames are ignored
    stale_frames_offsets = stale_draft_offsets.model_copy(
        update={"fps": 30, "actual_total_s": 8.0, "total_overrun_s": 3.0, "max_overrun_s": 3.0}
    )
    schemas.save_json_atomic(s2_dir / "actual_beat_offsets.json", stale_frames_offsets)
    tl_stale_frames = assemble.build_reconciled_timeline(ws, sb, quality="final")
    assert tl_stale_frames.scenes[1].has_overrun is False
    assert any("offsets expect 240 frames" in w and s2_id in w for w in tl_stale_frames.warnings)
    # Restore original stale_draft_offsets for the project.json hash assertion below
    schemas.save_json_atomic(s2_dir / "actual_beat_offsets.json", stale_draft_offsets)

    # Verify _update_project_manifest_after_assembly hashes final_1080p30.mp4 directly for Scene 2
    fake_out = ws / "05_output" / "lecture_final.mp4"
    fake_out.parent.mkdir(parents=True, exist_ok=True)
    fake_out.write_bytes(b"mp4-bytes")
    assemble._update_project_manifest_after_assembly(
        ws,
        quality="final",
        output_mp4_path=fake_out,
        timeline=tl,
        music_bed_path=None,
        target_lufs=-14.0,
    )
    proj = schemas.load_project_manifest(ws / "project.json")
    expected_hash = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=[
            (s1_id, schemas.file_sha256(s1_dir / "final_1080p30.mp4")),
            (s2_id, schemas.file_sha256(s2_dir / "final_1080p30.mp4")),
        ],
        audio_manifest_hashes=[
            (s1_id, schemas.file_sha256_or_none(ws / "03_audio" / f"{s1_id}_audio_manifest.json")),
            (s2_id, schemas.file_sha256_or_none(ws / "03_audio" / f"{s2_id}_audio_manifest.json")),
        ],
        beat_offset_hashes=[
            (s1_id, schemas.file_sha256_or_none(s1_dir / "actual_beat_offsets.json")),
            (s2_id, schemas.file_sha256_or_none(s2_dir / "actual_beat_offsets.json")),
        ],
        music_cfg_hash=schemas.canonical_sha256({"music_enabled": False, "music_bed_sha256": None}),
        target_lufs=-14.0,
        quality="final",
    )
    assert proj.stages.assembly_final.input_hash == expected_hash

    # Verify stereo WAV works cleanly in _wav_duration_and_rms_dbfs (wf.getnchannels inside with)
    monkeypatch.undo()
    stereo_wav = _make_music_bed_48k(tmp_path / "stereo_check.wav", duration_s=0.5)
    dur_s, rms_dbfs = assemble._wav_duration_and_rms_dbfs(stereo_wav)
    assert abs(dur_s - 0.5) < 1e-4
    assert -40.0 < rms_dbfs < -10.0


@pytest.mark.parametrize(
    "bad_key", ["input_i", "input_tp", "input_lra", "input_thresh", "target_offset"]
)
@pytest.mark.parametrize("bad_val", ["-inf", "inf", "nan", ""])
def test_loudnorm_non_finite_guard_checks_all_five_pass1_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_key: str,
    bad_val: str,
) -> None:
    """Non-finite values in ANY of the 5 Pass-1 loudnorm keys must safely bypass Pass 2."""
    stats = {
        "input_i": "-18.20",
        "input_tp": "-1.50",
        "input_lra": "4.30",
        "input_thresh": "-28.40",
        "target_offset": "0.12",
    }
    assert assemble._loudnorm_stats_are_finite(stats) is True

    bad_stats = {**stats, bad_key: bad_val}
    assert assemble._loudnorm_stats_are_finite(bad_stats) is False

    cmds: list[list[str]] = []

    def _fake_run_cmd(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds.append(cmd)
        if len(cmds) == 1:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout="",
                stderr=json.dumps(bad_stats),
            )
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(assemble, "_run_cmd", _fake_run_cmd)
    res = assemble.run_two_pass_loudnorm(
        tmp_path / "pre_master.wav",
        tmp_path / "master_audio.m4a",
    )
    assert res["mode"] == "silent_bypass"
    assert res["pass2"] is None
    assert len(cmds) == 2
    # Second command must be direct AAC encode, NOT Pass-2 loudnorm
    assert not any("measured_I=" in arg for arg in cmds[1])
