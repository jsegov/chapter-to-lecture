"""Offline tests for Milestone 3B (Full-Bleed 9:16 YouTube Shorts Compiler & Portrait Polish)."""

from __future__ import annotations

import base64
import json
import math
import re
import struct
import subprocess
import sys
import types
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "chapter-to-lecture" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import compile_shorts as cs
import ctl_tokens
import genmedia_assets
import render_assets as ra
import schemas
import tts_align


def _write_speech_like_wav(
    out_wav: Path,
    *,
    duration_s: float = 3.0,
    sample_rate: int = 24000,
    channels: int = 1,
    freq_hz: float = 220.0,
    amplitude: float = 0.25,
) -> Path:
    """Write a deterministic speech-like modulated sine PCM16 WAV for offline audio tests."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    n_samples = max(1, round(duration_s * sample_rate))
    frames = bytearray()
    for i in range(n_samples):
        t = i / float(sample_rate)
        # Gentle syllable-like amplitude envelope so loudnorm measures real speech dynamics
        env = 0.55 + 0.45 * math.sin(2.0 * math.pi * 2.5 * t)
        val = (
            amplitude
            * env
            * (
                0.7 * math.sin(2.0 * math.pi * freq_hz * t)
                + 0.3 * math.sin(2.0 * math.pi * (freq_hz * 1.5) * t)
            )
        )
        s16 = max(-32767, min(32767, round(val * 32767.0)))
        for _ in range(channels):
            frames.extend(struct.pack("<h", s16))
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return out_wav


def _make_rgba_plate(out_png: Path, width: int = 512, height: int = 384) -> Path:
    """Create a transparent RGBA hero plate (transparent border corners, rich cyan/emerald core)."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    yy, xx = np.mgrid[0:height, 0:width]
    cx, cy = width * 0.5, height * 0.5
    r = np.sqrt(((xx - cx) / (width * 0.36)) ** 2 + ((yy - cy) / (height * 0.36)) ** 2)
    inside = r <= 1.0
    arr[inside, 0] = 88
    arr[inside, 1] = 196
    arr[inside, 2] = 221
    arr[inside, 3] = 240
    inner = r <= 0.55
    arr[inner, 0] = 131
    arr[inner, 1] = 193
    arr[inner, 2] = 103
    arr[inner, 3] = 255
    Image.fromarray(arr, mode="RGBA").save(out_png, format="PNG")
    return out_png


