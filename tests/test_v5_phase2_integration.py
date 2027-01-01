"""Offline integration tests for V5 Phase 2 Wave 3-A pipeline wiring (V6 3-Theme calibrated).

Covers (100% offline, zero GEMINI_API_KEY, zero scipy):
  1. ``render_assets.py``:
     - Stage 2b ``data_ref`` (full path + shorthand slug) -> ``run_experiments.load_and_verify_experiment()``,
       ``data_ref_sha256`` reactivity & tamper rejection, ``window.__ctlData`` + ``data``/``data_payload``
       compat, and Stage 3 ``anchor_map`` -> clip-relative ``window.__ctlAnchors``.
     - ``omni_video`` producer dispatch (offline fallback + mocked live with ``strip_audio=False``
       extracting ``<asset_id>_ambient.wav`` while keeping slot MP4 silent ``-an``) & frame SHA caching.
     - ``normal_relight`` producer & ``render_normal_relight_clip()`` (30fps H.264 bt709 MP4,
       ``ambient >= 0.84``, ``peak <= 0.90``) + hard ``abs(depth_parallax_px) <= 6`` rejection across specs.
  2. ``render_scene.py``:
     - ``experiment_refs.json`` unlink pre-render + N4 cache hit + auto-invalidation when disk
       experiment artifact changes + deterministic V6 N4 hash when Phase 2 features inactive.
     - Real FFmpeg Step-4 ``book_unifier.cube`` 3D LUT (``lut3d`` black-floor lift ``[4,10,13]`` ->
       ``warm_chalkboard`` ``#19231F`` ``[25,35,31]`` & ``<= 0.90`` peak luma) + graceful ``lutrgb``
       fallback when ``lut3d`` absent + BT.709 stream parity & ``has_audio == False``.
  3. ``assemble.py``:
     - ``sfx_events.json`` ``ambient_clips[]`` 24-bit WAV mixing in silent pockets with multi-scene
       global offset + forced suppression & warning on ``> 0.05s`` spoken-narration overlap +
       bit-identical legacy ``compute_assembly_input_hash()`` when ``ambient_clips`` is empty.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import assemble
import ctl_tokens
import genmedia_assets
import render_assets as ra
import render_scene as rs
import run_experiments
import schemas

# ---------------------------------------------------------------------------
# Shared Synthetic Offline Fixtures & Helpers
# ---------------------------------------------------------------------------


def _write_solid_png(
    path: Path, rgb: tuple[int, int, int], size: tuple[int, int] = (160, 90)
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, rgb)
    img.save(path, format="PNG")
    return path


def _write_normal_map_png(path: Path, size: tuple[int, int] = (160, 90)) -> Path:
    """Write a smooth camera-space hemisphere normal map PNG (R=(1-nx)/2, G=(1+ny)/2, B=(1+nz)/2)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    xs = np.linspace(-0.7, 0.7, w, dtype=np.float32)[None, :]
    ys = np.linspace(0.7, -0.7, h, dtype=np.float32)[:, None]
    nx = np.broadcast_to(xs, (h, w))
    ny = np.broadcast_to(ys, (h, w))
    nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.05, 1.0))
    r = np.clip(np.rint(((1.0 - nx) * 0.5) * 255.0), 0, 255).astype(np.uint8)
    g = np.clip(np.rint(((1.0 + ny) * 0.5) * 255.0), 0, 255).astype(np.uint8)
    b = np.clip(np.rint(((1.0 + nz) * 0.5) * 255.0), 0, 255).astype(np.uint8)
    Image.fromarray(np.stack([r, g, b], axis=-1), mode="RGB").save(path, format="PNG")
    return path


def _make_bt709_mp4_from_image(
    img_path: Path,
    out_mp4: Path,
    *,
    duration_s: float = 1.0,
    fps: int = 30,
    with_audio: bool = False,
) -> Path:
    """Encode a deterministic H.264 BT.709 MP4 (optionally with a 440 Hz stereo audio track)."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-loop",
        "1",
        "-t",
        f"{duration_s:.3f}",
        "-r",
        str(fps),
        "-i",
        str(img_path),
    ]
    if with_audio:
        cmd.extend(
            [
                "-f",
                "lavfi",
                "-t",
                f"{duration_s:.3f}",
                "-i",
                "sine=frequency=440:sample_rate=48000",
            ]
        )
    cmd.extend(
        [
            "-vf",
            (
                "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
                "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
            ),
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-level:v",
            "4.1",
            "-crf",
            "10",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-fps_mode",
            "cfr",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_range",
            "tv",
            "-video_track_timescale",
            str(fps * 1000),
        ]
    )
    if with_audio:
        cmd.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(out_mp4))
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out_mp4


def _create_frozen_experiment(
    workspace: Path,
    exp_id: str = "ch4_kappa_sim",
    *,
    kappa_val: float = 0.795,
    precision_val: float = 0.882,
) -> schemas.ExperimentArtifact:
    """Write a valid SHA-256-verified Stage 2b ExperimentArtifact JSON under workspace."""
    exp_dir = workspace / "02_pedagogy" / "experiments"
    exp_dir.mkdir(parents=True, exist_ok=True)
    script_path = exp_dir / f"{exp_id}.py"
    script_path.write_text(
        f"def run_experiment(ctx):\n    return {{'metrics': {{'kappa': {kappa_val}}}}}\n",
        encoding="utf-8",
    )
    base_fields: dict[str, Any] = {
        "schema_version": "1.0",
        "exp_id": exp_id,
        "title": "Simulated Kappa Alignment Check",
        "hypothesis": "Explicit rubric raises Cohen's kappa cleanly above 0.70.",
        "domain": "ai_evals",
        "source_type": "deterministic_python_sim",
        "epistemic_disclosure_required": False,
        "disclosure_note": None,
        "script_path": f"02_pedagogy/experiments/{exp_id}.py",
        "script_sha256": schemas.file_sha256(script_path),
        "seed": 42,
        "prompts_sha256": None,
        "parameters": {"n_traces": 40, "threshold": 0.65},
        "metrics": {"kappa": kappa_val, "precision": precision_val, "fpr": 0.118},
        "traces": [
            {
                "id": "T01",
                "status": "PASS",
                "excerpt": "Filtered listings against stated cap.",
                "clash": "",
                "raters": ["M1: PASS", "M2: PASS", "M3: PASS"],
                "kappa": kappa_val,
                "precision": precision_val,
                "fpr": 0.118,
            }
        ],
        "series": {"p": [0.5, 0.75, 0.95], "kappa": [0.81, 0.62, 0.25]},
        "summary_tables": [],
        "sanity_assertions": [
            {"name": "kappa_in_range", "passed": True, "expected": "0..1", "actual": str(kappa_val)}
        ],
        "cost_ledger": {},
        "created_at": datetime.now(UTC).isoformat(),
    }
    art_sha = schemas.compute_experiment_artifact_sha256(base_fields)
    base_fields["artifact_sha256"] = art_sha
    artifact = schemas.ExperimentArtifact.model_validate(base_fields)
    schemas.save_json_atomic(exp_dir / f"{exp_id}.json", artifact)
    return artifact


def _write_scene_audio_manifest(
    workspace: Path,
    scene_id: str,
    *,
    beats: list[dict[str, Any]],
    fps: int = 30,
) -> Path:
    total_s = max(float(b["timeline_end_s"]) for b in beats)
    payload = {
        "schema_version": "1.0",
        "scene_id": scene_id,
        "fps": fps,
        "sample_rate": 24000,
        "total_frames": round(total_s * fps),
        "total_scene_duration_s": round(total_s, 6),
        "beats": beats,
    }
    out = workspace / "03_audio" / f"{scene_id}_audio_manifest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out


def _write_pcm_wav(
    path: Path,
    *,
    duration_s: float,
    freq_hz: float = 330.0,
    amplitude: float = 0.25,
    sample_rate: int = 48_000,
    channels: int = 2,
    sample_width: int = 3,
) -> Path:
    """Write a deterministic 16-bit or 24-bit PCM sine WAV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1, round(duration_s * sample_rate))
    t = np.arange(n_frames, dtype=np.float64) / float(sample_rate)
    tone = (amplitude * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float64)
    if channels == 2:
        stereo = np.stack([tone, tone], axis=1)
    else:
        stereo = tone[:, None]

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        if sample_width == 2:
            pcm = np.rint(np.clip(stereo, -0.99, 0.99) * 32767.0).astype("<i2")
            wf.writeframes(pcm.tobytes())
        elif sample_width == 3:
            pcm32 = np.rint(np.clip(stereo, -0.99, 0.99) * 8388607.0).astype("<i4")
            raw_u8 = pcm32.view(np.uint8).reshape(-1, 4)[:, :3]
            wf.writeframes(raw_u8.tobytes())
        else:
            raise ValueError(f"Unsupported sample_width={sample_width}")
    return path


