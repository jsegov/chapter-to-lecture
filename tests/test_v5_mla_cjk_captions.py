"""Offline unit & integration tests for V5 Phase 3 Milestone 3D (Spec 3 §9.2 #4).

Covers:
  1. CJK / Korean / mixed CJK+ASCII / bit-identical English caption wrapping + kinsoku guard
     in ``assemble.py`` and ``tts_align.py``.
  2. Same-Voice Isochronic Cross-Lingual MLA Dubbing (``dub_lecture.py``):
     - ``bootstrap_voice()`` hard-asserted never called.
     - ``0.95x`` direct placement, ``1.09x`` gentle ``atempo``, ``1.30x`` automatic ``0.82x``
       tighter retry + ``<= 1.12x`` hard cap borrowing up to ``0.85 * hold_s``.
     - ``|dur_dub - dur_en| <= 0.034s`` over bit-identical untouched ``music_bed_48k.wav`` and
       ``sfx_bus_48k.wav`` stems + SHA-256 translation cache hit + Auto-Dub deletion reminder.
  3. Opt-In ``--youtube-endscreen`` lossless visual coda (``assemble.py`` + ``schemas.py`` +
     ``youtube_endscreen_coda.html``):
     - Bit-identical legacy ``compute_assembly_input_hash()`` when disabled.
     - Zero top-level Playwright / Jinja2 / google-genai / scipy imports in ``assemble.py``.
     - ``used_stream_copy == True`` (``-c:v copy``) in BOTH ``final`` (1080p30) and ``draft``
       (480p15) modes, silent narration during coda, ``+2 dB`` music swell + ``2.5s`` exponential
       fade-out, Gate 2 Hook 7.7 ``vertical_manifest.json["phase_locked"]`` handling, and
       unobstructed ``640x360`` + ``296x296`` safe docks.
  4. Accessibility:
     - Rule ``L17`` Concept-Named Deixis WARNING-only guard in ``lint_storyboard.py``.
     - YouTube Studio Descriptive Audio (``dub_lecture.py --descriptive-audio``) with
       ``Charon``/``Iapetus`` distinct secondary voice, ``>= 1.4s`` gap + ``0.35s`` margin
       zero-collision invariant, ``floor((gap_s - 0.30) * 2.8)`` word cap, and ``-10 dB`` music
       ducking.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import math
import subprocess
import sys
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
TEMPLATES_MOTION_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "templates" / "motion"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import assemble
import dub_lecture
import lint_storyboard
import schemas
import tts_align

# ---------------------------------------------------------------------------
# Deterministic Offline Media Fixture Builders (Zero API Spend)
# ---------------------------------------------------------------------------


def _make_sine_wav_bytes(
    duration_s: float,
    *,
    sample_rate: int = 24_000,
    channels: int = 1,
    freq_hz: float = 260.0,
    amplitude: float = 0.22,
) -> bytes:
    nframes = max(1, round(duration_s * sample_rate))
    t = np.arange(nframes, dtype=np.float32) / float(sample_rate)
    mono = (amplitude * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)
    # Short 10ms fade to prevent boundary clicks
    fade = min(int(sample_rate * 0.01), nframes // 4)
    if fade > 1:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        mono[:fade] *= ramp
        mono[-fade:] *= ramp[::-1]
    if channels == 2:
        data = np.stack([mono, mono], axis=1)
    else:
        data = mono
    pcm = np.round(np.clip(data, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _write_wav(path: Path, wav_bytes: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav_bytes)
    return path


def _make_parity_mp4(
    out_mp4: Path,
    *,
    quality: Literal["final", "draft"],
    duration_s: float,
) -> Path:
    """Create a fast synthetic H.264 clip matching exact ``QUALITY_PROFILES[quality]`` parity."""
    prof = assemble._ENDSCREEN_QUALITY_PROFILES[quality]
    fps = int(prof["fps"])
    frames = max(1, round(duration_s * fps))
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x19231F:s={prof['width']}x{prof['height']}:r={fps}:d={duration_s + 0.5:.4f}",
        "-vf",
        "setsar=1,format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
        "-frames:v",
        str(frames),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level:v",
        str(prof["level"]),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-fps_mode",
        "cfr",
        "-crf",
        "28",
        "-preset",
        "veryfast",
        "-g",
        str(prof["gop"]),
        "-keyint_min",
        str(prof["gop"]),
        "-sc_threshold",
        "0",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-video_track_timescale",
        str(prof["timescale"]),
        "-an",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"FFmpeg clip generation failed: {res.stderr}"
    return out_mp4


def _build_three_beat_workspace(
    root: Path,
    *,
    quality: Literal["final", "draft"] = "final",
    with_music: bool = True,
    with_sfx_bus: bool = True,
    with_locked_voice: bool = True,
    beat_specs: list[tuple[str, float, float, str, str]] | None = None,
) -> tuple[Path, schemas.DirectorStoryboard]:
    """Build a complete self-contained offline workspace for MLA, AD, and End-Screen tests."""
    ws = root / "ch04_evals"
    ws.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)

    specs = beat_specs or [
        (
            "s01_b01",
            2.0,
            1.0,
            "Raw agreement looks reassuring at eighty five percent.",
            "Raw agreement looks reassuring at 85%.",
        ),
        (
            "s01_b02",
            2.0,
            2.0,
            "Yet chance agreement silently eats seventy one percent.",
            "Yet chance agreement silently eats 71%.",
        ),
        (
            "s01_b03",
            2.0,
            1.0,
            "Cohen's kappa isolates true skill above random chance.",
            "Cohen's κ isolates true skill above random chance.",
        ),
    ]

    sb_beats: list[schemas.StoryboardBeat] = []
    manifest_beats: list[schemas.BeatAudioTiming] = []
    cur_t = 0.0
    sid = "scene_01_kappa_intuition"
    audio_dir = ws / "03_audio" / sid
    audio_dir.mkdir(parents=True, exist_ok=True)

    for idx, (bid, speech_s, hold_s, spoken, caption) in enumerate(specs, start=1):
        wav_rel = f"03_audio/{sid}/chunk_{idx:02d}.wav"
        _write_wav(ws / wav_rel, _make_sine_wav_bytes(speech_s, freq_hz=220.0 + idx * 40.0))

        tl_start = cur_t
        sp_start = cur_t
        sp_end = cur_t + speech_s
        tl_end = sp_end + hold_s
        cur_t = tl_end

        words = spoken.split()
        step = speech_s / max(1, len(words))
        word_timings = [
            schemas.WordTiming(
                word=w,
                start_s=round(sp_start + k * step, 4),
                end_s=round(sp_start + (k + 1) * step, 4),
            )
            for k, w in enumerate(words)
        ]
        cap_words = tts_align.align_caption_words_to_beat(
            caption, word_timings, sp_start, sp_end, {}
        )

        sb_beats.append(
            schemas.StoryboardBeat(
                beat_id=bid,
                tts_chunk_id=f"s01_chunk_{idx:02d}",
                pedagogical_intent=f"Illustrate {bid} agreement contrast visually",
                audio_track=schemas.BeatAudioTrack(
                    spoken_text=spoken,
                    caption_text=caption,
                    style_cue="exposition",
                    estimated_speech_sec=speech_s,
                    visual_hold_s=hold_s,
                    pause_and_ponder=(hold_s >= 2.0),
                ),
                visual_track=schemas.BeatVisualTrack(
                    layout_zones=schemas.LayoutZones(
                        main_stage=f"Visual diagram for {bid} showing agreement grid"
                    ),
                    on_screen_text_max_words=10,
                    visual_events=[
                        schemas.VisualEvent(
                            trigger="beat_start",
                            action="highlight",
                            target_asset=f"grid_{idx}",
                        )
                    ],
                ),
            )
        )
        manifest_beats.append(
            schemas.BeatAudioTiming(
                beat_id=bid,
                tts_chunk_id=f"s01_chunk_{idx:02d}",
                audio_file=wav_rel,
                style_cue="exposition",
                chunk_audio_start_s=0.0,
                chunk_audio_end_s=speech_s,
                timeline_start_s=round(tl_start, 6),
                timeline_end_s=round(tl_end, 6),
                speech_start_s=round(sp_start, 6),
                speech_end_s=round(sp_end, 6),
                visual_hold_s=hold_s,
                pause_and_ponder=(hold_s >= 2.0),
                spoken_text=spoken,
                caption_text=caption,
                cues={},
                words=word_timings,
                caption_words=cap_words,
            )
        )

    total_scene_s = round(cur_t, 6)
    storyboard = schemas.DirectorStoryboard(
        schema_version="1.0",
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_evals",
        lesson_id="ch04_cohens_kappa",
        title="Chapter 4: Measuring Agreement With Cohen's Kappa",
        running_example="Three reviewers scoring an investor duplex listing",
        target_duration_sec=180,
        is_vertical_slice=True,
        symbol_palette={
            "kappa": schemas.SymbolPaletteEntry(
                hex="#93D2EC",
                color_name="BLUE",
                meaning="chance-corrected inter-rater agreement",
                spoken_as="Cohen's kappa",
            ),
            "P_e": schemas.SymbolPaletteEntry(
                hex="#FAA99B",
                color_name="RED",
                meaning="expected chance agreement baseline",
                spoken_as="P sub e",
            ),
        },
        pronunciation_glossary={"κ": "Cohen's kappa", "P_e": "P sub e"},
        custom_vocabulary=["Cohen's kappa", "chance agreement", "criteria drift"],
        scenes=[
            schemas.StoryboardScene(
                scene_id=sid,
                scene_index=1,
                title="Why Raw Agreement Misleads",
                act="act1_hook",
                visual_modality="manim",
                music_mood="curiosity",
                chapter_marker_label="Why Raw Agreement Misleads",
                estimated_duration_sec=total_scene_s,
                new_technical_terms=["Cohen's kappa", "chance agreement"],
                active_palette_keys=["BLUE", "GREEN", "RED"],
                source_grounding=schemas.SourceGrounding(blocks=["blk_001"], source_pages=[1]),
                canvas_entry_state="clean warm chalkboard stage",
                canvas_exit_state="agreement matrix visible",
                audio_manifest_ref=f"03_audio/{sid}_audio_manifest.json",
                beats=sb_beats,
            )
        ],
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", storyboard)

    audio_manifest = schemas.SceneAudioManifest(
        schema_version="1.0",
        scene_id=sid,
        total_frames=round(total_scene_s * 30),
        total_scene_duration_s=total_scene_s,
        beats=manifest_beats,
    )
    schemas.save_json_atomic(ws / "03_audio" / f"{sid}_audio_manifest.json", audio_manifest)

    # Render matching scene MP4 & render_meta
    tier_name = "final_1080p30" if quality == "final" else "draft_480p15"
    clip_path = ws / "04_scenes" / sid / f"{tier_name}.mp4"
    _make_parity_mp4(clip_path, quality=quality, duration_s=total_scene_s)
    probe = assemble.probe_video_clip(clip_path, expected_fps=30 if quality == "final" else 15)
    render_meta = schemas.RenderMeta(
        schema_version="1.0",
        scene_id=sid,
        quality=tier_name,
        artifact_path=f"04_scenes/{sid}/{tier_name}.mp4",
        code_hash=schemas.canonical_sha256({"code": sid}),
        render_input_hash=schemas.canonical_sha256({"sid": sid, "tier": tier_name}),
        mp4_sha256=schemas.file_sha256(clip_path),
        color_graded=True,
        saturation=1.04,
        stream_spec=schemas.StreamSpec(
            codec="h264",
            profile=probe.profile or "High",
            level=41 if quality == "final" else 31,
            width=probe.width,
            height=probe.height,
            fps=probe.fps,
            pix_fmt="yuv420p",
            video_track_timescale=30000 if quality == "final" else 15000,
            color_space="bt709",
            has_audio=False,
            duration_s=probe.duration_s,
            frame_count=probe.nb_frames,
        ),
        geometry_passed=True,
        geometry_error_count=0,
        has_timing_overrun=False,
        max_overrun_s=0.0,
        render_wall_s=0.5,
    )
    schemas.save_json_atomic(ws / "04_scenes" / sid / f"render_meta_{quality}.json", render_meta)

    if with_music:
        _write_wav(
            ws / "03_audio" / "music_bed_48k.wav",
            _make_sine_wav_bytes(
                total_scene_s,
                sample_rate=48_000,
                channels=2,
                freq_hz=146.83,
                amplitude=0.16,
            ),
        )

    if with_sfx_bus:
        _write_wav(
            ws / "03_audio" / "sfx_bus_48k.wav",
            _make_sine_wav_bytes(
                total_scene_s,
                sample_rate=48_000,
                channels=2,
                freq_hz=587.33,
                amplitude=0.04,
            ),
        )

    if with_locked_voice:
        locked_voice = tts_align.VoiceConfig(
            schema_version="2.0",
            mode="designed",
            model="gemini-3.8-flash-tts",
            voice_id="voice_8r0ck3rv1fyy",
            display_name="Whiteboard Peer Educator",
            language="en-US",
            omit_language_on_synth=False,
            style_map_version=2,
            style_map=dict(tts_align.DESIGNED_STYLE_MAP),
        )
        schemas.save_json_atomic(ws / "03_audio" / "voice_config.json", locked_voice)

    proj = schemas.ProjectManifest(
        schema_version="1.0",
        book_id="evals_for_ai_engineers",
        chapter_id="ch04_evals",
        chapter_title="Measuring Agreement",
        created_at=now,
        updated_at=now,
        config=schemas.ProjectConfig(enable_sfx=False),
    )
    schemas.save_project_manifest(proj, ws / "project.json")
    return ws, storyboard


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _segment_rms_dbfs(wav_path: Path, start_s: float, end_s: float) -> float:
    arr, sr = assemble._read_wav_stereo_float32(wav_path)
    i0 = max(0, min(len(arr), round(start_s * sr)))
    i1 = max(i0, min(len(arr), round(end_s * sr)))
    seg = arr[i0:i1]
    if len(seg) == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(seg, dtype=np.float64))))
    return 20.0 * math.log10(rms) if rms > 1e-9 else -120.0


# ---------------------------------------------------------------------------
# 1. CJK / Korean / Mixed / Bit-Identical English Caption Wrapping Golden Tests
# ---------------------------------------------------------------------------


def test_cjk_caption_locale_profiles_and_auto_detection() -> None:
    # Latin / English legacy profiles
    for loc in (None, "en-US", "es-419", "fr-FR", "pt-BR", "de-DE"):
        prof = assemble.resolve_caption_locale_profile(loc, ["Cohen's", "kappa", "agreement"])
        assert prof.join_mode == "space"
        assert prof.max_line_len == 42
        assert prof.display_width_mode == "chars"
        assert prof.clause_punct == ".?!;:,—"

    # Explicit CJK no-space locales
    for loc in ("ja-JP", "ja", "zh-CN", "zh-TW", "yue-HK"):
        prof = assemble.resolve_caption_locale_profile(loc)
        assert prof.join_mode == "cjk_smart"
        assert prof.max_line_len == 20
        assert prof.display_width_mode == "cjk_units"
        assert "。" in prof.kinsoku_line_start
        assert "、" in prof.kinsoku_line_start
        assert "」" in prof.kinsoku_line_start

    # Auto-detected CJK when locale=None and >=35% CJK chars
    auto_ja = assemble.resolve_caption_locale_profile(
        None, ["今", "度", "は", "評", "価", "で", "す"]
    )
    assert auto_ja.join_mode == "cjk_smart"
    assert auto_ja.max_line_len == 20

    # Spaced Korean
    ko = assemble.resolve_caption_locale_profile("ko-KR")
    assert ko.join_mode == "space"
    assert ko.max_line_len == 24
    assert ko.display_width_mode == "cjk_units"


def test_japanese_char_tokens_zero_phantom_spaces_and_kinsoku_guard() -> None:
    # Reproduces exp2_localization's char-level ASR token bug: ["今", "度", "は", ...]
    ja_tokens = list("今度は評価指標の偶然一致を正確に計算してみましょう。")
    lines = assemble.wrap_caption_lines(ja_tokens, locale="ja-JP")
    assert lines is not None
    assert 1 <= len(lines) <= 2

    prof = assemble.resolve_caption_locale_profile("ja-JP")
    joined = "".join(lines)
    assert "今 度 は" not in joined
    assert joined.startswith("今度は")
    assert " " not in joined  # zero phantom spaces in pure Japanese!
    for line in lines:
        assert assemble.caption_display_width(line, prof) <= 20.0 + 1e-9

    # Kinsoku line-start guard: Line 2 MUST NEVER start with 。、？！）」』】・
    kinsoku_case = list("評価の一致率が高すぎる場合、偶然の一致を差し引く必要がある。")
    klines = assemble.wrap_caption_lines(kinsoku_case, locale="ja-JP")
    assert klines is not None and len(klines) == 2
    assert klines[1][0] not in assemble.CAPTION_CJK_KINSOKU_LINE_START
    # Clause punctuation bonus splits cleanly right AFTER '、'
    assert klines[0].endswith("、")
    for line in klines:
        assert assemble.caption_display_width(line, prof) <= 20.0 + 1e-9

    # Boundary kinsoku: 20 CJK chars followed by '。' MUST pull 1 char onto line 2 rather than starting line 2 with '。'
    edge_21 = list("あいうえおかきくけこさしすせそたちつてと。")
    edge_lines = assemble.wrap_caption_lines(edge_21, locale="ja-JP")
    assert edge_lines is not None and len(edge_lines) == 2
    assert edge_lines[1][0] != "。"
    assert edge_lines[1].endswith("。")


def test_chinese_korean_and_mixed_cjk_ascii_wrapping() -> None:
    # Chinese (zh-CN): no phantom spaces, <=20 full-width units, kinsoku respected
    zh_tokens = list("即使原始一致率达到百分之八十五，随机一致性仍然可能非常高。")
    zh_lines = assemble.wrap_caption_lines(zh_tokens, locale="zh-CN")
    assert zh_lines is not None and len(zh_lines) == 2
    zh_prof = assemble.resolve_caption_locale_profile("zh-CN")
    assert " " not in "".join(zh_lines)
    assert zh_lines[1][0] not in assemble.CAPTION_CJK_KINSOKU_LINE_START
    for line in zh_lines:
        assert assemble.caption_display_width(line, zh_prof) <= 20.0 + 1e-9

    # Korean (ko-KR): space-preserved, <=24 full-width display units
    ko_words = [
        "우연에",
        "의한",
        "일치를",
        "제외하면",
        "실제",
        "평가자의",
        "신뢰도를",
        "정확히",
        "측정할",
        "수",
        "있습니다.",
    ]
    ko_lines = assemble.wrap_caption_lines(ko_words, locale="ko-KR")
    assert ko_lines is not None and len(ko_lines) == 2
    ko_prof = assemble.resolve_caption_locale_profile("ko-KR")
    assert " " in ko_lines[0] and " " in ko_lines[1]
    assert " ".join(ko_lines) == " ".join(ko_words)
    for line in ko_lines:
        assert assemble.caption_display_width(line, ko_prof) <= 24.0 + 1e-9

    # Mixed CJK + ASCII/Greek: "Cohen's κ" stays intact while Japanese has zero phantom spaces!
    mixed_tokens = [
        "今",
        "度",
        "は",
        "Cohen's",
        "κ",
        "で",
        "85%",
        "agreement",
        "を",
        "検",
        "証",
        "し",
        "ま",
        "す",
        "。",
    ]
    ja_prof = assemble.resolve_caption_locale_profile("ja-JP")
    joined_direct = assemble.join_caption_tokens(mixed_tokens, ja_prof)
    assert joined_direct == "今度はCohen's κで85% agreementを検証します。"
    mixed_lines = assemble.wrap_caption_lines(mixed_tokens, locale="ja-JP")
    assert mixed_lines is not None and 1 <= len(mixed_lines) <= 2
    assert "Cohen's κ" in mixed_lines[0]
    assert "今 度 は" not in "".join(mixed_lines)
    for line in mixed_lines:
        assert assemble.caption_display_width(line, ja_prof) <= 20.0 + 1e-9


def test_english_caption_wrapping_bit_identical_and_tts_align_cjk_locale() -> None:
    en_words = [
        "Raw",
        "agreement",
        "hits",
        "85%,",
        "yet",
        "chance",
        "agreement",
        "already",
        "accounts",
        "for",
        "71%.",
    ]
    # Exact bit-identical legacy output between locale=None and locale="en-US"
    legacy_none = assemble.wrap_caption_lines(en_words)
    legacy_en = assemble.wrap_caption_lines(en_words, locale="en-US")
    assert legacy_none == legacy_en
    assert legacy_none is not None
    assert all(len(line) <= 42 for line in legacy_none)
    assert " ".join(legacy_none) == " ".join(en_words)

    en_short = [
        "When",
        "two",
        "raters",
        "agree,",
        "we",
        "still",
        "subtract",
        "expected",
        "chance",
        "overlap.",
    ]
    res_none = assemble.wrap_caption_lines(en_short)
    res_en = assemble.wrap_caption_lines(en_short, locale="en-US")
    assert res_none == (
        "When two raters agree, we still",
        "subtract expected chance overlap.",
    )
    assert res_en == res_none

    # tts_align.align_caption_words_to_beat() CJK char segmentation vs English legacy
    ja_aligned = tts_align.align_caption_words_to_beat(
        "今度はCohen's κを計算します。",
        [
            schemas.WordTiming(word="今度は", start_s=0.0, end_s=0.5),
            schemas.WordTiming(word="Cohen's", start_s=0.5, end_s=0.9),
            schemas.WordTiming(word="κ", start_s=0.9, end_s=1.2),
            schemas.WordTiming(word="を計算します。", start_s=1.2, end_s=2.0),
        ],
        0.0,
        2.0,
        {},
        locale="ja-JP",
    )
    ja_texts = [cw.text for cw in ja_aligned]
    assert ja_texts[:3] == ["今", "度", "は"]
    assert "Cohen's" in ja_texts
    assert "κ" in ja_texts
    assert ja_texts[-1] == "。"

    # English default remains strictly whitespace-split and monotonic
    en_aligned_default = tts_align.align_caption_words_to_beat(
        "Cohen's κ beats chance.",
        [
            schemas.WordTiming(word="Cohen's", start_s=0.0, end_s=0.5),
            schemas.WordTiming(word="kappa", start_s=0.5, end_s=0.9),
            schemas.WordTiming(word="beats", start_s=0.9, end_s=1.3),
            schemas.WordTiming(word="chance", start_s=1.3, end_s=1.8),
        ],
        0.0,
        1.8,
        {"κ": "kappa"},
    )
    en_aligned_explicit = tts_align.align_caption_words_to_beat(
        "Cohen's κ beats chance.",
        [
            schemas.WordTiming(word="Cohen's", start_s=0.0, end_s=0.5),
            schemas.WordTiming(word="kappa", start_s=0.5, end_s=0.9),
            schemas.WordTiming(word="beats", start_s=0.9, end_s=1.3),
            schemas.WordTiming(word="chance", start_s=1.3, end_s=1.8),
        ],
        0.0,
        1.8,
        {"κ": "kappa"},
        locale="en-US",
    )
    assert [c.model_dump() for c in en_aligned_default] == [
        c.model_dump() for c in en_aligned_explicit
    ]
    assert [c.text for c in en_aligned_default] == ["Cohen's", "κ", "beats", "chance."]


# ---------------------------------------------------------------------------
# 2. Isochronic MLA Dubbing & Same-Voice Lock (`dub_lecture.py`)
# ---------------------------------------------------------------------------


def test_mla_dubbing_isochronic_safety_valve_same_voice_lock_and_untouched_stems(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Verify Gate 2 Hooks 7.1 & 7.6 defaults
    assert dub_lecture.DEFAULT_MLA_TTS_MODEL == "gemini-3.8-flash-tts"
    assert dub_lecture.LOCALE_CHARS_PER_SEC["es"] == 16.5
    assert dub_lecture.LOCALE_CHARS_PER_SEC["ja"] == 6.8
    assert dub_lecture.LOCALE_CHARS_PER_SEC["pt"] == 15.5
    assert dub_lecture.LOCALE_CHARS_PER_SEC["fr"] == 15.0
    assert dub_lecture.LOCALE_CHARS_PER_SEC["de"] == 14.0

    # HARD ASSERTION: bootstrap_voice MUST NEVER be called during dubbing
    def _forbid_bootstrap(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("tts_align.bootstrap_voice() must NEVER be called by dub_lecture.py!")

    monkeypatch.setattr(tts_align, "bootstrap_voice", _forbid_bootstrap)

    ws, sb = _build_three_beat_workspace(
        tmp_path,
        quality="final",
        with_music=True,
        with_sfx_bus=True,
        with_locked_voice=True,
    )
    music_sha_before = _sha256_file(ws / "03_audio" / "music_bed_48k.wav")
    sfx_sha_before = _sha256_file(ws / "03_audio" / "sfx_bus_48k.wav")

    # Compute exact beat windows so we drive 0.95x, 1.09x, and 1.30x ratios cleanly!
    tl = assemble.build_reconciled_timeline(ws, sb, quality="final")
    plans = {p.beat_id: p for p in dub_lecture.build_beat_dub_plans(tl, "ja-JP")}
    # s01_b01: speech=2.0, hold=1.0 -> window=2.60s
    # s01_b02: speech=2.0, hold=2.0 -> window=3.20s
    # s01_b03: speech=2.0, hold=1.0 -> window=2.60s, max_borrow=2.85s
    assert math.isclose(plans["s01_b01"].window_s, 2.60, abs_tol=1e-4)
    assert math.isclose(plans["s01_b02"].window_s, 3.20, abs_tol=1e-4)
    assert math.isclose(plans["s01_b03"].window_s, 2.60, abs_tol=1e-4)

    translate_calls: list[tuple[str, int, int]] = []
    seen_voice_ids: list[str] = []

    def fake_translate(
        plan: dub_lecture.BeatDubPlan,
        char_budget: int,
        attempt: int,
        glossary: Any,
    ) -> dub_lecture.TranslatedBeatResult:
        translate_calls.append((plan.beat_id, char_budget, attempt))
        if plan.beat_id == "s01_b01":
            txt = "今度は単純一致率が85%に見えます。"
        elif plan.beat_id == "s01_b02":
            txt = "しかし偶然一致がすでに71%を占めています。"
        else:
            txt = (
                "Cohen's κは偶然を除いた真のスキルを測ります。"
                if attempt == 2
                else "Cohen's κは偶然による一致をすべて差し引いて本当のスキルだけを分離して測定します。"
            )
        return dub_lecture.TranslatedBeatResult(
            beat_id=plan.beat_id,
            spoken_text=txt,
            caption_text=txt,
        )

    def fake_synth(
        text: str,
        voice_cfg: tts_align.VoiceConfig,
        style_cue: str,
        beat_id: str,
        attempt: int,
    ) -> bytes:
        seen_voice_ids.append(voice_cfg.voice_id)
        win = plans[beat_id].window_s
        if beat_id == "s01_b01":
            dur = win * 0.95  # <= 1.00 -> direct placement!
        elif beat_id == "s01_b02":
            dur = win * 1.09  # 1.00..1.12 -> gentle atempo!
        else:
            # Beat 3: attempt 1 is 1.30x -> triggers 0.82x tighter retry!
            # Attempt 2 stays at 1.24x (> 1.12x) -> exercises hard 1.12x cap + 0.85*hold borrow + warning!
            dur = win * 1.30 if attempt == 1 else win * 1.24
        return _make_sine_wav_bytes(dur, sample_rate=24_000, channels=1, freq_hz=280.0)

    report = dub_lecture.dub_lecture_language(
        ws,
        sb,
        lang="ja-JP",
        quality="final",
        tier="B",
        tts_mode="batch",
        emit_wav=True,
        skip_transcribe=True,
        skip_thumbnails=True,
        translate_fn=fake_translate,
        synth_fn=fake_synth,
    )

    # Same-voice lock verified
    assert report["voice_id"] == "voice_8r0ck3rv1fyy"
    assert report["voice_mode"] == "designed"
    assert report["bootstrap_voice_called"] is False
    assert all(vid == "voice_8r0ck3rv1fyy" for vid in seen_voice_ids)

    # Safety-valve outcomes across all 3 beats
    by_beat = {entry["beat_id"]: entry for entry in report["per_beat"]}
    assert by_beat["s01_b01"]["action"] == "direct"
    assert by_beat["s01_b01"]["atempo_applied"] == 1.0
    assert by_beat["s01_b01"]["retry_triggered"] is False

    assert by_beat["s01_b02"]["action"] == "atempo"
    assert 1.05 <= by_beat["s01_b02"]["atempo_applied"] <= 1.12
    assert by_beat["s01_b02"]["retry_triggered"] is False

    assert by_beat["s01_b03"]["retry_triggered"] is True
    assert by_beat["s01_b03"]["atempo_capped"] is True
    assert by_beat["s01_b03"]["borrowed_hold"] is True
    assert by_beat["s01_b03"]["atempo_applied"] <= 1.12
    assert report["max_atempo_applied"] <= 1.12
    assert any("s01_b03" in w for w in report["warnings"])

    # Verify tighter 0.82x retry budget was passed on s01_b03 attempt 2
    b3_calls = [c for c in translate_calls if c[0] == "s01_b03"]
    assert len(b3_calls) == 2
    assert b3_calls[0][2] == 1 and b3_calls[1][2] == 2
    assert b3_calls[1][1] == plans["s01_b03"].retry_char_budget
    assert b3_calls[1][1] < b3_calls[0][1]

    # Exact duration parity: |dur_dub - dur_en| <= 0.034s (<= 1 frame @ 30fps)
    assert report["duration_delta_s"] <= 0.034, (
        f"Expected |dur_dub - dur_en| <= 0.034s, got {report['duration_delta_s']}s"
    )
    dub_m4a = ws / report["artifacts"]["dub_m4a"]
    dub_wav = ws / report["artifacts"]["dub_wav"]
    assert dub_m4a.is_file() and dub_m4a.stat().st_size > 1000
    assert dub_wav.is_file() and dub_wav.stat().st_size > 1000

    # English stems MUST remain 100% untouched (bit-identical SHA-256!)
    assert _sha256_file(ws / "03_audio" / "music_bed_48k.wav") == music_sha_before
    assert _sha256_file(ws / "03_audio" / "sfx_bus_48k.wav") == sfx_sha_before

    # CJK-safe captions emitted with zero phantom spaces & <= 20 display units/line
    vtt_text = (ws / report["artifacts"]["captions_vtt"]).read_text(encoding="utf-8")
    assert "WEBVTT" in vtt_text
    assert "今度は" in vtt_text
    assert "今 度 は" not in vtt_text
    assert "Cohen's κ" in vtt_text
    ja_prof = assemble.resolve_caption_locale_profile("ja-JP")
    for raw_line in vtt_text.splitlines():
        if not raw_line or raw_line == "WEBVTT" or "-->" in raw_line:
            continue
        assert assemble.caption_display_width(raw_line, ja_prof) <= 20.0 + 1e-9

    # Localized YouTube metadata includes Auto-Dub deletion reminder & Tier-B strings exist
    yt_meta = json.loads((ws / report["artifacts"]["youtube_metadata"]).read_text(encoding="utf-8"))
    assert "Auto-Dub" in yt_meta["youtube_auto_dub_deletion_reminder"]
    assert (ws / report["artifacts"]["tier_b_strings"]).is_file()

    # Re-running hits SHA-256 translation cache with 0 new translate calls!
    translate_calls.clear()
    report2 = dub_lecture.dub_lecture_language(
        ws,
        sb,
        lang="ja-JP",
        quality="final",
        tier="A",
        tts_mode="batch",
        skip_transcribe=True,
        skip_thumbnails=True,
        translate_fn=fake_translate,
        synth_fn=fake_synth,
    )
    assert len(translate_calls) == 0
    assert report2["translation_cache_hits"] == 3


def test_mla_dubbing_rejects_missing_locked_voice_without_calling_bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_bootstrap(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("bootstrap_voice must never be called")

    monkeypatch.setattr(tts_align, "bootstrap_voice", _forbid_bootstrap)
    ws, sb = _build_three_beat_workspace(tmp_path, with_locked_voice=False)
    with pytest.raises(dub_lecture.VoiceLockError, match="NEVER creates new voices"):
        dub_lecture.dub_lecture_language(ws, sb, lang="es-419", skip_transcribe=True)


# ---------------------------------------------------------------------------
# 3. Opt-In `--youtube-endscreen` Lossless Visual Coda & Legacy Hash Parity
# ---------------------------------------------------------------------------


def test_assemble_keeps_zero_top_level_browser_or_genai_or_scipy_imports() -> None:
    src = (SCRIPTS_DIR / "assemble.py").read_text(encoding="utf-8")
    tree = ast.parse(src, filename="assemble.py")
    forbidden = {"google", "genai", "playwright", "jinja2", "render_assets", "scipy"}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top not in forbidden, f"Forbidden top-level import in assemble.py: {top}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            assert top not in forbidden, f"Forbidden top-level import in assemble.py: {top}"


def test_endscreen_hash_parity_template_docks_and_stream_copy_final_and_draft(
    tmp_path: Path,
) -> None:
    # 1. Bit-identical legacy compute_assembly_input_hash when youtube_endscreen_s is omitted/None/0
    base_kwargs: dict[str, Any] = {
        "scene_mp4_hashes": [("scene_01_intro", "sha256:" + "a" * 64)],
        "audio_manifest_hashes": [("scene_01_intro", "sha256:" + "b" * 64)],
        "beat_offset_hashes": [("scene_01_intro", None)],
        "music_cfg_hash": "sha256:" + "c" * 64,
        "target_lufs": -14.0,
        "quality": "final",
    }
    h_legacy = schemas.compute_assembly_input_hash(**base_kwargs)
    h_none = schemas.compute_assembly_input_hash(**base_kwargs, youtube_endscreen_s=None)
    h_zero = schemas.compute_assembly_input_hash(**base_kwargs, youtube_endscreen_s=0.0)
    h_enabled = schemas.compute_assembly_input_hash(**base_kwargs, youtube_endscreen_s=15.0)
    assert h_legacy == h_none == h_zero
    assert h_enabled != h_legacy

    # 2. Verify youtube_endscreen_coda.html template structure & safe dock geometry
    tpl_path = TEMPLATES_MOTION_DIR / "youtube_endscreen_coda.html"
    assert tpl_path.is_file()
    tpl_text = tpl_path.read_text(encoding="utf-8")
    assert "window.__ctlSetTime" in tpl_text
    assert 'data-clear-dock="video"' in tpl_text
    assert 'data-clear-dock="subscribe"' in tpl_text
    assert "left: 112px;" in tpl_text and "top: 390px;" in tpl_text
    assert "width: 640px;" in tpl_text and "height: 360px;" in tpl_text
    assert "left: 1312px;" in tpl_text and "top: 422px;" in tpl_text
    assert "width: 296px;" in tpl_text and "height: 296px;" in tpl_text
    # Subscribe bottom (422 + 296 = 718) stays >= 120px above bottom player bar (y=940)
    docks = assemble.ENDSCREEN_SAFE_DOCKS_1080P
    assert docks["bottom_player_bar"]["y0"] - docks["subscribe_dock"]["y1"] >= 120
    assert "Chapter " not in tpl_text

    # Duration clamping [10.0, 20.0]
    assert assemble.clamp_endscreen_duration_s(5.0) == 10.0
    assert assemble.clamp_endscreen_duration_s(15.0) == 15.0
    assert assemble.clamp_endscreen_duration_s(30.0) == 20.0

    # 3. End-to-end FINAL (1080p30) mode: legacy OFF vs --youtube-endscreen ON (-c:v copy!)
    ws_final, sb_final = _build_three_beat_workspace(tmp_path / "final_run", quality="final")
    # Default OFF preserves exact legacy project.json hash
    rep_off = assemble.assemble_lecture(
        ws_final, sb_final, quality="final", no_sfx=True, no_ponder_chime=True
    )
    assert rep_off["used_stream_copy"] is True
    assert "youtube_endscreen" not in rep_off
    proj_off = schemas.load_project_manifest(ws_final / "project.json")
    off_hash = proj_off.stages.assembly_final.input_hash
    lecture_dur_s = rep_off["total_duration_s"]

    # Add vertical_manifest.json with phase_locked=False (Gate 2 Hook 7.7 acrossfade fallback)
    vert_dir = ws_final.parent / "music_vertical"
    vert_dir.mkdir(parents=True, exist_ok=True)
    _write_wav(
        vert_dir / "stem_pause_bed.wav",
        _make_sine_wav_bytes(18.0, sample_rate=48_000, channels=2, freq_hz=196.0, amplitude=0.14),
    )
    (vert_dir / "vertical_manifest.json").write_text(
        json.dumps({"schema_version": "1.0", "phase_locked": False}), encoding="utf-8"
    )

    rep_on_final = assemble.assemble_lecture(
        ws_final,
        sb_final,
        quality="final",
        no_sfx=True,
        no_ponder_chime=True,
        youtube_endscreen=True,
        endscreen_duration_s=15.0,
        endscreen_prefer_playwright=False,
    )
    assert rep_on_final["used_stream_copy"] is True, rep_on_final["fallback_reasons"]
    assert rep_on_final["fallback_reasons"] == []
    assert math.isclose(rep_on_final["total_duration_s"], lecture_dur_s + 15.0, abs_tol=0.05)
    assert rep_on_final["youtube_endscreen"]["enabled"] is True
    assert rep_on_final["youtube_endscreen"]["narration_silent_during_coda"] is True
    assert "Chapter 4" not in rep_on_final["youtube_endscreen"]["header_title"]
    assert rep_on_final["youtube_endscreen"]["music_coda"]["phase_locked"] is False
    assert rep_on_final["youtube_endscreen"]["music_coda"]["strategy"] == "acrossfade_2_5s"
    proj_on = schemas.load_project_manifest(ws_final / "project.json")
    assert proj_on.stages.assembly_final.input_hash != off_hash

    # Verify music coda swell (+2 dB) & exponential fade-out to silence
    ext_music = ws_final / "05_output" / ".tmp" / "music_bed_endscreen_final_48k.wav"
    assert ext_music.is_file()
    mid_coda_rms = _segment_rms_dbfs(ext_music, lecture_dur_s + 3.0, lecture_dur_s + 7.0)
    tail_coda_rms = _segment_rms_dbfs(ext_music, lecture_dur_s + 14.7, lecture_dur_s + 15.0)
    assert mid_coda_rms > -30.0
    assert tail_coda_rms < -45.0

    # Verify SILENT narration during coda (assemble with --no-music -> coda audio is pure silence!)
    rep_silent_coda = assemble.assemble_lecture(
        ws_final,
        sb_final,
        quality="final",
        no_music=True,
        no_sfx=True,
        no_ponder_chime=True,
        youtube_endscreen=True,
        endscreen_duration_s=10.0,
        endscreen_prefer_playwright=False,
    )
    assert rep_silent_coda["used_stream_copy"] is True
    pre_master = ws_final / "03_audio" / "pre_master_48k.wav"
    coda_voice_rms = _segment_rms_dbfs(pre_master, lecture_dur_s + 0.2, lecture_dur_s + 9.8)
    assert coda_voice_rms < -80.0, (
        f"Expected silent narration during coda, got {coda_voice_rms} dBFS"
    )

    # 4. End-to-end DRAFT (480p15, level 3.1, gop 30, timescale 15000) mode: used_stream_copy == True!
    ws_draft, sb_draft = _build_three_beat_workspace(tmp_path / "draft_run", quality="draft")
    rep_on_draft = assemble.assemble_lecture(
        ws_draft,
        sb_draft,
        quality="draft",
        fast_draft=True,
        no_sfx=True,
        no_ponder_chime=True,
        youtube_endscreen=True,
        endscreen_duration_s=12.0,
        endscreen_prefer_playwright=False,
    )
    assert rep_on_draft["used_stream_copy"] is True, rep_on_draft["fallback_reasons"]
    assert rep_on_draft["fallback_reasons"] == []
    assert rep_on_draft["probe"]["width"] == 854
    assert rep_on_draft["probe"]["height"] == 480
    assert rep_on_draft["probe"]["r_frame_rate"] == "15/1"


# ---------------------------------------------------------------------------
# 4. Accessibility: Rule L17 Concept-Named Deixis & Descriptive Audio
# ---------------------------------------------------------------------------


def test_l17_concept_named_deixis_flags_bare_pointers_and_passes_self_describing(
    tmp_path: Path,
) -> None:
    ws, sb = _build_three_beat_workspace(
        tmp_path,
        beat_specs=[
            (
                "s01_b01",
                2.5,
                0.8,
                "Look at the red box on the left and this yellow square.",
                "Look at the red box on the left and this yellow square.",
            ),
            (
                "s01_b02",
                2.5,
                0.8,
                "Notice how the green bar drops here while something shifts over on the right.",
                "Notice how the green bar drops here.",
            ),
            (
                "s01_b03",
                2.5,
                0.8,
                "That blue Pass-Pass corner and the coral false-positive tail explain everything.",
                "That blue Pass-Pass corner and coral false-positive tail explain everything.",
            ),
            (
                "s01_b04",
                2.5,
                0.8,
                "Watch the emerald agreement bar climb as Cohen's kappa stabilizes.",
                "Watch the emerald agreement bar climb as Cohen's κ stabilizes.",
            ),
        ],
    )

    report = lint_storyboard.lint_storyboard_data(
        sb.model_dump(mode="json"),
        workspace=ws,
    )
    l17_findings = [f for f in report.findings if f.rule_id == "L17"]
    assert len(l17_findings) >= 3
    assert all(f.severity == "WARNING" for f in l17_findings)
    assert report.metrics.deixis_warning_count == len(l17_findings)

    flagged_beats = {f.beat_id for f in l17_findings}
    assert "s01_b01" in flagged_beats
    assert "s01_b02" in flagged_beats
    # Self-describing concept-named beats MUST pass cleanly with 0 L17 warnings!
    assert "s01_b03" not in flagged_beats
    assert "s01_b04" not in flagged_beats


def test_descriptive_audio_voice_lock_gap_margin_word_cap_and_music_duck(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_bootstrap(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("bootstrap_voice must never be called in Descriptive Audio mode!")

    monkeypatch.setattr(tts_align, "bootstrap_voice", _forbid_bootstrap)

    # Reject non-AD voices; accept Charon and Iapetus
    with pytest.raises(dub_lecture.VoiceLockError):
        dub_lecture.validate_ad_voice("Sadaltager")
    with pytest.raises(dub_lecture.VoiceLockError):
        dub_lecture.validate_ad_voice("voice_8r0ck3rv1fyy")
    assert dub_lecture.validate_ad_voice("Charon").voice_id == "Charon"
    assert dub_lecture.validate_ad_voice("Iapetus").voice_id == "Iapetus"

    # Build workspace with:
    #   b01: speech [0.0..2.0], hold=0.8s (gap=0.8s < 1.4s -> MUST BE SKIPPED!)
    #   b02: speech [2.8..4.8], hold=3.0s (gap=3.0s >= 1.4s -> AD window [5.15..7.45], usable=2.30s!)
    #   b03: speech [7.8..9.8], hold=2.0s (trailing gap=2.0s >= 1.4s -> AD window [10.15..11.80], usable=1.65s!)
    ws, sb = _build_three_beat_workspace(
        tmp_path,
        quality="final",
        with_music=True,
        with_sfx_bus=True,
        beat_specs=[
            ("s01_b01", 2.0, 0.8, "First short statement.", "First short statement."),
            ("s01_b02", 2.0, 3.0, "Second statement before long visual hold.", "Second statement."),
            ("s01_b03", 2.0, 2.0, "Final statement before trailing hold.", "Final statement."),
        ],
    )
    music_sha_before = _sha256_file(ws / "03_audio" / "music_bed_48k.wav")
    tl = assemble.build_reconciled_timeline(ws, sb, quality="final")

    # Verify gap scanner enforces >=1.4s min gap & 0.35s safety margin
    gaps = dub_lecture.scan_descriptive_audio_gaps(tl, sb)
    assert len(gaps) == 2
    assert all(g.raw_gap_s >= 1.4 for g in gaps)

    speech_intervals = [
        (
            rs.global_start_s + b.effective_speech_start_s,
            rs.global_start_s + b.effective_speech_end_s,
        )
        for rs in tl.scenes
        for b in rs.beats
    ]
    for g in gaps:
        assert g.max_words == math.floor((g.usable_s - 0.30) * 2.8)
        assert g.max_words <= math.floor((g.raw_gap_s - 0.30) * 2.8)
        for sp_s, sp_e in speech_intervals:
            # Zero narrator collision with >= 0.35s clearance!
            assert (g.ad_window_end_s <= sp_s - 0.35 + 1e-6) or (
                g.ad_window_start_s >= sp_e + 0.35 - 1e-6
            )

    # Run full Descriptive Audio generation with mocked AD script (testing word-cap clamp!) & AD TTS
    used_ad_voices: list[str] = []

    def fake_script_ad(found_gaps: Any) -> dict[str, str]:
        return {
            g.gap_id: (
                "Split chalkboard duplex shows two sage passes one coral fail and animated matrix"
            )
            for g in found_gaps
        }

    def fake_ad_synth(text: str, voice_cfg: tts_align.VoiceConfig, gap_id: str) -> bytes:
        used_ad_voices.append(voice_cfg.voice_id)
        return _make_sine_wav_bytes(1.1, sample_rate=24_000, channels=1, freq_hz=330.0)

    ad_rep = dub_lecture.generate_descriptive_audio(
        ws,
        sb,
        quality="final",
        ad_voice="Iapetus",
        script_ad_fn=fake_script_ad,
        ad_synth_fn=fake_ad_synth,
    )

    assert ad_rep["ad_voice"] == "Iapetus"
    assert ad_rep["bootstrap_voice_called"] is False
    assert ad_rep["music_duck_db"] == -10.0
    assert ad_rep["cues_count"] == 2
    assert all(v == "Iapetus" for v in used_ad_voices)

    # Verify word caps & zero narrator collision on placed AD cues
    for cue in ad_rep["cues"]:
        assert cue["word_count"] <= cue["max_words"]
        assert cue["ad_end_s"] <= cue["ad_window_end_s"] + 1e-6
        for sp_s, sp_e in speech_intervals:
            assert (cue["ad_end_s"] <= sp_s - 0.35 + 1e-5) or (
                cue["ad_start_s"] >= sp_e + 0.35 - 1e-5
            )

    # Verify -10 dB music ducking under AD windows while source music_bed_48k.wav stays untouched!
    assert _sha256_file(ws / "03_audio" / "music_bed_48k.wav") == music_sha_before
    ducked_music = ws / ad_rep["artifacts"]["ducked_music_bed_wav"]
    assert ducked_music.is_file()
    unducked_rms = _segment_rms_dbfs(ducked_music, 1.0, 2.0)
    first_cue = ad_rep["cues"][0]
    ducked_rms = _segment_rms_dbfs(
        ducked_music, first_cue["ad_start_s"] + 0.15, first_cue["ad_end_s"] - 0.15
    )
    attenuation_db = ducked_rms - unducked_rms
    assert -10.6 <= attenuation_db <= -9.4, (
        f"Expected ~-10.0 dB music duck under AD window, got {attenuation_db:.2f} dB"
    )

    # Output files exist and match timeline length cleanly
    ad_m4a = ws / ad_rep["artifacts"]["audio_description_m4a"]
    ad_json = ws / ad_rep["artifacts"]["ad_script_json"]
    assert ad_m4a.is_file() and ad_m4a.stat().st_size > 1000
    assert ad_json.is_file()
    assert ad_rep["duration_delta_s"] <= 0.05


def test_endscreen_phase_locked_vertical_music_and_cjk_build_caption_cues_fallback(
    tmp_path: Path,
) -> None:
    # 1. phase_locked=True vertical stem splice + +2 dB swell + 2.5s exp fade-out
    ws, sb = _build_three_beat_workspace(tmp_path / "vert_locked", quality="final")
    vert_dir = ws.parent / "music_vertical"
    vert_dir.mkdir(parents=True, exist_ok=True)
    _write_wav(
        vert_dir / "stem_pause_bed.wav",
        _make_sine_wav_bytes(16.0, sample_rate=48_000, channels=2, freq_hz=220.0, amplitude=0.14),
    )
    (vert_dir / "vertical_manifest.json").write_text(
        json.dumps({"schema_version": "1.0", "phase_locked": True}), encoding="utf-8"
    )

    tl = assemble.build_reconciled_timeline(ws, sb, quality="final")
    out_wav = ws / "05_output" / ".tmp" / "music_locked_48k.wav"
    coda_samples = 15 * assemble.MASTER_SAMPLE_RATE
    _, meta = assemble.build_endscreen_music_bed(
        ws,
        ws / "03_audio" / "music_bed_48k.wav",
        lecture_samples=tl.total_samples,
        coda_samples=coda_samples,
        out_wav_path=out_wav,
    )
    assert meta["phase_locked"] is True
    assert meta["strategy"] == "phase_locked_vertical"
    assert meta["coda_stem_source"] == "vertical:stem_pause_bed.wav"
    assert meta["swell_db"] == 2.0
    assert meta["fade_out_s"] == 2.5
    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnframes() == tl.total_samples + coda_samples
    tail_rms = _segment_rms_dbfs(out_wav, tl.total_duration_s + 14.7, tl.total_duration_s + 15.0)
    assert tail_rms < -45.0

    # 2. build_caption_cues() with empty caption_words[] on CJK fallback text + kinsoku cue guard
    ja_beat = assemble.ReconciledBeat(
        beat_id="s01_b01",
        tts_chunk_id="s01_chunk_01",
        audio_file="03_audio/s01/c.wav",
        style_cue="exposition",
        chunk_audio_start_s=0.0,
        chunk_audio_end_s=5.0,
        chunk_rms_dbfs=-20.0,
        planned_timeline_start_s=0.0,
        planned_timeline_end_s=5.0,
        effective_timeline_start_s=0.0,
        effective_timeline_end_s=5.0,
        effective_speech_start_s=0.0,
        effective_speech_end_s=5.0,
        visual_hold_s=0.0,
        pause_and_ponder=False,
        overrun_s=0.0,
        delta_s=0.0,
        spoken_text="",
        caption_text=(
            "今度はCohen's κを使って、単純な一致率と偶然一致の差をわかりやすく計算してみましょう。"
        ),
        cues={},
        words=[],
        caption_words=[],
    )
    fake_scene = assemble.ReconciledScene(
        scene=sb.scenes[0],
        audio_manifest=tl.scenes[0].audio_manifest,
        video_probe=tl.scenes[0].video_probe,
        render_meta=None,
        has_overrun=False,
        total_overrun_s=0.0,
        max_overrun_s=0.0,
        scene_frames=150,
        global_start_frame=0,
        global_end_frame=150,
        fps=30,
        beats=[ja_beat],
    )
    ja_tl = assemble.ReconciledTimeline(
        quality="final", fps=30, samples_per_frame=1600, total_frames=150, scenes=[fake_scene]
    )
    cues = assemble.build_caption_cues(ja_tl, locale="ja-JP")
    assert len(cues) >= 1
    ja_prof = assemble.resolve_caption_locale_profile("ja-JP")
    all_text = "".join("".join(c.lines) for c in cues)
    assert "今度はCohen's κを使って、" in all_text
    assert "今 度 は" not in all_text
    for c in cues:
        assert 1 <= len(c.lines) <= 2
        for line in c.lines:
            assert line[0] not in assemble.CAPTION_CJK_KINSOKU_LINE_START
            assert assemble.caption_display_width(line, ja_prof) <= 20.0 + 1e-9


def test_dub_lecture_cli_dry_run_mla_and_descriptive_audio(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_bootstrap(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("bootstrap_voice must never be called")

    monkeypatch.setattr(tts_align, "bootstrap_voice", _forbid_bootstrap)
    ws, _ = _build_three_beat_workspace(tmp_path / "cli_dry", quality="final")

    rc = dub_lecture.main(
        [
            "--workspace",
            str(ws),
            "--lang",
            "es-419",
            "--lang",
            "ja-JP",
            "--descriptive-audio",
            "--ad-voice",
            "Charon",
            "--dry-run",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload["dubs"].keys()) == {"es-419", "ja-JP"}
    assert payload["dubs"]["es-419"]["tts_model"] == "gemini-3.8-flash-tts"
    assert payload["dubs"]["ja-JP"]["voice_id"] == "voice_8r0ck3rv1fyy"
    assert payload["dubs"]["ja-JP"]["bootstrap_voice_called"] is False
    assert payload["descriptive_audio"]["ad_voice"] == "Charon"
    assert payload["descriptive_audio"]["music_duck_db"] == -10.0


def _contains_key_recursive(obj: Any, target_key: str) -> bool:
    if isinstance(obj, dict):
        if target_key in obj:
            return True
        return any(_contains_key_recursive(v, target_key) for v in obj.values())
    if isinstance(obj, list):
        return any(_contains_key_recursive(item, target_key) for item in obj)
    return False


def test_dub_lecture_v1beta_response_schemas_omit_additional_properties() -> None:
    """Gemini v1beta response_schema rejects additionalProperties with HTTP 400."""
    for model_cls in (
        dub_lecture.TranslatedBeatResult,
        dub_lecture.TranslatedMetadataResult,
        dub_lecture.DescriptiveAudioCueDraft,
        dub_lecture.DescriptiveAudioBatchDraft,
    ):
        js = model_cls.model_json_schema()
        assert not _contains_key_recursive(js, "additionalProperties"), (
            f"{model_cls.__name__} emitted forbidden additionalProperties in JSON schema!"
        )


def test_playwright_renderer_context_manager_and_endscreen_ctl_local_fonts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PlaywrightCardRenderer must support `with` and endscreen fonts must use https://ctl.local/fonts/."""
    import render_assets

    closed_flags: list[bool] = []
    captured_html: list[str] = []

    class _StubRenderer(render_assets.PlaywrightCardRenderer):
        def close(self) -> None:
            closed_flags.append(True)

        def render_motion(self, html: str, **kwargs: Any) -> dict[str, Any]:
            captured_html.append(html)
            out_mp4 = Path(kwargs["out_mp4"])
            _make_parity_mp4(out_mp4, quality="draft", duration_s=float(kwargs["duration_s"]))
            return {"mp4_path": out_mp4}

    with _StubRenderer() as stub:
        assert isinstance(stub, render_assets.PlaywrightCardRenderer)
    assert closed_flags == [True]

    monkeypatch.setattr(render_assets, "PlaywrightCardRenderer", _StubRenderer)
    ws, sb = _build_three_beat_workspace(tmp_path / "endscreen_pw", quality="draft")
    out_coda = ws / "05_output" / ".tmp" / "coda_draft.mp4"
    _probe, meta = assemble.build_youtube_endscreen_coda(
        ws,
        sb,
        quality="draft",
        duration_s=10.0,
        out_mp4=out_coda,
        prefer_playwright=True,
    )
    assert meta["renderer"] == "playwright_motion_normalized"
    assert "playwright_fallback_reason" not in meta
    assert captured_html, "Expected Playwright render_motion to receive rendered endscreen HTML"
    assert "file://" not in captured_html[0]
    assert "https://ctl.local/fonts/" in captured_html[0]
    assert len(closed_flags) == 2


