"""Offline unit & mocked-API tests for skills/chapter-to-lecture/scripts/tts_align.py."""

from __future__ import annotations

import array
import base64
import io
import json
import math
import sys
import wave
from datetime import UTC, datetime, timedelta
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


@pytest.fixture(autouse=True)
def _clear_gemini_api_key_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee offline tests never auto-hit live Gemini endpoints if host exports GEMINI_API_KEY."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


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
        voice_id="Sadaltager",
        language="en-US",
        tts_text_clean="Hello curious learner.",
        resolved_style=tts_align.PREBUILT_STYLE_MAP["exposition"],
        mode="standard",
    )
    assert std["model"] == "gemini-3.8-flash-tts"
    assert std["response_format"] == {"type": "audio"}
    sc = std["generation_config"]["speech_config"]
    assert isinstance(sc, list) and len(sc) == 1
    assert sc[0] == {"voice": "Sadaltager", "language": "en-US"}
    assert "service_tier" not in std
    for banned in ("temperature", "topP", "topK", "candidateCount", "systemInstruction"):
        assert banned not in std["generation_config"]

    flex = tts_align.build_tts_interaction_kwargs(
        model="gemini-3.8-flash-tts",
        voice_id="Sadaltager",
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
    fake_expire = datetime(2027, 12, 30, 0, 0, tzinfo=UTC)

    class FakeVoices:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            calls.append(kwargs)
            return SimpleNamespace(
                id="voices/voice_abc123",
                display_name="Warm STEM Lecturer",
                model="models/gemini-3.8-flash-tts",
                expire_time=fake_expire.isoformat(),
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
    assert cfg1.schema_version == "2.0"
    assert cfg1.voice_id == "voice_abc123"  # bare ID normalized (voices/ prefix stripped)
    assert cfg1.design_model == "models/gemini-3.8-flash-tts"
    assert cfg1.expire_time == fake_expire
    assert cfg1.resolve_style("exposition") == ""  # designed mode anchors baseline on empty style
    assert (ch1_dir / "03_audio" / "voice_preview.wav").is_file()
    assert (book_dir / "voice_config.json").is_file()
    assert (book_dir / "voice_preview.wav").is_file()
    assert len(calls) == 1
    assert calls[0]["store"] is True
    assert "model" not in calls[0]["voice"]  # Vertex v1beta1 compatible omission

    # Verify book_memory.json recorded canonical book-root voice_config_ref
    bm_loaded = schemas.load_book_memory(book_dir / "book_memory.json")
    assert bm_loaded.voice_config_ref == "voice_config.json"

    # Second call on ch1 with identical prompt must NOT regenerate existing Voice Design resource
    cfg1_again = tts_align.bootstrap_voice(
        ch1_dir,
        design_voice_prompt="Warm curious STEM educator in his 30s.",
        client=fake_client,
    )
    assert cfg1_again.voice_id == "voice_abc123"
    assert len(calls) == 1

    # Chapter 2 inherits identical voice config AND preview WAV from canonical book root!
    cfg2 = tts_align.resolve_voice_config(ch2_dir)
    assert cfg2.voice_id == "voice_abc123"
    assert cfg2.mode == "designed"
    assert cfg2.sample_preview_path == "03_audio/voice_preview.wav"
    assert (ch2_dir / "03_audio" / "voice_config.json").is_file()
    assert (ch2_dir / "03_audio" / "voice_preview.wav").is_file()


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
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(words, good_dur)
    ]

    # Baseline passes (including Check #4b boundary-speech check)
    ok = tts_align.evaluate_audio_qa(good_stats, words, [], good_asr, {})
    assert ok.passed, ok.details
    assert ok.tail_active_speech_s <= 0.60
    assert ok.head_active_speech_s <= 0.60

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

    # 2. WPM out of [135, 225] bounds (too slow: 30 words in 20s = 90 WPM)
    slow_stats = tts_align.inspect_wav_acoustics(make_synth_wav_bytes(20.0))
    slow_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(words, 20.0)
    ]
    r_wpm = tts_align.evaluate_audio_qa(slow_stats, words, [], slow_asr, {})
    assert not r_wpm.passed and "wpm_anomaly" in r_wpm.failure_reasons

    # 3. High WER (> 8%)
    corrupt_words = [("WRONG" if i < 5 else w) for i, w in enumerate(words)]
    corrupt_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(corrupt_words, good_dur)
    ]
    r_wer = tts_align.evaluate_audio_qa(good_stats, words, [], corrupt_asr, {})
    assert not r_wer.passed and "high_wer" in r_wer.failure_reasons

    # 4. Repeated trailing 6+ word phrase
    tail_repeat_words = words + words[-8:]
    rep_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(tail_repeat_words, good_dur)
    ]
    r_rep = tts_align.evaluate_audio_qa(good_stats, words, [], rep_asr, {})
    assert not r_rep.passed and "trailing_repeat" in r_rep.failure_reasons

    # 5. Spoken inline tag (<short pause> read aloud as "short pause")
    tag_words = words[:10] + ["short", "pause"] + words[10:]
    tag_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(tag_words, good_dur)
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
        "voiceConfig": {"voice": "Sadaltager"},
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
    """Regression from live gemini-3.8-flash-tts + gemini-transcribe-1 Chapter 4 run (V2 bounds)."""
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

    # 1. Sluggish v1 Charon take: 100 words in 49.68s (chunk_wpm=120.8, active_wpm=153.0)
    # WER stays 0.0 after numeral normalization, but v2 rejects sluggish < 135 WPM (and < 125 dense math).
    sluggish_stats = tts_align.WavAcousticStats(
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
    qa_sluggish = tts_align.evaluate_audio_qa(sluggish_stats, clean_words, [], asr_words, {})
    assert qa_sluggish.wer == 0.0, (
        f"Expected 0.0 WER after numeral normalization, got {qa_sluggish.wer}"
    )
    assert not qa_sluggish.passed and qa_sluggish.failure_reasons == ["wpm_anomaly"]

    # 2. Reflective dense-math pace (130.0 chunk / 153.0 active WPM):
    # fails default [135, 225] floor, passes dense_math_mode=True ([125, 225])!
    dense_dur = len(clean_words) / (130.0 / 60.0)
    dense_active = len(clean_words) / (153.0 / 60.0)
    dense_stats = tts_align.WavAcousticStats(
        sample_rate=24_000,
        channels=1,
        sampwidth=2,
        nframes=round(dense_dur * 24_000),
        duration_s=dense_dur,
        peak_abs=30_000,
        peak_dbfs=-0.76,
        rms_dbfs=-16.77,
        active_speech_s=dense_active,
        active_speech_ratio=dense_active / dense_dur,
        max_consecutive_clipped=0,
        max_internal_silence_s=1.24,
    )
    qa_dense_default = tts_align.evaluate_audio_qa(
        dense_stats, clean_words, [], asr_words, {}, dense_math_mode=False
    )
    assert not qa_dense_default.passed and "wpm_anomaly" in qa_dense_default.failure_reasons
    qa_dense_ok = tts_align.evaluate_audio_qa(
        dense_stats, clean_words, [], asr_words, {}, dense_math_mode=True
    )
    assert qa_dense_ok.passed, qa_dense_ok.details

    # 3. Brisk default v2 pace (165.0 chunk / 195.0 active WPM): passes default mode cleanly!
    brisk_dur = len(clean_words) / (165.0 / 60.0)
    brisk_active = len(clean_words) / (195.0 / 60.0)
    brisk_stats = tts_align.WavAcousticStats(
        sample_rate=24_000,
        channels=1,
        sampwidth=2,
        nframes=round(brisk_dur * 24_000),
        duration_s=brisk_dur,
        peak_abs=30_000,
        peak_dbfs=-0.76,
        rms_dbfs=-16.77,
        active_speech_s=brisk_active,
        active_speech_ratio=brisk_active / brisk_dur,
        max_consecutive_clipped=0,
        max_internal_silence_s=1.10,
    )
    qa_brisk = tts_align.evaluate_audio_qa(brisk_stats, clean_words, [], asr_words, {})
    assert qa_brisk.passed, qa_brisk.details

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


# ---------------------------------------------------------------------------
# 9. V2-M2 Regression Suite: Voice Design Default, Check #4b, SDK & Multi-Beat
# ---------------------------------------------------------------------------


def test_voice_config_v1_to_v2_style_map_migration_preserves_custom_overrides(
    tmp_path: Path,
) -> None:
    # 1. Prebuilt v1 JSON with 1 custom override ("recap") + 3 unmodified v1 defaults
    prebuilt_v1 = {
        "schema_version": "1.0",
        "mode": "prebuilt",
        "model": "gemini-3.8-flash-tts",
        "voice_id": "Charon",
        "display_name": "Charon (Informative Narrator)",
        "language": "en-US",
        "style_map": {
            "exposition": tts_align._V1_PREBUILT_STYLE_MAP["exposition"],
            "puzzle": tts_align._V1_PREBUILT_STYLE_MAP["puzzle"],
            "wonder": tts_align._V1_PREBUILT_STYLE_MAP["wonder"],
            "recap": "my custom crisp recap voice direction",
        },
    }
    cfg_pre = tts_align.VoiceConfig.model_validate(prebuilt_v1)
    assert cfg_pre.schema_version == "2.0"
    assert cfg_pre.style_map_version == 2
    assert cfg_pre.style_map["exposition"] == tts_align.PREBUILT_STYLE_MAP["exposition"]
    assert cfg_pre.style_map["puzzle"] == tts_align.PREBUILT_STYLE_MAP["puzzle"]
    assert cfg_pre.style_map["wonder"] == tts_align.PREBUILT_STYLE_MAP["wonder"]
    assert cfg_pre.style_map["recap"] == "my custom crisp recap voice direction"

    # 2. Designed v1 JSON with "voices/" prefix + custom "puzzle" override
    designed_v1 = {
        "schema_version": "1.0",
        "mode": "designed",
        "model": "gemini-3.8-flash-tts",
        "voice_id": "voices/voice_old999",
        "display_name": "Legacy Designed",
        "language": "en-US",
        "design_prompt": "Warm lecturer.",
        "style_map": {
            "exposition": "",
            "puzzle": "custom playful mystery tone",
            "wonder": tts_align._V1_DESIGNED_STYLE_MAP["wonder"],
            "recap": tts_align._V1_DESIGNED_STYLE_MAP["recap"],
        },
    }
    ws = tmp_path / "ch_v1_upgrade"
    cfg_path = ws / "03_audio" / "voice_config.json"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(json.dumps(designed_v1, indent=2), encoding="utf-8")

    resolved = tts_align.resolve_voice_config(ws)
    assert resolved.schema_version == "2.0"
    assert resolved.style_map_version == 2
    assert resolved.voice_id == "voice_old999"  # bare ID normalized
    assert resolved.style_map["exposition"] == ""
    assert resolved.style_map["puzzle"] == "custom playful mystery tone"
    assert resolved.style_map["wonder"] == tts_align.DESIGNED_STYLE_MAP["wonder"]
    assert resolved.style_map["recap"] == tts_align.DESIGNED_STYLE_MAP["recap"]
    # Auto-migrated JSON was persisted back to disk
    persisted = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert persisted["schema_version"] == "2.0"
    assert persisted["style_map_version"] == 2
    assert persisted["voice_id"] == "voice_old999"


def test_auto_bootstrap_default_whiteboard_peer_and_offline_fallbacks(tmp_path: Path) -> None:
    preview_wav = make_synth_wav_bytes(1.0)
    create_calls: list[dict[str, Any]] = []

    class FakeVoices:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            create_calls.append(kwargs)
            return SimpleNamespace(
                id="voice_wb_peer_01",
                display_name="Whiteboard Peer Educator",
                model="models/gemini-3.8-flash-tts",
                expire_time="2027-12-30T00:00:00Z",
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(preview_wav).decode("ascii"),
                    mime_type="audio/wav",
                ),
            )

    # (a) --dry-run returns ephemeral Sadaltager with ZERO voices.create() AND ZERO disk writes!
    book_a = tmp_path / "book_a"
    ch1_a = book_a / "ch01_intro"
    ch1_a.mkdir(parents=True)
    schemas.save_book_memory(
        schemas.BookMemory(book_id="book_a", book_title="Book A"),
        book_a / "book_memory.json",
    )
    dry_cfg = tts_align.resolve_voice_config(
        ch1_a, dry_run=True, client=SimpleNamespace(voices=FakeVoices())
    )
    assert dry_cfg.mode == "prebuilt"
    assert dry_cfg.voice_id == "Sadaltager"
    assert len(create_calls) == 0
    assert not (ch1_a / "03_audio" / "voice_config.json").exists()
    assert not (book_a / "voice_config.json").exists()

    # (b) Subsequent live run on the SAME workspace auto-provisions whiteboard-peer once!
    live_cfg = tts_align.resolve_voice_config(
        ch1_a, dry_run=False, client=SimpleNamespace(voices=FakeVoices())
    )
    assert live_cfg.mode == "designed"
    assert live_cfg.voice_id == "voice_wb_peer_01"
    assert live_cfg.voice_source_preset == "whiteboard-peer"
    assert live_cfg.display_name == "Whiteboard Peer Educator"
    assert len(create_calls) == 1
    assert create_calls[0]["store"] is True
    assert "model" not in create_calls[0]["voice"]
    assert (book_a / "voice_config.json").is_file()
    assert (book_a / "voice_preview.wav").is_file()
    assert (ch1_a / "03_audio" / "voice_config.json").is_file()
    assert (ch1_a / "03_audio" / "voice_preview.wav").is_file()
    bm_a = schemas.load_book_memory(book_a / "book_memory.json")
    assert bm_a.voice_config_ref == "voice_config.json"

    # (c) Unset GEMINI_API_KEY + no client falls back cleanly to prebuilt Sadaltager
    ch_offline = tmp_path / "ch_offline"
    ch_offline.mkdir()
    offline_cfg = tts_align.resolve_voice_config(ch_offline)
    assert offline_cfg.mode == "prebuilt"
    assert offline_cfg.voice_id == "Sadaltager"
    assert len(create_calls) == 1  # zero voices.create() calls

    # (d) Explicit --voice Sadaltager bypasses voices.create() even when voices client is available
    ch_explicit = tmp_path / "ch_explicit"
    ch_explicit.mkdir()
    exp_cfg = tts_align.resolve_voice_config(
        ch_explicit,
        voice_preset_override="Sadaltager",
        client=SimpleNamespace(voices=FakeVoices()),
    )
    assert exp_cfg.mode == "prebuilt"
    assert exp_cfg.voice_id == "Sadaltager"
    assert len(create_calls) == 1

    # (e) Conflicting --voice on locked workspace fails without --force, succeeds with --force
    with pytest.raises(tts_align.PreFlightValidationError, match="--force"):
        tts_align.resolve_voice_config(ch_explicit, voice_preset_override="Sulafat")
    forced_cfg = tts_align.resolve_voice_config(
        ch_explicit, voice_preset_override="Sulafat", force=True
    )
    assert forced_cfg.voice_id == "Sulafat"


