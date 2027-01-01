"""Comprehensive unit & integration tests for V5 Seam A schemas and YouTube Publish Pack."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
SCHEMAS_PY = SCRIPTS_DIR / "schemas.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import assemble
import schemas

SHA_1 = "sha256:" + "1" * 64
SHA_2 = "sha256:" + "2" * 64
SHA_3 = "sha256:" + "3" * 64
SHA_4 = "sha256:" + "4" * 64
SHA_5 = "sha256:" + "5" * 64
SHA_6 = "sha256:" + "6" * 64
SHA_7 = "sha256:" + "7" * 64
SAMPLE_TS = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_legacy_beat_dict(
    *,
    beat_id: str = "s01_b01",
    chunk_id: str = "s01_chunk_01",
    spoken: str = "Why do two experts disagree on the exact same trace?",
    caption: str = "Why do two experts disagree on the exact same trace?",
    pause_and_ponder: bool = False,
) -> dict[str, Any]:
    return {
        "beat_id": beat_id,
        "tts_chunk_id": chunk_id,
        "pedagogical_intent": "Introduce concrete tension",
        "audio_track": {
            "spoken_text": spoken,
            "caption_text": caption,
            "style_cue": "puzzle" if pause_and_ponder else "exposition",
            "visual_hold_s": 2.0 if pause_and_ponder else 0.5,
            "pause_and_ponder": pause_and_ponder,
            "estimated_speech_sec": 3.0,
        },
        "visual_track": {
            "on_screen_text_max_words": 8,
            "visual_events": [{"trigger": "beat_start", "action": "FadeIn"}],
        },
    }


def _make_legacy_scene_dict(
    *,
    scene_id: str = "scene_01_hook",
    scene_index: int = 1,
    act: str = "act1_hook",
    title: str = "Why Experts Disagree",
    chapter_marker_label: str = "Why Experts Disagree",
    visual_modality: str = "manim",
    new_technical_terms: list[str] | None = None,
    beats: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "scene_id": scene_id,
        "scene_index": scene_index,
        "act": act,
        "title": title,
        "chapter_marker_label": chapter_marker_label,
        "music_mood": "curiosity",
        "visual_modality": visual_modality,
        "estimated_duration_sec": 30.0,
        "new_technical_terms": list(new_technical_terms or []),
        "active_palette_keys": ["BLUE", "YELLOW"],
        "source_grounding": {"source_pages": [56]},
        "canvas_entry_state": "Warm chalkboard canvas",
        "canvas_exit_state": "Key frame settled",
        "audio_manifest_ref": f"03_audio/{scene_id}_audio_manifest.json",
        "beats": beats if beats is not None else [_make_legacy_beat_dict()],
    }


def _make_storyboard(
    *,
    title: str = "Chapter 4: Collaborative Evaluation Practices",
    running_example: str = "two engineers grading an AI duplex pitch",
    scenes: list[dict[str, Any]] | None = None,
    symbol_palette: dict[str, Any] | None = None,
) -> schemas.DirectorStoryboard:
    default_scenes = [
        _make_legacy_scene_dict(
            scene_id="scene_01_hook",
            scene_index=1,
            act="act1_hook",
            title="The Disagreement Puzzle",
            chapter_marker_label="The Disagreement Puzzle",
            new_technical_terms=["Observed agreement ($P_o$)", "Rater drift"],
            beats=[
                _make_legacy_beat_dict(
                    beat_id="s01_b01",
                    chunk_id="s01_chunk_01",
                    spoken="Look at two engineers <short pause> grading the same pitch.",
                    caption="Look at two engineers grading the same pitch.",
                    pause_and_ponder=False,
                ),
                _make_legacy_beat_dict(
                    beat_id="s01_b02",
                    chunk_id="s01_chunk_01",
                    spoken=(
                        'Wait — <anchor id="ponder_q"/> if 95 percent pass, '
                        "how much agreement happens purely by luck?"
                    ),
                    caption=("Wait — if 95% pass, how much agreement happens purely by luck?"),
                    pause_and_ponder=True,
                ),
            ],
        ),
        _make_legacy_scene_dict(
            scene_id="scene_02_kappa_reveal",
            scene_index=2,
            act="act4_formalism_reveal",
            title="Chance-Corrected Agreement",
            chapter_marker_label="Chance-Corrected Agreement & Cohen's Kappa",
            new_technical_terms=[
                "Cohen's $\\kappa$",
                "Chance agreement $\\frac{P_o - P_e}{1 - P_e}$",
            ],
            beats=[
                _make_legacy_beat_dict(
                    beat_id="s02_b01",
                    chunk_id="s02_chunk_01",
                    spoken="Can we subtract chance out cleanly?",
                    caption="Can we subtract chance out cleanly?",
                    pause_and_ponder=True,
                )
            ],
        ),
    ]
    return schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "evals_for_ai_engineers",
            "chapter_id": "ch04_eval",
            "lesson_id": "ch04_eval_v5",
            "title": title,
            "running_example": running_example,
            "target_duration_sec": 360,
            "symbol_palette": symbol_palette
            if symbol_palette is not None
            else {
                "P_o": {
                    "hex": "#8DD4A0",
                    "color_name": "GREEN",
                    "meaning": "Observed agreement",
                    "spoken_as": "P observed",
                },
                "\\kappa": {
                    "hex": "#F2CF6D",
                    "color_name": "YELLOW",
                    "meaning": "Chance-corrected agreement",
                    "spoken_as": "kappa",
                },
            },
            "scenes": scenes if scenes is not None else default_scenes,
        }
    )


def _make_in_memory_timeline(
    storyboard: schemas.DirectorStoryboard,
    scene_durations_s: list[float],
    *,
    quality: str = "final",
    fps: int = 30,
) -> assemble.ReconciledTimeline:
    spf = assemble.MASTER_SAMPLE_RATE // fps
    scenes_out: list[assemble.ReconciledScene] = []
    cum_frames = 0
    for sb_scene, dur_s in zip(storyboard.scenes, scene_durations_s, strict=True):
        n_frames = round(dur_s * fps)
        n_beats = max(1, len(sb_scene.beats))
        beat_span = dur_s / n_beats
        r_beats: list[assemble.ReconciledBeat] = []
        audio_beats_raw: list[dict[str, Any]] = []
        for idx, b in enumerate(sb_scene.beats):
            b_start = idx * beat_span
            b_end = (idx + 1) * beat_span
            r_beats.append(
                assemble.ReconciledBeat(
                    beat_id=b.beat_id,
                    tts_chunk_id=b.tts_chunk_id,
                    audio_file=f"03_audio/{sb_scene.scene_id}/chunk.wav",
                    style_cue=b.audio_track.style_cue,
                    chunk_audio_start_s=0.0,
                    chunk_audio_end_s=max(0.1, beat_span - b.audio_track.visual_hold_s),
                    chunk_rms_dbfs=-18.0,
                    planned_timeline_start_s=b_start,
                    planned_timeline_end_s=b_end,
                    effective_timeline_start_s=b_start,
                    effective_timeline_end_s=b_end,
                    effective_speech_start_s=b_start,
                    effective_speech_end_s=max(b_start + 0.1, b_end - b.audio_track.visual_hold_s),
                    visual_hold_s=b.audio_track.visual_hold_s,
                    pause_and_ponder=b.audio_track.pause_and_ponder,
                    overrun_s=0.0,
                    delta_s=0.0,
                    spoken_text=b.audio_track.spoken_text,
                    caption_text=b.audio_track.caption_text,
                    cues={},
                    words=[],
                    caption_words=[],
                )
            )
            audio_beats_raw.append(
                {
                    "beat_id": b.beat_id,
                    "tts_chunk_id": b.tts_chunk_id,
                    "audio_file": f"03_audio/{sb_scene.scene_id}/chunk.wav",
                    "style_cue": b.audio_track.style_cue,
                    "timeline_start_s": b_start,
                    "speech_start_s": b_start,
                    "speech_end_s": max(b_start + 0.1, b_end - b.audio_track.visual_hold_s),
                    "visual_hold_s": b.audio_track.visual_hold_s,
                    "pause_and_ponder": b.audio_track.pause_and_ponder,
                    "timeline_end_s": b_end,
                    "spoken_text": b.audio_track.spoken_text,
                    "caption_text": b.audio_track.caption_text,
                }
            )
        audio_manifest = schemas.SceneAudioManifest.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": sb_scene.scene_id,
                "fps": 30,
                "sample_rate": 24000,
                "total_frames": round(dur_s * 30),
                "total_scene_duration_s": dur_s,
                "beats": audio_beats_raw,
            }
        )
        probe = assemble.VideoStreamProbe(
            path=Path(f"04_scenes/{sb_scene.scene_id}/final_1080p30.mp4"),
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
        scenes_out.append(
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
        quality="final" if quality == "final" else "draft",
        fps=fps,
        samples_per_frame=spf,
        total_frames=cum_frames,
        scenes=scenes_out,
    )


def _make_canonical_scene_mp4(
    out_path: Path,
    *,
    duration_s: float,
    fps: int = 30,
    width: int = 1920,
    height: int = 1080,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    timescale = 30000 if fps == 30 else 15000
    level = "4.1" if fps == 30 else "3.1"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x19231F:s={width}x{height}:r={fps}:d={duration_s:.6f}",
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
            "-level:v",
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
        ],
        check=True,
        capture_output=True,
    )
    return out_path


def _make_speech_wav_24k(out_path: Path, *, duration_s: float) -> Path:
    import array
    import math
    import wave

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sr = 24_000
    nframes = round(duration_s * sr)
    samples = array.array("h")
    peak = int(32767 * 0.22)
    for i in range(nframes):
        t = i / float(sr)
        val = (
            peak
            * (0.65 + 0.35 * math.sin(2.0 * math.pi * 3.5 * t))
            * math.sin(2.0 * math.pi * 210.0 * t)
        )
        samples.append(int(max(-32767, min(32767, val))))
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return out_path


# ---------------------------------------------------------------------------
# 1. Seam A Closed Literals, WordCueSpec & Model Round-Trips
# ---------------------------------------------------------------------------


def test_seam_a_closed_literals_match_spec() -> None:
    assert get_args(schemas.ShotType) == (
        "FULL_BLEED_DIORAMA",
        "PARALLAX_PUSH",
        "RACK_FOCUS_DETAIL",
        "CONCRETE_TO_SYMBOL_MORPH",
        "LIVE_PARAM_EXPLORER",
        "KINETIC_TYPO_BEAT",
        "THREE_D_ORBIT",
        "SPLIT_STAGE_COMPARE",
    )
    assert get_args(schemas.TransitionIn) == (
        "carry_morph",
        "spatial_pan",
        "dolly_through",
        "match_cut",
        "rack_handoff",
        "beat_cut",
        "fade_clear",
    )
    assert get_args(schemas.CameraMove) == (
        "static",
        "micro_drift",
        "dolly_push",
        "dolly_pull",
        "lateral_pan",
        "parallax_push",
        "orbit_3d",
    )
    assert get_args(schemas.HudHeaderMode) == ("shown", "auto_hide", "hidden")
    assert get_args(schemas.SceneEngine) == ("manim", "web")
    assert get_args(schemas.WebSceneArchetype) == (
        "world_3d_orbit",
        "data_morph_katex",
        "terminal_notebook_replay",
        "trace_stream_panel",
        "act_stinger_v2",
        "custom",
    )
    assert "web_scene" in get_args(schemas.VisualModality)
    assert len(get_args(schemas.VisualModality)) == 8
    for tmpl in (
        "act_stinger",
        "animated_code_diff",
        "act_stinger_v2",
        "world_3d_orbit",
        "data_morph_katex",
        "terminal_notebook_replay",
        "trace_stream_panel",
    ):
        assert tmpl in get_args(schemas.HtmlMotionTemplate)


def test_word_cue_spec_round_trip_and_bounds() -> None:
    cue = schemas.WordCueSpec(word="observed", action="highlight_po")
    assert cue.occurrence == 1
    assert cue.offset_s == 0.0
    assert schemas.WordCueSpec.model_validate_json(cue.model_dump_json()) == cue

    cue_custom = schemas.WordCueSpec(
        word="$2,400/month", occurrence=2, action="pulse", offset_s=-0.25
    )
    assert cue_custom.occurrence == 2
    assert cue_custom.offset_s == pytest.approx(-0.25)

    with pytest.raises(ValidationError):
        schemas.WordCueSpec(word="", action="highlight")
    with pytest.raises(ValidationError):
        schemas.WordCueSpec(word="kappa", action="")
    with pytest.raises(ValidationError):
        schemas.WordCueSpec(word="kappa", occurrence=0, action="highlight")
    with pytest.raises(ValidationError):
        schemas.WordCueSpec(word="kappa", action="highlight", offset_s=-1.5)
    with pytest.raises(ValidationError):
        schemas.WordCueSpec(word="kappa", action="highlight", offset_s=2.5)
    with pytest.raises(ValidationError):
        schemas.WordCueSpec.model_validate({"word": "kappa", "action": "x", "extra_key": 1})


def test_seam_a_beat_and_scene_round_trip_and_legacy_defaults(tmp_path: Path) -> None:
    # Legacy V1-V4 beat & scene validate cleanly with exact defaults
    legacy_scene = schemas.StoryboardScene.model_validate(_make_legacy_scene_dict())
    assert legacy_scene.scene_engine == "manim"
    assert legacy_scene.web_scene_template is None
    assert legacy_scene.web_scene_spec is None
    assert legacy_scene.experiment_ref is None
    assert legacy_scene.world_state_ref is None
    assert legacy_scene.short_clip_eligible is False
    assert legacy_scene.explorable_widget is None

    vt = legacy_scene.beats[0].visual_track
    assert vt.shot_type is None
    assert vt.transition_in is None
    assert vt.camera_move is None
    assert vt.carry_objects == []
    assert vt.hud_header_mode is None
    assert vt.word_cues == []
    assert vt.experiment_ref is None
    assert vt.world_state_ref is None
    assert vt.short_clip_eligible is False
    assert vt.explorable_widget is None

    # Full V5 Seam A storyboard with both manim and web scenes
    v5_manim_scene = _make_legacy_scene_dict(
        scene_id="scene_01_diorama_hook",
        scene_index=1,
        visual_modality="manim_editorial",
        beats=[
            {
                **_make_legacy_beat_dict(beat_id="s01_b01", chunk_id="s01_chunk_01"),
                "visual_track": {
                    "on_screen_text_max_words": 6,
                    "visual_events": [{"trigger": "beat_start", "action": "Dolly push"}],
                    "shot_type": "PARALLAX_PUSH",
                    "transition_in": "carry_morph",
                    "camera_move": "parallax_push",
                    "carry_objects": ["duplex_diorama", "po_pill"],
                    "hud_header_mode": "auto_hide",
                    "word_cues": [
                        {
                            "word": "disagree",
                            "occurrence": 1,
                            "action": "reveal_wireframe",
                            "offset_s": -0.1,
                        }
                    ],
                    "experiment_ref": "experiments/ch04_duplex_eval.json",
                    "world_state_ref": "world_state/ch04_step1",
                    "short_clip_eligible": True,
                    "explorable_widget": "kappa_calibration_rail",
                },
            }
        ],
    )
    v5_web_scene = {
        **_make_legacy_scene_dict(
            scene_id="scene_02_kappa_explorer",
            scene_index=2,
            act="act4_formalism_reveal",
            visual_modality="web_scene",
            beats=[_make_legacy_beat_dict(beat_id="s02_b01", chunk_id="s02_chunk_01")],
        ),
        "scene_engine": "web",
        "web_scene_template": "data_morph_katex",
        "web_scene_spec": {"bands": [{"label": "Noise", "max": 0.2}], "formula": r"\kappa"},
        "experiment_ref": "experiments/ch04_kappa_sweep.json",
        "world_state_ref": "world_state/ch04_step2",
        "short_clip_eligible": True,
        "explorable_widget": "data_morph_katex",
    }

    sb = _make_storyboard(scenes=[v5_manim_scene, v5_web_scene])
    round_tripped = schemas.DirectorStoryboard.model_validate_json(sb.model_dump_json())
    assert round_tripped == sb
    assert round_tripped.scenes[0].beats[0].visual_track.shot_type == "PARALLAX_PUSH"
    assert round_tripped.scenes[0].beats[0].visual_track.word_cues[0].word == "disagree"
    assert round_tripped.scenes[1].scene_engine == "web"
    assert round_tripped.scenes[1].visual_modality == "web_scene"
    assert round_tripped.scenes[1].web_scene_template == "data_morph_katex"
    assert round_tripped.scenes[1].experiment_ref == "experiments/ch04_kappa_sweep.json"

    # CLI validation passes cleanly on V5 Seam A storyboard
    sb_path = tmp_path / "director_storyboard.json"
    schemas.save_json_atomic(sb_path, sb)
    proc = subprocess.run(
        [sys.executable, str(SCHEMAS_PY), "validate", "storyboard", str(sb_path), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"CLI failed: {proc.stdout} {proc.stderr}"
    assert json.loads(proc.stdout)["valid"] is True

    # Invalid closed literals are rejected
    with pytest.raises(ValidationError):
        schemas.BeatVisualTrack(
            on_screen_text_max_words=6,
            visual_events=[schemas.VisualEvent(trigger="beat_start", action="Show")],
            shot_type="SLIDE_DECK_BULLETS",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        schemas.StoryboardScene.model_validate({**v5_web_scene, "scene_engine": "blender"})


def test_project_config_scene_manifest_and_telemetry_v5_defaults() -> None:
    cfg = schemas.ProjectConfig()
    assert cfg.web_scene_workers == 4
    assert cfg.enable_web_gate_c is True

    # Bounds on web_scene_workers
    assert schemas.ProjectConfig(web_scene_workers=1).web_scene_workers == 1
    assert schemas.ProjectConfig(web_scene_workers=8).web_scene_workers == 8
    with pytest.raises(ValidationError):
        schemas.ProjectConfig(web_scene_workers=0)
    with pytest.raises(ValidationError):
        schemas.ProjectConfig(web_scene_workers=9)

    # SceneManifestEntry defaults to manim and supports web + scene.html
    legacy_entry = schemas.SceneManifestEntry(
        scene_id="scene_01_intro",
        scene_index=1,
        audio_manifest_path="03_audio/scene_01_intro_audio_manifest.json",
        code_path="04_scenes/scene_01_intro/scene.py",
    )
    assert legacy_entry.scene_engine == "manim"

    web_entry = schemas.SceneManifestEntry(
        scene_id="scene_02_web_panel",
        scene_index=2,
        audio_manifest_path="03_audio/scene_02_web_panel_audio_manifest.json",
        code_path="04_scenes/scene_02_web_panel/scene.html",
        scene_engine="web",
    )
    assert web_entry.scene_engine == "web"
    assert schemas.SceneManifestEntry.model_validate_json(web_entry.model_dump_json()) == web_entry

    # TelemetrySummary defaults and populated round-trip
    tel = schemas.TelemetrySummary()
    assert tel.nb3_thought_tokens == 0
    assert tel.decision_qa_calls == 0
    assert tel.helium_qa_calls == 0
    assert tel.genmedia_actual_usd is None

    tel_populated = schemas.TelemetrySummary(
        nb3_thought_tokens=2450,
        decision_qa_calls=6,
        helium_qa_calls=1,
        genmedia_actual_usd=0.0714,
    )
    assert (
        schemas.TelemetrySummary.model_validate_json(tel_populated.model_dump_json())
        == tel_populated
    )


# ---------------------------------------------------------------------------
# 2. Strict Bit-for-Bit V1-V4 Legacy Hash Preservation vs V5 Invalidation
# ---------------------------------------------------------------------------


def test_compute_asset_spec_hash_v5_backward_compat_and_reactivity() -> None:
    asset = {
        "asset_id": "stinger_v2",
        "producer": "html_motion",
        "template": "act_stinger_v2",
        "spec": {"title": "Act II", "duration_s": 3.0},
        "width_px": 1920,
        "dpr": 2,
    }
    legacy_expected = schemas.canonical_sha256(
        {
            "producer": "html_motion",
            "template": "act_stinger_v2",
            "template_sha": SHA_1,
            "spec": {"title": "Act II", "duration_s": 3.0},
            "palette": {},
            "width_px": 1920,
            "dpr": 2,
            "fonts_sha": SHA_2,
        }
    )

    h_omitted = schemas.compute_asset_spec_hash(asset, template_sha256=SHA_1, fonts_sha256=SHA_2)
    h_none = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        tokens_sha256=None,
        vendor_sha256=None,
    )
    h_empty = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        tokens_sha256="",
        vendor_sha256="",
    )
    assert h_omitted == legacy_expected
    assert h_none == legacy_expected
    assert h_empty == legacy_expected

    # Non-empty tokens_sha256 and vendor_sha256 invalidate cleanly
    h_tokens = schemas.compute_asset_spec_hash(
        asset, template_sha256=SHA_1, fonts_sha256=SHA_2, tokens_sha256=SHA_3
    )
    h_tokens_vendor = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        tokens_sha256=SHA_3,
        vendor_sha256=SHA_4,
    )
    h_vendor_changed = schemas.compute_asset_spec_hash(
        asset,
        template_sha256=SHA_1,
        fonts_sha256=SHA_2,
        tokens_sha256=SHA_3,
        vendor_sha256=SHA_5,
    )
    assert h_tokens != legacy_expected
    assert h_tokens_vendor != h_tokens
    assert h_vendor_changed != h_tokens_vendor


def test_compute_render_input_hash_v5_backward_compat_and_web_reactivity() -> None:
    legacy_expected = schemas.canonical_sha256(
        {
            "code": SHA_1,
            "kit": SHA_2,
            "audio_manifest": SHA_3,
            "assets_bundle": SHA_4,
            "render_cfg": {
                "fps": 30,
                "resolution": [1920, 1080],
                "math_engine": "typst",
                "saturation_boost": 1.0,
                "quality": "final_1080p30",
            },
        }
    )

    h_omitted = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
    )
    h_manim = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        scene_engine="manim",
        web_kit_sha256=None,
        tokens_sha256=None,
        data_payload_sha256=None,
    )
    assert h_omitted == legacy_expected
    assert h_manim == legacy_expected

    # Switching to scene_engine="web" mutates digest via render_cfg["scene_engine"] = "web"
    h_web = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        scene_engine="web",
    )
    assert h_web != legacy_expected

    # Each optional web hash key invalidates independently
    h_webkit = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        scene_engine="web",
        web_kit_sha256=SHA_5,
    )
    h_tokens = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        scene_engine="web",
        web_kit_sha256=SHA_5,
        tokens_sha256=SHA_6,
    )
    h_data = schemas.compute_render_input_hash(
        code_sha256=SHA_1,
        lecture_kit_sha256=SHA_2,
        audio_manifest_sha256=SHA_3,
        assets_bundle_sha256=SHA_4,
        scene_engine="web",
        web_kit_sha256=SHA_5,
        tokens_sha256=SHA_6,
        data_payload_sha256=SHA_7,
    )
    assert len({legacy_expected, h_web, h_webkit, h_tokens, h_data}) == 5

    with pytest.raises(ValueError, match="Unsupported scene_engine"):
        schemas.compute_render_input_hash(
            code_sha256=SHA_1,
            lecture_kit_sha256=SHA_2,
            audio_manifest_sha256=SHA_3,
            assets_bundle_sha256=SHA_4,
            scene_engine="webgl_invalid",  # type: ignore[arg-type]
        )


def test_storyboard_chunk_hashes_unaffected_by_v5_motion_fields() -> None:
    base_dict = _make_legacy_scene_dict()
    base_scene = schemas.StoryboardScene.model_validate(base_dict)

    v5_dict = json.loads(json.dumps(base_dict))
    v5_dict["scene_engine"] = "web"
    v5_dict["experiment_ref"] = "experiments/sim.json"
    v5_dict["short_clip_eligible"] = True
    v5_dict["beats"][0]["visual_track"].update(
        {
            "shot_type": "FULL_BLEED_DIORAMA",
            "transition_in": "carry_morph",
            "camera_move": "dolly_push",
            "carry_objects": ["hero_plate"],
            "hud_header_mode": "hidden",
            "word_cues": [{"word": "experts", "occurrence": 1, "action": "zoom", "offset_s": 0.0}],
            "explorable_widget": "trace_stream_panel",
        }
    )
    v5_scene = schemas.StoryboardScene.model_validate(v5_dict)

    c1, a1 = schemas.compute_storyboard_scene_chunk_hashes(
        base_scene, model="gemini-3.8-flash-tts", voice_id="Charon"
    )
    c2, a2 = schemas.compute_storyboard_scene_chunk_hashes(
        v5_scene, model="gemini-3.8-flash-tts", voice_id="Charon"
    )
    assert c1 == c2
    assert a1 == a2


# ---------------------------------------------------------------------------
# 3. YouTube Timestamp Formatting & Chapter Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start_ms", "include_hours", "expected"),
    [
        (0, False, "00:00"),
        (-500, False, "00:00"),
        (5_500, False, "00:05"),
        (65_000, False, "01:05"),
        (600_000, False, "10:00"),
        (3_599_000, False, "59:59"),
        (0, True, "0:00:00"),
        (5_500, True, "0:00:05"),
        (65_000, True, "0:01:05"),
        (3_600_000, True, "1:00:00"),
        (3_661_000, True, "1:01:01"),
        (3_661_000, False, "1:01:01"),
        (7_325_999, True, "2:02:05"),
    ],
)
def test_format_youtube_timestamp_under_and_over_one_hour(
    start_ms: int, include_hours: bool, expected: str
) -> None:
    assert assemble.format_youtube_timestamp(start_ms, include_hours=include_hours) == expected


def test_validate_youtube_chapters_rules_and_warnings() -> None:
    # Case 1: Clean 3-chapter full lecture (>= 300s, all >= 10s, starts at 0) -> 0 warnings
    clean_chapters = [
        assemble.ChapterMarker("Opening Puzzle", 0, 3600, 0, 120_000),
        assemble.ChapterMarker("Visual Discovery", 3600, 7200, 120_000, 240_000),
        assemble.ChapterMarker("Formalism & Synthesis", 7200, 10800, 240_000, 360_000),
    ]
    validated, warnings = assemble.validate_youtube_chapters(clean_chapters, total_duration_s=360.0)
    assert validated == clean_chapters
    assert warnings == []

    # Case 2: First chapter does not start at 0ms -> forced to 0ms with warning, others preserved
    offset_chapters = [
        assemble.ChapterMarker("Late Start", 60, 1200, 2_000, 40_000),
        assemble.ChapterMarker("Second Beat", 1200, 2400, 40_000, 80_000),
        assemble.ChapterMarker("Wrap Up", 2400, 3600, 80_000, 120_000),
    ]
    val_off, warn_off = assemble.validate_youtube_chapters(offset_chapters, total_duration_s=120.0)
    assert val_off[0].start_ms == 0
    assert val_off[0].start_frame == 0
    assert val_off[1].start_ms == 40_000
    assert val_off[2].start_ms == 80_000
    assert any("00:00" in w and "2000" in w for w in warn_off)

    # Case 3: Short chapter (< 10.0s) warns while preserving exact ReconciledTimeline start_ms
    short_chapters = [
        assemble.ChapterMarker("Quick Stinger", 0, 180, 0, 6_000),
        assemble.ChapterMarker("Main Exploration", 180, 900, 6_000, 30_000),
        assemble.ChapterMarker("Takeaway", 900, 1500, 30_000, 50_000),
    ]
    val_short, warn_short = assemble.validate_youtube_chapters(
        short_chapters, total_duration_s=50.0
    )
    assert [ch.start_ms for ch in val_short] == [0, 6_000, 30_000]
    assert any("Quick Stinger" in w and "6.0s" in w and "10.0s" in w for w in warn_short)

    # Case 4: Full lecture (>= 300s) with < 3 chapters warns; short slice (< 300s) does not
    two_long = [
        assemble.ChapterMarker("Part A", 0, 4500, 0, 150_000),
        assemble.ChapterMarker("Part B", 4500, 9000, 150_000, 300_000),
    ]
    _, warn_full = assemble.validate_youtube_chapters(two_long, total_duration_s=300.0)
    assert any("at least 3 chapters" in w for w in warn_full)

    two_medium = [
        assemble.ChapterMarker("Part A", 0, 900, 0, 30_000),
        assemble.ChapterMarker("Part B", 900, 1800, 30_000, 60_000),
    ]
    _, warn_slice = assemble.validate_youtube_chapters(two_medium, total_duration_s=60.0)
    assert warn_slice == []

    # Case 5: Empty chapters synthesizes 00:00 marker with warning
    val_empty, warn_empty = assemble.validate_youtube_chapters([], total_duration_s=45.0)
    assert len(val_empty) == 1
    assert val_empty[0].start_ms == 0
    assert any("synthesized" in w for w in warn_empty)


# ---------------------------------------------------------------------------
# 4. write_youtube_publish_pack Atomic Output & Content Contracts
# ---------------------------------------------------------------------------


def test_write_youtube_publish_pack_sections_sanitization_and_atomicity(tmp_path: Path) -> None:
    sb = _make_storyboard(
        title="Chapter 4: Collaborative Evaluation Practices",
        running_example="two engineers grading an AI duplex pitch",
    )
    tl = _make_in_memory_timeline(sb, scene_durations_s=[65.0, 75.0], quality="final", fps=30)
    chapters = assemble.build_chapters(tl)

    out_path = tmp_path / "05_output" / "youtube_publish_pack.md"
    written = assemble.write_youtube_publish_pack(
        sb,
        tl,
        chapters,
        out_path,
        quality="final",
        book_attribution={
            "book_title": "AI Evals for Engineers & PMs",
            "authors": "Hamel Husain & Shreya Shankar",
            "publisher": "O'Reilly",
            "year": "2026",
            "url": "https://example.org/ai-evals",
        },
        loudness_info={
            "mode": "two_pass_linear",
            "target_lufs": -14.0,
            "target_tp": -1.0,
            "pass2": {"output_i": "-14.02", "output_tp": "-1.05"},
        },
    )

    assert written == out_path
    assert out_path.is_file()
    # Atomic write left zero temporary files behind
    assert list(out_path.parent.glob("*.tmp.*")) == []

    md = out_path.read_text(encoding="utf-8")

    # Section 1: Exactly 3 standalone title candidates with ZERO "Chapter N" leaks
    title_block_match = re.search(
        r"## 1\. Title Candidates\n\n(.*?)\n\n## 2\.", md, flags=re.DOTALL
    )
    assert title_block_match is not None
    title_lines = [ln.strip() for ln in title_block_match.group(1).splitlines() if ln.strip()]
    assert len(title_lines) == 3
    for idx, line in enumerate(title_lines, start=1):
        assert line.startswith(f"{idx}. ")
        cand = line[len(f"{idx}. ") :]
        assert len(cand) <= 100
        assert not re.search(r"\bchapter\s+\d+\b|\bch\.?\s*\d+\b", cand, re.IGNORECASE), (
            f"Chapter leak in title candidate: {cand!r}"
        )

    # Section 2: Description with verified 00:00 Chapters, clean Key Concepts (no raw LaTeX),
    # Source Attribution, and reserved Spec 3 placeholder markers
    assert (
        "Chapters:\n00:00 The Disagreement Puzzle\n01:05 Chance-Corrected Agreement & Cohen's Kappa"
        in md
    )
    assert "<!-- CTL_SPEC3_EXPLORABLE_LINK -->" in md
    assert "<!-- CTL_SPEC3_SHORTS_LINKS -->" in md
    assert (
        'Adapted from concepts in "AI Evals for Engineers & PMs" by Hamel Husain & Shreya Shankar.'
        in md
    )
    assert "Publication: O'Reilly, 2026" in md
    assert "Reference: https://example.org/ai-evals" in md

    concepts_match = re.search(r"Key Concepts:\n(.*?)\n\nSource Attribution:", md, flags=re.DOTALL)
    assert concepts_match is not None
    concepts_text = concepts_match.group(1)
    assert "\\" not in concepts_text
    assert "$" not in concepts_text
    assert "{" not in concepts_text and "}" not in concepts_text
    assert not re.search(r"_[A-Za-z0-9]", concepts_text)
    assert "Cohen's kappa" in concepts_text

    # Section 3: Pinned Comment Draft populated from FIRST pause_and_ponder=True beat (s01_b02)
    pinned_match = re.search(
        r"## 3\. Pinned Comment Draft\n\n```text\n(.*?)\n```", md, flags=re.DOTALL
    )
    assert pinned_match is not None
    pinned = pinned_match.group(1)
    assert "how much agreement happens purely by luck?" in pinned
    assert "<anchor" not in pinned
    assert "00:32" in pinned  # 65s / 2 beats = 32.5s -> 00:32
    assert "Can we subtract chance out cleanly?" not in pinned  # second ponder beat not chosen

    # Section 4: Upload Verification Checklist
    assert "## 4. Upload Verification Checklist" in md
    assert "Measured -14.02 LUFS / -1.05 dBTP" in md
    assert "05_output/captions.vtt" in md
    assert "05_output/captions.srt" in md
    assert "Standalone Audio Check" in md


def test_write_youtube_publish_pack_over_one_hour_and_no_ponder_fallback(tmp_path: Path) -> None:
    scenes = [
        _make_legacy_scene_dict(
            scene_id="scene_01_intro",
            scene_index=1,
            title="Opening Intuition",
            chapter_marker_label="Opening Intuition",
            beats=[_make_legacy_beat_dict(beat_id="s01_b01", pause_and_ponder=False)],
        ),
        _make_legacy_scene_dict(
            scene_id="scene_02_core",
            scene_index=2,
            act="act3_visual_discovery",
            title="Core Mechanics",
            chapter_marker_label="Core Mechanics",
            beats=[
                _make_legacy_beat_dict(
                    beat_id="s02_b01", chunk_id="s02_chunk_01", pause_and_ponder=False
                )
            ],
        ),
        _make_legacy_scene_dict(
            scene_id="scene_03_synthesis",
            scene_index=3,
            act="act7_synthesis_callback",
            title="Putting It Together",
            chapter_marker_label="Putting It Together",
            beats=[
                _make_legacy_beat_dict(
                    beat_id="s03_b01", chunk_id="s03_chunk_01", pause_and_ponder=False
                )
            ],
        ),
    ]
    sb = _make_storyboard(title="Ch. 9: Deep Scaling Laws", scenes=scenes)
    tl = _make_in_memory_timeline(
        sb, scene_durations_s=[1800.0, 1865.0, 600.0], quality="draft", fps=15
    )
    chapters = assemble.build_chapters(tl)

    out_path = tmp_path / "youtube_publish_pack.md"
    assemble.write_youtube_publish_pack(sb, tl, chapters, out_path, quality="draft")
    md = out_path.read_text(encoding="utf-8")

    # >= 1 hour uses H:MM:SS timestamps starting at 0:00:00
    assert "0:00:00 Opening Intuition" in md
    assert "0:30:00 Core Mechanics" in md
    assert "1:01:05 Putting It Together" in md
    # Draft mode clearly noted
    assert "`draft`" in md
    assert "re-assemble with --quality final" in md
    # Fallback pinned comment present when no pause_and_ponder=True beat exists
    assert "Which visual step or intuition clicked most for you" in md
    assert not re.search(r"## 1\. Title Candidates.*?Ch\.\s*9", md, flags=re.DOTALL | re.IGNORECASE)


# ---------------------------------------------------------------------------
# 5. End-to-End assemble_lecture Integration (assembly_report.json + pack)
# ---------------------------------------------------------------------------


def test_assemble_lecture_emits_publish_pack_and_report_field(tmp_path: Path) -> None:
    book_dir = tmp_path / "evals_book"
    ws = book_dir / "ch04_eval"
    ws.mkdir(parents=True)

    # Save BookMemory in parent directory to verify automatic Source Attribution pickup
    schemas.save_book_memory(
        schemas.BookMemory(
            book_id="evals_for_ai_engineers",
            book_title="AI Evals for Engineers & PMs",
            authors=["Hamel Husain", "Shreya Shankar"],
        ),
        book_dir / "book_memory.json",
    )
    schemas.save_project_manifest(
        schemas.ProjectManifest(
            book_id="evals_for_ai_engineers",
            chapter_id="ch04_eval",
            chapter_title="Collaborative Evaluation Practices",
            created_at=SAMPLE_TS,
            updated_at=SAMPLE_TS,
        ),
        ws / "project.json",
    )

    sb = _make_storyboard()
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)

    for sid, dur_s, ponder in (
        ("scene_01_hook", 4.0, True),
        ("scene_02_kappa_reveal", 4.0, True),
    ):
        wav_rel = f"03_audio/{sid}/1111222233334444.wav"
        _make_speech_wav_24k(ws / wav_rel, duration_s=3.0)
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
                        "style_cue": "puzzle",
                        "chunk_audio_start_s": 0.0,
                        "chunk_audio_end_s": 3.0,
                        "chunk_rms_dbfs": -18.0,
                        "timeline_start_s": 0.0,
                        "speech_start_s": 0.0,
                        "speech_end_s": 3.0,
                        "visual_hold_s": 1.0,
                        "pause_and_ponder": ponder,
                        "timeline_end_s": dur_s,
                        "spoken_text": "Why do experts disagree here?",
                        "caption_text": "Why do experts disagree here?",
                    }
                ],
            }
        )
        schemas.save_json_atomic(ws / "03_audio" / f"{sid}_audio_manifest.json", manifest)

        mp4 = _make_canonical_scene_mp4(
            ws / "04_scenes" / sid / "final_1080p30.mp4", duration_s=dur_s
        )
        rm = schemas.RenderMeta.model_validate(
            {
                "schema_version": "1.0",
                "scene_id": sid,
                "quality": "final_1080p30",
                "artifact_path": f"04_scenes/{sid}/final_1080p30.mp4",
                "code_hash": SHA_1,
                "render_input_hash": SHA_2,
                "mp4_sha256": schemas.file_sha256(mp4),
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
                    "duration_s": dur_s,
                    "frame_count": round(dur_s * 30),
                },
                "geometry_passed": True,
                "geometry_error_count": 0,
                "has_timing_overrun": False,
                "max_overrun_s": 0.0,
                "render_wall_s": 0.5,
            }
        )
        schemas.save_json_atomic(ws / "04_scenes" / sid / "render_meta_final.json", rm)

    report = assemble.assemble_lecture(
        ws,
        sb,
        quality="final",
        no_music=True,
        no_sfx=True,
        no_ponder_chime=True,
    )

    assert report["youtube_publish_pack"] == "05_output/youtube_publish_pack.md"
    assert report["used_stream_copy"] is True

    report_disk = json.loads(
        (ws / "05_output" / "assembly_report.json").read_text(encoding="utf-8")
    )
    assert report_disk["youtube_publish_pack"] == "05_output/youtube_publish_pack.md"

    pack_path = ws / "05_output" / "youtube_publish_pack.md"
    assert pack_path.is_file()
    pack_text = pack_path.read_text(encoding="utf-8")
    assert "00:00 The Disagreement Puzzle" in pack_text
    assert "00:04 Chance-Corrected Agreement & Cohen's Kappa" in pack_text
    assert (
        'Adapted from concepts in "AI Evals for Engineers & PMs" by Hamel Husain, Shreya Shankar.'
        in pack_text
    )
    assert "<!-- CTL_SPEC3_EXPLORABLE_LINK -->" in pack_text
    assert "<!-- CTL_SPEC3_SHORTS_LINKS -->" in pack_text
    assert "YouTube Chapter Warnings" in pack_text  # 4.0s chapters < 10.0s YouTube minimum