def _read_wav_stereo_f32(path: Path) -> tuple[int, np.ndarray]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    assert sw == 2
    arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    return sr, arr.reshape(-1, nch)


# ---------------------------------------------------------------------------
# 1. render_assets.py: data_ref, __ctlData, __ctlAnchors, SHA Cache & Tamper
# ---------------------------------------------------------------------------


def test_data_ref_resolution_hash_reactivity_tamper_and_anchors(tmp_path: Path) -> None:
    """Verify data_ref full/shorthand verification, SHA reactivity, tamper error & Stage 3 anchors."""
    ws = tmp_path / "ch04_ws"
    scene_id = "scene_02_eval"
    scene_dir = ws / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)

    art1 = _create_frozen_experiment(ws, "ch4_kappa_sim", kappa_val=0.795)

    # Full workspace-relative path AND shorthand slug both resolve & verify identically
    spec_full = {
        "duration_s": 8.0,
        "data_ref": "02_pedagogy/experiments/ch4_kappa_sim.json",
        "data_payload": {"preserved_flag": True},
        "data": {"inline_override": "kept"},
    }
    spec_short = {
        "duration_s": 8.0,
        "data_ref": "ch4_kappa_sim",
        "data_payload": {"preserved_flag": True},
        "data": {"inline_override": "kept"},
    }
    d_full = ra.resolve_web_scene_data(spec_full, workspace_dir=ws, scene_dir=scene_dir)
    d_short = ra.resolve_web_scene_data(spec_short, workspace_dir=ws, scene_dir=scene_dir)
    assert d_full["exp_id"] == "ch4_kappa_sim"
    assert d_full["metrics"]["kappa"] == pytest.approx(0.795)
    assert d_full["artifact_sha256"] == art1.artifact_sha256
    assert d_full["experiment"]["artifact_sha256"] == art1.artifact_sha256
    # Existing data / data_payload handling stays 100% intact
    assert d_full["data_payload"] == {"preserved_flag": True}
    assert d_full["inline_override"] == "kept"
    assert d_full["data"] == {"inline_override": "kept"}
    assert d_full == d_short

    # expected_asset_spec_hash incorporates data_ref_sha256 & matches explicit kwarg
    asset_short = {
        "asset_id": "eval_replay",
        "producer": "html_motion",
        "template": "eval_harness_replay",
        "spec": {"duration_s": 6.0, "data_ref": "ch4_kappa_sim"},
    }
    h1 = ra.expected_asset_spec_hash(asset_short, workspace=ws, scene_dir=scene_dir)
    h1_explicit = ra.expected_asset_spec_hash(
        asset_short, workspace=ws, scene_dir=scene_dir, data_ref_sha256=art1.artifact_sha256
    )
    assert h1 == h1_explicit

    # Legacy asset without data_ref stays bit-identical to compute_asset_spec_hash without data_ref_sha256
    legacy_asset = {
        "asset_id": "legacy_card",
        "producer": "html_card",
        "template": "comparison_card",
        "spec": {"title": "Legacy", "left_title": "A", "right_title": "B"},
    }
    assert ra.expected_asset_spec_hash(legacy_asset, workspace=ws) == ra.expected_asset_spec_hash(
        legacy_asset, workspace=ws, data_ref_sha256=None
    )

    # Updating frozen experiment changes artifact_sha256 -> invalidates expected_asset_spec_hash!
    art2 = _create_frozen_experiment(ws, "ch4_kappa_sim", kappa_val=0.842)
    assert art2.artifact_sha256 != art1.artifact_sha256
    h2 = ra.expected_asset_spec_hash(asset_short, workspace=ws, scene_dir=scene_dir)
    assert h2 != h1

    # Tampering with metrics without updating artifact_sha256 MUST fail loudly!
    art_json_path = ws / "02_pedagogy" / "experiments" / "ch4_kappa_sim.json"
    tampered = json.loads(art_json_path.read_text(encoding="utf-8"))
    tampered["metrics"]["kappa"] = 0.999
    art_json_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")

    with pytest.raises(run_experiments.ExperimentIntegrityError):
        ra.resolve_web_scene_data(spec_short, workspace_dir=ws, scene_dir=scene_dir)
    with pytest.raises(run_experiments.ExperimentIntegrityError):
        ra.expected_asset_spec_hash(asset_short, workspace=ws, scene_dir=scene_dir)

    # Restore valid artifact & test Stage 3 anchor_map -> clip-relative window.__ctlAnchors
    _create_frozen_experiment(ws, "ch4_kappa_sim", kappa_val=0.842)
    _write_scene_audio_manifest(
        ws,
        scene_id,
        beats=[
            {
                "beat_id": "s02_b01",
                "tts_chunk_id": "s02_chunk_01",
                "audio_file": "03_audio/scene_02_eval/c1.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.2,
                "speech_end_s": 4.2,
                "visual_hold_s": 0.8,
                "timeline_end_s": 5.0,
                "spoken_text": "Setup beat.",
                "caption_text": "Setup beat.",
                "cues": {"intro": 1.0},
            },
            {
                "beat_id": "s02_b02",
                "tts_chunk_id": "s02_chunk_02",
                "audio_file": "03_audio/scene_02_eval/c2.wav",
                "timeline_start_s": 5.0,
                "speech_start_s": 5.2,
                "speech_end_s": 9.4,
                "visual_hold_s": 0.6,
                "timeline_end_s": 10.0,
                "spoken_text": "Reveal matrix and clash.",
                "caption_text": "Reveal matrix and clash.",
                "cues": {"reveal": 6.75, "clash": 8.50},
            },
            {
                "beat_id": "s02_b03",
                "tts_chunk_id": "s02_chunk_03",
                "audio_file": "03_audio/scene_02_eval/c3.wav",
                "timeline_start_s": 10.0,
                "speech_start_s": 10.2,
                "speech_end_s": 13.5,
                "visual_hold_s": 0.5,
                "timeline_end_s": 14.0,
                "spoken_text": "Verdict lands.",
                "caption_text": "Verdict lands.",
                "cues": {"verdict": 12.25},
            },
        ],
    )

    anchor_spec = {
        "duration_s": 9.0,
        "data_ref": "ch4_kappa_sim",
        "anchor_map": {
            "matrix_pop": "s02_b02:reveal",
            "clash_spot": "s02_b02:clash",
            "verdict_lock": "s02_b03:verdict",
        },
    }
    resolved_anchors = ra._resolve_web_scene_anchors(
        None,
        duration_s=9.0,
        fps=30,
        spec=anchor_spec,
        workspace_dir=ws,
        scene_dir=scene_dir,
    )
    # Earliest referenced beat is s02_b02 (timeline_start_s=5.0) -> clip-relative offsets!
    assert resolved_anchors["clip_start_s"] == pytest.approx(5.0)
    assert resolved_anchors["cues"]["matrix_pop"] == pytest.approx(1.75)
    assert resolved_anchors["cues"]["clash_spot"] == pytest.approx(3.50)
    assert resolved_anchors["cues"]["verdict_lock"] == pytest.approx(7.25)
    assert resolved_anchors["matrix_pop"] == pytest.approx(1.75)
    assert resolved_anchors["verdict_lock"] == pytest.approx(7.25)

    # Shifting audio manifest cue timestamp invalidates expected_asset_spec_hash!
    asset_with_anchors = {
        "asset_id": "eval_anchored",
        "producer": "html_motion",
        "template": "eval_harness_replay",
        "spec": anchor_spec,
    }
    ha1 = ra.expected_asset_spec_hash(asset_with_anchors, workspace=ws, scene_dir=scene_dir)
    _write_scene_audio_manifest(
        ws,
        scene_id,
        beats=[
            {
                "beat_id": "s02_b02",
                "tts_chunk_id": "s02_chunk_02",
                "audio_file": "03_audio/scene_02_eval/c2.wav",
                "timeline_start_s": 5.0,
                "speech_start_s": 5.2,
                "speech_end_s": 9.4,
                "visual_hold_s": 0.6,
                "timeline_end_s": 10.0,
                "spoken_text": "Reveal matrix and clash.",
                "caption_text": "Reveal matrix and clash.",
                "cues": {"reveal": 7.15, "clash": 8.50},
            },
            {
                "beat_id": "s02_b03",
                "tts_chunk_id": "s02_chunk_03",
                "audio_file": "03_audio/scene_02_eval/c3.wav",
                "timeline_start_s": 10.0,
                "speech_start_s": 10.2,
                "speech_end_s": 13.5,
                "visual_hold_s": 0.5,
                "timeline_end_s": 14.0,
                "spoken_text": "Verdict lands.",
                "caption_text": "Verdict lands.",
                "cues": {"verdict": 12.25},
            },
        ],
    )
    ha2 = ra.expected_asset_spec_hash(asset_with_anchors, workspace=ws, scene_dir=scene_dir)
    assert ha2 != ha1