def test_adopt_voice_id_fetches_metadata_and_preview_zero_creation_cost(tmp_path: Path) -> None:
    book_dir = tmp_path / "evals_v2"
    ch_v1 = book_dir / "ch04_v1"
    ch_v2 = book_dir / "ch04_v2"
    ch_v1.mkdir(parents=True)
    ch_v2.mkdir(parents=True)

    # Legacy book_memory.json pointing to ch04_v1's Charon config (must NOT block adopting on ch04_v2!)
    tts_align.bootstrap_voice(ch_v1, voice_preset="Charon")
    bm = schemas.BookMemory(
        book_id="evals_v2",
        book_title="Evals for AI Engineers",
        voice_config_ref="ch04_v1/03_audio/voice_config.json",
    )
    schemas.save_book_memory(bm, book_dir / "book_memory.json")

    preview_wav = make_synth_wav_bytes(1.0)
    get_calls: list[str] = []
    create_calls: list[Any] = []

    class FakeVoices:
        def get(self, *, id: str) -> SimpleNamespace:
            get_calls.append(id)
            return SimpleNamespace(
                id="voices/voice_8r0ck3rv1fyy",
                display_name="Whiteboard Peer Educator",
                model="models/gemini-3.8-flash-tts",
                language_code="en-US",
                expire_time="2027-12-30T12:00:00Z",
                prompted=SimpleNamespace(
                    input=tts_align.VOICE_DESIGN_PRESETS["whiteboard-peer"]["prompt"],
                    base_voice=None,
                ),
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(preview_wav).decode("ascii"),
                    mime_type="audio/wav",
                ),
            )

        def create(self, **kwargs: Any) -> Any:
            create_calls.append(kwargs)
            raise AssertionError("adopt_voice must never call voices.create()")

    fake_client = SimpleNamespace(voices=FakeVoices())
    cfg = tts_align.adopt_voice(
        ch_v2,
        voice_id="voices/voice_8r0ck3rv1fyy",
        client=fake_client,
    )
    assert get_calls == ["voice_8r0ck3rv1fyy"]
    assert create_calls == []
    assert cfg.mode == "designed"
    assert cfg.voice_id == "voice_8r0ck3rv1fyy"
    assert cfg.voice_source_preset == "whiteboard-peer"
    assert cfg.design_prompt == tts_align.VOICE_DESIGN_PRESETS["whiteboard-peer"]["prompt"]
    assert cfg.design_model == "models/gemini-3.8-flash-tts"
    assert cfg.expire_time == datetime(2027, 12, 30, 12, 0, tzinfo=UTC)
    assert (book_dir / "voice_config.json").is_file()
    assert (book_dir / "voice_preview.wav").is_file()
    assert (ch_v2 / "03_audio" / "voice_config.json").is_file()
    assert (ch_v2 / "03_audio" / "voice_preview.wav").is_file()
    # ch04_v1's local config stays byte-for-byte untouched!
    v1_cfg = tts_align.VoiceConfig.model_validate_json(
        (ch_v1 / "03_audio" / "voice_config.json").read_text(encoding="utf-8")
    )
    assert v1_cfg.voice_id == "Charon"

    # Idempotent on same voice_id without --force, rejects different voice_id without --force
    cfg_again = tts_align.adopt_voice(ch_v2, voice_id="voice_8r0ck3rv1fyy", client=fake_client)
    assert cfg_again.voice_id == "voice_8r0ck3rv1fyy"
    with pytest.raises(tts_align.PreFlightValidationError, match="--force"):
        tts_align.adopt_voice(ch_v2, voice_id="voice_other999", client=fake_client)