def _make_opaque_4x3_plate(out_png: Path, width: int = 640, height: int = 480) -> Path:
    """Create a legacy opaque RGB 4:3 plate for testing 64px elliptical alpha feathering."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[..., 0] = 36
    arr[..., 1] = 84
    arr[..., 2] = 128
    arr[120:360, 160:480, :] = (240, 172, 95)
    Image.fromarray(arr, mode="RGB").save(out_png, format="PNG")
    return out_png


def _build_short_workspace_fixture(
    tmp_path: Path,
    *,
    beat_durations: tuple[float, float] = (1.5, 1.5),
) -> Path:
    """Build a minimal complete workspace with storyboard, audio manifest, stems, RGBA plate, and publish pack."""
    book_dir = tmp_path / "demo_book"
    ws = book_dir / "ch04_shorts_fixture"
    (ws / "02_pedagogy").mkdir(parents=True, exist_ok=True)
    (ws / "03_audio" / "scene_01_duplex_clash").mkdir(parents=True, exist_ok=True)
    (ws / "04_scenes" / "scene_01_duplex_clash" / "assets").mkdir(parents=True, exist_ok=True)
    (ws / "05_output").mkdir(parents=True, exist_ok=True)
    (book_dir / "music_vertical").mkdir(parents=True, exist_ok=True)

    d1, d2 = beat_durations
    total_d = round(d1 + d2, 4)

    # Create voice WAVs & master voice/sfx/music stems
    beat1_wav = _write_speech_like_wav(
        ws / "03_audio" / "scene_01_duplex_clash" / "b01.wav",
        duration_s=d1,
        sample_rate=24000,
        channels=1,
        freq_hz=210.0,
    )
    beat2_wav = _write_speech_like_wav(
        ws / "03_audio" / "scene_01_duplex_clash" / "b02.wav",
        duration_s=d2,
        sample_rate=24000,
        channels=1,
        freq_hz=245.0,
    )
    _write_speech_like_wav(
        ws / "03_audio" / "voice_master_48k.wav",
        duration_s=total_d + 0.5,
        sample_rate=48000,
        channels=2,
        freq_hz=225.0,
        amplitude=0.28,
    )
    _write_speech_like_wav(
        ws / "03_audio" / "sfx_bus_48k.wav",
        duration_s=total_d + 0.5,
        sample_rate=48000,
        channels=2,
        freq_hz=587.33,
        amplitude=0.04,
    )

    # Book-level non-phase-locked vertical music stem (tests Gate 2 Hook 7.7 acrossfade path!)
    _write_speech_like_wav(
        book_dir / "music_vertical" / "stem_tension.wav",
        duration_s=6.0,
        sample_rate=48000,
        channels=2,
        freq_hz=146.83,
        amplitude=0.08,
    )
    (book_dir / "music_vertical" / "vertical_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "music_mode": "vertical_stems",
                "phase_locked": False,
                "fallback_used": True,
                "render_strategy": "acrossfade_fallback",
                "stems": {"stem_tension": {"file": "stem_tension.wav", "phase_locked": False}},
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Transparent RGBA hero plate
    _make_rgba_plate(ws / "04_scenes" / "scene_01_duplex_clash" / "assets" / "duplex_plate.png")

    # Storyboard with short_clip_eligible=True
    storyboard = schemas.DirectorStoryboard(
        book_id="demo_book",
        chapter_id="ch04_shorts_fixture",
        lesson_id="why_85_percent_agreement_lies",
        title="Why 85 Percent Raw Agreement Misleads AI Eval Teams",
        running_example="Real-estate investor duplex listing scored by three reviewers.",
        target_duration_sec=180,
        scenes=[
            schemas.StoryboardScene(
                scene_id="scene_01_duplex_clash",
                scene_index=1,
                act="act1_hook",
                title="Why 85% Agreement Collapses to 0.48",
                chapter_marker_label="1. The 85% Agreement Trap",
                music_mood="build",
                visual_modality="manim_editorial",
                estimated_duration_sec=total_d,
                new_technical_terms=["Cohen's Kappa", "chance agreement", "#shorts"],
                active_palette_keys=["P_o"],
                source_grounding=schemas.SourceGrounding(source_pages=[1]),
                canvas_entry_state="Clean chalkboard stage",
                canvas_exit_state="Split duplex verdict highlighted",
                audio_manifest_ref="03_audio/scene_01_duplex_clash_audio_manifest.json",
                short_clip_eligible=True,
                beats=[
                    schemas.StoryboardBeat(
                        beat_id="s01_b01",
                        tts_chunk_id="s01_chunk_01",
                        pedagogical_intent="Hook viewer with concrete 2-to-1 rater split",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Two reviewers stamped pass and one stamped fail on this duplex.",
                            caption_text="Two reviewers stamped PASS and one stamped FAIL.",
                            style_cue="wonder",
                            visual_hold_s=0.0,
                            pause_and_ponder=False,
                            estimated_speech_sec=d1,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            layout_zones=schemas.LayoutZones(
                                top_header="Why 85% Agreement Collapses"
                            ),
                            on_screen_text_max_words=8,
                            asset_refs=["duplex_plate"],
                            visual_events=[
                                schemas.VisualEvent(
                                    trigger="beat_start",
                                    action="Reveal duplex split plate",
                                )
                            ],
                            short_clip_eligible=True,
                        ),
                    ),
                    schemas.StoryboardBeat(
                        beat_id="s01_b02",
                        tts_chunk_id="s01_chunk_02",
                        pedagogical_intent="Deliver paradox payoff on chance agreement",
                        audio_track=schemas.BeatAudioTrack(
                            spoken_text="Under skewed marginals raw agreement hides huge chance overlap.",
                            caption_text="Skewed marginals hide huge chance overlap.",
                            style_cue="exposition",
                            visual_hold_s=0.0,
                            pause_and_ponder=True,
                            estimated_speech_sec=d2,
                        ),
                        visual_track=schemas.BeatVisualTrack(
                            on_screen_text_max_words=8,
                            asset_refs=["duplex_plate"],
                            visual_events=[
                                schemas.VisualEvent(
                                    trigger="beat_start",
                                    action="Highlight chance overlap zone",
                                )
                            ],
                            short_clip_eligible=True,
                        ),
                    ),
                ],
            )
        ],
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", storyboard)

    # Scene audio manifest with exact word-synced caption_words[]
    def _mk_caption_words(text: str, t0: float, t1: float) -> list[schemas.CaptionWordTiming]:
        toks = text.split()
        step = (t1 - t0) / max(1, len(toks))
        return [
            schemas.CaptionWordTiming(
                text=tok,
                start_s=round(t0 + i * step, 4),
                end_s=round(t0 + (i + 1) * step, 4),
            )
            for i, tok in enumerate(toks)
        ]

    audio_manifest = schemas.SceneAudioManifest(
        scene_id="scene_01_duplex_clash",
        total_frames=round(total_d * 30),
        total_scene_duration_s=total_d,
        beats=[
            schemas.BeatAudioTiming(
                beat_id="s01_b01",
                tts_chunk_id="s01_chunk_01",
                audio_file=beat1_wav.relative_to(ws).as_posix(),
                timeline_start_s=0.0,
                speech_start_s=0.0,
                speech_end_s=d1,
                visual_hold_s=0.0,
                pause_and_ponder=False,
                timeline_end_s=d1,
                spoken_text="Two reviewers stamped pass and one stamped fail on this duplex.",
                caption_text="Two reviewers stamped PASS and one stamped FAIL.",
                caption_words=_mk_caption_words(
                    "Two reviewers stamped PASS and one stamped FAIL.", 0.0, d1
                ),
            ),
            schemas.BeatAudioTiming(
                beat_id="s01_b02",
                tts_chunk_id="s01_chunk_02",
                audio_file=beat2_wav.relative_to(ws).as_posix(),
                timeline_start_s=d1,
                speech_start_s=d1,
                speech_end_s=total_d,
                visual_hold_s=0.0,
                pause_and_ponder=True,
                timeline_end_s=total_d,
                spoken_text="Under skewed marginals raw agreement hides huge chance overlap.",
                caption_text="Skewed marginals hide huge chance overlap.",
                caption_words=_mk_caption_words(
                    "Skewed marginals hide huge chance overlap.", d1, total_d
                ),
            ),
        ],
    )
    schemas.save_json_atomic(
        ws / "03_audio" / "scene_01_duplex_clash_audio_manifest.json",
        audio_manifest,
    )

    # Publish pack with reserved Spec 3 Shorts marker
    (ws / "05_output" / "youtube_publish_pack.md").write_text(
        "# YouTube Publish Pack\n\n<!-- CTL_SPEC3_EXPLORABLE_LINK -->\n<!-- CTL_SPEC3_SHORTS_LINKS -->\n",
        encoding="utf-8",
    )
    return ws


# ---------------------------------------------------------------------------
# 1. Template Hygiene, Worker RAM Cap, Feathering, Karaoke & Tag Sanitization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "template_name",
    ("_base_short_9x16", "short_plate_story", "short_math_widget", "short_workbench_clip"),
)
def test_short_templates_offline_hygiene_and_palette_tokens(template_name: str) -> None:
    tpl_path = cs.resolve_shorts_templates_dir() / f"{template_name}.html"
    assert tpl_path.is_file()
    raw = tpl_path.read_text(encoding="utf-8")

    # Zero banned non-deterministic APIs or CSS animations
    for banned in (
        "Math.random(",
        "Date.now(",
        "requestAnimationFrame",
        "setInterval",
        "setTimeout",
        "@keyframes",
        "animation:",
        "transition:",
        "CMU Serif",
    ):
        assert banned not in raw, f"{template_name} contains banned token {banned}"

    # Zero external URLs
    for url in re.findall(r"""https?://[^\s'"`<>)]+""", raw, flags=re.IGNORECASE):
        assert url.startswith("https://ctl.local/") or url == "http://www.w3.org/2000/svg"

    # Every #RRGGBB hex literal strictly on ctl_tokens.json palette
    allowed = ctl_tokens.all_token_hex_colors()
    for hx in re.findall(r"#[0-9A-Fa-f]{6}\b", raw):
        assert hx.upper() in allowed, f"{template_name} has off-palette hex {hx}"


