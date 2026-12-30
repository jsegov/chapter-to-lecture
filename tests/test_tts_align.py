"""Offline unit & mocked-API tests for skills/chapter-to-lecture/scripts/tts_align.py."""

from __future__ import annotations

import array
import base64
import io
import json
import math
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

import schemas
import tts_align

# ---------------------------------------------------------------------------
# Synthetic Audio & Storyboard Fixture Helpers
# ---------------------------------------------------------------------------


def make_synth_wav_bytes(
    duration_s: float,
    *,
    sample_rate: int = 24_000,
    amplitude: float = 0.25,
    freq_hz: float = 220.0,
    silence_windows: list[tuple[float, float]] | None = None,
    clip_samples: int = 0,
) -> bytes:
    """Generate a valid 24 kHz mono 16-bit RIFF WAV with configurable speech-like acoustics."""
    nframes = round(duration_s * sample_rate)
    samples = array.array("h")
    peak_val = int(32767 * amplitude)
    for i in range(nframes):
        t = i / float(sample_rate)
        in_silence = any(s <= t <= e for s, e in (silence_windows or []))
        if in_silence:
            val = 0
        else:
            # Multi-harmonic speech-like waveform with gentle syllabic envelope
            env = 0.75 + 0.25 * math.sin(2.0 * math.pi * 4.0 * t)
            raw = (
                0.65 * math.sin(2.0 * math.pi * freq_hz * t)
                + 0.25 * math.sin(2.0 * math.pi * (freq_hz * 2.1) * t)
                + 0.10 * math.sin(2.0 * math.pi * (freq_hz * 3.3) * t)
            )
            val = int(max(-32767, min(32767, peak_val * env * raw)))
        samples.append(val)

    for k in range(min(clip_samples, nframes)):
        samples[min(nframes - 1, 500 + k)] = 32700

    if sys.byteorder == "big":
        samples.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def make_asr_words_for_text(
    words: list[str],
    duration_s: float,
    *,
    start_offset_s: float = 0.05,
    end_margin_s: float = 0.05,
    word_overrides: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    """Build realistic ``word_info`` annotations evenly spanning ``duration_s``."""
    usable = max(0.2, duration_s - start_offset_s - end_margin_s)
    step = usable / max(1, len(words))
    anns: list[dict[str, Any]] = []
    for idx, w in enumerate(words):
        txt = (word_overrides or {}).get(idx, w)
        s = start_offset_s + idx * step
        e = s + step * 0.85
        anns.append(
            {
                "type": "word_info",
                "text": txt,
                "start_offset": f"{s:.3f}s",
                "end_offset": f"{e:.3f}s",
            }
        )
    return anns


def make_mock_transcribe_resp(word_anns: list[dict[str, Any]]) -> SimpleNamespace:
    return SimpleNamespace(
        steps=[
            SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="text",
                        text=" ".join(a["text"] for a in word_anns),
                        annotations=[SimpleNamespace(**a) for a in word_anns],
                    )
                ]
            )
        ]
    )


def make_mock_tts_resp(wav_bytes: bytes) -> SimpleNamespace:
    return SimpleNamespace(
        output_audio=SimpleNamespace(
            type="audio",
            data=base64.b64encode(wav_bytes).decode("ascii"),
            mime_type="audio/wav",
        ),
        steps=[],
    )