# ---------------------------------------------------------------------------
# 2. render_assets.py: omni_video, normal_relight & depth_parallax_px Guard
# ---------------------------------------------------------------------------


def test_omni_video_dispatch_fallback_strip_audio_and_frame_hash(tmp_path: Path) -> None:
    """Verify omni_video compile_asset dispatch, fallback, strip_audio=False WAV & frame hash."""
    assert "omni_video" in ra.GENMEDIA_PRODUCERS
    assert "omni_video" in ra.MOTION_PRODUCERS
    assert not ra._is_stateless_batch_genmedia_eligible(
        {"asset_id": "m1", "producer": "omni_video", "spec": {"prompt": "morph"}}
    )

    ws = tmp_path / "ws_omni"
    assets_dir = ws / "04_scenes" / "scene_01_intro" / "assets"
    assets_dir.mkdir(parents=True)

    f0 = _write_solid_png(assets_dir / "plate_a.png", (16, 48, 72), size=(320, 180))
    _write_solid_png(assets_dir / "plate_b.png", (24, 96, 64), size=(320, 180))

    omni_spec = {
        "asset_id": "duplex_morph",
        "producer": "omni_video",
        "spec": {
            "omni_mode": "first_last_interp",
            "first_frame_asset": "plate_a",
            "last_frame_asset": "plate_b",
            "duration_s": 3.0,
            "resolution": "720p",
            "prompt": "Smooth warm chalkboard campus morph.",
        },
    }

    # 1. Offline fallback via no_genmedia=True produces silent H.264 bt709 MP4 + keyframe PNG
    h_before = ra.expected_asset_spec_hash(omni_spec, workspace=ws, assets_dir=assets_dir)
    rec, man, cached = ra.compile_asset(
        omni_spec,
        assets_dir=assets_dir,
        workspace_dir=ws,
        no_genmedia=True,
    )
    assert not cached
    assert rec.producer == "omni_video"
    assert rec.fallback_used is True
    assert rec.mp4_path is not None
    assert (assets_dir / "duplex_morph.mp4").is_file()
    assert (assets_dir / "duplex_morph_keyframe.png").is_file()
    assert man.spec_hash == h_before

    probe = rs.probe_video_stream(assets_dir / "duplex_morph.mp4")
    assert probe.has_audio is False
    assert probe.color_space == "bt709"

    # Second call with identical inputs hits content-addressed cache!
    rec2, _man2, cached2 = ra.compile_asset(
        omni_spec,
        assets_dir=assets_dir,
        workspace_dir=ws,
        no_genmedia=True,
    )
    assert cached2 is True
    assert rec2.spec_hash == rec.spec_hash

    # Mutating first_frame_asset pixels MUST change expected_asset_spec_hash & invalidate cache
    _write_solid_png(f0, (32, 64, 110), size=(320, 180))
    h_after = ra.expected_asset_spec_hash(omni_spec, workspace=ws, assets_dir=assets_dir)
    assert h_after != h_before

    # 2. Mocked live Omni clip WITH audio + strip_audio=False -> extracts <asset_id>_ambient.wav
    #    while keeping published slot MP4 strictly silent (has_audio=False)!
    audio_mp4 = _make_bt709_mp4_from_image(
        f0, tmp_path / "mock_omni_with_audio.mp4", duration_s=3.0, fps=30, with_audio=True
    )
    audio_mp4_bytes = audio_mp4.read_bytes()

    class _FakeInteractions:
        def create(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "id": "ix_omni_test_1",
                "outputs": [{"type": "video", "data": audio_mp4_bytes}],
                "usage": {"total_input_tokens": 100, "total_output_tokens": 50},
            }

    class _FakeClient:
        interactions = _FakeInteractions()

    omni_ambient_spec = {
        "asset_id": "cold_open_omni",
        "producer": "omni_video",
        "spec": {
            "omni_mode": "image_to_video",
            "first_frame_asset": "plate_a",
            "duration_s": 3.0,
            "resolution": "720p",
            "strip_audio": False,
            "prompt": "Subtle studio dolly push across warm chalkboard hall.",
        },
    }
    rec_live, man_live, cached_live = ra.compile_asset(
        omni_ambient_spec,
        assets_dir=assets_dir,
        workspace_dir=ws,
        no_genmedia=False,
        skip_vlm_qa=True,
        genmedia_client=_FakeClient(),
    )
    assert not cached_live
    assert rec_live.fallback_used is False
    slot_mp4 = assets_dir / "cold_open_omni.mp4"
    amb_wav = assets_dir / "cold_open_omni_ambient.wav"
    assert slot_mp4.is_file()
    assert amb_wav.is_file() and amb_wav.stat().st_size > 1000
    assert rs.probe_video_stream(slot_mp4).has_audio is False
    assert man_live.gate_b5_metrics.get("ambient_wav_path") is not None
    with wave.open(str(amb_wav), "rb") as wf:
        assert wf.getframerate() == 48_000
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 3  # pcm_s24le