def test_worker_ram_cap_karaoke_wrapping_and_tag_sanitization() -> None:
    # Gate 1/2 RAM cap: <= 8 GiB -> max 2 workers
    assert cs.choose_short_worker_count(4, host_ram_bytes=8 * 1024**3) == 2
    assert cs.choose_short_worker_count(4, host_ram_bytes=6 * 1024**3) == 2
    assert cs.choose_short_worker_count(4, host_ram_bytes=16 * 1024**3) == 4

    # Latin karaoke wrapping: <= 18 chars/line, <= 2 lines, 2-4 words/cue
    latin_words = [
        {"text": w, "start_s": i * 0.25, "end_s": (i + 1) * 0.25}
        for i, w in enumerate(
            [
                "Why",
                "eighty",
                "five",
                "percent",
                "raw",
                "agreement",
                "can",
                "collapse",
                "below",
                "chance",
            ]
        )
    ]
    latin_cues = cs.build_karaoke_cues(latin_words)
    assert len(latin_cues) >= 2
    for cue in latin_cues:
        assert 1 <= len(cue["lines"]) <= 2
        for line in cue["lines"]:
            assert len(" ".join(w["text"] for w in line)) <= 18

    # CJK karaoke wrapping: <= 10 CJK chars/line, zero phantom spaces
    cjk_chars = list("評価者の一致率が偶然で崩壊する理由を視覚化する")
    cjk_words = [
        {"text": ch, "start_s": i * 0.15, "end_s": (i + 1) * 0.15} for i, ch in enumerate(cjk_chars)
    ]
    cjk_cues = cs.build_karaoke_cues(cjk_words, max_words_per_cue=10)
    assert len(cjk_cues) >= 2
    for cue in cjk_cues:
        assert " " not in cue["text"]
        assert 1 <= len(cue["lines"]) <= 2
        for line in cue["lines"]:
            assert len(line) <= 10

    # Strict #shorts spam removal
    cleaned = cs.sanitize_short_tags(
        ["#shorts", "#Shorts", "shorts", "#YouTubeShorts", "Cohen's Kappa", "#AI_Evals"]
    )
    assert cleaned == ["Cohen's Kappa", "AI_Evals"]