def make_minimal_storyboard(
    *,
    spoken_b1: str,
    caption_b1: str,
    spoken_b2: str | None = None,
    caption_b2: str | None = None,
    visual_hold_b1: float = 1.5,
    same_chunk: bool = True,
    style_b1: schemas.StyleCue = "puzzle",
    style_b2: schemas.StyleCue = "puzzle",
) -> schemas.DirectorStoryboard:
    beats: list[dict[str, Any]] = [
        {
            "beat_id": "s01_b01",
            "tts_chunk_id": "s01_chunk_01",
            "pedagogical_intent": "Introduce skewed label trap",
            "audio_track": {
                "spoken_text": spoken_b1,
                "caption_text": caption_b1,
                "style_cue": style_b1,
                "visual_hold_s": visual_hold_b1,
                "pause_and_ponder": False,
                "estimated_speech_sec": 12.0,
            },
            "visual_track": {
                "on_screen_text_max_words": 10,
                "visual_events": [{"trigger": "beat_start", "action": "FadeIn grid"}],
            },
        }
    ]
    if spoken_b2 is not None and caption_b2 is not None:
        beats.append(
            {
                "beat_id": "s01_b02",
                "tts_chunk_id": "s01_chunk_01" if same_chunk else "s01_chunk_02",
                "pedagogical_intent": "Compute chance baseline",
                "audio_track": {
                    "spoken_text": spoken_b2,
                    "caption_text": caption_b2,
                    "style_cue": style_b2,
                    "visual_hold_s": 2.0,
                    "pause_and_ponder": True,
                    "estimated_speech_sec": 12.0,
                },
                "visual_track": {
                    "on_screen_text_max_words": 10,
                    "visual_events": [{"trigger": "beat_start", "action": "Reveal kappa"}],
                },
            }
        )

    return schemas.DirectorStoryboard.model_validate(
        {
            "schema_version": "1.0",
            "book_id": "evals_book",
            "chapter_id": "ch04_eval",
            "lesson_id": "ch04_lesson",
            "title": "Collaborative Evaluation",
            "running_example": "Trace #23",
            "target_duration_sec": 240,
            "is_vertical_slice": True,
            "pronunciation_glossary": {
                "Euler": "Oiler",
                "Cohen's kappa": "Cohens kappa",
            },
            "custom_vocabulary": ["EvalGen", "DocWrangler"],
            "scenes": [
                {
                    "scene_id": "scene_01_skewed_trap",
                    "scene_index": 1,
                    "act": "act1_hook",
                    "title": "The Skewed Label Trap",
                    "chapter_marker_label": "The Skewed Label Trap",
                    "music_mood": "curiosity",
                    "visual_modality": "manim",
                    "estimated_duration_sec": 28.0,
                    "active_palette_keys": ["BLUE", "YELLOW"],
                    "source_grounding": {"source_pages": [58]},
                    "canvas_entry_state": "blank",
                    "canvas_exit_state": "grid_shown",
                    "audio_manifest_ref": "03_audio/scene_01_skewed_trap_audio_manifest.json",
                    "beats": beats,
                }
            ],
        }
    )


def make_project_manifest(workspace: Path) -> None:
    now = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)
    proj = schemas.ProjectManifest(
        book_id="evals_book",
        chapter_id="ch04_eval",
        chapter_title="Collaborative Evaluation",
        created_at=now,
        updated_at=now,
    )
    schemas.save_project_manifest(proj, workspace / "project.json")


# ---------------------------------------------------------------------------
# 1. Client v1beta Pin & Single-Speaker Payload Contract
# ---------------------------------------------------------------------------


def test_make_gemini_client_pins_v1beta_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeClient:
        def __init__(self, *, api_key: str, http_options: Any) -> None:
            captured["api_key"] = api_key
            captured["http_options"] = http_options

    from google import genai

    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setattr(genai, "Client", FakeClient)

    tts_align.make_gemini_client(timeout_ms=600_000)
    assert captured["api_key"] == "test-key-123"
    assert captured["http_options"].api_version == "v1beta"
    assert captured["http_options"].timeout == 600_000


def test_make_gemini_client_missing_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(tts_align.ConfigError, match="GEMINI_API_KEY"):
        tts_align.make_gemini_client()


def test_tts_interaction_kwargs_single_speaker_and_flex() -> None:
    std = tts_align.build_tts_interaction_kwargs(
        model="gemini-3.8-flash-tts",
        voice_id="Charon",
        language="en-US",
        tts_text_clean="Hello curious learner.",
        resolved_style="calm, clear, curious educational narration",
        mode="standard",
    )
    assert std["model"] == "gemini-3.8-flash-tts"
    assert std["response_format"] == {"type": "audio"}
    sc = std["generation_config"]["speech_config"]
    assert isinstance(sc, list) and len(sc) == 1
    assert sc[0] == {"voice": "Charon", "language": "en-US"}
    assert "service_tier" not in std
    for banned in ("temperature", "topP", "topK", "candidateCount", "systemInstruction"):
        assert banned not in std["generation_config"]

    flex = tts_align.build_tts_interaction_kwargs(
        model="gemini-3.8-flash-tts",
        voice_id="Charon",
        language="en-US",
        tts_text_clean="Hello curious learner.",
        resolved_style="",
        mode="flex",
    )
    assert flex["service_tier"] == "flex"
    assert flex["input"][0]["content"][0]["annotations"] == []


# ---------------------------------------------------------------------------
# 2. Voice Bootstrap & Book-Memory Inheritance
# ---------------------------------------------------------------------------