def test_normal_relight_clip_and_depth_parallax_hard_guard(tmp_path: Path) -> None:
    """Verify normal_relight MP4 rendering (bt709, ambient>=0.84, peak<=0.90) and >6px hard ban."""
    ws = tmp_path / "ws_relight"
    assets_dir = ws / "04_scenes" / "scene_03_relight" / "assets"
    assets_dir.mkdir(parents=True)

    # Create matte green-slate (#19231F) + bright highlight base plate + smooth normal map
    base_arr = np.full((90, 160, 3), (25, 35, 31), dtype=np.uint8)
    base_arr[20:70, 50:110] = (245, 245, 245)  # bright region to test <=0.90 peak cap
    base_p = assets_dir / "hero_plate.png"
    Image.fromarray(base_arr, mode="RGB").save(base_p)
    norm_p = _write_normal_map_png(assets_dir / "hero_plate_normals.png", size=(160, 90))

    # 1. Hard depth_parallax_px > 6 rejection across ALL producers & direct helper!
    for bad_px in (6.1, 8, -7, 24.0):
        with pytest.raises(ValueError, match="depth_parallax_px"):
            ra.render_normal_relight_clip(
                base_p, norm_p, tmp_path / "bad.mp4", duration_s=0.5, depth_parallax_px=bad_px
            )
        with pytest.raises(ValueError, match="depth_parallax_px"):
            ra.expected_asset_spec_hash(
                {
                    "asset_id": "any_plate",
                    "producer": "editorial_plate",
                    "spec": {"prompt": "iso", "depth_parallax_px": bad_px},
                },
                workspace=ws,
            )
        with pytest.raises(ValueError, match="depth_parallax_px"):
            ra.compile_asset(
                {
                    "asset_id": "bad_motion",
                    "producer": "html_motion",
                    "template": "act_stinger_v2",
                    "spec": {"duration_s": 1.0, "depth_parallax_px": bad_px},
                },
                assets_dir=assets_dir,
                workspace_dir=ws,
            )

    # 2. Valid normal_relight asset via compile_asset (with depth_parallax_px=4 within +/-6px)
    relight_spec = {
        "asset_id": "hero_relit",
        "producer": "normal_relight",
        "spec": {
            "base_plate_asset": "hero_plate",
            "duration_s": 0.6,
            "fps": 30,
            "ambient": 0.40,  # deliberately below 0.84 -> must clamp >= 0.84!
            "peak_luma_cap": 0.96,  # deliberately above 0.90 -> must clamp <= 0.90!
            "depth_parallax_px": 4.0,
        },
    }
    rec, man, cached = ra.compile_asset(relight_spec, assets_dir=assets_dir, workspace_dir=ws)
    assert not cached
    assert rec.producer == "normal_relight"
    assert rec.mp4_path is not None
    mp4_path = assets_dir / "hero_relit.mp4"
    kf_path = assets_dir / "hero_relit_keyframe.png"
    assert mp4_path.is_file()
    assert kf_path.is_file()

    stream = rs.probe_video_stream(mp4_path)
    assert stream.has_audio is False
    assert stream.color_space == "bt709"
    assert stream.pix_fmt == "yuv420p"
    assert abs(stream.fps - 30.0) < 0.1
    assert stream.frame_count == 18

    # Check rendered keyframe obeys ambient >= 0.84 (no dark crush) AND peak luma <= 0.90!
    kf_rgb = np.asarray(Image.open(kf_path).convert("RGB"), dtype=np.float32) / 255.0
    luma = 0.2126 * kf_rgb[..., 0] + 0.7152 * kf_rgb[..., 1] + 0.0722 * kf_rgb[..., 2]
    assert float(luma.max()) <= 0.905
    # Corner dark pixel started at (25, 35, 31); with ambient >= 0.84, R >= 25*0.84 = 21.0
    assert float(kf_rgb[5, 5, 0] * 255.0) >= 20.0

    # Cache hit on identical second compile, cache miss when normal map changes
    _rec2, _man2, cached2 = ra.compile_asset(relight_spec, assets_dir=assets_dir, workspace_dir=ws)
    assert cached2 is True
    h1 = man.spec_hash
    _write_solid_png(norm_p, (128, 128, 255), size=(160, 90))
    h2 = ra.expected_asset_spec_hash(relight_spec, workspace=ws, assets_dir=assets_dir)
    assert h2 != h1


# ---------------------------------------------------------------------------
# 3. render_scene.py: experiment_refs.json N4 Invalidation & Step-4 book_unifier.cube
# ---------------------------------------------------------------------------