def test_bootstrap_voice_prompt_change_guard_and_remix_from(tmp_path: Path) -> None:
    ws = tmp_path / "ch_guard"
    ws.mkdir()
    preview_wav = make_synth_wav_bytes(1.0)
    calls: list[dict[str, Any]] = []

    class FakeVoices:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            calls.append(kwargs)
            return SimpleNamespace(
                id=f"voice_gen_{len(calls)}",
                display_name=kwargs["voice"].get("display_name", "Custom"),
                model="models/gemini-3.8-flash-tts",
                expire_time="2027-12-30T00:00:00Z",
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(preview_wav).decode("ascii"),
                    mime_type="audio/wav",
                ),
            )

    fake_client = SimpleNamespace(voices=FakeVoices())
    cfg1 = tts_align.bootstrap_voice(
        ws,
        design_voice_prompt="Prompt A: crisp CS educator.",
        client=fake_client,
    )
    assert cfg1.voice_id == "voice_gen_1"

    # Changed prompt without --force MUST raise PreFlightValidationError (Bug #8 fix)
    with pytest.raises(tts_align.PreFlightValidationError, match="--force"):
        tts_align.bootstrap_voice(
            ws,
            design_voice_prompt="Prompt B: completely different tone.",
            client=fake_client,
        )
    assert len(calls) == 1

    # --remix-from without --design-voice MUST raise PreFlightValidationError
    with pytest.raises(tts_align.PreFlightValidationError, match="--remix-from"):
        tts_align.bootstrap_voice(
            ws, base_voice="voices/voice_base", force=True, client=fake_client
        )

    # With --force + --remix-from: succeeds, strips voices/ prefix, omits voice["model"]
    cfg2 = tts_align.bootstrap_voice(
        ws,
        design_voice_prompt="Make the voice slightly warmer and 10% faster.",
        base_voice="voices/voice_base",
        force=True,
        client=fake_client,
    )
    assert cfg2.voice_id == "voice_gen_2"
    assert cfg2.base_voice == "voice_base"
    assert len(calls) == 2
    assert "model" not in calls[1]["voice"]
    assert calls[1]["voice"]["prompted"]["base_voice"] == "voice_base"


def test_check4b_untranscribed_tail_and_head_boundary_speech() -> None:
    words = [f"word{i}" for i in range(60)]

    # 1. Reproduce Upbeat STEM Storyteller tail-repeat blind spot:
    # 25.0s continuous active speech (~144 WPM), ASR stops at 20.0s -> 4.65s untranscribed tail!
    # Check #3 WER = 0.00%, Check #4 text repeat = False, Check #4b MUST reject!
    tail_dur = 25.0
    tail_wav = make_synth_wav_bytes(tail_dur)
    tail_stats = tts_align.inspect_wav_acoustics(tail_wav)
    tail_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(words, 20.0)
    ]
    r_tail = tts_align.evaluate_audio_qa(tail_stats, words, [], tail_asr, {})
    assert r_tail.wer == 0.0
    assert not r_tail.passed
    assert "trailing_repeat" in r_tail.failure_reasons
    assert "untranscribed_tail" in r_tail.failure_reasons
    assert r_tail.tail_active_speech_s > 4.0
    assert r_tail.head_active_speech_s == 0.0

    # 2. Leading untranscribed active head speech (ASR starts at 2.5s on active tone) -> rejects
    head_dur = 22.5
    head_wav = make_synth_wav_bytes(head_dur)
    head_stats = tts_align.inspect_wav_acoustics(head_wav)
    head_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(words, head_dur, start_offset_s=2.5, end_margin_s=0.05)
    ]
    r_head = tts_align.evaluate_audio_qa(head_stats, words, [], head_asr, {})
    assert not r_head.passed
    assert "trailing_repeat" in r_head.failure_reasons
    assert "untranscribed_head" in r_head.failure_reasons
    assert r_head.head_active_speech_s > 2.0

    # 3. Clean clip with ASR spanning [0.05, 19.95] passes cleanly with <= 0.60s boundary speech
    clean_dur = 20.0
    clean_wav = make_synth_wav_bytes(clean_dur)
    clean_stats = tts_align.inspect_wav_acoustics(clean_wav)
    clean_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(words, clean_dur)
    ]
    r_clean = tts_align.evaluate_audio_qa(clean_stats, words, [], clean_asr, {})
    assert r_clean.passed, r_clean.details
    assert r_clean.tail_active_speech_s <= 0.60
    assert r_clean.head_active_speech_s <= 0.60


def test_wpm_bounds_dense_math_mode_and_sluggish_retry_escalation(tmp_path: Path) -> None:
    # 1. ACTIVE_WPM_MAX = 255.0 accepts brisk 184 chunk / 222 active WPM
    words = [f"term{i}" for i in range(60)]
    dur_brisk = 60.0 / (184.0 / 60.0)
    active_brisk = 60.0 / (222.0 / 60.0)
    brisk_stats = tts_align.WavAcousticStats(
        sample_rate=24_000,
        channels=1,
        sampwidth=2,
        nframes=round(dur_brisk * 24_000),
        duration_s=dur_brisk,
        peak_abs=20_000,
        peak_dbfs=-4.3,
        rms_dbfs=-18.0,
        active_speech_s=active_brisk,
        active_speech_ratio=active_brisk / dur_brisk,
        max_consecutive_clipped=0,
        max_internal_silence_s=0.4,
    )
    brisk_asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(words, dur_brisk)
    ]
    qa_brisk = tts_align.evaluate_audio_qa(brisk_stats, words, [], brisk_asr, {})
    assert qa_brisk.passed, qa_brisk.details

    # 2. End-to-end dense_math_mode=True propagation through run_tts_pipeline()
    ws_dm = tmp_path / "ch_dense_math"
    ws_dm.mkdir()
    spoken = " ".join(f"alpha{i}" for i in range(30))
    sb_dm = make_minimal_storyboard(spoken_b1=spoken, caption_b1=spoken)
    sb_dm.pacing_profile.dense_math_mode = True
    voice_dm = tts_align.resolve_voice_config(ws_dm)
    clean_words = tts_align.tokenize_spoken_words(spoken)
    # 129 WPM chunk / ~145 WPM active (with 1.5s silence inside 13.95s):
    # fails default [135, 225] / [150, 255], passes dense_math_mode=True [125, 225] / [140, 255]!
    dm_dur = len(clean_words) / (129.0 / 60.0)
    dm_wav = make_synth_wav_bytes(dm_dur, silence_windows=[(4.0, 5.5)])
    dm_asr = make_asr_words_for_text(clean_words, dm_dur)

    class DenseMathInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] == "gemini-transcribe-1":
                return make_mock_transcribe_resp(dm_asr)
            return make_mock_tts_resp(dm_wav)

    manifests_dm = tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws_dm,
            sb_dm,
            sb_dm.scenes,
            voice_dm,
            client=SimpleNamespace(interactions=DenseMathInteractions()),
            sleep_fn=lambda _: None,
        )
    )
    assert "scene_01_skewed_trap" in manifests_dm

    # 3. Sluggish Attempt 1 (~128 WPM in default mode) escalates style with brisk hint on Attempt 2
    ws_esc = tmp_path / "ch_sluggish_esc"
    ws_esc.mkdir()
    sb_esc = make_minimal_storyboard(spoken_b1=spoken, caption_b1=spoken, style_b1="exposition")
    voice_esc = tts_align.VoiceConfig(
        mode="designed",
        voice_id="voice_test_esc",
        display_name="Test Designed",
        style_map=dict(tts_align.DESIGNED_STYLE_MAP),
    )
    slow_dur = len(clean_words) / (128.0 / 60.0)
    fast_dur = len(clean_words) / (180.0 / 60.0)
    slow_wav = make_synth_wav_bytes(slow_dur)
    fast_wav = make_synth_wav_bytes(fast_dur)
    seen_styles: list[str] = []
    attempt_ctr = {"n": 0}

    class SluggishThenBriskInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] == "gemini-transcribe-1":
                dur = slow_dur if attempt_ctr["n"] == 1 else fast_dur
                return make_mock_transcribe_resp(make_asr_words_for_text(clean_words, dur))
            attempt_ctr["n"] += 1
            anns = kwargs["input"][0]["content"][0]["annotations"]
            seen_styles.append(anns[0]["style"] if anns else "")
            return make_mock_tts_resp(slow_wav if attempt_ctr["n"] == 1 else fast_wav)

    manifests_esc = tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws_esc,
            sb_esc,
            sb_esc.scenes,
            voice_esc,
            client=SimpleNamespace(interactions=SluggishThenBriskInteractions()),
            sleep_fn=lambda _: None,
        )
    )
    assert "scene_01_skewed_trap" in manifests_esc
    assert attempt_ctr["n"] == 2
    assert seen_styles[0] == ""
    assert tts_align.BRISK_CADENCE_RETRY_HINT in seen_styles[1]


def _import_httpx_compat() -> Any:
    try:
        import httpx2 as httpx_mod  # type: ignore[import-not-found]
    except ImportError:
        import httpx as httpx_mod  # type: ignore[import-not-found,no-redef]
    return httpx_mod