def test_voice_bootstrap_designed_and_book_memory_inheritance(tmp_path: Path) -> None:
    book_dir = tmp_path / "evals_book"
    ch1_dir = book_dir / "ch01_intro"
    ch2_dir = book_dir / "ch02_next"
    ch1_dir.mkdir(parents=True)
    ch2_dir.mkdir(parents=True)

    bm = schemas.BookMemory(book_id="evals_book", book_title="Evals for AI Engineers")
    schemas.save_book_memory(bm, book_dir / "book_memory.json")

    preview_wav = make_synth_wav_bytes(1.0)
    calls: list[dict[str, Any]] = []

    class FakeVoices:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            calls.append(kwargs)
            return SimpleNamespace(
                id="voice_abc123",
                display_name="Warm STEM Lecturer",
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(preview_wav).decode("ascii"),
                    mime_type="audio/wav",
                ),
            )

    fake_client = SimpleNamespace(voices=FakeVoices())
    cfg1 = tts_align.bootstrap_voice(
        ch1_dir,
        design_voice_prompt="Warm curious STEM educator in his 30s.",
        voice_gender="male",
        display_name="Warm STEM Lecturer",
        language="en-US",
        client=fake_client,
    )
    assert cfg1.mode == "designed"
    assert cfg1.voice_id == "voice_abc123"
    assert cfg1.resolve_style("exposition") == ""  # designed mode anchors baseline on empty style
    assert (ch1_dir / "03_audio" / "voice_preview.wav").is_file()
    assert len(calls) == 1
    assert calls[0]["store"] is True

    # Verify book_memory.json recorded relative voice_config_ref
    bm_loaded = schemas.load_book_memory(book_dir / "book_memory.json")
    assert bm_loaded.voice_config_ref == "ch01_intro/03_audio/voice_config.json"

    # Second call on ch1 must NOT regenerate existing Voice Design resource
    cfg1_again = tts_align.bootstrap_voice(
        ch1_dir,
        design_voice_prompt="Warm curious STEM educator in his 30s.",
        client=fake_client,
    )
    assert cfg1_again.voice_id == "voice_abc123"
    assert len(calls) == 1

    # Chapter 2 inherits identical voice config from ../book_memory.json automatically!
    cfg2 = tts_align.resolve_voice_config(ch2_dir)
    assert cfg2.voice_id == "voice_abc123"
    assert cfg2.mode == "designed"
    assert (ch2_dir / "03_audio" / "voice_config.json").is_file()


# ---------------------------------------------------------------------------
# 3. Inline Tag Allowlist & Anchor Pre-Processor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad_text", "expected_substr"),
    [
        ("Wait here <long pause> and observe.", "visual_hold_s"),
        ("Let us <break time='1s'/> stop.", "SSML"),
        ("<prosody rate='slow'>Slow down.</prosody>", "SSML"),
        ("Closing tag </speak> is banned.", "SSML"),
        ("Legacy [pause] bracket cue.", "bracket"),
        ("Say warmly: hello everyone.", "stage-direction"),
        (r"Compute \frac{1}{2} directly.", "LaTeX"),
        ("Value x_1 squared x^2 fails.", "LaTeX"),
        ("Unescaped 3 < 5 breaks tags.", "Stray"),
        ("Unknown <weird_tag> fails.", "Unknown or disallowed"),
        ("Extended <sigh> rejected by default.", "lecture-safe"),
        ('Malformed <anchor id="BAD_UPPER"/> tag.', "Malformed anchor"),
    ],
)
def test_tag_validator_rejects_banned_constructs(bad_text: str, expected_substr: str) -> None:
    with pytest.raises(tts_align.PreFlightValidationError, match=expected_substr):
        tts_align.extract_anchors_and_validate_text(bad_text, "s01_b01")


def test_tag_validator_accepts_lecture_safe_and_extended_opt_in() -> None:
    clean, words, anchors, tags = tts_align.extract_anchors_and_validate_text(
        'Suppose ninety-five percent pass. <short pause> <anchor id="show_grid"/> '
        "<breath> Notice the trap <chuckle> right away.",
        "s01_b01",
    )
    assert "<anchor" not in clean
    assert "<short pause>" in clean and "<breath>" in clean and "<chuckle>" in clean
    assert len(anchors) == 1
    assert anchors[0].anchor_id == "show_grid"
    assert anchors[0].clean_word_idx == 4  # Suppose, ninety-five, percent, pass.
    assert [t.tag for t in tags] == ["<short pause>", "<breath>", "<chuckle>"]
    assert words[:4] == ["Suppose", "ninety-five", "percent", "pass."]

    # Extended official tag allowed only with allow_extended_tags=True
    clean_ext, _, _, ext_tags = tts_align.extract_anchors_and_validate_text(
        "Let us take a beat <sigh> and look again.",
        "s01_b01",
        allow_extended_tags=True,
    )
    assert "<sigh>" in clean_ext
    assert ext_tags[0].tag == "<sigh>"

    # <long pause> remains banned even with allow_extended_tags=True!
    with pytest.raises(tts_align.PreFlightValidationError, match="visual_hold_s"):
        tts_align.extract_anchors_and_validate_text(
            "Still banned <long pause> always.",
            "s01_b01",
            allow_extended_tags=True,
        )


