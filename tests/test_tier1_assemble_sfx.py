"""Tests for V4 Tier 1 D-minor micro-SFX bus & upgraded D5+A5 Pause & Ponder chime in assemble.py."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import assemble
import schemas

SAMPLE_SHA = "sha256:" + "b" * 64


# ---------------------------------------------------------------------------
# Local Test Helpers ($0, Real FFmpeg & Bundled assets/sfx/*.wav)
# ---------------------------------------------------------------------------


def _make_canonical_scene_mp4(
    out_path: Path,
    *,
    duration_s: float,
    color: str = "0x102030",
    fps: int = 30,
    width: int = 1920,
    height: int = 1080,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    timescale = 30000 if fps == 30 else 15000
    level = "4.1" if fps == 30 else "3.1"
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
        level,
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
    base_freq: float = 195.0,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sr = 24_000
    nframes = round(duration_s * sr)
    t = np.arange(nframes, dtype=np.float64) / float(sr)
    env = 0.65 + 0.35 * np.sin(2.0 * np.pi * 3.5 * t)
    sig = (
        0.55 * np.sin(2.0 * np.pi * base_freq * t)
        + 0.30 * np.sin(2.0 * np.pi * (base_freq * 2.0) * t)
        + 0.15 * np.sin(2.0 * np.pi * (base_freq * 3.5) * t)
    )
    pcm = np.clip(np.rint(32767.0 * amplitude * env * sig), -32767, 32767).astype("<i2")
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return out_path


def _make_silent_wav_48k_stereo(out_path: Path, *, total_samples: int) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    zeros = np.zeros((total_samples, 2), dtype="<i2")
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(assemble.MASTER_SAMPLE_RATE)
        wf.writeframes(zeros.tobytes())
    return out_path


def _make_music_bed_48k(out_path: Path, *, duration_s: float) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sr = 48_000
    nframes = round(duration_s * sr)
    t = np.arange(nframes, dtype=np.float64) / float(sr)
    amp = 32767.0 * 0.10
    left = np.rint(
        amp * (0.6 * np.sin(2.0 * np.pi * 146.83 * t) + 0.4 * np.sin(2.0 * np.pi * 220.0 * t))
    ).astype("<i2")
    right = np.rint(
        amp * (0.6 * np.sin(2.0 * np.pi * 174.61 * t) + 0.4 * np.sin(2.0 * np.pi * 293.66 * t))
    ).astype("<i2")
    stereo = np.stack([left, right], axis=1)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return out_path


def _read_wav_stereo_float32(wav_path: Path) -> tuple[int, np.ndarray]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 3:
        # 24-bit signed little-endian PCM (pcm_s24le from FFmpeg pre_master_48k.wav)
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        vals = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        vals = np.where(vals >= 0x800000, vals - 0x1000000, vals)
        data = vals.astype(np.float32) / 8388608.0
    else:
        raise ValueError(f"Unsupported sample width {sw}")
    return sr, data.reshape(-1, nch)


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


def _make_minimal_timeline(
    workspace: Path,
    *,
    scene_durations_s: list[tuple[str, float]],
    fps: int = 30,
    ponder_beats: dict[str, list[tuple[float, float]]] | None = None,
) -> assemble.ReconciledTimeline:
    """Construct a lightweight in-memory ReconciledTimeline without rendering MP4s."""
    ponder_map = ponder_beats or {}
    spf = assemble.MASTER_SAMPLE_RATE // fps
    scenes: list[assemble.ReconciledScene] = []
    cum_frames = 0
    for idx, (sid, dur_s) in enumerate(scene_durations_s, start=1):
        n_frames = round(dur_s * fps)
        sb_scene = schemas.StoryboardScene.model_validate(
            {
                "scene_id": sid,
                "scene_index": idx,
                "act": "act1_hook" if idx == 1 else "act2_toy_sandbox",
                "title": f"Scene {idx}",
                "chapter_marker_label": f"Chapter {idx}",
                "music_mood": "curiosity",
                "visual_modality": "manim",
                "estimated_duration_sec": dur_s,
                "active_palette_keys": ["BLUE"],
                "source_grounding": {"source_pages": [1]},
                "canvas_entry_state": "blank",
                "canvas_exit_state": "done",
                "audio_manifest_ref": f"03_audio/{sid}_audio_manifest.json",
                "beats": [
                    {
                        "beat_id": f"s{idx:02d}_b01",
                        "tts_chunk_id": f"s{idx:02d}_chunk_01",
                        "pedagogical_intent": "Test beat",
                        "audio_track": {
                            "spoken_text": "Hello world.",
                            "caption_text": "Hello world.",
                            "style_cue": "exposition",
                            "visual_hold_s": 0.0,
                            "pause_and_ponder": False,
                            "estimated_speech_sec": 1.0,
                        },
                        "visual_track": {
                            "on_screen_text_max_words": 4,
                            "visual_events": [{"trigger": "beat_start", "action": "FadeIn"}],
                        },
                    }
                ],
            }
        )
        audio_manifest = schemas.SceneAudioManifest.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": sid,
                "fps": 30,
                "sample_rate": 24000,
                "total_frames": round(dur_s * 30),
                "total_scene_duration_s": dur_s,
                "beats": [
                    {
                        "beat_id": f"s{idx:02d}_b01",
                        "tts_chunk_id": f"s{idx:02d}_chunk_01",
                        "audio_file": f"03_audio/{sid}/chunk.wav",
                        "style_cue": "exposition",
                        "timeline_start_s": 0.0,
                        "speech_start_s": 0.0,
                        "speech_end_s": min(1.0, dur_s),
                        "visual_hold_s": max(0.0, dur_s - min(1.0, dur_s)),
                        "pause_and_ponder": False,
                        "timeline_end_s": dur_s,
                        "spoken_text": "Hello world.",
                        "caption_text": "Hello world.",
                        "cues": {},
                        "words": [],
                        "caption_words": [],
                    }
                ],
            }
        )
        probe = assemble.VideoStreamProbe(
            path=workspace
            / "04_scenes"
            / sid
            / ("final_1080p30.mp4" if fps == 30 else "draft_480p15.mp4"),
            codec_name="h264",
            profile="High",
            pix_fmt="yuv420p",
            width=1920 if fps == 30 else 854,
            height=1080 if fps == 30 else 480,
            r_frame_rate=f"{fps}/1",
            fps=float(fps),
            time_base="1/30000" if fps == 30 else "1/15000",
            color_primaries="bt709",
            nb_frames=n_frames,
            duration_s=dur_s,
            has_audio=False,
        )
        r_beats: list[assemble.ReconciledBeat] = []
        for b_idx, (sp_start, sp_end) in enumerate(ponder_map.get(sid, []), start=1):
            r_beats.append(
                assemble.ReconciledBeat(
                    beat_id=f"s{idx:02d}_b{b_idx:02d}",
                    tts_chunk_id=f"s{idx:02d}_chunk_01",
                    audio_file=f"03_audio/{sid}/chunk.wav",
                    style_cue="puzzle",
                    chunk_audio_start_s=0.0,
                    chunk_audio_end_s=max(0.1, sp_end - sp_start),
                    chunk_rms_dbfs=-18.0,
                    planned_timeline_start_s=sp_start,
                    planned_timeline_end_s=min(dur_s, sp_end + 2.0),
                    effective_timeline_start_s=sp_start,
                    effective_timeline_end_s=min(dur_s, sp_end + 2.0),
                    effective_speech_start_s=sp_start,
                    effective_speech_end_s=sp_end,
                    visual_hold_s=2.0,
                    pause_and_ponder=True,
                    overrun_s=0.0,
                    delta_s=0.0,
                    spoken_text="Think about this.",
                    caption_text="Think about this.",
                    cues={},
                    words=[],
                    caption_words=[],
                )
            )
        scenes.append(
            assemble.ReconciledScene(
                scene=sb_scene,
                audio_manifest=audio_manifest,
                video_probe=probe,
                render_meta=None,
                has_overrun=False,
                total_overrun_s=0.0,
                max_overrun_s=0.0,
                scene_frames=n_frames,
                global_start_frame=cum_frames,
                global_end_frame=cum_frames + n_frames,
                fps=fps,
                beats=r_beats,
            )
        )
        cum_frames += n_frames

    return assemble.ReconciledTimeline(
        quality="final" if fps == 30 else "draft",
        fps=fps,
        samples_per_frame=spf,
        total_frames=cum_frames,
        scenes=scenes,
    )


def _write_sfx_manifest(
    workspace: Path,
    scene_id: str,
    events: list[dict[str, Any]],
    *,
    fps: int = 30,
) -> Path:
    manifest = schemas.SfxEventManifest.model_validate(
        {
            "schema_version": "1.0",
            "scene_id": scene_id,
            "fps": fps,
            "events": events,
        }
    )
    out_path = workspace / "04_scenes" / scene_id / "sfx_events.json"
    return schemas.save_json_atomic(out_path, manifest)


def _build_real_two_scene_workspace(
    tmp_path: Path,
    *,
    quality: str = "final",
    enable_sfx_config: bool = True,
    scene2_ponder: bool = True,
) -> tuple[Path, schemas.DirectorStoryboard]:
    ws = tmp_path / f"ws_{quality}"
    ws.mkdir(parents=True)
    fps = 30 if quality == "final" else 15
    width, height = (1920, 1080) if quality == "final" else (854, 480)
    tier_name = "final_1080p30" if quality == "final" else "draft_480p15"
    now = datetime(2026, 12, 31, 0, 0, 0, tzinfo=UTC)

    schemas.save_project_manifest(
        schemas.ProjectManifest(
            book_id="evals_for_ai_engineers",
            chapter_id="ch04_sfx_test",
            chapter_title="SFX Bus Integration",
            created_at=now,
            updated_at=now,
            config=schemas.ProjectConfig(enable_sfx=enable_sfx_config),
        ),
        ws / "project.json",
    )

    s1_id = "scene_01_sfx_intro"
    s2_id = "scene_02_ponder_close"
    s1_text = "Let us trace how micro sound cues align on exact integer frames."
    s2_text = "Pause for a second and ask why D minor stays harmonically locked."

    sb = schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "evals_for_ai_engineers",
            "chapter_id": "ch04_sfx_test",
            "lesson_id": "ch04_sfx_test",
            "title": "Chapter 4: SFX Bus Integration",
            "running_example": "Trace #23",
            "target_duration_sec": 60,
            "is_vertical_slice": True,
            "scenes": [
                {
                    "scene_id": s1_id,
                    "scene_index": 1,
                    "act": "act1_hook",
                    "title": "Micro SFX Intro",
                    "chapter_marker_label": "Micro SFX Intro",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 5.0,
                    "active_palette_keys": ["BLUE"],
                    "source_grounding": {"source_pages": [1]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "card",
                    "audio_manifest_ref": f"03_audio/{s1_id}_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s01_b01",
                            "tts_chunk_id": "s01_chunk_01",
                            "pedagogical_intent": "Introduce SFX alignment",
                            "audio_track": {
                                "spoken_text": s1_text,
                                "caption_text": s1_text,
                                "style_cue": "exposition",
                                "visual_hold_s": 1.0,
                                "pause_and_ponder": False,
                                "estimated_speech_sec": 4.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 8,
                                "visual_events": [{"trigger": "beat_start", "action": "FadeIn"}],
                            },
                        }
                    ],
                },
                {
                    "scene_id": s2_id,
                    "scene_index": 2,
                    "act": "act7_synthesis_callback",
                    "title": "Ponder Close",
                    "chapter_marker_label": "Ponder Close",
                    "music_mood": "resolution",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 5.0,
                    "active_palette_keys": ["YELLOW"],
                    "source_grounding": {"source_pages": [2]},
                    "canvas_entry_state": "card",
                    "canvas_exit_state": "summary",
                    "audio_manifest_ref": f"03_audio/{s2_id}_audio_manifest.json",
                    "beats": [
                        {
                            "beat_id": "s02_b01",
                            "tts_chunk_id": "s02_chunk_01",
                            "pedagogical_intent": "Pause and ponder",
                            "audio_track": {
                                "spoken_text": s2_text,
                                "caption_text": s2_text,
                                "style_cue": "puzzle",
                                "visual_hold_s": 2.0,
                                "pause_and_ponder": scene2_ponder,
                                "estimated_speech_sec": 3.0,
                            },
                            "visual_track": {
                                "on_screen_text_max_words": 8,
                                "visual_events": [{"trigger": "beat_start", "action": "Highlight"}],
                            },
                        }
                    ],
                },
            ],
        }
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)

    for sid, txt, speech_s, hold_s, ponder, freq in (
        (s1_id, s1_text, 4.0, 1.0, False, 195.0),
        (s2_id, s2_text, 3.0, 2.0, scene2_ponder, 210.0),
    ):
        dur_s = speech_s + hold_s
        wav_rel = f"03_audio/{sid}/1111222233334444.wav"
        _make_speech_wav_24k(ws / wav_rel, duration_s=speech_s, base_freq=freq)
        toks = txt.split()
        step = speech_s / len(toks)
        words = [
            {"word": tok, "start_s": round(i * step, 4), "end_s": round((i + 1) * step, 4)}
            for i, tok in enumerate(toks)
        ]
        cap_words = [
            {"text": tok, "start_s": round(i * step, 4), "end_s": round((i + 1) * step, 4)}
            for i, tok in enumerate(toks)
        ]
        manifest = schemas.SceneAudioManifest.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": sid,
                "fps": 30,
                "sample_rate": 24000,
                "total_frames": round(dur_s * 30),
                "total_scene_duration_s": dur_s,
                "beats": [
                    {
                        "beat_id": f"{sid[:3]}_b01",
                        "tts_chunk_id": f"{sid[:3]}_chunk_01",
                        "audio_file": wav_rel,
                        "style_cue": "puzzle" if ponder else "exposition",
                        "chunk_audio_start_s": 0.0,
                        "chunk_audio_end_s": speech_s,
                        "chunk_rms_dbfs": -18.0,
                        "timeline_start_s": 0.0,
                        "speech_start_s": 0.0,
                        "speech_end_s": speech_s,
                        "visual_hold_s": hold_s,
                        "pause_and_ponder": ponder,
                        "timeline_end_s": dur_s,
                        "spoken_text": txt,
                        "caption_text": txt,
                        "cues": {},
                        "words": words,
                        "caption_words": cap_words,
                    }
                ],
            }
        )
        schemas.save_json_atomic(ws / "03_audio" / f"{sid}_audio_manifest.json", manifest)

        mp4_path = _make_canonical_scene_mp4(
            ws / "04_scenes" / sid / f"{tier_name}.mp4",
            duration_s=dur_s,
            fps=fps,
            width=width,
            height=height,
        )
        rm = schemas.RenderMeta.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": sid,
                "quality": tier_name,
                "artifact_path": f"04_scenes/{sid}/{tier_name}.mp4",
                "code_hash": SAMPLE_SHA,
                "render_input_hash": SAMPLE_SHA,
                "mp4_sha256": schemas.file_sha256(mp4_path),
                "color_graded": True,
                "saturation": 1.04,
                "stream_spec": {
                    "codec": "h264",
                    "profile": "High",
                    "level": 41 if fps == 30 else 31,
                    "width": width,
                    "height": height,
                    "fps": float(fps),
                    "pix_fmt": "yuv420p",
                    "video_track_timescale": 30000 if fps == 30 else 15000,
                    "color_space": "bt709",
                    "has_audio": False,
                    "duration_s": dur_s,
                    "frame_count": round(dur_s * fps),
                },
                "geometry_passed": True,
                "geometry_error_count": 0,
                "has_timing_overrun": False,
                "max_overrun_s": 0.0,
                "contact_sheet_paths": [],
                "render_wall_s": 1.0,
            }
        )
        schemas.save_json_atomic(ws / "04_scenes" / sid / f"render_meta_{quality}.json", rm)

    _make_music_bed_48k(ws / "03_audio" / "music_bed_48k.wav", duration_s=10.0)
    return ws, sb


# ---------------------------------------------------------------------------
# 1. Sample-Exact 30fps & 15fps Placement + Volume Scaling
# ---------------------------------------------------------------------------


def test_build_sfx_bus_exact_sample_placement_30fps_and_15fps(tmp_path: Path) -> None:
    """Verify exact sample offsets for fps=30 final, fps=15 draft, cross-fps, and volume_db."""
    # Case A: 30 fps (final), 2 scenes of 3.0s each -> 6.0s = 288,000 samples
    ws30 = tmp_path / "ws30"
    ws30.mkdir()
    tl30 = _make_minimal_timeline(
        ws30,
        scene_durations_s=[("scene_01_alpha", 3.0), ("scene_02_beta", 3.0)],
        fps=30,
    )
    # Scene 1 frame 30 -> 1.000s = 48,000 samples (pop_reveal, -6 dB)
    # Scene 2 frame 45 -> (90 + 45) * 1600 = 216,000 samples = 4.500s (pop_reveal, +6 dB)
    _write_sfx_manifest(
        ws30,
        "scene_01_alpha",
        [{"frame": 30, "cue_name": "pop_reveal", "volume_db": -6.0}],
        fps=30,
    )
    _write_sfx_manifest(
        ws30,
        "scene_02_beta",
        [{"frame": 45, "cue_name": "pop_reveal", "volume_db": 6.0}],
        fps=30,
    )

    bus_path, stats = assemble.build_sfx_bus_wav(
        ws30, tl30, enable_sfx=True, enable_ponder_chime=False
    )
    assert bus_path is not None and bus_path.is_file()
    assert stats["events_mixed"] == 2
    assert stats["events_dropped_rate_limit"] == 0

    sr, stereo = _read_wav_stereo_float32(bus_path)
    assert sr == 48_000
    assert stereo.shape == (288_000, 2)
    assert np.array_equal(stereo[:, 0], stereo[:, 1])

    # Strictly silent before first cue at sample 48,000
    assert float(np.max(np.abs(stereo[:48_000]))) == 0.0
    peak_s1 = float(np.max(np.abs(stereo[48_000 : 48_000 + 3840])))
    peak_s2 = float(np.max(np.abs(stereo[216_000 : 216_000 + 3840])))
    assert peak_s1 > 0.005
    assert peak_s2 > peak_s1
    # +6 dB vs -6 dB = 12 dB difference -> ~3.98x amplitude ratio
    ratio = peak_s2 / peak_s1
    assert 3.7 <= ratio <= 4.3, f"Expected ~3.98x amplitude ratio for +12dB delta, got {ratio:.3f}"

    # Case B: 15 fps (draft), 2 scenes of 4.0s each -> 8.0s = 384,000 samples
    ws15 = tmp_path / "ws15"
    ws15.mkdir()
    tl15 = _make_minimal_timeline(
        ws15,
        scene_durations_s=[("scene_01_alpha", 4.0), ("scene_02_beta", 4.0)],
        fps=15,
    )
    # Scene 1 authored at 15fps: frame 15 -> 15 * 3200 = 48,000 samples (1.0s)
    # Scene 2 authored at 30fps: frame 60 -> scaled to 30 frames @ 15fps -> (60+30)*3200 = 288,000 (6.0s)
    _write_sfx_manifest(
        ws15,
        "scene_01_alpha",
        [{"frame": 15, "cue_name": "lock_click", "volume_db": 0.0}],
        fps=15,
    )
    _write_sfx_manifest(
        ws15,
        "scene_02_beta",
        [{"frame": 60, "cue_name": "lock_click", "volume_db": 0.0}],
        fps=30,
    )

    bus15_path, stats15 = assemble.build_sfx_bus_wav(
        ws15, tl15, enable_sfx=True, enable_ponder_chime=False
    )
    assert bus15_path is not None and bus15_path.is_file()
    assert stats15["events_mixed"] == 2
    sr15, stereo15 = _read_wav_stereo_float32(bus15_path)
    assert sr15 == 48_000
    assert stereo15.shape == (384_000, 2)
    assert float(np.max(np.abs(stereo15[:48_000]))) == 0.0
    assert float(np.max(np.abs(stereo15[48_000 : 48_000 + 2640]))) > 0.01
    assert float(np.max(np.abs(stereo15[200_000:288_000]))) == 0.0
    assert float(np.max(np.abs(stereo15[288_000 : 288_000 + 2640]))) > 0.01


# ---------------------------------------------------------------------------
# 2. Rate-Limiter Safety Caps: 450 ms Refractory & <= 12 Events/Minute
# ---------------------------------------------------------------------------


def test_sfx_rate_limiter_450ms_refractory_and_priority_replacement(tmp_path: Path) -> None:
    """Enforce 450 ms refractory spacing, <=100 ms high-priority replacement, and chime protection."""
    ws = tmp_path / "ws_refractory"
    ws.mkdir()
    tl = _make_minimal_timeline(ws, scene_durations_s=[("scene_01_dense", 8.0)], fps=30)

    # Frame timeline (30fps, 1 frame = 33.33ms):
    # - f=30 (1.00s): tick_soft (prio 3) -> ACCEPT
    # - f=36 (1.20s, +200ms): pop_reveal (prio 3) -> DROP (refractory)
    # - f=60 (2.00s): tick_soft (prio 3) -> ACCEPT
    # - f=62 (2.067s, +67ms <= 100ms): bloom_formula (prio 1) -> REPLACE tick_soft (1 refractory drop)
    # - f=90 (3.00s): tick_soft (prio 3) -> ACCEPT
    # - f=99 (3.30s, +300ms): chime_ponder (prio 1) -> REPLACE tick_soft (chime never dropped)
    # - f=150 (5.00s): lock_click -> ACCEPT
    # - f=164 (5.467s, +467ms >= 450ms): lock_click -> ACCEPT
    _write_sfx_manifest(
        ws,
        "scene_01_dense",
        [
            {"frame": 30, "cue_name": "tick_soft"},
            {"frame": 36, "cue_name": "pop_reveal"},
            {"frame": 60, "cue_name": "tick_soft"},
            {"frame": 62, "cue_name": "bloom_formula"},
            {"frame": 90, "cue_name": "tick_soft"},
            {"frame": 99, "cue_name": "chime_ponder"},
            {"frame": 150, "cue_name": "lock_click"},
            {"frame": 164, "cue_name": "lock_click"},
        ],
        fps=30,
    )

    bus_path, stats = assemble.build_sfx_bus_wav(ws, tl, enable_sfx=True, enable_ponder_chime=False)
    assert bus_path is not None
    assert stats["events_total"] == 8
    assert stats["events_mixed"] == 5
    assert stats["events_dropped_refractory"] == 3
    assert stats["events_dropped_density"] == 0
    assert stats["events_dropped_rate_limit"] == 3
    assert any("SFX rate limiter dropped 3 event(s)" in w for w in tl.warnings)

    # Confirm chime_ponder at f=99 (158,400 samples) survived and has energy around 3.5s
    _sr, stereo = _read_wav_stereo_float32(bus_path)
    assert float(np.max(np.abs(stereo[158_400 + 12_000 : 158_400 + 36_000]))) > 0.005


def test_sfx_rate_limiter_12_per_minute_density_cap_and_rolling_window(tmp_path: Path) -> None:
    """Enforce <= 12 non-chime cues per rolling 60 s window while keeping chime_ponder exempt."""
    ws = tmp_path / "ws_density"
    ws.mkdir()
    tl = _make_minimal_timeline(ws, scene_durations_s=[("scene_01_long", 90.0)], fps=30)

    # 18 pop_reveal events spaced 2.0s apart in [2s .. 36s] (all > 450ms apart) -> 12 kept, 6 dropped
    events: list[dict[str, Any]] = [
        {"frame": int((2 + 2 * i) * 30), "cue_name": "pop_reveal"} for i in range(18)
    ]
    # Pedagogical chime_ponder at t=38s must NOT be blocked by the 12/min non-chime cap
    events.append({"frame": 38 * 30, "cue_name": "chime_ponder"})
    # 2 events after the 60s rolling window moves past t=2s & t=4s -> both accepted
    events.append({"frame": 65 * 30, "cue_name": "whoosh_in"})
    events.append({"frame": 68 * 30, "cue_name": "whoosh_out"})

    _write_sfx_manifest(ws, "scene_01_long", events, fps=30)

    bus_path, stats = assemble.build_sfx_bus_wav(ws, tl, enable_sfx=True, enable_ponder_chime=False)
    assert bus_path is not None
    assert stats["events_total"] == 21
    assert stats["events_dropped_refractory"] == 0
    assert stats["events_dropped_density"] == 6
    assert stats["events_dropped_rate_limit"] == 6
    assert stats["events_mixed"] == 15  # 12 initial + 1 chime_ponder + 2 post-window
    assert any("density >12/min" in w for w in tl.warnings)


# ---------------------------------------------------------------------------
# 3. Upgraded D5+A5 Pause & Ponder Chime & 1.0s Double-Chime Guard
# ---------------------------------------------------------------------------


def test_ponder_chime_d5_a5_spectrum_and_no_double_chime_within_1s(tmp_path: Path) -> None:
    """Verify D5+A5 spectral lock (587.33 + 880.00 Hz) and 1.0s double-chime deduplication."""
    # Part A: Explicit chime_ponder within 1.0s of pause_and_ponder beat -> deduplicated (1 chime)
    ws_dedupe = tmp_path / "ws_dedupe"
    ws_dedupe.mkdir()
    tl_dedupe = _make_minimal_timeline(
        ws_dedupe,
        scene_durations_s=[("scene_01_ponder", 5.0)],
        fps=30,
        ponder_beats={"scene_01_ponder": [(0.0, 2.0)]},  # auto chime at 2.15s
    )
    # Explicit chime_ponder at frame 60 (2.00s, delta=0.15s <= 1.0s)
    _write_sfx_manifest(
        ws_dedupe,
        "scene_01_ponder",
        [{"frame": 60, "cue_name": "chime_ponder", "volume_db": 0.0}],
        fps=30,
    )
    bus_path, stats = assemble.build_sfx_bus_wav(
        ws_dedupe, tl_dedupe, enable_sfx=True, enable_ponder_chime=True
    )
    assert bus_path is not None
    assert stats["events_mixed"] == 1
    assert stats["scene_sfx_events_mixed"] == 1
    assert stats["ponder_chimes_mixed"] == 0
    assert stats["ponder_chimes_deduped"] == 1

    # Spectral check on sfx_bus_48k.wav: dominant peak at D5 (587.33 Hz), strong A5 (880.00 Hz)
    sr, stereo = _read_wav_stereo_float32(bus_path)
    seg = stereo[96_000 : 96_000 + 48_000, 0]
    freqs = np.fft.rfftfreq(len(seg), d=1.0 / sr)
    mag = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    dom_freq = float(freqs[int(np.argmax(mag))])
    assert abs(dom_freq - 587.33) <= 5.0, f"Expected D5 ~587.33 Hz, got {dom_freq:.2f} Hz"
    a5_mag = float(np.max(mag[(freqs >= 875.0) & (freqs <= 885.0)]))
    c5_mag = float(np.max(mag[(freqs >= 518.0) & (freqs <= 528.0)]))
    assert a5_mag > c5_mag * 5.0, "A5 harmonic (880 Hz) must dominate legacy C5 (523.25 Hz)"

    # Part B: Explicit chime_ponder > 1.0s away -> BOTH kept (zero false dedupe)
    ws_far = tmp_path / "ws_far"
    ws_far.mkdir()
    tl_far = _make_minimal_timeline(
        ws_far,
        scene_durations_s=[("scene_01_ponder", 6.0)],
        fps=30,
        ponder_beats={"scene_01_ponder": [(1.0, 3.0)]},  # auto chime at 3.15s
    )
    _write_sfx_manifest(
        ws_far,
        "scene_01_ponder",
        [{"frame": 15, "cue_name": "chime_ponder"}],  # 0.50s (delta=2.65s > 1.0s)
        fps=30,
    )
    bus_far, stats_far = assemble.build_sfx_bus_wav(
        ws_far, tl_far, enable_sfx=True, enable_ponder_chime=True
    )
    assert bus_far is not None
    assert stats_far["events_mixed"] == 2
    assert stats_far["scene_sfx_events_mixed"] == 1
    assert stats_far["ponder_chimes_mixed"] == 1
    assert stats_far["ponder_chimes_deduped"] == 0

    # Part C: Inline FFmpeg fallback in mix_pre_master (when sfx_bus_path=None) uses D5 + A5!
    ws_inline = tmp_path / "ws_inline"
    ws_inline.mkdir()
    tl_inline = _make_minimal_timeline(
        ws_inline,
        scene_durations_s=[("scene_01_inline", 4.0)],
        fps=30,
        ponder_beats={"scene_01_inline": [(0.0, 1.0)]},  # chime at 1.15s = 55,200 samples
    )
    voice_silent = _make_silent_wav_48k_stereo(
        ws_inline / "03_audio" / "voice_master_48k.wav",
        total_samples=tl_inline.total_samples,
    )
    pre_master = assemble.mix_pre_master(
        ws_inline,
        tl_inline,
        voice_silent,
        music_bed_path=None,
        enable_ponder_chime=True,
        sfx_bus_path=None,
    )
    sr_pm, stereo_pm = _read_wav_stereo_float32(pre_master)
    assert sr_pm == 48_000
    assert stereo_pm.shape == (tl_inline.total_samples, 2)
    chime_seg = stereo_pm[55_200 : 55_200 + 48_000, 0]
    pm_freqs = np.fft.rfftfreq(len(chime_seg), d=1.0 / sr_pm)
    pm_mag = np.abs(np.fft.rfft(chime_seg * np.hanning(len(chime_seg))))
    pm_dom = float(pm_freqs[int(np.argmax(pm_mag))])
    assert abs(pm_dom - 587.33) <= 5.0, (
        f"Inline fallback chime peak expected ~587.33 Hz, got {pm_dom:.2f} Hz"
    )
    pm_a5 = float(np.max(pm_mag[(pm_freqs >= 875.0) & (pm_freqs <= 885.0)]))
    pm_c5 = float(np.max(pm_mag[(pm_freqs >= 518.0) & (pm_freqs <= 528.0)]))
    assert pm_a5 > pm_c5 * 5.0, (
        "Inline fallback chime must use A5 (880 Hz), not legacy C5 (523.25 Hz)"
    )


# ---------------------------------------------------------------------------
# 4. Soft Clipping Headroom & Missing sfx_events.json Graceful Skip
# ---------------------------------------------------------------------------


def test_soft_clipping_headroom_and_missing_sfx_graceful_skip(tmp_path: Path) -> None:
    """Verify smooth headroom soft-clipping and zero-overhead skip when no sfx_events.json."""
    x = np.array([0.0, 0.5, -0.89, 0.95, 2.5, -10.0], dtype=np.float32)
    y = assemble._soft_clip_float32(x, knee=0.90, ceiling=0.98)
    assert np.allclose(y[:3], x[:3], atol=1e-6)
    assert float(np.max(np.abs(y))) < 0.98
    assert float(y[4]) > 0.90 and float(y[5]) < -0.90

    ws = tmp_path / "ws_empty"
    ws.mkdir()
    tl = _make_minimal_timeline(ws, scene_durations_s=[("scene_01_empty", 4.0)], fps=30)
    bus_path, stats = assemble.build_sfx_bus_wav(ws, tl, enable_sfx=True, enable_ponder_chime=True)
    assert bus_path is None
    assert stats["events_mixed"] == 0
    assert stats["events_dropped_rate_limit"] == 0
    assert not (ws / "03_audio" / "sfx_bus_48k.wav").exists()


# ---------------------------------------------------------------------------
# 5. End-to-End Real FFmpeg Assembly: Stream Copy, Loudnorm, Report & Hash Guard
# ---------------------------------------------------------------------------


def test_assemble_end_to_end_with_sfx_bus_stream_copy_loudnorm_and_hash(tmp_path: Path) -> None:
    """End-to-end 1080p30 assembly with SFX bus preserves -c:v copy, -14 LUFS, 0ms drift & DAG hash."""
    ws, _sb = _build_real_two_scene_workspace(tmp_path, quality="final", scene2_ponder=True)
    s1_id = "scene_01_sfx_intro"
    s2_id = "scene_02_ponder_close"

    # Scene 1: 3 spaced cues + 1 too-dense cue (100ms after cue 2) to exercise rate-limit drop
    sfx_path_s1 = _write_sfx_manifest(
        ws,
        s1_id,
        [
            {"frame": 15, "cue_name": "whoosh_in", "volume_db": 0.0, "beat_id": "s01_b01"},
            {"frame": 60, "cue_name": "pop_reveal", "volume_db": -2.0, "beat_id": "s01_b01"},
            {"frame": 63, "cue_name": "tick_soft", "volume_db": 0.0, "beat_id": "s01_b01"},
            {"frame": 105, "cue_name": "bloom_formula", "volume_db": 1.5, "beat_id": "s01_b01"},
        ],
        fps=30,
    )

    rc = assemble.main(["--workspace", str(ws), "--quality", "final"])
    assert rc == 0

    report = json.loads((ws / "05_output" / "assembly_report.json").read_text(encoding="utf-8"))
    assert report["used_stream_copy"] is True
    assert report["fallback_reasons"] == []
    assert report["sfx_enabled"] is True
    assert report["ponder_chime_enabled"] is True
    # 3 scene SFX + 1 auto ponder chime on Scene 2 = 4 mixed; 1 refractory drop
    assert report["sfx_events_mixed"] == 4
    assert report["sfx_events_dropped_rate_limit"] == 1
    assert report["sfx_telemetry"]["scene_sfx_events_mixed"] == 3
    assert report["sfx_telemetry"]["ponder_chimes_mixed"] == 1
    assert report["sfx_telemetry"]["events_dropped_refractory"] == 1
    assert report["probe"]["av_sync_delta_s"] <= 0.10

    # Exact sample count on sfx_bus_48k.wav
    sfx_bus = ws / "03_audio" / "sfx_bus_48k.wav"
    assert sfx_bus.is_file()
    with wave.open(str(sfx_bus), "rb") as wf:
        assert wf.getframerate() == 48_000
        assert wf.getnchannels() == 2
        assert wf.getnframes() == report["total_frames"] * report["samples_per_frame"]

    # Real EBU R128 loudness measurement on final MP4
    loudness = _measure_mp4_loudness(ws / "05_output" / "lecture_final.mp4")
    measured_i = float(loudness["input_i"])
    measured_tp = float(loudness["input_tp"])
    assert -15.0 <= measured_i <= -13.0, f"Measured LUFS {measured_i} outside [-15, -13]"
    assert measured_tp <= -0.9, f"Measured True Peak {measured_tp} > -0.9 dBTP"

    # DAG hash MUST include sfx_events_hashes & enable_sfx=True when sfx_events.json exists
    proj_enabled = schemas.load_project_manifest(ws / "project.json")
    hash_with_sfx = proj_enabled.stages.assembly_final.input_hash
    assert hash_with_sfx is not None

    expected_with_sfx = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=[
            (s1_id, schemas.file_sha256(ws / "04_scenes" / s1_id / "final_1080p30.mp4")),
            (s2_id, schemas.file_sha256(ws / "04_scenes" / s2_id / "final_1080p30.mp4")),
        ],
        audio_manifest_hashes=[
            (s1_id, schemas.file_sha256_or_none(ws / "03_audio" / f"{s1_id}_audio_manifest.json")),
            (s2_id, schemas.file_sha256_or_none(ws / "03_audio" / f"{s2_id}_audio_manifest.json")),
        ],
        beat_offset_hashes=[
            (
                s1_id,
                schemas.file_sha256_or_none(ws / "04_scenes" / s1_id / "actual_beat_offsets.json"),
            ),
            (
                s2_id,
                schemas.file_sha256_or_none(ws / "04_scenes" / s2_id / "actual_beat_offsets.json"),
            ),
        ],
        music_cfg_hash=schemas.canonical_sha256(
            {
                "music_enabled": True,
                "music_bed_sha256": schemas.file_sha256(ws / "03_audio" / "music_bed_48k.wav"),
            }
        ),
        target_lufs=-14.0,
        quality="final",
        sfx_events_hashes=[
            (s1_id, schemas.file_sha256_or_none(sfx_path_s1)),
            (s2_id, None),
        ],
        enable_sfx=True,
    )
    assert hash_with_sfx == expected_with_sfx

    # Re-run with --no-sfx: disables SFX bus, cleans stale sfx_bus_48k.wav, invalidates DAG hash!
    rc_nosfx = assemble.main(["--workspace", str(ws), "--quality", "final", "--no-sfx"])
    assert rc_nosfx == 0
    report_nosfx = json.loads(
        (ws / "05_output" / "assembly_report.json").read_text(encoding="utf-8")
    )
    assert report_nosfx["sfx_enabled"] is False
    assert report_nosfx["sfx_events_mixed"] == 0
    assert report_nosfx["sfx_events_dropped_rate_limit"] == 0
    assert report_nosfx["used_stream_copy"] is True
    assert not sfx_bus.exists()

    proj_nosfx = schemas.load_project_manifest(ws / "project.json")
    hash_nosfx = proj_nosfx.stages.assembly_final.input_hash
    assert hash_nosfx != hash_with_sfx


def test_project_config_enable_sfx_false_and_v1_hash_parity_without_sfx_json(
    tmp_path: Path,
) -> None:
    """Verify project.config.enable_sfx=False default and bit-identical v1.0 hash without sfx_events.json."""
    ws, sb = _build_real_two_scene_workspace(
        tmp_path, quality="final", enable_sfx_config=False, scene2_ponder=False
    )
    s1_id = "scene_01_sfx_intro"
    s2_id = "scene_02_ponder_close"

    # Dry-run respects project.config.enable_sfx=False even without --no-sfx
    dry_report = assemble.assemble_lecture(ws, sb, quality="final", dry_run=True)
    assert dry_report["sfx_enabled"] is False

    # Full run with NO sfx_events.json anywhere -> v1.0 hash MUST remain bit-identical!
    rc = assemble.main(["--workspace", str(ws), "--quality", "final", "--no-music"])
    assert rc == 0

    report = json.loads((ws / "05_output" / "assembly_report.json").read_text(encoding="utf-8"))
    assert report["sfx_enabled"] is False
    assert report["sfx_events_mixed"] == 0
    assert report["sfx_events_dropped_rate_limit"] == 0

    proj = schemas.load_project_manifest(ws / "project.json")
    # Call compute_assembly_input_hash WITHOUT sfx_events_hashes / enable_sfx (v1.0 signature)
    expected_v1_hash = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=[
            (s1_id, schemas.file_sha256(ws / "04_scenes" / s1_id / "final_1080p30.mp4")),
            (s2_id, schemas.file_sha256(ws / "04_scenes" / s2_id / "final_1080p30.mp4")),
        ],
        audio_manifest_hashes=[
            (s1_id, schemas.file_sha256_or_none(ws / "03_audio" / f"{s1_id}_audio_manifest.json")),
            (s2_id, schemas.file_sha256_or_none(ws / "03_audio" / f"{s2_id}_audio_manifest.json")),
        ],
        beat_offset_hashes=[
            (s1_id, None),
            (s2_id, None),
        ],
        music_cfg_hash=schemas.canonical_sha256({"music_enabled": False, "music_bed_sha256": None}),
        target_lufs=-14.0,
        quality="final",
    )
    assert proj.stages.assembly_final.input_hash == expected_v1_hash


def test_assemble_draft_15fps_with_sfx_events(tmp_path: Path) -> None:
    """Verify --quality draft (fps=15) mixes sfx_events.json with lossless -c:v copy."""
    ws, _sb = _build_real_two_scene_workspace(tmp_path, quality="draft", scene2_ponder=False)
    _write_sfx_manifest(
        ws,
        "scene_01_sfx_intro",
        [
            {"frame": 15, "cue_name": "whoosh_in"},
            {"frame": 45, "cue_name": "lock_click"},
        ],
        fps=15,
    )
    rc = assemble.main(["--workspace", str(ws), "--quality", "draft", "--fast-draft", "--no-music"])
    assert rc == 0
    report = json.loads((ws / "05_output" / "assembly_report.json").read_text(encoding="utf-8"))
    assert report["fps"] == 15
    assert report["samples_per_frame"] == 3200
    assert report["used_stream_copy"] is True
    assert report["sfx_enabled"] is True
    assert report["sfx_events_mixed"] == 2
    assert (ws / "05_output" / "lecture_draft.mp4").is_file()


def test_sfx_bus_20min_performance_and_exact_length(tmp_path: Path) -> None:
    """Ensure pure-NumPy pre-mix for a 20-minute lecture completes rapidly with exact length."""
    ws = tmp_path / "ws_20min"
    ws.mkdir()
    tl = _make_minimal_timeline(ws, scene_durations_s=[("scene_01_full", 1200.0)], fps=30)
    # 40 well-spaced cues across 20 minutes (2 cues/min, well under 12/min)
    cues = [
        {"frame": int((10 + i * 29) * 30), "cue_name": "whoosh_in" if i % 2 == 0 else "pop_reveal"}
        for i in range(40)
    ]
    _write_sfx_manifest(ws, "scene_01_full", cues, fps=30)

    t0 = time.monotonic()
    bus_path, stats = assemble.build_sfx_bus_wav(ws, tl, enable_sfx=True, enable_ponder_chime=False)
    elapsed = time.monotonic() - t0
    assert bus_path is not None and bus_path.is_file()
    assert stats["events_mixed"] == 40
    assert stats["events_dropped_rate_limit"] == 0
    with wave.open(str(bus_path), "rb") as wf:
        assert wf.getframerate() == 48_000
        assert wf.getnchannels() == 2
        assert wf.getnframes() == 1200 * 48_000
    assert elapsed < 5.0, f"20-minute SFX pre-mix took {elapsed:.2f}s (expected fast NumPy pre-mix)"