def test_interactions_errors_retry_flex_fallback_and_main_exit(tmp_path: Path) -> None:
    httpx = _import_httpx_compat()
    from google.genai import _interactions_errors as ie

    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/interactions")
    timeout_exc = ie.APITimeoutError(request=req)
    conn_exc = ie.APIConnectionError(request=req)
    resp_429_cap = httpx.Response(429, request=req)
    cap_429_exc = ie.RateLimitError(
        "You have reached the maximum number of voices (200) allowed per project.",
        response=resp_429_cap,
        body=None,
    )
    resp_400 = httpx.Response(400, request=req)
    bad_req_exc = ie.BadRequestError("Invalid parameter", response=resp_400, body=None)
    resp_404 = httpx.Response(404, request=req)
    not_found_exc = ie.NotFoundError("Voice not found", response=resp_404, body=None)

    assert tts_align._is_timeout_or_connection_error(timeout_exc)
    assert tts_align._is_timeout_or_connection_error(conn_exc)
    assert tts_align._is_api_error(bad_req_exc)
    assert tts_align._is_not_found_error(not_found_exc)

    # 1. _call_with_transport_retry retries APITimeoutError & APIConnectionError (including voices.create)
    calls = {"n": 0}

    def flaky_fn() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise timeout_exc
        if calls["n"] == 2:
            raise conn_exc
        return "recovered"

    assert tts_align._call_with_transport_retry(flaky_fn, sleep_fn=lambda _: None) == "recovered"
    assert calls["n"] == 3

    # 2. 200-voice quota cap 429 fast-fails immediately into ConfigError without retrying!
    cap_calls = {"n": 0}

    def cap_fn() -> None:
        cap_calls["n"] += 1
        raise cap_429_exc

    with pytest.raises(tts_align.ConfigError, match="200 stored-voice cap"):
        tts_align._call_with_transport_retry(cap_fn, sleep_fn=lambda _: None)
    assert cap_calls["n"] == 1

    # 3. synthesize_tts_unary Flex fallback triggers on real APITimeoutError!
    good_wav = make_synth_wav_bytes(2.0)
    tiers_seen: list[str] = []

    class FlexTimeoutInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            tier = kwargs.get("service_tier", "standard")
            tiers_seen.append(tier)
            if tier == "flex":
                raise timeout_exc
            return make_mock_tts_resp(good_wav)

    wav_out, _ = tts_align.synthesize_tts_unary(
        SimpleNamespace(interactions=FlexTimeoutInteractions()),
        voice_cfg=tts_align.VoiceConfig(),
        tts_text_clean="Hello flex fallback.",
        resolved_style="",
        mode="flex",
        flex_fallback_standard=True,
        sleep_fn=lambda _: None,
    )
    assert wav_out[:4] == b"RIFF"
    assert "flex" in tiers_seen and tiers_seen[-1] == "standard"

    # 4. main() catches _interactions_errors.APIError cleanly into EXIT_RUNTIME_ERROR
    ws = tmp_path / "ch_api_err"
    ws.mkdir()
    sb = make_minimal_storyboard(
        spoken_b1="One two three four five six seven eight nine ten eleven twelve.",
        caption_b1="One two three four five six seven eight nine ten eleven twelve.",
    )
    schemas.save_json_atomic(ws / "02_pedagogy" / "director_storyboard.json", sb)

    class AlwaysBadReqInteractions:
        def create(self, **kwargs: Any) -> Any:
            raise bad_req_exc

    rc = tts_align.main(
        ["--workspace", str(ws)],
        client=SimpleNamespace(interactions=AlwaysBadReqInteractions()),
    )
    assert rc == tts_align.EXIT_RUNTIME_ERROR


def test_preflight_ttl_sync_and_404_auto_recovery_concurrency_safe(tmp_path: Path) -> None:
    httpx = _import_httpx_compat()
    from google.genai import _interactions_errors as ie

    req = httpx.Request("GET", "https://generativelanguage.googleapis.com/v1beta/voices/voice_old")
    not_found_exc = ie.NotFoundError(
        "Voice missing", response=httpx.Response(404, request=req), body=None
    )
    preview_wav = make_synth_wav_bytes(1.0)

    # Build a 2-chunk storyboard so concurrency=4 executes multiple worker threads simultaneously
    b1 = "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen."
    b2 = "Sixteen seventeen eighteen nineteen twenty twenty-one twenty-two twenty-three twenty-four twenty-five."
    sb = make_minimal_storyboard(
        spoken_b1=b1, caption_b1=b1, spoken_b2=b2, caption_b2=b2, same_chunk=False
    )
    words_b1 = tts_align.tokenize_spoken_words(b1)
    words_b2 = tts_align.tokenize_spoken_words(b2)
    dur_b1 = len(words_b1) / (180.0 / 60.0)
    dur_b2 = len(words_b2) / (180.0 / 60.0)
    wav_b1 = make_synth_wav_bytes(dur_b1)
    wav_b2 = make_synth_wav_bytes(dur_b2)

    # (a) Preflight voices.get() syncs expire_time when unknown (None) using bare ID
    book_a = tmp_path / "book_preflight"
    ws_a = book_a / "ch01"
    ws_a.mkdir(parents=True)
    schemas.save_book_memory(
        schemas.BookMemory(book_id="book_preflight", book_title="Preflight"),
        book_a / "book_memory.json",
    )
    vc_a = tts_align.VoiceConfig(
        mode="designed",
        voice_id="voice_live_sync",
        display_name="Sync Voice",
        design_prompt="Prompt sync.",
        expire_time=None,
        style_map=dict(tts_align.DESIGNED_STYLE_MAP),
    )
    tts_align._persist_voice_config_and_preview(ws_a, vc_a, preview_bytes=preview_wav)

    sync_exp = datetime(2028, 1, 15, 0, 0, tzinfo=UTC)
    get_ids: list[str] = []

    class SyncVoices:
        def get(self, *, id: str) -> SimpleNamespace:
            get_ids.append(id)
            return SimpleNamespace(id=f"voices/{id}", expire_time=sync_exp.isoformat())

    class OkInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] == "gemini-transcribe-1":
                # Decide based on audio size (wav_b1 vs wav_b2)
                raw = base64.b64decode(kwargs["input"][0]["data"])
                if len(raw) == len(wav_b1):
                    return make_mock_transcribe_resp(make_asr_words_for_text(words_b1, dur_b1))
                return make_mock_transcribe_resp(make_asr_words_for_text(words_b2, dur_b2))
            txt = kwargs["input"][0]["content"][0]["text"]
            return make_mock_tts_resp(wav_b1 if "One two" in txt else wav_b2)

    tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws_a,
            sb,
            sb.scenes,
            vc_a,
            client=SimpleNamespace(voices=SyncVoices(), interactions=OkInteractions()),
            sleep_fn=lambda _: None,
        )
    )
    assert get_ids == ["voice_live_sync"]
    book_synced = tts_align.VoiceConfig.model_validate_json(
        (book_a / "voice_config.json").read_text(encoding="utf-8")
    )
    assert book_synced.expire_time == sync_exp

    # (b) Preflight 404 auto-recreates from design_prompt + base_voice & recomputes hashes
    ws_b = tmp_path / "ch_preflight_404"
    ws_b.mkdir()
    vc_b = tts_align.VoiceConfig(
        mode="designed",
        voice_id="voice_expired_404",
        display_name="Remix Voice",
        design_prompt="Warmer brisk remix.",
        base_voice="voice_parent_1",
        expire_time=datetime.now(UTC) + timedelta(days=5),  # within 30d -> triggers preflight
        style_map=dict(tts_align.DESIGNED_STYLE_MAP),
    )
    tts_align._persist_voice_config_and_preview(ws_b, vc_b, preview_bytes=preview_wav)
    recreate_calls_b: list[dict[str, Any]] = []

    class Preflight404Voices:
        def get(self, *, id: str) -> Any:
            raise not_found_exc

        def create(self, **kwargs: Any) -> SimpleNamespace:
            recreate_calls_b.append(kwargs)
            return SimpleNamespace(
                id="voice_recreated_b",
                display_name="Remix Voice",
                model="models/gemini-3.8-flash-tts",
                expire_time=(datetime.now(UTC) + timedelta(days=365)).isoformat(),
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(preview_wav).decode("ascii"), mime_type="audio/wav"
                ),
            )

    synth_voice_ids_b: list[str] = []

    class RecordVoiceInteractions(OkInteractions):
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] != "gemini-transcribe-1":
                synth_voice_ids_b.append(kwargs["generation_config"]["speech_config"][0]["voice"])
            return super().create(**kwargs)

    tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws_b,
            sb,
            sb.scenes,
            vc_b,
            client=SimpleNamespace(
                voices=Preflight404Voices(), interactions=RecordVoiceInteractions()
            ),
            sleep_fn=lambda _: None,
        )
    )
    assert len(recreate_calls_b) == 1
    assert recreate_calls_b[0]["voice"]["prompted"]["base_voice"] == "voice_parent_1"
    assert synth_voice_ids_b == ["voice_recreated_b", "voice_recreated_b"]

    # (c) Mid-synthesis 404 under concurrency=4 auto-recovers STRICTLY ONCE & updates last_used_at
    book_c = tmp_path / "book_mid404"
    ws_c = book_c / "ch01"
    ws_c.mkdir(parents=True)
    schemas.save_book_memory(
        schemas.BookMemory(book_id="book_mid404", book_title="Mid 404"),
        book_c / "book_memory.json",
    )
    old_used = datetime.now(UTC) - timedelta(days=2)
    vc_c = tts_align.VoiceConfig(
        mode="designed",
        voice_id="voice_deleted_mid",
        display_name="Mid Deleted",
        design_prompt="Prompt mid recovery.",
        expire_time=datetime.now(UTC) + timedelta(days=300),  # > 30d -> skips preflight!
        last_used_at=old_used,
        style_map=dict(tts_align.DESIGNED_STYLE_MAP),
    )
    tts_align._persist_voice_config_and_preview(ws_c, vc_c, preview_bytes=preview_wav)
    recreate_calls_c: list[dict[str, Any]] = []

    class Mid404Voices:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            recreate_calls_c.append(kwargs)
            return SimpleNamespace(
                id="voice_recovered_once",
                display_name="Mid Deleted",
                model="models/gemini-3.8-flash-tts",
                expire_time=(datetime.now(UTC) + timedelta(days=365)).isoformat(),
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(preview_wav).decode("ascii"), mime_type="audio/wav"
                ),
            )

    class Mid404Interactions(OkInteractions):
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs["model"] != "gemini-transcribe-1":
                vid = kwargs["generation_config"]["speech_config"][0]["voice"]
                if vid == "voice_deleted_mid":
                    raise not_found_exc
            return super().create(**kwargs)

    tts_align.asyncio.run(
        tts_align.run_tts_pipeline(
            ws_c,
            sb,
            sb.scenes,
            vc_c,
            concurrency=4,
            client=SimpleNamespace(voices=Mid404Voices(), interactions=Mid404Interactions()),
            sleep_fn=lambda _: None,
        )
    )
    assert len(recreate_calls_c) == 1  # concurrency-safe: at-most-once creation!
    local_c = tts_align.VoiceConfig.model_validate_json(
        (ws_c / "03_audio" / "voice_config.json").read_text(encoding="utf-8")
    )
    book_c_cfg = tts_align.VoiceConfig.model_validate_json(
        (book_c / "voice_config.json").read_text(encoding="utf-8")
    )
    assert local_c.voice_id == book_c_cfg.voice_id == "voice_recovered_once"
    assert local_c.last_used_at > old_used
    assert book_c_cfg.last_used_at > old_used

    # (d) Missing design_prompt raises ConfigError on 404
    ws_d = tmp_path / "ch_no_prompt"
    ws_d.mkdir()
    vc_d = tts_align.VoiceConfig(
        mode="designed",
        voice_id="voice_no_prompt",
        display_name="No Prompt",
        design_prompt=None,
        expire_time=None,
        style_map=dict(tts_align.DESIGNED_STYLE_MAP),
    )
    with pytest.raises(tts_align.ConfigError, match="--bootstrap-voice --force"):
        tts_align.asyncio.run(
            tts_align.run_tts_pipeline(
                ws_d,
                sb,
                sb.scenes,
                vc_d,
                client=SimpleNamespace(voices=Preflight404Voices(), interactions=OkInteractions()),
                sleep_fn=lambda _: None,
            )
        )