# ---------------------------------------------------------------------------
# 4. RIFF WAV Direct Write (Zero Double-WAV Wrap)
# ---------------------------------------------------------------------------


def test_riff_wav_direct_write_no_double_wrap() -> None:
    orig_wav = make_synth_wav_bytes(2.0)
    assert orig_wav[:4] == b"RIFF" and orig_wav[8:12] == b"WAVE"
    decoded, stats = tts_align.decode_and_normalize_wav(base64.b64encode(orig_wav).decode("ascii"))
    assert decoded == orig_wav
    # Verify exactly ONE RIFF header (no second RIFF inside data payload)
    assert decoded.count(b"RIFF") == 1
    assert stats.sample_rate == 24_000
    assert stats.channels == 1
    assert abs(stats.duration_s - 2.0) < 1e-4

    # Defensive fallback: headerless PCM gets wrapped cleanly ONCE
    with wave.open(io.BytesIO(orig_wav), "rb") as wf:
        raw_pcm = wf.readframes(wf.getnframes())
    wrapped, stats_pcm = tts_align.decode_and_normalize_wav(raw_pcm)
    assert wrapped[:4] == b"RIFF" and wrapped[8:12] == b"WAVE"
    assert wrapped.count(b"RIFF") == 1
    assert abs(stats_pcm.duration_s - 2.0) < 1e-4


# ---------------------------------------------------------------------------
# 5. Anchor-Invariant SHA-256 Caching & Fuzzy Alignment -> SceneAudioManifest
# ---------------------------------------------------------------------------