def test_render_scene_experiment_refs_n4_invalidation_and_legacy_hash_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify experiment_refs.json unlinking, cache hit, disk-change invalidation & V6 N4 parity."""
    ws = tmp_path / "ws_n4"
    scene_id = "scene_01_exp"
    scene_dir = ws / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)

    _write_scene_audio_manifest(
        ws,
        scene_id,
        beats=[
            {
                "beat_id": "s01_b01",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": f"03_audio/{scene_id}/c1.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.1,
                "speech_end_s": 0.8,
                "visual_hold_s": 0.2,
                "timeline_end_s": 1.0,
                "spoken_text": "Hello experiment.",
                "caption_text": "Hello experiment.",
                "cues": {},
            }
        ],
    )
    scene_py = scene_dir / "scene.py"
    scene_py.write_text(
        "from lecture_kit import LectureScene\n"
        "class SceneExp(LectureScene):\n"
        "    def build(self):\n"
        "        self.timeline.sync_beat('s01_b01')\n",
        encoding="utf-8",
    )

    art1 = _create_frozen_experiment(ws, "ch4_sim", kappa_val=0.71)
    sample_png = _write_solid_png(tmp_path / "raw_frame.png", (25, 35, 31), size=(320, 180))

    render_calls: list[dict[str, Any]] = []
    emit_exp_refs = {"active": False, "art": art1}

    class _PassLint:
        passed = True
        error_count = 0

        def to_dict(self) -> dict[str, Any]:
            return {"passed": True, "errors": []}

    monkeypatch.setattr(rs.lint_scene, "lint_file", lambda *a, **kw: _PassLint())

    def _fake_subprocess_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "-m" in cmd and "manim" in cmd:
            # Verify stale experiment_refs.json was unlinked right before Manim ran!
            assert not (scene_dir / "experiment_refs.json").exists()
            media_idx = cmd.index("--media_dir")
            media_dir = Path(cmd[media_idx + 1])
            out_dir = media_dir / "videos" / "scene" / "480p15"
            _make_bt709_mp4_from_image(sample_png, out_dir / "SceneExp.mp4", duration_s=0.5, fps=15)
            if emit_exp_refs["active"]:
                cur_art = emit_exp_refs["art"]
                schemas.save_json_atomic(
                    scene_dir / "experiment_refs.json",
                    {
                        "schema_version": "1.0",
                        "scene_id": scene_id,
                        "experiments": [
                            {
                                "exp_id": cur_art.exp_id,
                                "artifact_path": f"02_pedagogy/experiments/{cur_art.exp_id}.json",
                                "artifact_sha256": cur_art.artifact_sha256,
                            }
                        ],
                    },
                )
            render_calls.append({"cmd": cmd})
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_subprocess_run(cmd, **kwargs)

    real_subprocess_run = subprocess.run
    monkeypatch.setattr(rs.subprocess, "run", _fake_subprocess_run)

    # 1. Scene WITHOUT experiment_refs.json -> exact V6 warm_chalkboard N4 hash!
    r_leg = rs.render_single_scene(
        str(ws), scene_id, quality="draft", skip_qa_sheet=True, ensure_assets=False
    )
    assert r_leg["ok"] is True
    assert r_leg["cached"] is False
    assert len(render_calls) == 1
    expected_legacy_hash = schemas.compute_render_input_hash(
        code_sha256=schemas.file_sha256(scene_py),
        lecture_kit_sha256=schemas.file_sha256(SCRIPTS_DIR / "lecture_kit.py"),
        audio_manifest_sha256=schemas.file_sha256(
            ws / "03_audio" / f"{scene_id}_audio_manifest.json"
        ),
        assets_bundle_sha256=schemas.compute_assets_bundle_hash({}),
        fps=15,
        resolution=(854, 480),
        math_engine="typst",
        saturation_boost=1.04,
        quality="draft_480p15",
        enable_ambient_canvas=True,
        enable_bloom=False,
        scene_edge_fade_s=(0.25, 0.25),
        video_overlays_sha256=None,
        theme_sha256=ctl_tokens.theme_sha256("warm_chalkboard"),
    )
    assert r_leg["render_meta"]["render_input_hash"] == expected_legacy_hash

    # 2. Scene WITH experiment_refs.json: force render -> stores experiment_refs_sha256
    emit_exp_refs["active"] = True
    r1 = rs.render_single_scene(
        str(ws), scene_id, quality="draft", skip_qa_sheet=True, ensure_assets=False, force=True
    )
    assert r1["ok"] is True and r1["cached"] is False
    assert len(render_calls) == 2
    h_exp1 = r1["render_meta"]["render_input_hash"]
    assert h_exp1 != expected_legacy_hash

    # 3. Unchanged experiment -> clean N4 cache HIT!
    r2 = rs.render_single_scene(
        str(ws), scene_id, quality="draft", skip_qa_sheet=True, ensure_assets=False
    )
    assert r2["ok"] is True and r2["cached"] is True
    assert len(render_calls) == 2

    # 4. Re-running experiment updates disk artifact_sha256 -> automatic N4 cache MISS & re-render!
    art2 = _create_frozen_experiment(ws, "ch4_sim", kappa_val=0.88)
    assert art2.artifact_sha256 != art1.artifact_sha256
    emit_exp_refs["art"] = art2
    r3 = rs.render_single_scene(
        str(ws), scene_id, quality="draft", skip_qa_sheet=True, ensure_assets=False
    )
    assert r3["ok"] is True and r3["cached"] is False
    assert len(render_calls) == 3
    assert r3["render_meta"]["render_input_hash"] != h_exp1

    # 5. Next identical run hits cache with the new hash!
    r4 = rs.render_single_scene(
        str(ws), scene_id, quality="draft", skip_qa_sheet=True, ensure_assets=False
    )
    assert r4["ok"] is True and r4["cached"] is True
    assert len(render_calls) == 3


def test_step4_book_lut3d_real_ffmpeg_and_lutrgb_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Real FFmpeg Step-4 test: lut3d lifts [4,10,13] -> #19231F [25,35,31], caps luma <=0.90, lutrgb fallback."""
    book_dir = tmp_path / "book_root"
    ws = book_dir / "ch04"
    scene_dir = ws / "04_scenes" / "scene_01_lut"
    scene_dir.mkdir(parents=True)

    # Compile real 33x33x33 book_unifier.cube under <book_dir>/visual_bible/
    cube_path = book_dir / "visual_bible" / "book_unifier.cube"
    genmedia_assets.compile_book_unifier_cube(cube_path)
    assert rs.resolve_book_unifier_cube(ws) == cube_path

    # Build synthetic raw Manim MP4 (matte green-slate #19231F) and overlay MP4 (left [4,10,13], right [255,255,255])
    raw_img = _write_solid_png(tmp_path / "raw_canvas.png", (25, 35, 31), size=(160, 90))
    raw_mp4 = _make_bt709_mp4_from_image(raw_img, tmp_path / "raw.mp4", duration_s=1.0, fps=30)

    ov_arr = np.zeros((90, 160, 3), dtype=np.uint8)
    ov_arr[:, :80] = (4, 10, 13)
    ov_arr[:, 80:] = (255, 255, 255)
    ov_img = tmp_path / "ov_src.png"
    Image.fromarray(ov_arr, mode="RGB").save(ov_img)
    ov_mp4 = _make_bt709_mp4_from_image(
        ov_img, scene_dir / "assets" / "omni_slot.mp4", duration_s=1.0, fps=30
    )

    overlay_manifest = schemas.VideoOverlayManifest(
        schema_version="1.0",
        scene_id="scene_01_lut",
        fps=30,
        resolution=(160, 90),
        overlays=[
            schemas.VideoOverlaySpec(
                asset_id="omni_slot",
                mp4_path="04_scenes/scene_01_lut/assets/omni_slot.mp4",
                start_frame=0,
                end_frame=30,
                rect_px=(0, 0, 160, 90),
                corner_radius_px=0,
                fade_in_frames=0,
                fade_out_frames=0,
                apply_saturation_grade=False,
                strip_audio=True,
                apply_book_lut=True,
            )
        ],
    )
    final_profile = dict(rs.QUALITY_PROFILES["final"])
    final_profile["width"] = 160
    final_profile["height"] = 90
    final_profile["ffmpeg_preset"] = "ultrafast"

    # 1. Verify build_step4_filtergraph places lut3d right after fps=30 and before setpts/format=rgba (bloom OFF)
    raw_spec = rs.probe_video_stream(raw_mp4)
    _, fc_lut3d = rs.build_step4_filtergraph(
        raw_spec=raw_spec,
        profile=final_profile,
        saturation=1.04,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
        resolved_overlays=[(overlay_manifest.overlays[0], ov_mp4, 0, 0, 160, 90, 0, None)],
        overlay_fps=30,
        book_lut_path=cube_path,
    )
    assert "fps=30,lut3d=file='" in fc_lut3d
    assert ":interp=tetrahedral,setpts=" in fc_lut3d
    assert "gblur" not in fc_lut3d
    assert "eq=saturation=1.04" in fc_lut3d
    assert "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv" in fc_lut3d

    # Non-LUT overlay (apply_book_lut=False) must NOT receive lut3d
    no_lut_entry = overlay_manifest.overlays[0].model_copy(update={"apply_book_lut": False})
    _, fc_nolut = rs.build_step4_filtergraph(
        raw_spec=raw_spec,
        profile=final_profile,
        saturation=1.04,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
        resolved_overlays=[(no_lut_entry, ov_mp4, 0, 0, 160, 90, 0, None)],
        overlay_fps=30,
        book_lut_path=cube_path,
    )
    assert "lut3d" not in fc_nolut
    assert "lutrgb" not in fc_nolut

    # 2. Real FFmpeg execution with lut3d
    out_lut3d = scene_dir / "final_lut3d.mp4"
    spec_lut3d = rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_lut3d,
        profile=final_profile,
        saturation=1.04,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
        video_overlays=overlay_manifest,
        workspace=ws,
    )
    assert spec_lut3d.color_space == "bt709"
    assert spec_lut3d.has_audio is False

    frame_lut3d = tmp_path / "out_lut3d_mid.png"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            "0.5",
            "-i",
            str(out_lut3d),
            "-vf",
            "scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
            "-frames:v",
            "1",
            str(frame_lut3d),
        ],
        check=True,
    )
    arr3d = np.asarray(Image.open(frame_lut3d).convert("RGB"))
    left_rgb = arr3d[45, 40].astype(int)
    right_rgb = arr3d[45, 120].astype(float)
    right_luma = (0.2126 * right_rgb[0] + 0.7152 * right_rgb[1] + 0.0722 * right_rgb[2]) / 255.0
    # [4, 10, 13] lifted toward warm_chalkboard #19231F [25, 35, 31] within H.264 4:2:0 tolerance (<= 3 RGB)
    assert abs(int(left_rgb[0]) - 25) <= 3, f"R floor drift: {left_rgb}"
    assert abs(int(left_rgb[1]) - 35) <= 3, f"G floor drift: {left_rgb}"
    assert abs(int(left_rgb[2]) - 31) <= 3, f"B floor drift: {left_rgb}"
    assert right_luma <= 0.905, f"lut3d peak luma {right_luma:.4f} exceeded 0.90"

    # 3. Simulate missing lut3d filter -> non-fatal warning + clean lutrgb fallback!
    monkeypatch.setattr(rs, "ffmpeg_has_filter", lambda name, **kw: name != "lut3d")
    caplog.set_level(logging.WARNING, logger=rs.logger.name)
    out_fb = scene_dir / "final_lutrgb_fb.mp4"
    spec_fb = rs._normalize_video_with_ffmpeg(
        raw_mp4,
        out_fb,
        profile=final_profile,
        saturation=1.04,
        enable_bloom=False,
        edge_fade_in_s=0.0,
        edge_fade_out_s=0.0,
        video_overlays=overlay_manifest,
        workspace=ws,
    )
    assert spec_fb.color_space == "bt709"
    assert spec_fb.has_audio is False
    assert any("lut3d" in rec.message and "lutrgb" in rec.message for rec in caplog.records)

    frame_fb = tmp_path / "out_fb_mid.png"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            "0.5",
            "-i",
            str(out_fb),
            "-vf",
            "scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
            "-frames:v",
            "1",
            str(frame_fb),
        ],
        check=True,
    )
    arr_fb = np.asarray(Image.open(frame_fb).convert("RGB"))
    fb_left = arr_fb[45, 40].astype(int)
    fb_right = arr_fb[45, 120].astype(float)
    fb_luma = (0.2126 * fb_right[0] + 0.7152 * fb_right[1] + 0.0722 * fb_right[2]) / 255.0
    assert abs(int(fb_left[0]) - 25) <= 3, f"lutrgb R floor drift: {fb_left}"
    assert abs(int(fb_left[1]) - 35) <= 3, f"lutrgb G floor drift: {fb_left}"
    assert abs(int(fb_left[2]) - 31) <= 3, f"lutrgb B floor drift: {fb_left}"
    assert fb_luma <= 0.908, f"lutrgb peak luma {fb_luma:.4f} exceeded 0.90"