def test_decode_wav_audio_l16_mime_type_and_preview_clipping_exempt(tmp_path: Path) -> None:
    # 1. Headerless audio/l16; rate=24000; channels=1
    wav_24k = make_synth_wav_bytes(1.0, sample_rate=24_000)
    with wave.open(io.BytesIO(wav_24k), "rb") as wf:
        raw_24k = wf.readframes(wf.getnframes())
    out_24k, stats_24k = tts_align.decode_and_normalize_wav(
        raw_24k, mime_type="audio/l16; rate=24000; channels=1"
    )
    assert out_24k[:4] == b"RIFF" and out_24k.count(b"RIFF") == 1
    assert stats_24k.sample_rate == 24_000
    assert abs(stats_24k.duration_s - 1.0) < 0.01

    # 2. Headerless audio/l16; rate=16000; channels=1 resampled cleanly to 24 kHz mono
    wav_16k = make_synth_wav_bytes(1.0, sample_rate=16_000)
    with wave.open(io.BytesIO(wav_16k), "rb") as wf:
        raw_16k = wf.readframes(wf.getnframes())
    out_16k, stats_16k = tts_align.decode_and_normalize_wav(
        raw_16k, mime_type="audio/l16; rate=16000; channels=1"
    )
    assert out_16k[:4] == b"RIFF" and out_16k.count(b"RIFF") == 1
    assert stats_16k.sample_rate == 24_000
    assert abs(stats_16k.duration_s - 1.0) < 0.01

    # 3. Preview clipping exemption: 6 clipped samples at 0.0 dBFS succeeds in bootstrap_voice()
    clipped_preview = make_synth_wav_bytes(1.0, clip_samples=6)
    clip_stats = tts_align.inspect_wav_acoustics(clipped_preview)
    assert clip_stats.max_consecutive_clipped >= 6

    ws = tmp_path / "ch_clip_preview"
    ws.mkdir()

    class ClippedPreviewVoices:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(
                id="voice_clipped_preview",
                display_name="Clipped Preview Voice",
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(clipped_preview).decode("ascii"),
                    mime_type="audio/wav",
                ),
            )

    cfg = tts_align.bootstrap_voice(
        ws,
        voice_design_preset="whiteboard-peer",
        client=SimpleNamespace(voices=ClippedPreviewVoices()),
    )
    assert cfg.voice_id == "voice_clipped_preview"
    assert (ws / "03_audio" / "voice_preview.wav").is_file()