def test_anchor_invariant_sha256_cache_and_fuzzy_alignment(tmp_path: Path) -> None:
    ws = tmp_path / "ch04_eval"
    ws.mkdir(parents=True)
    make_project_manifest(ws)

    # ~36 words across 2 beats in 1 chunk -> at ~180 WPM, ~12s speech
    b1_text = (
        'Suppose ninety-five percent of your traces pass. <anchor id="show_grid"/> '
        "A lazy evaluator that rubber-stamps every single trace as pass still scores "
        "ninety-five percent raw agreement."
    )
    b1_cap = (
        "Suppose 95% of your traces pass. A lazy evaluator that rubber-stamps every "
        "single trace as Pass still scores 95% raw agreement."
    )
    b2_text = (
        'Now check Oiler and Cohens kappa carefully. <anchor id="reveal_kappa"/> '
        "How much agreement happens purely by chance when both annotators flip biased coins?"
    )
    b2_cap = (
        "Now check Euler and Cohen's κ carefully. "
        "How much agreement happens purely by chance when both annotators flip biased coins?"
    )

    sb = make_minimal_storyboard(
        spoken_b1=b1_text,
        caption_b1=b1_cap,
        spoken_b2=b2_text,
        caption_b2=b2_cap,
        visual_hold_b1=1.5,
        same_chunk=True,
    )
    voice_cfg = tts_align.resolve_voice_config(ws)

    all_clean_words = tts_align.tokenize_spoken_words(
        tts_align.ANCHOR_RE.sub(" ", b1_text + " " + b2_text)
    )
    dur_s = len(all_clean_words) / (180.0 / 60.0)  # 180 WPM exact

    # Put a quiet valley right between beat 1 and beat 2 to exercise RMS valley snapping!
    b1_word_count = len(tts_align.tokenize_spoken_words(tts_align.ANCHOR_RE.sub(" ", b1_text)))
    approx_boundary_s = 0.05 + (b1_word_count / len(all_clean_words)) * (dur_s - 0.1)
    wav_bytes = make_synth_wav_bytes(
        dur_s,
        silence_windows=[(approx_boundary_s - 0.04, approx_boundary_s + 0.04)],
    )

    # Simulate ASR misrecognition on "Cohens" -> "cones" while keeping WER <= 8%!
    cohens_idx = next(i for i, w in enumerate(all_clean_words) if w.lower().startswith("cohen"))
    word_anns = make_asr_words_for_text(
        all_clean_words,
        dur_s,
        word_overrides={cohens_idx: "cones"},
    )

    tts_calls: list[dict[str, Any]] = []
    transcribe_calls: list[dict[str, Any]] = []

    class FakeInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] == "gemini-transcribe-1":
                transcribe_calls.append(kwargs)
                return make_mock_transcribe_resp(word_anns)
            tts_calls.append(kwargs)
            return make_mock_tts_resp(wav_bytes)

    client = SimpleNamespace(interactions=FakeInteractions())

    # Run 1: uncached -> 1 TTS call + 1 transcribe call
    manifests_1 = tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws, sb, sb.scenes, voice_cfg, client=client, sleep_fn=lambda _: None
        )
    )
    assert len(tts_calls) == 1
    assert len(transcribe_calls) == 1
    assert (
        "EvalGen"
        in transcribe_calls[0]["generation_config"]["transcription_config"]["custom_vocabulary"]
    )

    m1 = manifests_1["scene_01_skewed_trap"]
    # Validate strictly via schemas.SceneAudioManifest (extra="forbid")
    m1_disk = schemas.SceneAudioManifest.model_validate_json(
        (ws / "03_audio" / "scene_01_skewed_trap_audio_manifest.json").read_text(encoding="utf-8")
    )
    assert m1_disk.fps == 30
    assert m1_disk.total_frames == round(m1_disk.total_scene_duration_s * 30)
    assert m1_disk.pacing_summary is not None
    assert m1_disk.beats[0].timeline_start_s == 0.0
    assert m1_disk.beats[0].timeline_end_s == m1_disk.beats[1].timeline_start_s
    assert m1_disk.beats[1].timeline_end_s == m1_disk.total_scene_duration_s
    assert "show_grid" in m1_disk.beats[0].cues
    assert "reveal_kappa" in m1_disk.beats[1].cues

    # Verify anchor alignment accuracy within +-35ms despite simulated ASR misrecognition!
    # Words in b2: Now[0] check[1] Oiler[2] and[3] Cohens[4] kappa[5] carefully.[6] <anchor/> How[7]
    expected_kappa_anchor_wav_s = tts_align._parse_offset_s(
        word_anns[cohens_idx + 3]["start_offset"]
    )
    expected_kappa_scene_s = m1_disk.beats[1].speech_start_s + (
        expected_kappa_anchor_wav_s - (m1_disk.beats[1].chunk_audio_start_s or 0.0)
    )
    assert abs(m1_disk.beats[1].cues["reveal_kappa"] - expected_kappa_scene_s) <= 0.035

    # Verify caption_words carry clean symbols ("95%", "Euler", "κ") and never leak "Oiler"
    cap_texts_b2 = [cw.text for cw in m1_disk.beats[1].caption_words]
    assert "Euler" in cap_texts_b2
    assert "κ" in cap_texts_b2
    assert "Oiler" not in cap_texts_b2

    # Verify project.json recorded full sha256:<64hex> and disk uses 16-hex short_hash
    proj = schemas.load_project_manifest(ws / "project.json")
    rec = proj.scenes["scene_01_skewed_trap"].tts_chunks["s01_chunk_01"]
    assert rec.chunk_hash.startswith("sha256:") and len(rec.chunk_hash) == 71
    expected_short = schemas.short_hash(rec.chunk_hash)
    assert rec.wav_path == f"03_audio/scene_01_skewed_trap/{expected_short}.wav"
    assert (ws / rec.wav_path).is_file()
    assert (ws / rec.qa_json_path).is_file()

    # Run 2: Move <anchor id="show_grid"/> later in Beat 1 without changing spoken prose!
    b1_moved = (
        "Suppose ninety-five percent of your traces pass. "
        'A lazy evaluator that rubber-stamps every single trace as pass <anchor id="show_grid"/> '
        "still scores ninety-five percent raw agreement."
    )
    sb_moved = make_minimal_storyboard(
        spoken_b1=b1_moved,
        caption_b1=b1_cap,
        spoken_b2=b2_text,
        caption_b2=b2_cap,
        visual_hold_b1=1.5,
        same_chunk=True,
    )
    manifests_2 = tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws, sb_moved, sb_moved.scenes, voice_cfg, client=client, sleep_fn=lambda _: None
        )
    )
    # ZERO additional API calls (100% cache hit at $0.00)!
    assert len(tts_calls) == 1
    assert len(transcribe_calls) == 1
    m2 = manifests_2["scene_01_skewed_trap"]
    assert m2.beats[0].audio_file == m1.beats[0].audio_file
    assert m2.beats[0].cues["show_grid"] > m1.beats[0].cues["show_grid"]


# ---------------------------------------------------------------------------
# 6. 5-Point Automated Audio QA Gate & 3-Attempt Escalation
# ---------------------------------------------------------------------------