def test_elliptical_64px_feathering_vs_rgba_transparent_plate(tmp_path: Path) -> None:
    opaque_src = _make_opaque_4x3_plate(tmp_path / "opaque_4x3.png")
    feathered_out = tmp_path / "feathered.png"
    res_opaque = cs.feather_opaque_plate_elliptical(opaque_src, feathered_out, feather_px=64)
    assert res_opaque["feathered"] is True
    assert res_opaque["feather_px"] == 64
    with Image.open(feathered_out) as im:
        assert im.mode == "RGBA"
        arr = np.asarray(im)
        # Corners strictly transparent (zero hard rectangular edge!)
        assert int(arr[0, 0, 3]) == 0
        assert int(arr[0, -1, 3]) == 0
        assert int(arr[-1, 0, 3]) == 0
        assert int(arr[-1, -1, 3]) == 0
        # Center remains crisp opaque
        assert int(arr[arr.shape[0] // 2, arr.shape[1] // 2, 3]) == 255
        # Smooth intermediate alpha values exist inside the 64px feather band
        mid_alphas = arr[..., 3]
        assert np.any((mid_alphas > 20) & (mid_alphas < 235))

    rgba_src = _make_rgba_plate(tmp_path / "clean_rgba.png")
    rgba_out = tmp_path / "preserved_rgba.png"
    res_rgba = cs.feather_opaque_plate_elliptical(rgba_src, rgba_out, feather_px=64)
    assert res_rgba["transparent_rgba"] is True
    assert res_rgba["feathered"] is False


# ---------------------------------------------------------------------------
# 2. Optional VLM Shortlist (>= 0.70), Locked Voice --hook-tts & Hook 7.4/7.7
# ---------------------------------------------------------------------------


def test_vlm_shortlist_cutoff_and_hook_tts_never_calls_bootstrap_voice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A. VLM shortlist with calibrated 0.70 cutoff on 4 candidates
    cands = [
        cs.ShortBeatSpan(
            scene_id="scene_01_a",
            beat_ids=[f"s01_b0{i + 1}"],
            start_s=float(i * 40),
            end_s=float((i + 1) * 40),
            duration_s=40.0,
            slug=f"cand_{i}",
            hook_title=f"Candidate {i}",
            score=2.0,
        )
        for i in range(4)
    ]
    fake_scene_timings = [
        {
            "beats": [
                {"beat_id": f"s01_b0{i + 1}", "spoken_text": f"Hook text {i}"} for i in range(4)
            ]
        }
    ]
    # Candidate 0 = 0.45 (rejected < 0.70), 1 = 0.88, 2 = 0.74, 3 = 0.92
    fake_answers = {
        "cand_0_standalone_hook_strength": {"score": 0.45},
        "cand_0_aha_payoff_clarity": {"score": 0.80},
        "cand_0_visual_self_containment": {"score": 0.80},
        "cand_1_standalone_hook_strength": {"score": 0.88},
        "cand_1_aha_payoff_clarity": {"score": 0.82},
        "cand_1_visual_self_containment": {"score": 0.85},
        "cand_2_standalone_hook_strength": {"score": 0.74},
        "cand_2_aha_payoff_clarity": {"score": 0.76},
        "cand_2_visual_self_containment": {"score": 0.78},
        "cand_3_standalone_hook_strength": {"score": 0.92},
        "cand_3_aha_payoff_clarity": {"score": 0.90},
        "cand_3_visual_self_containment": {"score": 0.88},
    }

    class _FakeDecisions:
        def create(self, **kwargs: Any) -> Any:
            return types.SimpleNamespace(answers=fake_answers, usage=None)

    fake_client = types.SimpleNamespace(decisions=_FakeDecisions())
    winners, report = cs.shortlist_candidates_with_vlm(
        cands, scene_timings=fake_scene_timings, client=fake_client, max_shorts=3, cutoff=0.70
    )
    assert report["invoked"] is True
    assert [w.slug for w in winners] == ["cand_3", "cand_1", "cand_2"]
    assert all((w.vlm_hook_strength or 0.0) >= 0.70 for w in winners)

    # B. --hook-tts strictly locks Book Voice ID and NEVER invokes bootstrap_voice()
    ws = _build_short_workspace_fixture(tmp_path)
    voice_cfg = tts_align.VoiceConfig(
        schema_version="2.0",
        mode="designed",
        model="gemini-3.8-flash-tts",
        voice_id="voice_8r0ck3rv1fyy",
        display_name="Whiteboard Peer Educator",
        style_map_version=2,
        style_map={"hook": "Warm crisp educator hook"},
    )
    schemas.save_json_atomic(ws / "03_audio" / "voice_config.json", voice_cfg)

    def _forbid_bootstrap(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("bootstrap_voice() MUST NEVER be called by compile_shorts.py!")

    monkeypatch.setattr(tts_align, "bootstrap_voice", _forbid_bootstrap)

    sample_wav_path = _write_speech_like_wav(tmp_path / "hook_resp.wav", duration_s=1.2)
    sample_b64 = base64.b64encode(sample_wav_path.read_bytes()).decode("ascii")
    captured_kwargs: dict[str, Any] = {}

    class _FakeInteractions:
        def create(self, **kwargs: Any) -> Any:
            captured_kwargs.update(kwargs)
            return types.SimpleNamespace(
                output_audio=types.SimpleNamespace(data=sample_b64, mime_type="audio/wav")
            )

    out_hook, hook_dur = cs.synthesize_hook_tts(
        ws,
        "Why does 85 percent agreement still fail?",
        tmp_path / "out_hook.wav",
        client=types.SimpleNamespace(interactions=_FakeInteractions()),
    )
    assert out_hook.is_file()
    assert 1.0 <= hook_dur <= 1.4
    speech_cfg = captured_kwargs["generation_config"]["speech_config"][0]
    assert speech_cfg["voice"] == "voice_8r0ck3rv1fyy"


def test_hook_7_7_non_phase_locked_acrossfade_and_hook_7_4_book_lut(tmp_path: Path) -> None:
    ws = _build_short_workspace_fixture(tmp_path)
    music_out = tmp_path / "short_music.wav"
    info = cs.prepare_short_music_bed(ws, duration_s=10.0, out_wav=music_out, mood="tension")
    assert info["phase_locked"] is False
    assert info["strategy"] == "acrossfade_2.5s_loop"
    assert music_out.is_file()
    with wave.open(str(music_out), "rb") as wf:
        assert wf.getframerate() == 48000
        assert wf.getnchannels() == 2
        assert abs((wf.getnframes() / 48000.0) - 10.0) <= 0.05

    # Hook 7.4: Verbatim book_unifier.cube LUT application on a tiny 0.5s clip
    cube_path = tmp_path / "book_unifier.cube"
    genmedia_assets.compile_book_unifier_cube(cube_path)
    raw_omni = tmp_path / "raw_omni.mp4"
    graded_omni = tmp_path / "graded_omni.mp4"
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
            "color=c=0x19231F:s=320x180:r=30:d=0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(raw_omni),
        ],
        check=True,
    )
    applied = cs.apply_book_unifier_lut(raw_omni, graded_omni, cube_path)
    assert applied is True
    assert graded_omni.is_file() and graded_omni.stat().st_size > 500


# ---------------------------------------------------------------------------
# 3. SHORT_SAFE_BOX & SHORT_ART_COVERAGE Pass/Fail Fixtures (Playwright + Pixel)
# ---------------------------------------------------------------------------


def test_short_safe_box_and_art_coverage_pass_and_reject_bad_fixtures(tmp_path: Path) -> None:
    # A. Direct pixel-array anti-void rejection (exp3-style 54% blank void)
    blank_void_arr = np.zeros((1920, 1080, 3), dtype=np.uint8)
    # Paint ONLY inside the 840x960 safe box, leaving 100% outside flat black void
    blank_void_arr[288:1248, 48:888, :] = (88, 196, 221)
    void_res = cs.analyze_short_art_coverage_array(blank_void_arr)
    assert void_res["passed"] is False
    assert void_res["blank_void_ratio"] > 0.50

    # B. Live Playwright verification on good templates AND failing dead-zone/void fixtures
    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        tokens_dict = ctl_tokens.load_ctl_tokens()

        # 1) All 3 production Short templates PASS both SHORT_SAFE_BOX and SHORT_ART_COVERAGE
        sample_cues = cs.build_karaoke_cues(
            [
                {"text": "Why", "start_s": 0.0, "end_s": 0.3},
                {"text": "85%", "start_s": 0.3, "end_s": 0.6},
                {"text": "agreement", "start_s": 0.6, "end_s": 1.0},
                {"text": "hides", "start_s": 1.0, "end_s": 1.4},
                {"text": "chance", "start_s": 1.4, "end_s": 1.9},
            ]
        )
        for tpl_name in cs.SHORT_TEMPLATES:
            html = cs.compile_short_template(
                tpl_name,
                {
                    "hook_title": "Why 85% Agreement Misleads",
                    "kicker": "VISUAL PROOF",
                    "duration_s": 3.0,
                    "karaoke_cues": sample_cues,
                },
            )
            ctx = browser.new_context(
                viewport={"width": 1080, "height": 1920}, device_scale_factor=1
            )
            page = ctx.new_page()
            ra.PlaywrightCardRenderer._install_ctl_virtual_route(
                page, html=html, tokens_dict=tokens_dict
            )
            try:
                page.goto("https://ctl.local/index.html", wait_until="load")
                page.evaluate("() => document.fonts.ready")
                sb_rep = cs.audit_short_safe_box(page, sample_times=[0.0, 0.5, 1.2, 2.0])
                assert sb_rep["passed"] is True, f"{tpl_name} safe-box failed: {sb_rep}"
                art_rep = cs.audit_short_art_coverage(page, keyframe_t_s=0.8)
                assert art_rep["passed"] is True, f"{tpl_name} art-coverage failed: {art_rep}"
                assert art_rep["blank_void_ratio"] <= 0.50
            finally:
                page.close()
                ctx.close()

        # 2) Failing SHORT_SAFE_BOX fixture pushing text into right 192px & bottom 672px dead zones
        bad_safe_html = """<!DOCTYPE html>
        <html><body style="margin:0;width:1080px;height:1920px;background:#000;position:relative;">
          <div data-safe-ui="bad_right" style="position:absolute;left:820px;top:340px;width:220px;height:90px;background:#93D2EC;color:#010101;">Right Dead Zone Leak</div>
          <div data-safe-ui="bad_bottom" style="position:absolute;left:100px;top:1210px;width:400px;height:180px;background:#FAA99B;color:#010101;">Bottom Dead Zone Leak</div>
          <script>window.__ctlSetTime = function() { return true; };</script>
        </body></html>"""
        ctx_b = browser.new_context(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        page_b = ctx_b.new_page()
        ra.PlaywrightCardRenderer._install_ctl_virtual_route(
            page_b, html=bad_safe_html, tokens_dict=tokens_dict
        )
        try:
            page_b.goto("https://ctl.local/index.html", wait_until="load")
            bad_sb = cs.audit_short_safe_box(page_b, sample_times=[0.0])
            assert bad_sb["passed"] is False
            leaked_ids = {v["id"] for v in bad_sb["violations"] if v["kind"] == "out_of_safe_box"}
            assert "bad_right" in leaked_ids
            assert "bad_bottom" in leaked_ids

            # Also verify live Playwright SHORT_ART_COVERAGE rejects this flat-black blank void!
            bad_art = cs.audit_short_art_coverage(page_b, keyframe_t_s=0.0)
            assert bad_art["passed"] is False
            assert bad_art["blank_void_ratio"] > 0.50
        finally:
            page_b.close()
            ctx_b.close()
    finally:
        renderer.close()


# ---------------------------------------------------------------------------
# 4. Real 3.0s Offline End-to-End 1080x1920 @ 30fps bt709 Short Compile
# ---------------------------------------------------------------------------


def test_end_to_end_real_3s_short_compile_ffprobe_lufs_and_publish_pack(tmp_path: Path) -> None:
    ws = _build_short_workspace_fixture(tmp_path, beat_durations=(1.5, 1.5))

    # Dry-run check first
    dry = cs.compile_shorts(
        ws, select_spans=["s01_b01:s01_b02"], max_shorts=1, dry_run=True, workers=1
    )
    assert dry["dry_run"] is True
    assert len(dry["selected"]) == 1

    # Full real 3.0s 1080x1920 @ 30fps CFR bt709 compilation + audio mastering
    res = cs.compile_shorts(
        ws,
        select_spans=["s01_b01:s01_b02"],
        max_shorts=1,
        workers=1,
        dry_run=False,
    )
    assert res["dry_run"] is False
    assert res["publish_pack_updated"] is True
    assert len(res["shorts"]) == 1

    short_rec = res["shorts"][0]
    mp4_path = ws / short_rec["mp4_path"]
    vtt_path = ws / short_rec["vtt_path"]
    qa_png_path = ws / short_rec["safezone_qa_png"]
    manifest_path = Path(res["manifest_path"])
    notes_path = Path(res["upload_notes_path"])

    assert mp4_path.is_file() and mp4_path.stat().st_size > 10_000
    assert vtt_path.is_file()
    assert qa_png_path.is_file()
    assert manifest_path.is_file()
    assert notes_path.is_file()

    # Validate ShortsManifest Pydantic schema round-trip
    parsed_manifest = cs.ShortsManifest.model_validate_json(
        manifest_path.read_text(encoding="utf-8")
    )
    assert len(parsed_manifest.shorts) == 1

    # Verify ffprobe stream parity: 1080x1920, 30/1, yuv420p, bt709, AAC 48 kHz stereo
    probe = cs.probe_short_mp4(mp4_path)
    assert probe["video_codec"] == "h264"
    assert probe["width"] == 1080
    assert probe["height"] == 1920
    assert probe["r_frame_rate"] == "30/1"
    assert probe["pix_fmt"] == "yuv420p"
    assert probe["color_space"] == "bt709"
    assert probe["color_primaries"] == "bt709"
    assert probe["color_transfer"] == "bt709"
    assert probe["audio_codec"] == "aac"
    assert probe["audio_sample_rate"] == 48000
    assert probe["audio_channels"] == 2
    assert 2.8 <= probe["video_duration_s"] <= 3.2

    # Verify two-pass linear loudnorm targeted -14.0 LUFS & <= -1.0 dBTP
    loudness = short_rec["loudness"]
    assert loudness["mode"] == "two_pass_linear"
    pass2 = loudness["pass2"]
    assert -15.5 <= float(pass2["output_i"]) <= -12.5
    assert float(pass2["output_tp"]) <= -0.9

    # Verify QA gates & safe-zone QA overlay PNG dimensions
    assert short_rec["safe_box_qa"]["passed"] is True
    assert short_rec["art_coverage_qa"]["passed"] is True
    assert short_rec["plate_feathered"] is False  # RGBA transparent plate preferred!
    with Image.open(qa_png_path) as qa_im:
        assert qa_im.size == (1080, 1920)

    # Verify sidecar .vtt
    vtt_text = vtt_path.read_text(encoding="utf-8")
    assert vtt_text.startswith("WEBVTT")
    assert "-->" in vtt_text

    # Verify shorts_upload_notes.md bans #shorts spam in tags & includes Related Video funnel checklist
    assert "#shorts" not in [t.lower() for t in short_rec["tags"]]
    assert "shorts" not in [t.lower() for t in short_rec["tags"]]
    notes_text = notes_path.read_text(encoding="utf-8")
    assert "Related Video" in notes_text
    assert "Topic Tags:" in notes_text
    for line in notes_text.splitlines():
        if line.startswith(("- **Topic Tags:**", "- **Suggested Title")):
            assert "#shorts" not in line.lower()

    # Verify Spec 1 marker inside 05_output/youtube_publish_pack.md was populated
    pack_text = (ws / "05_output" / "youtube_publish_pack.md").read_text(encoding="utf-8")
    assert "CTL_SPEC3_SHORTS_LINKS_START" in pack_text
    assert short_rec["mp4_path"] in pack_text


# ---------------------------------------------------------------------------
# 5. Gate 2 Hook 7.3 Portrait Wrap Polish on Phase 2 WebScene Templates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("template_name", ("eval_harness_replay", "sim_playground_canvas"))
def test_gate2_hook_7_3_portrait_header_wrap_and_no_tally_clip(template_name: str) -> None:
    payload = {
        "title": "A Deliberately Long Multi-Line Portrait Title That Tests Header Wrapping",
        "kicker": "COMPUTED-TRUTH PORTRAIT LAYOUT CHECK",
        "duration_s": 3.0,
    }
    html = ra.compile_web_scene_template(template_name, payload, width_px=1080, height_px=1920)
    renderer = ra.PlaywrightCardRenderer()
    try:
        browser = renderer._ensure_browser()
        ctx = browser.new_context(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        page = ctx.new_page()
        tokens_dict = ctl_tokens.load_ctl_tokens()
        page.add_init_script(
            ra._build_seam_b_init_script(
                mode="render",
                tokens=tokens_dict,
                data=payload,
                anchors={
                    "scene_id": "scene_portrait_test",
                    "fps": 30,
                    "total_scene_duration_s": 3.0,
                },
            )
        )
        ra.PlaywrightCardRenderer._install_ctl_virtual_route(
            page, html=html, tokens_dict=tokens_dict
        )
        try:
            page.goto("https://ctl.local/index.html", wait_until="load")
            page.evaluate("() => document.fonts.ready")
            page.evaluate("async () => { await Promise.resolve(window.__ctlSetTime(2.5)); }")
            check = page.evaluate(
                """() => {
                    const hdr = document.querySelector('.ctl-hud-header');
                    const hdrCs = window.getComputedStyle(hdr);
                    const root = document.getElementById('scene-root');
                    const overflowX = Math.max(0, Math.ceil(root.scrollWidth - root.clientWidth));
                    const metricsPanel = document.querySelector('.ehr-metrics-panel, .sim-readouts-panel');
                    const panelCs = metricsPanel ? window.getComputedStyle(metricsPanel) : null;
                    return {
                        flexWrap: hdrCs.flexWrap,
                        overflowX: overflowX,
                        panelOverflow: panelCs ? panelCs.overflow : null,
                    };
                }"""
            )
            assert check["flexWrap"] == "wrap"
            assert check["overflowX"] == 0
            assert check["panelOverflow"] == "visible"
        finally:
            page.close()
            ctx.close()
    finally:
        renderer.close()


def test_auto_discovery_35_to_60s_priority_ranking_and_cli_dry_run_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify default 35-60s auto-discovery strictly <= 60s & CLI --dry-run --json."""
    ws = _build_short_workspace_fixture(tmp_path, beat_durations=(22.0, 23.0))
    rc = cs.main(["--workspace", str(ws), "--dry-run", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert len(payload["selected"]) == 1
    sel = payload["selected"][0]
    assert 35.0 <= sel["duration_s"] <= 60.0
    assert sel["short_clip_eligible"] is True
    assert sel["beat_ids"] == ["s01_b01", "s01_b02"]