def test_cli_voice_management_list_delete_audition_and_gender_choices(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    deleted_ids: list[str] = []
    list_pages = [
        SimpleNamespace(
            voices=[
                SimpleNamespace(
                    id="voices/voice_111",
                    display_name="Voice One",
                    type="prompted",
                    expire_time="2027-12-30T00:00:00Z",
                    prompted=SimpleNamespace(base_voice=None),
                )
            ],
            next_page_token="tok2",
        ),
        SimpleNamespace(
            voices=[
                SimpleNamespace(
                    id="voice_222",
                    display_name="Voice Two",
                    type="prompted",
                    expire_time="2027-12-31T00:00:00Z",
                    prompted=SimpleNamespace(base_voice="voices/voice_111"),
                )
            ],
            next_page_token=None,
        ),
    ]
    list_idx = {"i": 0}
    audition_wav = make_synth_wav_bytes(2.0)

    class FakeManageVoices:
        def list(self, **kwargs: Any) -> SimpleNamespace:
            assert kwargs["type_"] == ["prompted", "replicated"]
            resp = list_pages[list_idx["i"]]
            list_idx["i"] += 1
            return resp

        def delete(self, *, id: str) -> SimpleNamespace:
            deleted_ids.append(id)
            return SimpleNamespace()

        def create(self, **kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(
                id="voice_aud_1",
                display_name="Whiteboard Peer Educator",
                sample_audio=SimpleNamespace(
                    data=base64.b64encode(audition_wav).decode("ascii"), mime_type="audio/wav"
                ),
            )

    class FakeAuditionInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            return make_mock_tts_resp(audition_wav)

    fake_client = SimpleNamespace(
        voices=FakeManageVoices(), interactions=FakeAuditionInteractions()
    )

    # 1. --list-voices requires NO --workspace and reports N/200 quota across paginated results
    rc_list = tts_align.main(["--list-voices"], client=fake_client)
    assert rc_list == tts_align.EXIT_OK
    list_out = json.loads(capsys.readouterr().out)
    assert list_out["stored_count"] == 2
    assert list_out["quota_limit"] == 200
    assert list_out["quota_usage"] == "2/200"
    assert [v["id"] for v in list_out["stored_voices"]] == ["voice_111", "voice_222"]
    assert list_out["stored_voices"][1]["base_voice"] == "voice_111"

    # 2. --delete-voice requires NO --workspace and strips voices/ prefix
    rc_del = tts_align.main(["--delete-voice", "voices/voice_xyz"], client=fake_client)
    assert rc_del == tts_align.EXIT_OK
    del_out = json.loads(capsys.readouterr().out)
    assert del_out["deleted_voice_id"] == "voice_xyz"
    assert deleted_ids == ["voice_xyz"]

    # 3. Invalid --voice-gender exits 2 via argparse choices
    with pytest.raises(SystemExit) as exc_info:
        tts_align.main(
            ["--workspace", str(tmp_path), "--bootstrap-voice", "--voice-gender", "robot"]
        )
    assert exc_info.value.code == 2

    # 4. --audition-text writes 03_audio/voice_audition.wav and returns WPM metrics
    ws = tmp_path / "ch_audition"
    ws.mkdir()
    rc_aud = tts_align.main(
        [
            "--workspace",
            str(ws),
            "--bootstrap-voice",
            "--voice-design-preset",
            "whiteboard-peer",
            "--omit-language-on-synth",
            "--audition-text",
            "Hello there, let us test a crisp whiteboard explanation right now.",
        ],
        client=fake_client,
    )
    assert rc_aud == tts_align.EXIT_OK
    aud_out = json.loads(capsys.readouterr().out)
    assert (ws / "03_audio" / "voice_audition.wav").is_file()
    assert aud_out["audition"]["audition_wav_path"] == "03_audio/voice_audition.wav"
    assert aud_out["audition"]["duration_s"] > 0.0

    # 5. omit_language_on_synth=True omits language in unary & languageCode in batch JSONL & changes hash
    vc_omit = tts_align.VoiceConfig.model_validate_json(
        (ws / "03_audio" / "voice_config.json").read_text(encoding="utf-8")
    )
    assert vc_omit.omit_language_on_synth is True
    unary_kw = tts_align.build_tts_interaction_kwargs(
        model=vc_omit.model,
        voice_id=vc_omit.voice_id,
        language=None,
        tts_text_clean="Testing accent preservation.",
        resolved_style="",
    )
    assert unary_kw["generation_config"]["speech_config"] == [{"voice": vc_omit.voice_id}]
    sb = make_minimal_storyboard(
        spoken_b1="Testing accent preservation across batch mode cleanly.",
        caption_b1="Testing accent preservation across batch mode cleanly.",
    )
    ch_omit = tts_align.prepare_scene_chunks(sb.scenes[0], vc_omit)[0]
    batch_line = tts_align.build_batch_jsonl_line(ch_omit, vc_omit)
    assert "languageCode" not in batch_line["request"]["generationConfig"]["speechConfig"]

    vc_keep = vc_omit.model_copy(update={"omit_language_on_synth": False})
    ch_keep = tts_align.prepare_scene_chunks(sb.scenes[0], vc_keep)[0]
    assert ch_omit.full_hash != ch_keep.full_hash


def test_four_beat_shared_chunk_valley_centering_and_zero_hold_drift_guard() -> None:
    # Part A: 4 beats sharing 1 tts_chunk_id with holds [0.8, 1.2, 0.8, 3.2]
    # Tests: (1) touching ASR timestamps expanded +-35ms to hit quiet valley,
    #        (2) wide quiet silence centered on midpoint (not left-biased!),
    #        (3) anchor cue accuracy in Beat 4.
    b_texts = [
        "Beat one introduces the core intuition clearly.",
        "Beat two compares raw agreement against chance.",
        "Beat three reveals how skew distorts the score.",
        'Beat four locks in <anchor id="b4_peak"/> Cohen\'s kappa cleanly.',
    ]
    holds = [0.8, 1.2, 0.8, 3.2]
    beats_spec: list[dict[str, Any]] = []
    for idx, (txt, hold) in enumerate(zip(b_texts, holds, strict=True), start=1):
        beats_spec.append(
            {
                "beat_id": f"s01_b0{idx}",
                "tts_chunk_id": "s01_chunk_01",
                "pedagogical_intent": f"Beat {idx}",
                "audio_track": {
                    "spoken_text": txt,
                    "caption_text": tts_align.ANCHOR_RE.sub("", txt).replace("  ", " "),
                    "style_cue": "exposition",
                    "visual_hold_s": hold,
                    "pause_and_ponder": idx == 4,
                    "estimated_speech_sec": 3.0,
                },
                "visual_track": {
                    "on_screen_text_max_words": 8,
                    "visual_events": [{"trigger": "beat_start", "action": "Animate"}],
                },
            }
        )
    scene_varied = schemas.StoryboardScene.model_validate(
        {
            "scene_id": "scene_01_four_beats",
            "scene_index": 1,
            "act": "act2_toy_sandbox",
            "title": "Four Beat Shared Chunk",
            "chapter_marker_label": "Four Beat Shared Chunk",
            "music_mood": "curiosity",
            "visual_modality": "manim",
            "estimated_duration_sec": 18.0,
            "active_palette_keys": ["BLUE", "YELLOW"],
            "source_grounding": {"source_pages": [60]},
            "canvas_entry_state": "blank",
            "canvas_exit_state": "done",
            "audio_manifest_ref": "03_audio/scene_01_four_beats_audio_manifest.json",
            "beats": beats_spec,
        }
    )
    vc = tts_align.VoiceConfig()
    chunks_v = tts_align.prepare_scene_chunks(scene_varied, vc)
    assert len(chunks_v) == 1
    ch_v = chunks_v[0]

    # Put a 200ms silence between beat 1 & 2 centered at 3.00s ([2.90, 3.10]),
    # and a narrow 30ms quiet gap at 6.02s ([6.005, 6.035]) where ASR words touch at 6.000s!
    dur_v = 12.0
    wav_v = make_synth_wav_bytes(
        dur_v,
        silence_windows=[(2.90, 3.10), (6.005, 6.035), (8.95, 9.05)],
    )
    stats_v = tts_align.inspect_wav_acoustics(wav_v)

    # Craft exact ASR timestamps:
    # Beat 0 words span [0.10, 2.88], Beat 1 words span [3.12, 6.00] (touching Beat 2 at 6.00!),
    # Beat 2 words span [6.00, 8.94], Beat 3 words span [9.06, 11.90].
    beat_ranges = [(0.10, 2.88), (3.12, 6.00), (6.00, 8.94), (9.06, 11.90)]
    asr_v: list[tts_align.AsrWord] = []
    for (w0, w1), (t0, t1) in zip(ch_v.beat_word_spans, beat_ranges, strict=True):
        b_words = ch_v.clean_words[w0:w1]
        step = (t1 - t0) / len(b_words)
        for k, w in enumerate(b_words):
            asr_v.append(
                tts_align.AsrWord(text=w, start_s=t0 + k * step, end_s=t0 + (k + 1) * step)
            )

    qa_v = tts_align.QaReport(passed=True, rms_dbfs=stats_v.rms_dbfs, wav_duration_s=dur_v)
    manifest_v = tts_align.build_scene_audio_manifest(
        scene_varied, chunks_v, {ch_v.tts_chunk_id: (wav_v, stats_v, asr_v, qa_v, 1, False)}, {}
    )
    # 1. Wide silence [2.90, 3.10] -> split centered near 3.00s (NOT left-biased at 2.905s!)
    split_01 = manifest_v.beats[0].chunk_audio_end_s
    assert split_01 is not None and abs(split_01 - 3.00) <= 0.025, (
        f"Expected centered ~3.00s, got {split_01}"
    )
    # 2. Touching ASR boundary at 6.000s -> expanded +-35ms and snapped into quiet gap [6.005, 6.035]
    split_12 = manifest_v.beats[1].chunk_audio_end_s
    assert split_12 is not None and 6.002 <= split_12 <= 6.038, (
        f"Expected snapped ~6.02s, got {split_12}"
    )
    # 3. Anchor cue accuracy in Beat 4 (within 1 frame = 33.4ms of expected WAV->scene mapping)
    b4_anchor_word_idx = (
        ch_v.beat_word_spans[3][0] + 4
    )  # "Beat[0] four[1] locks[2] in[3] Cohen's[4]"
    expected_b4_wav_t = asr_v[b4_anchor_word_idx].start_s
    b4 = manifest_v.beats[3]
    expected_b4_scene_t = b4.speech_start_s + (expected_b4_wav_t - (b4.chunk_audio_start_s or 0.0))
    assert abs(b4.cues["b4_peak"] - expected_b4_scene_t) <= 0.034

    # Part B: 4-beat 0.0s-hold shared chunk -> cumulative drift <= 16.7ms & zero end-sample clipping!
    beats_zero = [
        {
            **bs,
            "audio_track": {**bs["audio_track"], "visual_hold_s": 0.0, "pause_and_ponder": False},
        }
        for bs in beats_spec
    ]
    scene_zero = schemas.StoryboardScene.model_validate(
        {
            **scene_varied.model_dump(mode="json"),
            "scene_id": "scene_02_zero_hold",
            "beats": beats_zero,
        }
    )
    chunks_z = tts_align.prepare_scene_chunks(scene_zero, vc)
    ch_z = chunks_z[0]
    # Pick non-integer-frame duration (10.017s = 300.51 frames) with awkward split points that
    # would accumulate > 40ms drift if rounded per beat independently!
    dur_z = 10.017
    wav_z = make_synth_wav_bytes(
        dur_z,
        silence_windows=[(2.515, 2.525), (5.030, 5.040), (7.545, 7.555)],
    )
    stats_z = tts_align.inspect_wav_acoustics(wav_z)
    z_ranges = [(0.05, 2.510), (2.530, 5.025), (5.045, 7.540), (7.560, 9.98)]
    asr_z: list[tts_align.AsrWord] = []
    for (w0, w1), (t0, t1) in zip(ch_z.beat_word_spans, z_ranges, strict=True):
        b_words = ch_z.clean_words[w0:w1]
        step = (t1 - t0) / len(b_words)
        for k, w in enumerate(b_words):
            asr_z.append(
                tts_align.AsrWord(text=w, start_s=t0 + k * step, end_s=t0 + (k + 1) * step)
            )
    qa_z = tts_align.QaReport(passed=True, rms_dbfs=stats_z.rms_dbfs, wav_duration_s=dur_z)
    manifest_z = tts_align.build_scene_audio_manifest(
        scene_zero, chunks_z, {ch_z.tts_chunk_id: (wav_z, stats_z, asr_z, qa_z, 1, False)}, {}
    )
    # Every internal beat boundary is within <= 0.5 frame (16.7ms) of its WAV split point!
    for b in manifest_z.beats[:-1]:
        assert b.chunk_audio_end_s is not None
        assert abs(b.speech_end_s - b.chunk_audio_end_s) <= (0.5 / 30.0) + 1e-5
    # Scene-final 0.0s-hold beat uses math.ceil -> zero end-sample clipping (timeline_end_s >= dur_z)!
    assert manifest_z.beats[-1].timeline_end_s >= stats_z.duration_s - 1e-6
    assert manifest_z.beats[-1].timeline_end_s - stats_z.duration_s < (1.0 / 30.0) + 1e-5


def test_measure_split_rms_dbfs_silence_vs_active_tone() -> None:
    wav = make_synth_wav_bytes(
        4.0,
        amplitude=0.25,
        silence_windows=[(1.50, 2.00)],
    )
    # Inside dead silence [1.50, 2.00]: floored at -120 dBFS
    silent_db = tts_align.measure_split_rms_dbfs(wav, 1.75)
    assert silent_db <= -100.0

    # Inside active speech-like tone: well above -30 dBFS (~ -18 dBFS for amplitude=0.25)
    active_db = tts_align.measure_split_rms_dbfs(wav, 0.75)
    assert -28.0 <= active_db <= -10.0

    # Half-window right on the silence/speech transition reflects active speech leakage
    edge_db = tts_align.measure_split_rms_dbfs(wav, 2.01, half_window_s=0.025)
    assert edge_db > -35.0


def test_find_rms_valley_s_late_and_early_asr_drift_rescue() -> None:
    # 1. Late-drifted ASR boundary: 450ms silence at [2.55, 3.00], ASR places touching boundary
    #    +100ms inside the next word at 3.10s (active speech!).
    wav_late = make_synth_wav_bytes(6.0, amplitude=0.25, silence_windows=[(2.55, 3.00)])
    assert tts_align.measure_split_rms_dbfs(wav_late, 3.10) > -30.0

    split_late = tts_align.find_rms_valley_s(
        wav_late,
        3.10,
        3.10,
        min_bound_s=2.20,
        max_bound_s=3.45,
    )
    assert 2.60 <= split_late <= 2.95, f"Expected center near 2.775s, got {split_late:.4f}s"
    assert tts_align.measure_split_rms_dbfs(wav_late, split_late) < -45.0

    # 1b. Extreme >150ms drift where even [min_bound_s, max_bound_s] misses the silence ->
    #     second-stage [mid - 0.65, mid + 0.45] expansion rescues into [2.55, 3.00]!
    split_extreme = tts_align.find_rms_valley_s(
        wav_late,
        3.18,
        3.18,
        min_bound_s=3.05,
        max_bound_s=3.40,
    )
    assert 2.58 <= split_extreme <= 2.96, (
        f"Expected rescue into [2.55, 3.00], got {split_extreme:.4f}s"
    )
    assert tts_align.measure_split_rms_dbfs(wav_late, split_extreme) < -45.0

    # 2. Early-drifted ASR boundary: 450ms silence at [3.00, 3.45], ASR places touching boundary
    #    -100ms inside the previous word at 2.90s (active speech!).
    wav_early = make_synth_wav_bytes(6.0, amplitude=0.25, silence_windows=[(3.00, 3.45)])
    assert tts_align.measure_split_rms_dbfs(wav_early, 2.90) > -30.0

    split_early = tts_align.find_rms_valley_s(
        wav_early,
        2.90,
        2.90,
        min_bound_s=2.60,
        max_bound_s=3.70,
    )
    assert 3.05 <= split_early <= 3.40, f"Expected center near 3.225s, got {split_early:.4f}s"
    assert tts_align.measure_split_rms_dbfs(wav_early, split_early) < -45.0


def test_find_rms_valley_s_multiple_pauses_picks_nearest_genuine_valley() -> None:
    # Construct WAV with:
    # - Earlier intra-sentence breath pause [2.05, 2.35] (300ms, far from mid=3.12)
    # - Genuine inter-sentence pause [2.74, 3.04] (300ms, edge only 80ms before mid=3.12)
    # - Tiny 10ms plosive closure [3.115, 3.125] right at mid=3.12 (MUST NOT pick!)
    # - Short 50ms stop closure [3.20, 3.25] inside the next word (like /p/ in "Split" — MUST NOT pick!)
    wav = make_synth_wav_bytes(
        6.0,
        amplitude=0.25,
        silence_windows=[
            (2.05, 2.35),
            (2.74, 3.04),
            (3.115, 3.125),
            (3.20, 3.25),
        ],
    )
    split_s = tts_align.find_rms_valley_s(
        wav,
        3.12,
        3.12,
        min_bound_s=1.95,
        max_bound_s=3.50,
    )
    # Must land centered in the genuine inter-sentence pause [2.74, 3.04] (~2.89s),
    # ignoring the 10ms closure at 3.12s, the 50ms intra-word closure at 3.225s, and the earlier 2.20s pause!
    assert 2.80 <= split_s <= 2.98, f"Expected genuine valley ~2.89s, got {split_s:.4f}s"
    assert tts_align.measure_split_rms_dbfs(wav, split_s) < -45.0


def test_build_scene_audio_manifest_logs_hot_split_warning_when_no_silence(
    caplog: pytest.LogCaptureFixture,
) -> None:
    b1 = "Beat one speaks continuously right up to the end."
    b2 = "Beat two starts immediately with zero acoustic pause."
    sb = make_minimal_storyboard(spoken_b1=b1, caption_b1=b1, spoken_b2=b2, caption_b2=b2)
    vc = tts_align.VoiceConfig()
    chunks = tts_align.prepare_scene_chunks(sb.scenes[0], vc)
    ch = chunks[0]

    # Continuous active tone with ZERO silence windows -> internal split must log a hot-split warning
    dur_s = 6.0
    hot_wav = make_synth_wav_bytes(dur_s, amplitude=0.25, silence_windows=[])
    stats = tts_align.inspect_wav_acoustics(hot_wav)
    asr = [
        tts_align.AsrWord(
            text=ann["text"],
            start_s=tts_align._parse_offset_s(ann["start_offset"]),
            end_s=tts_align._parse_offset_s(ann["end_offset"]),
        )
        for ann in make_asr_words_for_text(ch.clean_words, dur_s)
    ]
    qa = tts_align.QaReport(passed=True, rms_dbfs=stats.rms_dbfs, wav_duration_s=dur_s)

    with caplog.at_level("WARNING", logger="chapter_to_lecture.tts_align"):
        tts_align.build_scene_audio_manifest(
            sb.scenes[0], chunks, {ch.tts_chunk_id: (hot_wav, stats, asr, qa, 1, False)}, {}
        )
    assert any("Hot multi-beat split" in rec.message for rec in caplog.records)


def test_batch_and_files_api_calls_use_transport_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Transient503Error(RuntimeError):
        status_code = 503

    wav_bytes = make_synth_wav_bytes(2.0)
    sb = make_minimal_storyboard(
        spoken_b1="Testing transient retries across batch and files endpoints.",
        caption_b1="Testing transient retries across batch and files endpoints.",
    )
    vc = tts_align.VoiceConfig()
    chunks = tts_align.prepare_scene_chunks(sb.scenes[0], vc)
    ch = chunks[0]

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
                                        "data": base64.b64encode(wav_bytes).decode("ascii"),
                                        "mimeType": "audio/wav",
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        }
    ).encode("utf-8")

    counts: dict[str, int] = {
        "upload": 0,
        "create": 0,
        "get": 0,
        "download": 0,
        "transcribe_upload": 0,
        "transcribe_create": 0,
    }
    sleeps: list[float] = []

    class FlakyFiles:
        def upload(self, *, file: str, config: dict[str, Any]) -> SimpleNamespace:
            if config.get("mime_type") == "audio/wav":
                counts["transcribe_upload"] += 1
                if counts["transcribe_upload"] == 1:
                    raise Transient503Error("upload wav 503")
                return SimpleNamespace(name="files/audio_1", uri="https://files/audio_1")
            counts["upload"] += 1
            if counts["upload"] == 1:
                raise Transient503Error("upload jsonl 503")
            return SimpleNamespace(name="files/batch_in_1")

        def download(self, *, file: str) -> bytes:
            counts["download"] += 1
            if counts["download"] == 1:
                raise Transient503Error("download 503")
            return result_jsonl

        def delete(self, *, name: str) -> None:
            pass

    class FlakyBatches:
        def create(self, **_kwargs: Any) -> SimpleNamespace:
            counts["create"] += 1
            if counts["create"] == 1:
                raise Transient503Error("batches.create 503")
            return SimpleNamespace(name="batches/job_1", state="JOB_STATE_RUNNING")

        def get(self, *, name: str) -> SimpleNamespace:
            counts["get"] += 1
            if counts["get"] == 1:
                raise Transient503Error("batches.get poll 503")
            return SimpleNamespace(
                name=name,
                state="JOB_STATE_SUCCEEDED",
                dest=SimpleNamespace(file_name="files/batch_out_1", inlined_responses=None),
            )

    class FlakyInteractions:
        def create(self, **_kwargs: Any) -> SimpleNamespace:
            counts["transcribe_create"] += 1
            return make_mock_transcribe_resp(make_asr_words_for_text(ch.clean_words, 2.0))

    fake_client = SimpleNamespace(
        files=FlakyFiles(),
        batches=FlakyBatches(),
        interactions=FlakyInteractions(),
    )

    # 1. Fresh submit -> upload, batches.create, poll batches.get, files.download all retry on 503
    ws = tmp_path / "ws_batch_retry"
    ws.mkdir()
    res = tts_align.run_batch_synthesis(
        fake_client,
        ws,
        chunks,
        vc,
        poll_interval_s=0.0,
        sleep_fn=sleeps.append,
    )
    assert ch.short_hash in res
    assert counts["upload"] == 2
    assert counts["create"] == 2
    assert counts["get"] == 2
    assert counts["download"] == 2

    # 2. Resume path (batches.get before poll loop) also retries on 503
    resume_get_calls = 0

    def _flaky_resume_get(*, name: str) -> SimpleNamespace:
        nonlocal resume_get_calls
        resume_get_calls += 1
        if resume_get_calls == 1:
            raise Transient503Error("resume batches.get 503")
        return SimpleNamespace(
            name=name,
            state="JOB_STATE_SUCCEEDED",
            dest=SimpleNamespace(file_name="files/batch_out_1", inlined_responses=None),
        )

    fake_client.batches.get = _flaky_resume_get
    res_resume = tts_align.run_batch_synthesis(
        fake_client,
        ws,
        chunks,
        vc,
        poll_interval_s=0.0,
        sleep_fn=sleeps.append,
    )
    assert ch.short_hash in res_resume
    assert resume_get_calls == 2

    # 3. transcribe_with_gemini files.upload (for large WAV > INLINE_AUDIO_MAX_BYTES) retries on 503
    monkeypatch.setattr(tts_align, "INLINE_AUDIO_MAX_BYTES", 10)
    words = tts_align.transcribe_with_gemini(
        fake_client,
        wav_bytes,
        language="en-US",
        custom_vocabulary=[],
        sleep_fn=sleeps.append,
    )
    assert counts["transcribe_upload"] == 2
    assert len(words) == len(ch.clean_words)
    assert len(sleeps) >= 5