def test_audio_qa_gate_catches_all_five_failure_modes() -> None:
    words = [f"word{i}" for i in range(30)]
    good_dur = 10.0  # 180 WPM
    good_wav = make_synth_wav_bytes(good_dur)
    good_stats = tts_align.inspect_wav_acoustics(good_wav)
    good_asr = [
        tts_align.AsrWord(text=w, start_s=i * 0.3, end_s=i * 0.3 + 0.25)
        for i, w in enumerate(words)
    ]

    # Baseline passes
    ok = tts_align.evaluate_audio_qa(good_stats, words, [], good_asr, {})
    assert ok.passed, ok.details

    # 1a. Clipping (>=4 consecutive samples >= 31690)
    clip_stats = tts_align.inspect_wav_acoustics(make_synth_wav_bytes(good_dur, clip_samples=6))
    r_clip = tts_align.evaluate_audio_qa(clip_stats, words, [], good_asr, {})
    assert not r_clip.passed and "acoustic_clipping" in r_clip.failure_reasons

    # 1b. Dead air (>3.0s internal silence)
    dead_stats = tts_align.inspect_wav_acoustics(
        make_synth_wav_bytes(good_dur, silence_windows=[(2.0, 5.4)])
    )
    r_dead = tts_align.evaluate_audio_qa(dead_stats, words, [], good_asr, {})
    assert not r_dead.passed and "acoustic_dead_air" in r_dead.failure_reasons

    # 2. WPM out of [125, 225] bounds (too slow: 30 words in 20s = 90 WPM)
    slow_stats = tts_align.inspect_wav_acoustics(make_synth_wav_bytes(20.0))
    r_wpm = tts_align.evaluate_audio_qa(slow_stats, words, [], good_asr, {})
    assert not r_wpm.passed and "wpm_anomaly" in r_wpm.failure_reasons

    # 3. High WER (> 8%)
    corrupt_asr = [
        tts_align.AsrWord(text=("WRONG" if i < 5 else w), start_s=i * 0.3, end_s=i * 0.3 + 0.25)
        for i, w in enumerate(words)
    ]
    r_wer = tts_align.evaluate_audio_qa(good_stats, words, [], corrupt_asr, {})
    assert not r_wer.passed and "high_wer" in r_wer.failure_reasons

    # 4. Repeated trailing 6+ word phrase
    tail_repeat_words = words + words[-8:]
    rep_asr = [
        tts_align.AsrWord(text=w, start_s=i * 0.25, end_s=i * 0.25 + 0.2)
        for i, w in enumerate(tail_repeat_words)
    ]
    r_rep = tts_align.evaluate_audio_qa(good_stats, words, [], rep_asr, {})
    assert not r_rep.passed and "trailing_repeat" in r_rep.failure_reasons

    # 5. Spoken inline tag (<short pause> read aloud as "short pause")
    tag_words = words[:10] + ["short", "pause"] + words[10:]
    tag_asr = [
        tts_align.AsrWord(text=w, start_s=i * 0.25, end_s=i * 0.25 + 0.2)
        for i, w in enumerate(tag_words)
    ]
    inline_tags = [
        tts_align.InlineTagRef(tag="<short pause>", words=("short", "pause"), clean_word_idx=10)
    ]
    r_tag = tts_align.evaluate_audio_qa(good_stats, words, inline_tags, tag_asr, {})
    assert not r_tag.passed and "spoken_tag" in r_tag.failure_reasons


def test_qa_retry_escalation_strips_spoken_tag_and_succeeds(tmp_path: Path) -> None:
    ws = tmp_path / "ch_retry"
    ws.mkdir()
    spoken = (
        "Let us examine why naive accuracy misleads engineers <short pause> "
        "when ninety-five percent of traces pass by default in production pipelines."
    )
    sb = make_minimal_storyboard(spoken_b1=spoken, caption_b1=spoken.replace("<short pause> ", ""))
    voice_cfg = tts_align.resolve_voice_config(ws)
    clean_words = tts_align.tokenize_spoken_words(spoken)
    dur_s = len(clean_words) / (180.0 / 60.0)
    good_wav = make_synth_wav_bytes(dur_s)

    seen_texts: list[str] = []
    attempt_num = {"n": 0}

    class FakeInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] == "gemini-transcribe-1":
                if attempt_num["n"] <= 2:
                    # Simulate Gemini reading "<short pause>" aloud on attempts 1 & 2
                    bad_words = clean_words[:8] + ["short", "pause"] + clean_words[8:]
                    return make_mock_transcribe_resp(make_asr_words_for_text(bad_words, dur_s))
                return make_mock_transcribe_resp(make_asr_words_for_text(clean_words, dur_s))
            attempt_num["n"] += 1
            seen_texts.append(kwargs["input"][0]["content"][0]["text"])
            return make_mock_tts_resp(good_wav)

    client = SimpleNamespace(interactions=FakeInteractions())
    manifests = tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws, sb, sb.scenes, voice_cfg, client=client, sleep_fn=lambda _: None
        )
    )
    assert "scene_01_skewed_trap" in manifests
    assert attempt_num["n"] == 3
    # Attempt 1 & 2 kept <short pause>; Attempt 3 escalated by replacing tag with "..."
    assert "<short pause>" in seen_texts[0]
    assert "<short pause>" in seen_texts[1]
    assert "<short pause>" not in seen_texts[2] and "..." in seen_texts[2]
    # Quarantined attempts saved under .rejected/
    rej_files = list((ws / "03_audio" / "scene_01_skewed_trap" / ".rejected").glob("*_try*.wav"))
    assert len(rej_files) == 2