# ---------------------------------------------------------------------------
# 4. assemble.py: ambient_clips[] Mixing, Narration-Overlap Suppression & Hash
# ---------------------------------------------------------------------------


def _make_two_scene_timeline_for_ambient(
    ws: Path,
    *,
    fps: int = 30,
) -> assemble.ReconciledTimeline:
    """Construct a 2-scene timeline (Scene 1: 6s, Scene 2: 5s) with clear silent cold-open pockets."""
    samples_per_frame = assemble.MASTER_SAMPLE_RATE // fps

    def _build_scene(
        scene_id: str,
        scene_index: int,
        global_start_frame: int,
        dur_s: float,
        speech_start_s: float,
        speech_end_s: float,
        spoken_text: str,
    ) -> assemble.ReconciledScene:
        beat_id = f"s{scene_index:02d}_b01"
        chunk_id = f"s{scene_index:02d}_chunk_01"
        beat_audio = schemas.BeatAudioTiming(
            beat_id=beat_id,
            tts_chunk_id=chunk_id,
            audio_file=f"03_audio/{scene_id}/c1.wav",
            timeline_start_s=0.0,
            speech_start_s=speech_start_s,
            speech_end_s=speech_end_s,
            visual_hold_s=max(0.0, dur_s - speech_end_s),
            pause_and_ponder=False,
            timeline_end_s=dur_s,
            spoken_text=spoken_text,
            caption_text=spoken_text,
        )
        audio_man = schemas.SceneAudioManifest(
            schema_version="1.0",
            scene_id=scene_id,
            fps=30,
            sample_rate=24000,
            total_frames=round(dur_s * 30),
            total_scene_duration_s=dur_s,
            beats=[beat_audio],
        )
        _write_scene_audio_manifest(
            ws,
            scene_id,
            beats=[beat_audio.model_dump(mode="json")],
            fps=30,
        )
        r_beat = assemble.ReconciledBeat(
            beat_id=beat_id,
            tts_chunk_id=chunk_id,
            audio_file=beat_audio.audio_file,
            style_cue="exposition",
            chunk_audio_start_s=0.0,
            chunk_audio_end_s=max(0.1, speech_end_s - speech_start_s),
            chunk_rms_dbfs=-20.0,
            planned_timeline_start_s=0.0,
            planned_timeline_end_s=dur_s,
            effective_timeline_start_s=0.0,
            effective_timeline_end_s=dur_s,
            effective_speech_start_s=speech_start_s,
            effective_speech_end_s=speech_end_s,
            visual_hold_s=max(0.0, dur_s - speech_end_s),
            pause_and_ponder=False,
            overrun_s=0.0,
            delta_s=0.0,
            spoken_text=spoken_text,
            caption_text=spoken_text,
            cues={},
            words=[],
            caption_words=[],
        )
        sb_scene = schemas.StoryboardScene(
            scene_id=scene_id,
            scene_index=scene_index,
            act="act1_hook" if scene_index == 1 else "act2_toy_sandbox",
            title=f"Scene {scene_index}",
            chapter_marker_label=f"Section {scene_index}",
            visual_modality="manim_motion",
            estimated_duration_sec=dur_s,
            active_palette_keys=["BLUE"],
            source_grounding=schemas.SourceGrounding(source_pages=[1]),
            canvas_entry_state="blank",
            canvas_exit_state="hold",
            audio_manifest_ref=f"03_audio/{scene_id}_audio_manifest.json",
            beats=[
                schemas.StoryboardBeat(
                    beat_id=beat_id,
                    tts_chunk_id=chunk_id,
                    pedagogical_intent="test",
                    audio_track=schemas.BeatAudioTrack(
                        spoken_text=spoken_text,
                        caption_text=spoken_text,
                        estimated_speech_sec=max(0.5, speech_end_s - speech_start_s),
                    ),
                    visual_track=schemas.BeatVisualTrack(
                        on_screen_text_max_words=5,
                        visual_events=[
                            schemas.VisualEvent(trigger="beat_start", action="show_stage")
                        ],
                    ),
                )
            ],
        )
        frames = round(dur_s * fps)
        probe = assemble.VideoStreamProbe(
            path=ws / "04_scenes" / scene_id / "final_1080p30.mp4",
            codec_name="h264",
            profile="High",
            pix_fmt="yuv420p",
            width=1920,
            height=1080,
            r_frame_rate=f"{fps}/1",
            fps=float(fps),
            time_base="1/30000",
            color_primaries="bt709",
            nb_frames=frames,
            duration_s=dur_s,
            has_audio=False,
        )
        return assemble.ReconciledScene(
            scene=sb_scene,
            audio_manifest=audio_man,
            video_probe=probe,
            render_meta=None,
            has_overrun=False,
            total_overrun_s=0.0,
            max_overrun_s=0.0,
            scene_frames=frames,
            global_start_frame=global_start_frame,
            global_end_frame=global_start_frame + frames,
            fps=fps,
            beats=[r_beat],
        )

    s1 = _build_scene("scene_01_cold_open", 1, 0, 6.0, 3.5, 5.8, "Welcome to alignment.")
    s2 = _build_scene("scene_02_next", 2, 180, 5.0, 2.5, 4.8, "Now watch the prism.")
    return assemble.ReconciledTimeline(
        quality="final",
        fps=fps,
        samples_per_frame=samples_per_frame,
        total_frames=s1.scene_frames + s2.scene_frames,
        scenes=[s1, s2],
    )