def test_mla_and_descriptive_audio_match_endscreen_master_duration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MLA dubs and Descriptive Audio must match assembled lecture duration including --youtube-endscreen."""

    def _forbid_bootstrap(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("bootstrap_voice must never be called")

    monkeypatch.setattr(tts_align, "bootstrap_voice", _forbid_bootstrap)

    ws, sb = _build_three_beat_workspace(
        tmp_path / "endscreen_parity",
        quality="draft",
        with_music=True,
        with_sfx_bus=True,
        with_locked_voice=True,
    )
    # Assemble master WITH a 10.0s YouTube end-screen coda
    asm_rep = assemble.assemble_lecture(
        ws,
        sb,
        quality="draft",
        youtube_endscreen=True,
        endscreen_duration_s=10.0,
        endscreen_prefer_playwright=False,
    )
    assert asm_rep["youtube_endscreen"]["enabled"] is True
    expected_master_dur_s = float(asm_rep["total_duration_s"])
    assert expected_master_dur_s >= 19.5  # 10s lecture + 10s end-screen coda

    # MLA dub must match full 20.0s master (with silent narration + music swell across coda)
    def fake_tr(plan: dub_lecture.BeatDubPlan, budget: int, attempt: int, glossary: Any) -> Any:
        return dub_lecture.TranslatedBeatResult(
            beat_id=plan.beat_id,
            spoken_text="Acuerdo visual claro.",
            caption_text="Acuerdo visual claro.",
        )

    def fake_synth(
        text: str, voice_cfg: tts_align.VoiceConfig, style_cue: str, beat_id: str, attempt: int
    ) -> bytes:
        return _make_sine_wav_bytes(1.6, sample_rate=24_000, channels=1, freq_hz=240.0)

    dub_rep = dub_lecture.dub_lecture_language(
        ws,
        sb,
        lang="es-419",
        quality="draft",
        tts_mode="standard",
        skip_transcribe=True,
        skip_thumbnails=True,
        translate_fn=fake_tr,
        synth_fn=fake_synth,
    )
    assert math.isclose(dub_rep["endscreen_coda_s"], 10.0, abs_tol=0.1)
    assert abs(dub_rep["dub_duration_s"] - expected_master_dur_s) <= 0.05
    assert dub_rep["duration_delta_s"] <= 0.05

    # Descriptive Audio must ALSO match full 20.0s master
    ad_rep = dub_lecture.generate_descriptive_audio(
        ws,
        sb,
        quality="draft",
        ad_voice="Charon",
        script_ad_fn=lambda gaps: {g.gap_id: "Diagram highlights chance." for g in gaps},
        ad_synth_fn=lambda txt, cfg, gid: _make_sine_wav_bytes(
            0.8, sample_rate=24_000, channels=1, freq_hz=180.0
        ),
    )
    assert math.isclose(ad_rep["endscreen_coda_s"], 10.0, abs_tol=0.1)
    assert abs(ad_rep["ad_duration_s"] - expected_master_dur_s) <= 0.05
    assert ad_rep["duration_delta_s"] <= 0.05


def test_dub_lecture_preserves_existing_vlm_qa_thumbnail_report(tmp_path: Path) -> None:
    """ensure_localized_thumbnails_non_destructive must never clobber VLM QA PASS reports or other locales."""
    import thumbnails

    ws = tmp_path / "thumb_preserve"
    thumbs_dir = ws / "05_output" / "thumbnails"
    loc_es_dir = thumbs_dir / "localized" / "es-419"
    loc_ja_dir = thumbs_dir / "localized" / "ja-JP"
    loc_es_dir.mkdir(parents=True, exist_ok=True)
    loc_ja_dir.mkdir(parents=True, exist_ok=True)

    es_png = loc_es_dir / "thumb_A_skew_trap_es-419.png"
    ja_png = loc_ja_dir / "thumb_A_skew_trap_ja-JP.png"
    es_png.write_bytes(b"\x89PNG\r\n\x1a\nfake-es")
    ja_png.write_bytes(b"\x89PNG\r\n\x1a\nfake-ja")

    plan = thumbnails.ThumbnailPlan(
        theme_id="warm_chalkboard",
        book_id="evals_book",
        chapter_id="ch04_test",
        lesson_title="Test Lecture",
        candidates=[
            thumbnails.ThumbnailConceptSpec(
                concept_id="A",
                slug="skew_trap",
                layout_archetype="big_number_poster",
                hook_archetype="paradox_metric",
                paired_title="Why Raw Percentages Mislead AI Eval Teams",
                headline_primary="90.5%",
                headline_secondary="= PURE LUCK",
                cited_beat_id="s01_b01",
                nb3_prompt=(
                    "Oversized hand-drawn chalk calibration grid on matte heritage green-slate "
                    "blackboard with butter-ochre and soft-coral broad-side pastel fills on right."
                ),
            )
        ],
    )
    schemas.save_json_atomic(thumbs_dir / "thumbnail_plan.json", plan)

    report = thumbnails.ThumbnailPackagingReport(
        workspace=ws.as_posix(),
        theme_id="warm_chalkboard",
        dpr=thumbnails.THUMB_DEFAULT_DPR,
        book_id="evals_book",
        chapter_id="ch04_test",
        duration_label="5:50",
        passed=True,
        vlm_qa_skipped=False,
        candidates=[
            thumbnails.ThumbnailCandidateReport(
                concept_id="A",
                slug="skew_trap",
                layout_archetype="big_number_poster",
                hook_archetype="paradox_metric",
                theme_id="warm_chalkboard",
                paired_title="Why Raw Percentages Mislead AI Eval Teams",
                headline_primary="90.5%",
                headline_secondary="= PURE LUCK",
                cited_beat_id="s01_b01",
                ground_truth_claim=thumbnails.GroundTruthClaim(
                    cited_beat_id="s01_b01",
                    scene_id="scene_01",
                    scene_title="Scene 1",
                    spoken_text="Ninety point five percent raw agreement drops to kappa zero point two five.",
                    caption_text="90.5% raw agreement drops to κ = 0.25.",
                ),
                hero_source="nb3_standard",
                factual_math_check="PASS",
                visual_cohesion_score=4.5,
                cold_viewer_curiosity_score=0.84,
                educational_trust_prestige_score=0.79,
                passed=True,
                localized_outputs={
                    "es-419": {
                        "output_path": "05_output/thumbnails/localized/es-419/thumb_A_skew_trap_es-419.png"
                    },
                    "ja-JP": {
                        "output_path": "05_output/thumbnails/localized/ja-JP/thumb_A_skew_trap_ja-JP.png"
                    },
                },
            )
        ],
        created_at=datetime.now(UTC),
    )
    report_path = thumbs_dir / "packaging_qa_report.json"
    schemas.save_json_atomic(report_path, report)
    before_sha = _sha256_file(report_path)

    assert thumbnails.ensure_localized_thumbnails_non_destructive(ws, "es-419") is True
    assert thumbnails.ensure_localized_thumbnails_non_destructive(ws, "ja-JP") is True
    assert _sha256_file(report_path) == before_sha
    reloaded = thumbnails.ThumbnailPackagingReport.model_validate_json(
        report_path.read_text(encoding="utf-8")
    )
    assert reloaded.theme_id == "warm_chalkboard"
    assert reloaded.vlm_qa_skipped is False
    assert reloaded.candidates[0].factual_math_check == "PASS"
    assert set(reloaded.candidates[0].localized_outputs.keys()) == {"es-419", "ja-JP"}