def test_qa_exhaustion_writes_qa_failures_and_exits_3(tmp_path: Path) -> None:
    ws = tmp_path / "ch_fail"
    ws.mkdir()
    spoken = (
        "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen."
    )
    sb = make_minimal_storyboard(spoken_b1=spoken, caption_b1=spoken)
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    schemas.save_json_atomic(sb_path, sb)

    clipped_wav = make_synth_wav_bytes(5.0, clip_samples=10)
    clean_words = tts_align.tokenize_spoken_words(spoken)

    class AlwaysBadInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] == "gemini-transcribe-1":
                return make_mock_transcribe_resp(make_asr_words_for_text(clean_words, 5.0))
            return make_mock_tts_resp(clipped_wav)

    rc = tts_align.main(
        ["--workspace", str(ws), "--max-qa-retries", "2"],
        client=SimpleNamespace(interactions=AlwaysBadInteractions()),
    )
    assert rc == tts_align.EXIT_QA_FAILED
    fail_path = ws / "03_audio" / "qa_failures.json"
    assert fail_path.is_file()
    data = json.loads(fail_path.read_text(encoding="utf-8"))
    assert data["failed_count"] == 1
    assert "acoustic_clipping" in data["failures"][0]["failure_reasons"]


# ---------------------------------------------------------------------------
# 7. Batch Mode Idempotency (`batch_state.json`) & PT RPD Warning
# ---------------------------------------------------------------------------