def test_rpd_usage_flushed_on_qa_exhausted_and_failed_waves(tmp_path: Path) -> None:
    import asyncio

    # 1. QA-exhausted chunk attaches tts_calls_sent and flushes RPD ledger before raising
    ws_qa = tmp_path / "ws_rpd_qa"
    ws_qa.mkdir()
    spoken = " ".join(["word"] * 20) + "."
    sb_one = make_minimal_storyboard(spoken_b1=spoken, caption_b1=spoken)
    vc = tts_align.VoiceConfig()

    silent_wav = make_synth_wav_bytes(2.0, amplitude=0.0)

    class AlwaysSilentInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            if kwargs.get("model") == "gemini-transcribe-1":
                return make_mock_transcribe_resp(make_asr_words_for_text(["word"] * 20, 2.0))
            return make_mock_tts_resp(silent_wav)

    with pytest.raises(tts_align.AudioQaExhaustedError) as exc_qa:
        asyncio.run(
            tts_align.run_tts_pipeline(
                ws_qa,
                sb_one,
                list(sb_one.scenes),
                vc,
                mode="standard",
                max_qa_retries=2,
                client=SimpleNamespace(interactions=AlwaysSilentInteractions()),
                sleep_fn=lambda _s: None,
            )
        )
    assert exc_qa.value.tts_calls_sent == 2
    assert tts_align.load_rpd_usage(ws_qa)[1] == 2

    # 2. Failed wave (chunk 1 succeeds + chunk 2 sends 1 call then crashes) flushes ALL calls!
    ws_err = tmp_path / "ws_rpd_err"
    ws_err.mkdir()
    good_text = " ".join(f"alpha{i}" for i in range(30)) + "."
    bad_text = " ".join(f"beta{i}" for i in range(30)) + "."
    sb_two = make_minimal_storyboard(
        spoken_b1=good_text,
        caption_b1=good_text,
        spoken_b2=bad_text,
        caption_b2=bad_text,
        same_chunk=False,
    )
    good_wav = make_synth_wav_bytes(9.5, amplitude=0.25)
    bad_attempts = 0

    class MixedWaveInteractions:
        def create(self, **kwargs: Any) -> SimpleNamespace:
            nonlocal bad_attempts
            if kwargs.get("model") == "gemini-transcribe-1":
                # First chunk passes alignment; second chunk triggers QA fail on attempt 1
                if bad_attempts > 0:
                    return make_mock_transcribe_resp(make_asr_words_for_text(["wrong"] * 30, 9.5))
                return make_mock_transcribe_resp(
                    make_asr_words_for_text([f"alpha{i}" for i in range(30)], 9.5)
                )
            inp = kwargs["input"][0]["content"][0]["text"]
            if "beta0" in inp:
                bad_attempts += 1
                if bad_attempts == 1:
                    return make_mock_tts_resp(silent_wav)
                raise RuntimeError("unrecoverable downstream boom")
            return make_mock_tts_resp(good_wav)

    with pytest.raises(RuntimeError, match="unrecoverable downstream boom"):
        asyncio.run(
            tts_align.run_tts_pipeline(
                ws_err,
                sb_two,
                list(sb_two.scenes),
                vc,
                mode="standard",
                concurrency=1,
                max_qa_retries=2,
                client=SimpleNamespace(interactions=MixedWaveInteractions()),
                sleep_fn=lambda _s: None,
            )
        )
    # Chunk 1 sent 1 call + Chunk 2 sent 2 calls (1 silent + 1 boom) = 3 total flushed!
    assert tts_align.load_rpd_usage(ws_err)[1] == 3