def test_assemble_ambient_clips_silent_pocket_and_narration_overlap_suppression(
    tmp_path: Path,
) -> None:
    """Verify 24-bit ambient_clips mix at exact global offsets and drop on >0.05s speech overlap."""
    ws = tmp_path / "ws_amb"
    tl = _make_two_scene_timeline_for_ambient(ws, fps=30)

    # Write 24-bit 48kHz stereo ambient WAVs (exact format emitted by genmedia_assets omni_video)
    amb1 = _write_pcm_wav(
        ws / "04_scenes" / "scene_01_cold_open" / "assets" / "hook_omni_ambient.wav",
        duration_s=2.5,
        freq_hz=220.0,
        amplitude=0.35,
        sample_width=3,
    )
    amb2 = _write_pcm_wav(
        ws / "04_scenes" / "scene_02_next" / "assets" / "stinger_omni_ambient.wav",
        duration_s=1.5,
        freq_hz=330.0,
        amplitude=0.35,
        sample_width=3,
    )

    # 1. Valid silent pockets in Scene 1 [0.0, 2.5s] & Scene 2 [0.0, 1.5s] (global [6.0, 7.5s])
    schemas.save_json_atomic(
        ws / "04_scenes" / "scene_01_cold_open" / "sfx_events.json",
        {
            "schema_version": "1.0",
            "scene_id": "scene_01_cold_open",
            "fps": 30,
            "events": [],
            "ambient_clips": [
                {
                    "asset_id": "hook_omni",
                    "wav_path": "04_scenes/scene_01_cold_open/assets/hook_omni_ambient.wav",
                    "start_frame": 0,
                    "end_frame": 75,  # [0.0, 2.5s], speech starts at 3.5s
                    "volume_db": 0.0,
                }
            ],
        },
    )
    schemas.save_json_atomic(
        ws / "04_scenes" / "scene_02_next" / "sfx_events.json",
        {
            "schema_version": "1.0",
            "scene_id": "scene_02_next",
            "fps": 30,
            "events": [],
            "ambient_clips": [
                {
                    "asset_id": "stinger_omni",
                    "wav_path": str(amb2),
                    "start_frame": 0,
                    "end_frame": 45,  # [0.0, 1.5s] -> global [6.0, 7.5s], speech starts at 2.5s
                    "volume_db": -3.0,
                }
            ],
        },
    )
    assert amb1.is_file()

    bus_path, stats = assemble.build_sfx_bus_wav(ws, tl, enable_sfx=True, enable_ponder_chime=False)
    assert bus_path is not None and bus_path.is_file()
    assert stats["ambient_clips_total"] == 2
    assert stats["ambient_clips_mixed"] == 2
    assert stats["ambient_clips_dropped_narration_overlap"] == 0
    assert stats["events_mixed"] == 0

    sr, stereo = _read_wav_stereo_f32(bus_path)
    assert sr == 48_000
    assert stereo.shape == (tl.total_samples, 2)

    # Energy present in global [0.5, 2.0s] (Scene 1 silent pocket) and [6.2, 7.2s] (Scene 2 offset!)
    rms_s1_pocket = float(np.sqrt(np.mean(stereo[int(0.5 * sr) : int(2.0 * sr)] ** 2)))
    rms_s1_speech = float(np.sqrt(np.mean(stereo[int(3.6 * sr) : int(5.5 * sr)] ** 2)))
    rms_s2_pocket = float(np.sqrt(np.mean(stereo[int(6.2 * sr) : int(7.2 * sr)] ** 2)))
    rms_s2_speech = float(np.sqrt(np.mean(stereo[int(8.6 * sr) : int(10.5 * sr)] ** 2)))
    assert rms_s1_pocket > 0.10
    assert rms_s1_speech < 1e-4
    assert rms_s2_pocket > 0.08
    assert rms_s2_speech < 1e-4

    # 2. Spoken-narration overlap (> 0.05s) MUST be forcibly dropped/muted with L16d warning!
    tl_bad = _make_two_scene_timeline_for_ambient(ws, fps=30)
    schemas.save_json_atomic(
        ws / "04_scenes" / "scene_01_cold_open" / "sfx_events.json",
        {
            "schema_version": "1.0",
            "scene_id": "scene_01_cold_open",
            "fps": 30,
            "events": [],
            "ambient_clips": [
                {
                    "asset_id": "bad_overlap_omni",
                    "wav_path": "04_scenes/scene_01_cold_open/assets/hook_omni_ambient.wav",
                    "start_frame": 90,  # 3.0s
                    "end_frame": 150,  # 5.0s -> overlaps [3.5s, 5.8s] by 1.5s (> 0.05s)!
                    "volume_db": 0.0,
                }
            ],
        },
    )
    (ws / "04_scenes" / "scene_02_next" / "sfx_events.json").unlink()

    bus_bad, stats_bad = assemble.build_sfx_bus_wav(
        ws, tl_bad, enable_sfx=True, enable_ponder_chime=False
    )
    assert bus_bad is None
    assert stats_bad["ambient_clips_total"] == 1
    assert stats_bad["ambient_clips_mixed"] == 0
    assert stats_bad["ambient_clips_dropped_narration_overlap"] == 1
    assert any("L16d" in w and "bad_overlap_omni" in w for w in tl_bad.warnings)


def test_assemble_legacy_input_hash_parity_without_ambient_clips(tmp_path: Path) -> None:
    """Verify legacy compute_assembly_input_hash parity when ambient_clips is empty vs reactive with WAV."""
    ws = tmp_path / "ws_hash_amb"
    tl = _make_two_scene_timeline_for_ambient(ws, fps=30)

    # Create stub scene MP4s & final output MP4 + project.json
    sample_png = _write_solid_png(tmp_path / "stub.png", (25, 35, 31), size=(64, 64))
    for sc in tl.scenes:
        _make_bt709_mp4_from_image(sample_png, sc.video_probe.path, duration_s=0.2, fps=30)
    out_mp4 = _make_bt709_mp4_from_image(
        sample_png, ws / "05_output" / "lecture_final.mp4", duration_s=0.2, fps=30
    )

    now = datetime.now(UTC)
    proj = schemas.ProjectManifest(
        schema_version="1.0",
        book_id="test_book",
        chapter_id="ch04",
        chapter_title="Chapter 4: Alignment",
        created_at=now,
        updated_at=now,
    )
    schemas.save_project_manifest(proj, ws / "project.json")

    # Case A: sfx_events.json with empty ambient_clips -> bit-identical legacy hash
    sfx_path = ws / "04_scenes" / "scene_01_cold_open" / "sfx_events.json"
    schemas.save_json_atomic(
        sfx_path,
        {
            "schema_version": "1.0",
            "scene_id": "scene_01_cold_open",
            "fps": 30,
            "events": [{"frame": 10, "cue_name": "whoosh_in", "volume_db": 0.0}],
            "ambient_clips": [],
        },
    )
    assemble._update_project_manifest_after_assembly(
        ws,
        quality="final",
        output_mp4_path=out_mp4,
        timeline=tl,
        music_bed_path=None,
        target_lufs=-14.0,
        enable_sfx=True,
    )
    proj_after_empty = schemas.load_project_manifest(ws / "project.json")
    expected_legacy = schemas.compute_assembly_input_hash(
        scene_mp4_hashes=[
            (sc.scene.scene_id, schemas.file_sha256(sc.video_probe.path)) for sc in tl.scenes
        ],
        audio_manifest_hashes=[
            (
                sc.scene.scene_id,
                schemas.file_sha256_or_none(
                    ws / "03_audio" / f"{sc.scene.scene_id}_audio_manifest.json"
                ),
            )
            for sc in tl.scenes
        ],
        beat_offset_hashes=[(sc.scene.scene_id, None) for sc in tl.scenes],
        music_cfg_hash=schemas.canonical_sha256({"music_enabled": False, "music_bed_sha256": None}),
        target_lufs=-14.0,
        quality="final",
        sfx_events_hashes=[
            ("scene_01_cold_open", schemas.file_sha256_or_none(sfx_path)),
            ("scene_02_next", None),
        ],
        enable_sfx=True,
    )
    assert proj_after_empty.stages.assembly_final.input_hash == expected_legacy

    # Case B: adding ambient_clips + editing ambient WAV updates assembly input_hash cleanly
    amb_wav = _write_pcm_wav(
        ws / "04_scenes" / "scene_01_cold_open" / "assets" / "amb.wav",
        duration_s=1.0,
        freq_hz=220.0,
        sample_width=3,
    )
    schemas.save_json_atomic(
        sfx_path,
        {
            "schema_version": "1.0",
            "scene_id": "scene_01_cold_open",
            "fps": 30,
            "events": [{"frame": 10, "cue_name": "whoosh_in", "volume_db": 0.0}],
            "ambient_clips": [
                {
                    "asset_id": "hook_amb",
                    "wav_path": "04_scenes/scene_01_cold_open/assets/amb.wav",
                    "start_frame": 0,
                    "end_frame": 30,
                    "volume_db": 0.0,
                }
            ],
        },
    )
    assemble._update_project_manifest_after_assembly(
        ws,
        quality="final",
        output_mp4_path=out_mp4,
        timeline=tl,
        music_bed_path=None,
        target_lufs=-14.0,
        enable_sfx=True,
    )
    h_amb_1 = schemas.load_project_manifest(ws / "project.json").stages.assembly_final.input_hash
    assert h_amb_1 != expected_legacy

    _write_pcm_wav(amb_wav, duration_s=1.0, freq_hz=440.0, sample_width=3)
    assemble._update_project_manifest_after_assembly(
        ws,
        quality="final",
        output_mp4_path=out_mp4,
        timeline=tl,
        music_bed_path=None,
        target_lufs=-14.0,
        enable_sfx=True,
    )
    h_amb_2 = schemas.load_project_manifest(ws / "project.json").stages.assembly_final.input_hash
    assert h_amb_2 != h_amb_1