def test_batch_mode_jsonl_and_idempotent_resume(tmp_path: Path) -> None:
    ws = tmp_path / "ch_batch"
    ws.mkdir()
    spoken = (
        "Batch mode reduces TTS cost by half and uses a separate quota pool from standard tier."
    )
    sb = make_minimal_storyboard(spoken_b1=spoken, caption_b1=spoken)
    voice_cfg = tts_align.resolve_voice_config(ws)
    chunks = tts_align.prepare_scene_chunks(sb.scenes[0], voice_cfg)
    assert len(chunks) == 1
    ch = chunks[0]

    # Verify exact JSONL line schema
    line = tts_align.build_batch_jsonl_line(ch, voice_cfg)
    assert line["key"] == ch.short_hash
    assert line["request"]["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert line["request"]["generationConfig"]["speechConfig"] == {
        "languageCode": "en-US",
        "voiceConfig": {"voice": "Charon"},
    }
    assert (
        line["request"]["contents"][0]["parts"][0]["speechMetadata"]["style"] == ch.resolved_style
    )

    dur_s = len(ch.clean_words) / (180.0 / 60.0)
    good_wav = make_synth_wav_bytes(dur_s)
    result_jsonl = json.dumps(
        {
            "key": ch.short_hash,
            "response": {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/wav",
                                        "data": base64.b64encode(good_wav).decode("ascii"),
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        }
    ).encode("utf-8")

    create_calls = {"n": 0}
    get_calls = {"n": 0}

    class FakeFiles:
        def upload(self, **kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(name="files/batch-input-1")

        def download(self, **kwargs: Any) -> bytes:
            return result_jsonl

    class FakeBatches:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            create_calls["n"] += 1
            return SimpleNamespace(name="batches/job-999", state="JOB_STATE_RUNNING", dest=None)

        def get(self, *, name: str) -> SimpleNamespace:
            get_calls["n"] += 1
            return SimpleNamespace(
                name=name,
                state="JOB_STATE_SUCCEEDED",
                dest=SimpleNamespace(file_name="files/batch-output-1", inlined_responses=None),
            )

    fake_client = SimpleNamespace(files=FakeFiles(), batches=FakeBatches())

    # First run submits once and writes batch_state.json
    res1 = tts_align.run_batch_synthesis(
        fake_client, ws, chunks, voice_cfg, poll_interval_s=0.0, sleep_fn=lambda _: None
    )
    assert ch.short_hash in res1
    assert create_calls["n"] == 1
    assert (ws / "03_audio" / "batch_state.json").is_file()

    # Second run resumes from batch_state.json -> NEVER double-submits!
    res2 = tts_align.run_batch_synthesis(
        fake_client, ws, chunks, voice_cfg, poll_interval_s=0.0, sleep_fn=lambda _: None
    )
    assert ch.short_hash in res2
    assert create_calls["n"] == 1
    assert get_calls["n"] >= 2


def test_pt_rpd_budget_warning(tmp_path: Path) -> None:
    ws = tmp_path / "ch_rpd"
    ws.mkdir()
    now_pt = datetime(2026, 12, 30, 14, 0, tzinfo=tts_align.PT_TIMEZONE)
    tts_align.increment_rpd_usage(ws, 85, now=now_pt)

    assert tts_align.check_rpd_budget_warning(ws, 5, mode="standard", now=now_pt) is None
    warn = tts_align.check_rpd_budget_warning(ws, 10, mode="standard", now=now_pt)
    assert warn is not None and "--mode batch" in warn
    # Batch mode has separate quota pool -> no Tier-1 RPD warning
    assert tts_align.check_rpd_budget_warning(ws, 50, mode="batch", now=now_pt) is None


# ---------------------------------------------------------------------------
# 8. Live-ASR Numeral/Decimal Normalization & Reflective WPM QA Regression
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_token", "expected"),
    [
        ("0.85", ["zero", "point", "eight", "five"]),
        ("0.48.", ["zero", "point", "four", "eight"]),
        ("0.05", ["zero", "point", "zero", "five"]),
        (".6", ["point", "six"]),
        ("85%", ["eighty", "five", "percent"]),
        ("80%.", ["eighty", "percent"]),
        ("100", ["one", "hundred"]),
        ("1,250", ["one", "thousand", "two", "hundred", "fifty"]),
        ("#23", ["twenty", "three"]),
        ("3rd", ["third"]),
        ("word0", ["word0"]),
    ],
)
def test_normalize_token_handles_decimals_percentages_and_integers(
    raw_token: str,
    expected: list[str],
) -> None:
    assert tts_align.normalize_token_to_words(raw_token) == expected


def test_audio_qa_accepts_live_transcribe_decimals_and_reflective_math_wpm() -> None:
    """Regression from live gemini-3.8-flash-tts + gemini-transcribe-1 Chapter 4 run."""
    expected_text = (
        "Raw observed agreement, called P observed, adds the green diagonal: "
        "eighty-five out of one hundred, or zero point eight five. That sounds "
        "reassuring, until we check the marginal totals. Reviewer A passed "
        "eighty-five percent and Reviewer B passed eighty percent, so random luck "
        "alone already explains zero point seven one, our P expected. Cohen's "
        "kappa asks what fraction of the remaining non-chance gap we actually "
        "closed: zero point one four divided by zero point two nine gives zero "
        "point four eight. On the Landis and Koch scale, that lands squarely in "
        "moderate territory, well below the zero point six target."
    )
    asr_text = (
        "Raw observed agreement, called P observed, adds the green diagonal, "
        "85 out of 100 or 0.85. That sounds reassuring until we check the "
        "marginal totals. Reviewer A passed 85% and reviewer B passed 80%. "
        "So random luck alone already explains 0.71, our P expected. Cohen's "
        "kappa asks what fraction of the remaining non-chance gap we actually "
        "closed. 0.14 divided by 0.29 gives 0.48. On the Landis and Koch scale, "
        "that lands squarely in moderate territory, well below the 0.6 target."
    )
    clean_words = tts_align.tokenize_spoken_words(expected_text)
    asr_tokens = asr_text.split()
    dur_s = 49.68
    step = dur_s / len(asr_tokens)
    asr_words = [
        tts_align.AsrWord(text=w, start_s=i * step, end_s=(i + 0.85) * step)
        for i, w in enumerate(asr_tokens)
    ]
    # Exact live acoustics: 100 words in 49.68s (chunk_wpm=120.8, active_wpm=153.0)
    stats = tts_align.WavAcousticStats(
        sample_rate=24_000,
        channels=1,
        sampwidth=2,
        nframes=round(dur_s * 24_000),
        duration_s=dur_s,
        peak_abs=30_000,
        peak_dbfs=-0.76,
        rms_dbfs=-16.77,
        active_speech_s=39.22,
        active_speech_ratio=39.22 / dur_s,
        max_consecutive_clipped=0,
        max_internal_silence_s=1.24,
    )
    qa = tts_align.evaluate_audio_qa(stats, clean_words, [], asr_words, {})
    assert qa.wer == 0.0, f"Expected 0.0 WER after numeral normalization, got {qa.wer}"
    assert qa.passed, qa.details

    # Verify flat numeral alignment maps multi-word decimal directly onto compact ASR token
    aligned = tts_align.align_clean_words_to_asr(clean_words, asr_words, dur_s, {})
    assert len(aligned) == len(clean_words)
    # "zero point four eight." aligns tightly inside the "0.48." ASR token span
    idx_four = next(
        i
        for i in range(len(clean_words) - 3)
        if clean_words[i : i + 4] == ["zero", "point", "four", "eight."]
    )
    asr_048 = next(w for w in asr_words if w.text == "0.48.")
    assert abs(aligned[idx_four].start_s - asr_048.start_s) <= 0.02
    assert abs(aligned[idx_four + 3].end_s - asr_048.end_s) <= 0.02