def test_voice_config_normalizes_naive_timestamps_to_utc() -> None:
    vc_from_json = tts_align.VoiceConfig.model_validate_json(
        json.dumps(
            {
                "mode": "designed",
                "voice_id": "voice_abc123",
                "created_at": "2026-01-01T12:00:00",
                "last_used_at": "2026-01-02T12:00:00",
                "expire_time": "2027-01-01T12:00:00",
            }
        )
    )
    assert vc_from_json.created_at.tzinfo == UTC
    assert vc_from_json.last_used_at.tzinfo == UTC
    assert vc_from_json.expire_time is not None and vc_from_json.expire_time.tzinfo == UTC

    now = datetime.now(UTC)
    assert isinstance(vc_from_json.expire_time - now, timedelta)
    assert isinstance(now - vc_from_json.last_used_at, timedelta)

    # Direct naive datetime construction & assignment also normalize to UTC
    vc_direct = tts_align.VoiceConfig(
        created_at=datetime(2026, 2, 1, 8, 30, 0),
        last_used_at=datetime(2026, 2, 2, 8, 30, 0),
        expire_time=datetime(2027, 2, 1, 8, 30, 0),
    )
    assert vc_direct.created_at.tzinfo == UTC
    assert vc_direct.last_used_at.tzinfo == UTC
    assert vc_direct.expire_time is not None and vc_direct.expire_time.tzinfo == UTC


def test_select_scenes_deduplicates_preserving_order() -> None:
    base_sb = make_minimal_storyboard(
        spoken_b1="Scene narration one.",
        caption_b1="Scene narration one.",
    ).model_dump(mode="json")
    s1 = base_sb["scenes"][0]
    s2 = {
        **s1,
        "scene_id": "scene_02_second",
        "scene_index": 2,
        "audio_manifest_ref": "03_audio/scene_02_second_audio_manifest.json",
    }
    s3 = {
        **s1,
        "scene_id": "scene_03_third",
        "scene_index": 3,
        "audio_manifest_ref": "03_audio/scene_03_third_audio_manifest.json",
    }
    base_sb["scenes"] = [s1, s2, s3]
    sb = schemas.DirectorStoryboard.model_validate(base_sb)

    selected = tts_align._select_scenes(
        sb,
        "scene_03_third, scene_01_skewed_trap, scene_03_third, scene_02_second, scene_01_skewed_trap",
    )
    assert [s.scene_id for s in selected] == [
        "scene_03_third",
        "scene_01_skewed_trap",
        "scene_02_second",
    ]


def test_audition_text_dry_run_without_storyboard_makes_zero_api_calls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = tmp_path / "ws_dry_audition"
    ws.mkdir()

    class NoCallInteractions:
        def create(self, **_kwargs: Any) -> Any:
            raise AssertionError("Live TTS API must NOT be called during --dry-run")

    strict_client = SimpleNamespace(interactions=NoCallInteractions())
    rc = tts_align.main(
        [
            "--workspace",
            str(ws),
            "--audition-text",
            "Quick dry-run audition check.",
            "--dry-run",
        ],
        client=strict_client,
    )
    assert rc == tts_align.EXIT_OK
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["dry_run"] is True
    assert "audition" not in out
    assert not (ws / "03_audio" / "voice_audition.wav").exists()


def test_pt_timezone_fallback_when_zoneinfo_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timezone
    from zoneinfo import ZoneInfoNotFoundError

    def _missing_zone(_key: str) -> Any:
        raise ZoneInfoNotFoundError("America/Los_Angeles")

    monkeypatch.setattr(tts_align, "ZoneInfo", _missing_zone)
    tz = tts_align._resolve_pt_timezone()
    assert tz == timezone(timedelta(hours=-8))