def test_render_scene_book_lut_sha256_n4_cache_reactivity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify book_lut_sha256 enters N4 hash ONLY when apply_book_lut=True & LUT exists."""
    book_dir = tmp_path / "book_lut_n4"
    ws = book_dir / "ch04"
    scene_id = "scene_01_omni_n4"
    scene_dir = ws / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)

    cube_path = book_dir / "visual_bible" / "book_unifier.cube"
    genmedia_assets.compile_book_unifier_cube(cube_path, black_floor_rgb=(25, 35, 31))

    _write_scene_audio_manifest(
        ws,
        scene_id,
        beats=[
            {
                "beat_id": "s01_b01",
                "tts_chunk_id": "s01_chunk_01",
                "audio_file": f"03_audio/{scene_id}/c1.wav",
                "timeline_start_s": 0.0,
                "speech_start_s": 0.1,
                "speech_end_s": 0.8,
                "visual_hold_s": 0.2,
                "timeline_end_s": 1.0,
                "spoken_text": "LUT cache test.",
                "caption_text": "LUT cache test.",
                "cues": {},
            }
        ],
    )
    (scene_dir / "scene.py").write_text(
        "from lecture_kit import LectureScene\n"
        "class SceneLutN4(LectureScene):\n"
        "    def build(self):\n"
        "        self.timeline.sync_beat('s01_b01')\n",
        encoding="utf-8",
    )

    sample_png = _write_solid_png(tmp_path / "lut_raw.png", (25, 35, 31), size=(160, 90))
    ov_mp4 = _make_bt709_mp4_from_image(
        sample_png, scene_dir / "assets" / "omni_ov.mp4", duration_s=0.5, fps=30
    )

    class _PassLint:
        passed = True
        error_count = 0

        def to_dict(self) -> dict[str, Any]:
            return {"passed": True, "errors": []}

    monkeypatch.setattr(rs.lint_scene, "lint_file", lambda *a, **kw: _PassLint())

    calls: list[Path | None] = []
    real_run = subprocess.run

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "-m" in cmd and "manim" in cmd:
            media_dir = Path(cmd[cmd.index("--media_dir") + 1])
            _make_bt709_mp4_from_image(
                sample_png,
                media_dir / "videos" / "scene" / "1080p30" / "SceneLutN4.mp4",
                duration_s=0.5,
                fps=30,
            )
            schemas.save_json_atomic(
                scene_dir / "video_overlays.json",
                {
                    "schema_version": "1.0",
                    "scene_id": scene_id,
                    "fps": 30,
                    "resolution": [160, 90],
                    "overlays": [
                        {
                            "asset_id": "omni_ov",
                            "mp4_path": str(ov_mp4),
                            "start_frame": 0,
                            "end_frame": 15,
                            "rect_px": [0, 0, 160, 90],
                            "corner_radius_px": 0,
                            "fade_in_frames": 0,
                            "fade_out_frames": 0,
                            "apply_saturation_grade": False,
                            "strip_audio": True,
                            "apply_book_lut": True,
                        }
                    ],
                },
            )
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, **kwargs)

    real_norm = rs._normalize_video_with_ffmpeg

    def _spy_norm(*args: Any, **kwargs: Any) -> schemas.StreamSpec:
        calls.append(kwargs.get("book_lut_path"))
        return real_norm(*args, **kwargs)

    monkeypatch.setattr(rs.subprocess, "run", _fake_run)
    monkeypatch.setattr(rs, "_normalize_video_with_ffmpeg", _spy_norm)

    # First final render resolves book_unifier.cube and stores book_lut_sha256 in render_input_hash
    res1 = rs.render_single_scene(
        str(ws), scene_id, quality="final", skip_qa_sheet=True, ensure_assets=False
    )
    assert res1["ok"] is True and res1["cached"] is False
    assert calls == [cube_path]
    h1 = res1["render_meta"]["render_input_hash"]

    # Second identical final render hits cache cleanly!
    res2 = rs.render_single_scene(
        str(ws), scene_id, quality="final", skip_qa_sheet=True, ensure_assets=False
    )
    assert res2["ok"] is True and res2["cached"] is True
    assert len(calls) == 1

    # Re-compiling book_unifier.cube with a different slate floor invalidates cached scene!
    genmedia_assets.compile_book_unifier_cube(cube_path, black_floor_rgb=(30, 40, 36))
    res3 = rs.render_single_scene(
        str(ws), scene_id, quality="final", skip_qa_sheet=True, ensure_assets=False
    )
    assert res3["ok"] is True and res3["cached"] is False
    assert len(calls) == 2
    assert res3["render_meta"]["render_input_hash"] != h1


def test_playwright_injects_verified_data_ref_and_stage3_anchors(tmp_path: Path) -> None:
    """End-to-end headless Chromium test: data_ref -> __ctlData and anchor_map -> __ctlAnchors."""
    ws = tmp_path / "ws_pw_p2"
    scene_id = "scene_04_replay"
    scene_dir = ws / "04_scenes" / scene_id
    scene_dir.mkdir(parents=True)

    art = _create_frozen_experiment(ws, "ch4_pw_eval", kappa_val=0.812, precision_val=0.915)
    _write_scene_audio_manifest(
        ws,
        scene_id,
        beats=[
            {
                "beat_id": "s04_b02",
                "tts_chunk_id": "s04_chunk_02",
                "audio_file": f"03_audio/{scene_id}/c2.wav",
                "timeline_start_s": 10.0,
                "speech_start_s": 10.2,
                "speech_end_s": 14.5,
                "visual_hold_s": 0.5,
                "timeline_end_s": 15.0,
                "spoken_text": "Watch the evaluation replay lock onto trace one.",
                "caption_text": "Watch the evaluation replay lock onto trace one.",
                "cues": {"trace_pop": 11.4},
            }
        ],
    )

    spec = {
        "duration_s": 0.6,
        "fps": 15,
        "data_ref": "ch4_pw_eval",
        "anchor_map": {"trace_pop_ev": "s04_b02:trace_pop"},
    }
    resolved_data = ra.resolve_web_scene_data(spec, workspace_dir=ws, scene_dir=scene_dir)
    html = ra.compile_web_scene_template(
        "eval_harness_replay", resolved_data, width_px=1280, height_px=720, workspace_dir=ws
    )

    observed: dict[str, Any] = {}

    def _probe_globals(page: Any) -> dict[str, Any]:
        observed.update(
            page.evaluate(
                """() => ({
                    expId: window.__ctlData && window.__ctlData.exp_id,
                    kappa: window.__ctlData && window.__ctlData.metrics && window.__ctlData.metrics.kappa,
                    sha: window.__ctlData && window.__ctlData.artifact_sha256,
                    cueVal: window.__ctlAnchors && window.__ctlAnchors.cues && window.__ctlAnchors.cues.trace_pop_ev,
                    topAnchorVal: window.__ctlAnchors && window.__ctlAnchors.trace_pop_ev,
                    ctlAtVal: window.ctl ? window.ctl.at('trace_pop_ev', -1) : -1,
                })"""
            )
        )
        return {"passed": True, "error_count": 0, "warning_count": 0}

    out_mp4 = scene_dir / "eval_replay_test.mp4"
    ra.render_web_scene_to_raw_mp4(
        html,
        out_mp4=out_mp4,
        duration_s=0.6,
        width_px=1280,
        height_px=720,
        fps=15,
        data=resolved_data,
        scene_dir=scene_dir,
        workspace_dir=ws,
        max_workers=1,
        gate_c_fn=_probe_globals,
    )
    assert out_mp4.is_file() and out_mp4.stat().st_size > 0
    assert observed["expId"] == "ch4_pw_eval"
    assert observed["kappa"] == pytest.approx(0.812)
    assert observed["sha"] == art.artifact_sha256
    assert observed["cueVal"] == pytest.approx(1.4)
    assert observed["topAnchorVal"] == pytest.approx(1.4)
    assert observed["ctlAtVal"] == pytest.approx(1.4)
