"""Stage 6b (Milestone 3D): Same-Voice Cross-Lingual MLA Dubbing & YouTube Descriptive Audio.

Provides two isolated, non-destructive multi-track audio generators under ``05_output/``
while keeping English stems (``03_audio/music_bed_48k.wav``, ``03_audio/sfx_bus_48k.wav``,
``03_audio/voice_master_48k.wav``) 100% untouched:

1. **Same-Voice Multi-Language Audio (MLA) Dubbing (``--lang <bcp47>``):**
   - Resolves the chapter/book's already-locked voice via ``tts_align.resolve_voice_config()``
     and **HARD-ASSERTS ``bootstrap_voice()`` is NEVER called** (zero new stored voices).
   - Computes per-beat isochronic windows (``window_s = speech_s + 0.60 * hold_s``; target
     ``<= 1.05x`` source speech) using Gate 2 Hook 7.6 calibrated locale speech rates.
   - Performs SHA-256 cached beat translation via ``gemini_qa.run_helium_structured_audit()``
     and TTS synthesis (default ``gemini-3.8-flash-tts`` per Gate 2 Hook 7.1, ``batch``/``flex``
     50% off, optional ``--tts-model gemini-3.8-flash-lite-tts``).
   - Enforces the pitch-safe time-stretch safety valve:
       * ``ratio <= 1.00``: direct placement (``atempo = 1.0``)
       * ``1.00 < ratio <= 1.12``: gentle FFmpeg ``atempo``
       * ``ratio > 1.12``: 1 automatic ``0.82x`` tightened char-budget translation retry +
         re-synthesis, hard-capped at ``atempo <= 1.12x`` (borrowing up to ``0.85 * hold_s``
         with explicit warning in ``dub_report_<lang>.json`` if an extreme outlier remains).
   - Places every dubbed beat sample-exact at English ``effective_timeline_start_s`` (48 kHz,
     exact ``timeline.total_samples``), mixes over untouched ``music_bed_48k.wav`` and
     ``sfx_bus_48k.wav`` via ``assemble.mix_pre_master()`` + ``assemble.run_two_pass_loudnorm()``,
     and emits ``05_output/dubs/<lang>/dub_<lang>.m4a``, CJK-safe ``captions_<lang>.{vtt,srt}``,
     ``youtube_metadata_<lang>.json``, and ``dub_report_<lang>.json``.

2. **YouTube Studio Descriptive Audio (``--descriptive-audio --ad-voice Charon|Iapetus``):**
   - Validates ``--ad-voice`` against distinct secondary prebuilt narrators (``Charon``/``Iapetus``
     from ``tts_align.CURATED_PREBUILT_VOICES``; zero Voice Design creation).
   - Scans natural silent gaps ``>= 1.4s`` across ``ReconciledTimeline`` enforcing a ``0.35s``
     pre/post safety margin around every narrator utterance (zero speech collision).
   - Scripts terse neutral visual descriptions capped strictly at
     ``floor((gap_s - 0.30) * 2.8)`` words (never echoing narration), ducks ``music_bed_48k.wav``
     by ``-10.0 dB`` under AD windows, mixes with primary narrator + untouched SFX bus +
     ``run_two_pass_loudnorm()``, and emits ``05_output/accessibility/audio_description_en.m4a``
     and ``05_output/accessibility/ad_script_en.json``.
"""

from __future__ import annotations

import argparse
import dataclasses
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import assemble
import gemini_qa
import schemas
import tts_align

logger = logging.getLogger("chapter_to_lecture.dub_lecture")

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_VALIDATION_ERROR = 2

# Gate 2 Hook 7.1 locked default + verified budget opt-in
DEFAULT_MLA_TTS_MODEL: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = (
    "gemini-3.8-flash-tts"
)
ALLOWED_MLA_TTS_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash-tts",
    "gemini-3.8-flash-lite-tts",
)

# Gate 2 Hook 7.6 calibrated locale speech-rate baseline (characters / second)
LOCALE_CHARS_PER_SEC: dict[str, float] = {
    "es": 16.5,
    "ja": 6.8,
    "pt": 15.5,
    "fr": 15.0,
    "de": 14.0,
    "it": 15.5,
    "zh": 6.5,
    "yue": 6.5,
    "ko": 9.0,
    "hi": 14.5,
    "ar": 13.5,
    "vi": 15.0,
    "tr": 14.5,
    "pl": 14.0,
    "en": 16.0,
}
DEFAULT_LOCALE_CHARS_PER_SEC = 14.5

# Isochronic timing & pitch-safe time-stretch constants
WINDOW_HOLD_FRACTION = 0.60
OVERFLOW_HOLD_BORROW_FRACTION = 0.85
SOURCE_SPEECH_TARGET_RATIO = 1.05
ATEMPO_MAX_SAFE = 1.12
RETRY_CHAR_BUDGET_FACTOR = 0.82

# Descriptive Audio (YouTube Studio AD) constants
ALLOWED_AD_VOICES: tuple[str, ...] = ("Charon", "Iapetus")
DEFAULT_AD_VOICE: Literal["Charon", "Iapetus"] = "Charon"
AD_MIN_GAP_S = 1.4
AD_SAFETY_MARGIN_S = 0.35
AD_WORDS_PER_SEC = 2.8
AD_GAP_HEADROOM_S = 0.30
AD_MUSIC_DUCK_DB = -10.0

YOUTUBE_AUTO_DUB_DELETION_REMINDER = (
    "Before uploading this custom MLA track in YouTube Studio -> Languages, delete any "
    "auto-generated YouTube Auto-Dub track for this language so viewers hear your locked "
    "same-voice dub mixed cleanly over original stems."
)


class VoiceLockError(ValueError):
    """Raised when no locked chapter/book voice exists or an invalid AD voice is requested."""


# ---------------------------------------------------------------------------
# Structured LLM Schemas & Planning Data Structures
# ---------------------------------------------------------------------------


# NOTE: Structured Gemini v1beta `response_schema` models MUST inherit from plain `BaseModel`
# (NOT `schemas.StrictModel` with `extra="forbid"`), because `v1beta` `generation_config.response_schema`
# rejects JSON Schema `additionalProperties` with HTTP 400 INVALID_ARGUMENT.
class TranslatedBeatResult(BaseModel):
    """Structured single-beat translation returned by ``gemini-helium``."""

    beat_id: str
    spoken_text: str = Field(..., min_length=1)
    caption_text: str = Field(..., min_length=1)


class TranslatedMetadataResult(BaseModel):
    """Structured localized YouTube metadata returned by ``gemini-helium``."""

    title: str = Field(..., min_length=5, max_length=100)
    description: str = Field(..., min_length=10)
    chapters: list[str] = Field(default_factory=list)
    pinned_comment: str = Field(..., min_length=5)


class DescriptiveAudioCueDraft(BaseModel):
    """Structured single AD cue returned by ``gemini-helium``."""

    gap_id: str
    description_text: str = Field(..., min_length=1)


class DescriptiveAudioBatchDraft(BaseModel):
    """Structured list of AD visual descriptions for all eligible natural pauses."""

    cues: list[DescriptiveAudioCueDraft] = Field(default_factory=list)


@dataclass(frozen=True)
class BeatDubPlan:
    scene_id: str
    beat_id: str
    style_cue: str
    source_spoken_text: str
    source_caption_text: str
    scene_local_start_s: float
    global_start_s: float
    global_start_frame: int
    global_delay_samples: int
    speech_s: float
    hold_s: float
    window_s: float
    max_borrow_window_s: float
    target_speech_s: float
    target_char_budget: int
    retry_char_budget: int
    max_available_slot_s: float


@dataclass(frozen=True)
class AtempoDecision:
    ratio: float
    action: Literal["direct", "atempo", "retry_needed"]
    atempo: float


@dataclass(frozen=True)
class DescriptiveAudioGap:
    gap_id: str
    scene_id: str
    adjacent_beat_id: str | None
    raw_gap_start_s: float
    raw_gap_end_s: float
    raw_gap_s: float
    ad_window_start_s: float
    ad_window_end_s: float
    usable_s: float
    max_words: int
    visual_context: str
    adjacent_narration: str


# ---------------------------------------------------------------------------
# Helpers: Voice Lock, Speech Rates, Audio & FFmpeg
# ---------------------------------------------------------------------------


def resolve_locale_chars_per_sec(lang: str) -> float:
    """Return Gate 2 calibrated speech rate (chars/s) for a BCP-47 language tag."""
    primary = lang.strip().replace("_", "-").split("-", 1)[0].lower()
    return LOCALE_CHARS_PER_SEC.get(primary, DEFAULT_LOCALE_CHARS_PER_SEC)


def _has_existing_locked_voice_file(workspace: Path) -> Path | None:
    """Return path to existing chapter or book ``voice_config.json`` if present, else ``None``."""
    ws = workspace.resolve()
    local_cfg = ws / "03_audio" / "voice_config.json"
    if local_cfg.is_file():
        return local_cfg

    candidates: list[Path] = []
    proj_path = ws / "project.json"
    if proj_path.is_file():
        try:
            proj = schemas.load_project_manifest(proj_path)
            bm_p = Path(proj.book_memory_path)
            if not bm_p.is_absolute():
                bm_p = (ws / bm_p).resolve()
            if bm_p.is_file():
                bm = schemas.load_book_memory(bm_p)
                if bm.voice_config_ref:
                    candidates.append((bm_p.parent / bm.voice_config_ref).resolve())
                candidates.append((bm_p.parent / "voice_config.json").resolve())
        except (OSError, ValueError, ValidationError):
            pass

    parent_cfg = (ws.parent / "voice_config.json").resolve()
    if parent_cfg not in candidates:
        candidates.append(parent_cfg)

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def resolve_locked_book_voice(
    workspace: Path,
    *,
    target_lang: str,
    tts_model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = DEFAULT_MLA_TTS_MODEL,
    require_existing_lock: bool = True,
) -> tts_align.VoiceConfig:
    """Resolve the book's locked voice via ``tts_align.resolve_voice_config()``.

    HARD INVARIANT: ``tts_align.bootstrap_voice()`` is NEVER called (respects Gemini's
    200-voice stored quota and guarantees zero new voice creation during dubbing).
    """
    if tts_model not in ALLOWED_MLA_TTS_MODELS:
        raise ValueError(
            f"Unsupported --tts-model {tts_model!r}; expected one of {ALLOWED_MLA_TTS_MODELS}."
        )

    existing_lock = _has_existing_locked_voice_file(workspace)
    if require_existing_lock and existing_lock is None:
        raise VoiceLockError(
            f"No locked voice_config.json found under {workspace / '03_audio'} or book root; "
            "run Stage 3 tts_align.py first. dub_lecture.py NEVER creates new voices."
        )

    # dry_run=True & auto_design_default=False guarantees resolve_voice_config() NEVER invokes bootstrap_voice()
    base_cfg = tts_align.resolve_voice_config(
        workspace,
        model_override=tts_model,
        dry_run=True,
        auto_design_default=False,
    )
    return base_cfg.model_copy(
        update={
            "model": tts_model,
            "language": target_lang,
            "omit_language_on_synth": False,
        }
    )


def validate_ad_voice(
    ad_voice: str,
    *,
    tts_model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = DEFAULT_MLA_TTS_MODEL,
) -> tts_align.VoiceConfig:
    """Validate distinct secondary prebuilt AD narrator (``Charon``/``Iapetus``) with zero Voice Design."""
    if ad_voice not in ALLOWED_AD_VOICES:
        raise VoiceLockError(
            f"Invalid --ad-voice {ad_voice!r}; descriptive audio requires a distinct secondary "
            f"prebuilt narrator in {ALLOWED_AD_VOICES} (never creates a new designed voice)."
        )
    if ad_voice not in tts_align.CURATED_PREBUILT_VOICES:
        raise VoiceLockError(
            f"AD voice {ad_voice!r} is not registered in tts_align.CURATED_PREBUILT_VOICES."
        )
    return tts_align.VoiceConfig(
        schema_version="2.0",
        mode="prebuilt",
        model=tts_model,
        voice_id=ad_voice,
        display_name=tts_align.CURATED_PREBUILT_VOICES[ad_voice],
        language="en-US",
        omit_language_on_synth=False,
        style_map_version=2,
        style_map={
            "exposition": "calm, neutral, clear, concise audio describer",
            "puzzle": "calm, neutral, clear, concise audio describer",
            "wonder": "calm, neutral, clear, concise audio describer",
            "recap": "calm, neutral, clear, concise audio describer",
        },
    )


def _wav_duration_from_bytes(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        nframes = wf.getnframes()
    return nframes / float(sr) if sr > 0 else 0.0


def _probe_audio_duration_s(media_path: Path) -> float:
    proc = assemble._run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            "-show_format",
            str(media_path),
        ]
    )
    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if a_stream and a_stream.get("duration") is not None:
        return float(a_stream["duration"])
    fmt = data.get("format") or {}
    return float(fmt.get("duration") or 0.0)


def _run_ffmpeg_atempo(in_wav: Path, out_wav: Path, tempo: float) -> float:
    """Apply pitch-safe FFmpeg ``atempo`` (clamped to ``[1.0, ATEMPO_MAX_SAFE]``)."""
    clamped = max(1.0, min(ATEMPO_MAX_SAFE, float(tempo)))
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    if clamped <= 1.0005:
        if in_wav.resolve() != out_wav.resolve():
            shutil.copy2(in_wav, out_wav)
        return 1.0

    tmp_wav = out_wav.with_name(f"{out_wav.stem}.atempo.{os.getpid()}.wav")
    try:
        assemble._run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(in_wav),
                "-af",
                f"atempo={clamped:.6f}",
                "-ar",
                str(tts_align.TARGET_SAMPLE_RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(tmp_wav),
            ]
        )
        os.replace(tmp_wav, out_wav)
    except BaseException:
        tmp_wav.unlink(missing_ok=True)
        raise
    return round(clamped, 6)


def _emit_lossless_loudnorm_wav(
    pre_master_path: Path,
    out_wav_path: Path,
    loudness_info: Mapping[str, Any],
    *,
    target_lufs: float = -14.0,
    target_tp: float = -1.0,
    target_lra: float = 11.0,
) -> Path:
    """Emit optional lossless 48 kHz 24-bit WAV matching two-pass ``loudnorm`` calibration."""
    out_wav_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = out_wav_path.with_name(f"{out_wav_path.stem}.tmp.{os.getpid()}.wav")
    pass1 = loudness_info.get("pass1")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(pre_master_path)]
    if (
        loudness_info.get("mode") == "two_pass_linear"
        and isinstance(pass1, Mapping)
        and all(
            k in pass1
            for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
        )
    ):
        pass2_filter = (
            f"loudnorm=I={target_lufs}:TP={target_tp}:LRA={target_lra}:"
            f"measured_I={pass1['input_i']}:"
            f"measured_TP={pass1['input_tp']}:"
            f"measured_LRA={pass1['input_lra']}:"
            f"measured_thresh={pass1['input_thresh']}:"
            f"offset={pass1['target_offset']}:"
            "linear=true"
        )
        cmd.extend(["-af", pass2_filter])
    cmd.extend(
        [
            "-ar",
            str(assemble.MASTER_SAMPLE_RATE),
            "-ac",
            str(assemble.MASTER_CHANNELS),
            "-c:a",
            "pcm_s24le",
            str(tmp_wav),
        ]
    )
    try:
        assemble._run_cmd(cmd)
        os.replace(tmp_wav, out_wav_path)
    except BaseException:
        tmp_wav.unlink(missing_ok=True)
        raise
    return out_wav_path


# ---------------------------------------------------------------------------
# Part 1: Isochronic MLA Dubbing Planning, Translation & Synthesis
# ---------------------------------------------------------------------------


def compute_atempo_decision(wav_dur_s: float, window_s: float) -> AtempoDecision:
    """Classify dubbed beat duration vs. per-beat window into direct / atempo / retry."""
    eff_win = max(0.05, float(window_s))
    ratio = float(wav_dur_s) / eff_win
    if ratio <= 1.0:
        return AtempoDecision(ratio=ratio, action="direct", atempo=1.0)
    if ratio <= ATEMPO_MAX_SAFE:
        return AtempoDecision(ratio=ratio, action="atempo", atempo=ratio)
    return AtempoDecision(ratio=ratio, action="retry_needed", atempo=ATEMPO_MAX_SAFE)


def build_beat_dub_plans(
    timeline: assemble.ReconciledTimeline,
    lang: str,
) -> list[BeatDubPlan]:
    """Compute per-beat isochronic timing windows & char budgets across ``ReconciledTimeline``."""
    cps = resolve_locale_chars_per_sec(lang)
    plans: list[BeatDubPlan] = []

    for rs in timeline.scenes:
        beats = rs.beats
        for idx, beat in enumerate(beats):
            clean_spoken = schemas.strip_anchor_tags(beat.spoken_text).strip()
            clean_caption = beat.caption_text.strip() or clean_spoken
            if not clean_spoken:
                continue

            speech_s = max(0.05, beat.effective_speech_end_s - beat.effective_speech_start_s)
            hold_s = max(0.0, beat.visual_hold_s)
            window_s = speech_s + WINDOW_HOLD_FRACTION * hold_s
            max_borrow_window_s = speech_s + OVERFLOW_HOLD_BORROW_FRACTION * hold_s

            # Respect next beat start / scene end so beats never collide
            scene_dur_s = rs.scene_frames / float(rs.fps)
            next_start_s = (
                beats[idx + 1].effective_timeline_start_s if idx + 1 < len(beats) else scene_dur_s
            )
            max_available_slot_s = max(0.05, next_start_s - beat.effective_timeline_start_s)
            eff_window_s = min(window_s, max_available_slot_s)
            eff_max_borrow_s = min(max_borrow_window_s, max_available_slot_s)

            target_speech_s = min(eff_window_s, speech_s * SOURCE_SPEECH_TARGET_RATIO)
            target_char_budget = max(4, math.floor(target_speech_s * cps))
            retry_char_budget = max(4, math.floor(target_char_budget * RETRY_CHAR_BUDGET_FACTOR))

            g_start_s = rs.global_start_s + beat.effective_timeline_start_s
            g_start_frame = max(0, round(g_start_s * timeline.fps))
            g_delay_samples = g_start_frame * timeline.samples_per_frame

            plans.append(
                BeatDubPlan(
                    scene_id=rs.scene.scene_id,
                    beat_id=beat.beat_id,
                    style_cue=beat.style_cue,
                    source_spoken_text=clean_spoken,
                    source_caption_text=clean_caption,
                    scene_local_start_s=beat.effective_timeline_start_s,
                    global_start_s=g_start_s,
                    global_start_frame=g_start_frame,
                    global_delay_samples=g_delay_samples,
                    speech_s=speech_s,
                    hold_s=hold_s,
                    window_s=eff_window_s,
                    max_borrow_window_s=eff_max_borrow_s,
                    target_speech_s=target_speech_s,
                    target_char_budget=target_char_budget,
                    retry_char_budget=retry_char_budget,
                    max_available_slot_s=max_available_slot_s,
                )
            )

    return plans


def compute_translation_cache_key(
    plan: BeatDubPlan,
    *,
    lang: str,
    char_budget: int,
    attempt: int,
    glossary: Mapping[str, str],
    custom_vocabulary: Sequence[str],
) -> str:
    """Deterministic SHA-256 cache key for beat-level isochronic translation."""
    payload = {
        "schema": "ctl_dub_translate_v1",
        "model": gemini_qa.GEMINI_CRITIC_MODEL,
        "beat_id": plan.beat_id,
        "lang": lang,
        "source_spoken_text": plan.source_spoken_text,
        "source_caption_text": plan.source_caption_text,
        "char_budget": int(char_budget),
        "attempt": int(attempt),
        "glossary": {k: glossary[k] for k in sorted(glossary)},
        "custom_vocabulary": sorted(set(custom_vocabulary)),
    }
    return schemas.canonical_sha256(payload)


def _translate_beat_with_helium(
    client: Any,
    plan: BeatDubPlan,
    *,
    lang: str,
    char_budget: int,
    attempt: int,
    glossary: Mapping[str, str],
    custom_vocabulary: Sequence[str],
) -> tuple[TranslatedBeatResult, gemini_qa.CallTelemetry]:
    glossary_lines = "\n".join(f"- {k}: {v}" for k, v in sorted(glossary.items())[:40])
    vocab_hint = ", ".join(sorted(set(custom_vocabulary))[:40])
    tighter_note = (
        "CRITICAL RETRY: Your previous translation exceeded the isochronic time slot. "
        "Condense idioms aggressively while keeping the exact math/technical meaning intact.\n"
        if attempt > 1
        else ""
    )
    prompt = (
        f"Translate this single technical lecture beat into natural, idiomatic {lang} for "
        "voice-over dubbing by a warm peer STEM educator.\n"
        f"{tighter_note}"
        f"STRICT ISOCHRONIC BUDGET: spoken_text MUST be <= {char_budget} characters "
        f"(targeting ~{plan.target_speech_s:.2f}s spoken runtime; max window {plan.window_s:.2f}s).\n"
        "RULES:\n"
        "- Preserve technical math symbols and proper domain terms accurately.\n"
        "- Standalone timeless tone: NEVER say 'Chapter N', 'in this book', or 'click subscribe'.\n"
        "- caption_text should match spoken_text cleanly with proper punctuation and symbols.\n"
        f"Domain glossary:\n{glossary_lines or '(none)'}\n"
        f"Key domain vocabulary: {vocab_hint or '(none)'}\n\n"
        f"beat_id: {plan.beat_id}\n"
        f"source_spoken_text: {plan.source_spoken_text}\n"
        f"source_caption_text: {plan.source_caption_text}\n"
    )
    return gemini_qa.run_helium_structured_audit(
        client,
        [prompt],
        TranslatedBeatResult,
        thinking_level="low",
        temperature=0.1,
    )


def translate_beat_cached(
    plan: BeatDubPlan,
    *,
    lang: str,
    char_budget: int,
    attempt: int,
    cache_dir: Path,
    glossary: Mapping[str, str],
    custom_vocabulary: Sequence[str],
    client: Any | None = None,
    translate_fn: Callable[
        [BeatDubPlan, int, int, Mapping[str, str]], TranslatedBeatResult | Mapping[str, Any]
    ]
    | None = None,
    ledger: gemini_qa.UsageLedger | None = None,
) -> tuple[TranslatedBeatResult, bool]:
    """Translate a single beat with SHA-256 disk caching (returns ``(result, cache_hit)``)."""
    full_hash = compute_translation_cache_key(
        plan,
        lang=lang,
        char_budget=char_budget,
        attempt=attempt,
        glossary=glossary,
        custom_vocabulary=custom_vocabulary,
    )
    short = schemas.short_hash(full_hash)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{plan.beat_id}_a{attempt}_{short}.json"
    if cache_path.is_file():
        try:
            loaded = TranslatedBeatResult.model_validate_json(
                cache_path.read_text(encoding="utf-8")
            )
            return loaded, True
        except (OSError, ValueError, ValidationError):
            pass

    if translate_fn is not None:
        raw = translate_fn(plan, char_budget, attempt, glossary)
        result = (
            raw
            if isinstance(raw, TranslatedBeatResult)
            else TranslatedBeatResult.model_validate(raw)
        )
    else:
        api_client = client or gemini_qa.make_v1beta_client()
        result, tel = _translate_beat_with_helium(
            api_client,
            plan,
            lang=lang,
            char_budget=char_budget,
            attempt=attempt,
            glossary=glossary,
            custom_vocabulary=custom_vocabulary,
        )
        if ledger is not None:
            ledger.record(tel)

    schemas.save_json_atomic(cache_path, result)
    return result, False


def _synthesize_single_dub_beat(
    plan: BeatDubPlan,
    translated: TranslatedBeatResult,
    *,
    voice_cfg: tts_align.VoiceConfig,
    tts_mode: Literal["batch", "flex", "standard"],
    attempt: int,
    client: Any | None = None,
    synth_fn: Callable[[str, tts_align.VoiceConfig, str, str, int], Any] | None = None,
) -> tuple[bytes, float]:
    """Synthesize one beat WAV using locked ``voice_cfg`` and return ``(wav_bytes, duration_s)``."""
    resolved_style = voice_cfg.resolve_style(plan.style_cue)
    if synth_fn is not None:
        res = synth_fn(translated.spoken_text, voice_cfg, plan.style_cue, plan.beat_id, attempt)
        if isinstance(res, tuple):
            wav_bytes = res[0]
            stats_or_dur = res[1]
            if hasattr(stats_or_dur, "duration_s"):
                return wav_bytes, float(stats_or_dur.duration_s)
            return wav_bytes, float(stats_or_dur)
        wav_bytes = bytes(res)
        try:
            stats = tts_align.inspect_wav_acoustics(wav_bytes)
            return wav_bytes, float(stats.duration_s)
        except ValueError:
            return wav_bytes, _wav_duration_from_bytes(wav_bytes)

    api_client = client or tts_align.make_gemini_client()
    unary_mode: Literal["standard", "flex"] = "flex" if tts_mode == "flex" else "standard"
    wav_bytes, stats = tts_align.synthesize_tts_unary(
        api_client,
        voice_cfg=voice_cfg,
        tts_text_clean=translated.spoken_text,
        resolved_style=resolved_style,
        mode=unary_mode,
        flex_fallback_standard=(unary_mode == "flex"),
    )
    return wav_bytes, float(stats.duration_s)


def _place_dub_beats_into_voice_master(
    timeline: assemble.ReconciledTimeline,
    placed_beats_by_scene: Mapping[str, list[tuple[Path, int, float]]],
    out_voice_master: Path,
    *,
    work_dir: Path,
    use_soxr: bool,
    target_total_samples: int | None = None,
) -> Path:
    """Place dubbed beat WAVs sample-exact into 48 kHz stereo ``voice_master_48k_<lang>.wav``."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out_voice_master.parent.mkdir(parents=True, exist_ok=True)
    final_samples = (
        int(target_total_samples)
        if target_total_samples is not None and int(target_total_samples) >= timeline.total_samples
        else timeline.total_samples
    )
    resample_expr = (
        f"aresample={assemble.MASTER_SAMPLE_RATE}:resampler=soxr"
        if use_soxr
        else f"aresample={assemble.MASTER_SAMPLE_RATE}"
    )

    scene_wavs: list[Path] = []
    for rs in timeline.scenes:
        sid = rs.scene.scene_id
        scene_samples = rs.scene_frames * timeline.samples_per_frame
        scene_wav = work_dir / f"{sid}_dub_voice_48k.wav"
        entries = placed_beats_by_scene.get(sid, [])

        if not entries:
            assemble._run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"anullsrc=r={assemble.MASTER_SAMPLE_RATE}:cl=stereo",
                    "-af",
                    f"atrim=end_sample={scene_samples}",
                    "-c:a",
                    "pcm_s24le",
                    "-ar",
                    str(assemble.MASTER_SAMPLE_RATE),
                    "-ac",
                    str(assemble.MASTER_CHANNELS),
                    str(scene_wav),
                ]
            )
            scene_wavs.append(scene_wav)
            continue

        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        parts: list[str] = []
        for idx, (wav_p, local_delay_samples, max_dur_s) in enumerate(entries):
            cmd.extend(["-i", str(wav_p)])
            wav_dur = assemble._wav_duration_s(wav_p)
            trim_dur = max(0.03, min(wav_dur, max_dur_s))
            fade_d = min(0.015, trim_dur / 3.0)
            fade_out_st = max(0.0, trim_dur - fade_d)
            parts.append(
                f"[{idx}:a]atrim=start=0:end={trim_dur:.6f},"
                f"asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d={fade_d:.4f}:curve=qsin,"
                f"afade=t=out:st={fade_out_st:.6f}:d={fade_d:.4f}:curve=qsin,"
                f"{resample_expr},"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"adelay={local_delay_samples}S:all=1[db{idx}]"
            )
        if len(entries) == 1:
            parts.append(f"[db0]apad,atrim=end_sample={scene_samples}[scene_voice]")
        else:
            inputs = "".join(f"[db{idx}]" for idx in range(len(entries)))
            weights = " ".join("1" for _ in entries)
            parts.append(
                f"{inputs}amix=inputs={len(entries)}:duration=longest:"
                f"weights='{weights}':normalize=0,"
                f"apad,atrim=end_sample={scene_samples}[scene_voice]"
            )
        cmd.extend(
            [
                "-filter_complex",
                ";".join(parts),
                "-map",
                "[scene_voice]",
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(scene_wav),
            ]
        )
        assemble._run_cmd(cmd)
        scene_wavs.append(scene_wav)

    concat_list = work_dir / "dub_voice_concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{assemble._escape_concat_path(p)}'" for p in scene_wavs) + "\n",
        encoding="utf-8",
    )
    tmp_master = out_voice_master.with_name(f"{out_voice_master.stem}.tmp.{os.getpid()}.wav")
    try:
        assemble._run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-af",
                f"apad,atrim=end_sample={final_samples}",
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(tmp_master),
            ]
        )
        os.replace(tmp_master, out_voice_master)
    except BaseException:
        tmp_master.unlink(missing_ok=True)
        raise
    return out_voice_master


def _resolve_master_endscreen_coda_samples(
    workspace: Path,
    timeline: assemble.ReconciledTimeline,
    quality: Literal["final", "draft"],
) -> int:
    """Detect opt-in ``--youtube-endscreen`` coda samples from ``assembly_report.json``.

    Ensures MLA dub tracks and Descriptive Audio tracks match the exact English master MP4
    duration when ``assemble.py --youtube-endscreen`` appended a silent-narration musical coda.
    Returns ``0`` when no end-screen coda was assembled for ``quality``.
    """
    report_path = workspace / "05_output" / "assembly_report.json"
    if not report_path.is_file():
        return 0
    try:
        rep = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return 0
    if not isinstance(rep, dict):
        return 0
    rep_quality = str(rep.get("quality") or "").strip()
    if rep_quality and rep_quality != quality:
        return 0
    es = rep.get("youtube_endscreen")
    if not isinstance(es, dict) or not es.get("enabled"):
        return 0
    coda_frames = int(es.get("frames") or 0)
    if coda_frames <= 0:
        rep_total_frames = int(rep.get("total_frames") or 0)
        if rep_total_frames > timeline.total_frames:
            coda_frames = rep_total_frames - timeline.total_frames
    if coda_frames <= 0:
        return 0
    return coda_frames * timeline.samples_per_frame


def _estimate_tts_usd(
    audio_seconds: float,
    *,
    tts_model: str,
    tts_mode: str,
) -> float:
    """Estimate 2027 Gemini TTS USD cost (~25 audio tokens/s at model output rate)."""
    rate_per_s = 0.00030 if "lite" in tts_model else 0.00045
    tier_mult = 0.5 if tts_mode in ("batch", "flex") else 1.0
    return round(max(0.0, float(audio_seconds)) * rate_per_s * tier_mult, 6)


def _estimate_transcribe_usd(audio_seconds: float) -> float:
    """Estimate 2027 ``gemini-transcribe-1`` USD cost ($0.000047/s)."""
    return round(max(0.0, float(audio_seconds)) * 0.000047, 6)


def _build_localized_timeline_for_captions(
    timeline: assemble.ReconciledTimeline,
    translated_by_beat: Mapping[str, TranslatedBeatResult],
    aligned_caption_words_by_beat: Mapping[str, list[schemas.CaptionWordTiming]],
) -> assemble.ReconciledTimeline:
    """Create a localized shallow copy of ``ReconciledTimeline`` for CJK-safe caption export."""
    new_scenes: list[assemble.ReconciledScene] = []
    for rs in timeline.scenes:
        new_beats: list[assemble.ReconciledBeat] = []
        for beat in rs.beats:
            tr = translated_by_beat.get(beat.beat_id)
            if tr is None:
                new_beats.append(beat)
                continue
            cap_words = aligned_caption_words_by_beat.get(beat.beat_id, [])
            new_beats.append(
                dataclasses.replace(
                    beat,
                    spoken_text=tr.spoken_text,
                    caption_text=tr.caption_text,
                    caption_words=cap_words,
                )
            )
        new_scenes.append(dataclasses.replace(rs, beats=new_beats))
    return dataclasses.replace(timeline, scenes=new_scenes)


def _build_localized_youtube_metadata(
    storyboard: schemas.DirectorStoryboard,
    timeline: assemble.ReconciledTimeline,
    *,
    lang: str,
    tier: Literal["A", "B"],
    client: Any | None = None,
    translate_meta_fn: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
    ledger: gemini_qa.UsageLedger | None = None,
) -> dict[str, Any]:
    chapters = assemble.build_chapters(timeline)
    validated_chapters, _ = assemble.validate_youtube_chapters(chapters, timeline.total_duration_s)
    include_hours = timeline.total_duration_s >= 3600.0
    chapter_entries = [
        {
            "timestamp": assemble.format_youtube_timestamp(
                ch.start_ms, include_hours=include_hours
            ),
            "start_ms": ch.start_ms,
            "title_en": ch.title,
        }
        for ch in validated_chapters
    ]
    core_title = assemble._sanitize_standalone_text(storyboard.title) or "Visual Concept Explainer"
    base_meta: dict[str, Any] = {
        "schema_version": "1.0",
        "lang": lang,
        "tier": tier,
        "title": core_title,
        "description": (
            f"Visual lecture exploring {core_title} from first principles.\n\n"
            + "\n".join(f"{c['timestamp']} {c['title_en']}" for c in chapter_entries)
        ),
        "chapters": [f"{c['timestamp']} {c['title_en']}" for c in chapter_entries],
        "pinned_comment": (
            f"Which visual step clicked most for you in this breakdown of {core_title}?"
        ),
        "youtube_auto_dub_deletion_reminder": YOUTUBE_AUTO_DUB_DELETION_REMINDER,
        "studio_upload_notes": [
            YOUTUBE_AUTO_DUB_DELETION_REMINDER,
            f"Upload 05_output/dubs/{lang}/dub_{lang}.m4a under YouTube Studio -> Languages -> {lang} -> Audio.",
            f"Upload 05_output/dubs/{lang}/captions_{lang}.vtt under YouTube Studio -> Languages -> {lang} -> Subtitles.",
        ],
    }

    if translate_meta_fn is not None:
        translated = translate_meta_fn(base_meta, lang)
        merged = dict(base_meta)
        merged.update(translated)
        merged["youtube_auto_dub_deletion_reminder"] = YOUTUBE_AUTO_DUB_DELETION_REMINDER
        return merged

    if client is not None:
        try:
            prompt = (
                f"Translate this YouTube video metadata into natural {lang}. "
                "Preserve every timestamp prefix (e.g. '00:00') verbatim in chapters[]. "
                "Zero 'Chapter N' leaks.\n\n"
                + json.dumps(
                    {
                        "title": base_meta["title"],
                        "description": base_meta["description"],
                        "chapters": base_meta["chapters"],
                        "pinned_comment": base_meta["pinned_comment"],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            res, tel = gemini_qa.run_helium_structured_audit(
                client,
                [prompt],
                TranslatedMetadataResult,
                thinking_level="low",
                temperature=0.1,
            )
            if ledger is not None:
                ledger.record(tel)
            base_meta["title"] = res.title
            base_meta["description"] = res.description
            if res.chapters:
                base_meta["chapters"] = res.chapters
            base_meta["pinned_comment"] = res.pinned_comment
        except Exception as exc:  # noqa: BLE001
            logger.warning("Metadata translation skipped (%s); kept source metadata.", exc)

    return base_meta


def _write_tier_b_strings_bundle(
    storyboard: schemas.DirectorStoryboard,
    translated_by_beat: Mapping[str, TranslatedBeatResult],
    out_path: Path,
    *,
    lang: str,
) -> Path:
    """Emit ``strings_<lang>.json`` for optional Tier-B localized ``WebScene`` re-rendering."""
    scenes_map: dict[str, Any] = {}
    for scene in storyboard.scenes:
        scenes_map[scene.scene_id] = {
            "title": assemble._sanitize_standalone_text(scene.title),
            "chapter_marker_label": scene.chapter_marker_label or scene.title,
            "scene_engine": scene.scene_engine,
            "beats": {
                b.beat_id: {
                    "caption_text": translated_by_beat[b.beat_id].caption_text
                    if b.beat_id in translated_by_beat
                    else b.audio_track.caption_text,
                }
                for b in scene.beats
            },
        }
    payload = {
        "schema_version": "1.0",
        "lang": lang,
        "tier": "B",
        "title": assemble._sanitize_standalone_text(storyboard.title),
        "scenes": scenes_map,
    }
    return schemas.save_json_atomic(out_path, payload)


def dub_lecture_language(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    *,
    lang: str,
    quality: Literal["final", "draft"] = "final",
    tier: Literal["A", "B"] = "A",
    tts_mode: Literal["batch", "flex", "standard"] = "batch",
    tts_model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = DEFAULT_MLA_TTS_MODEL,
    emit_wav: bool = False,
    target_lufs: float = -14.0,
    target_tp: float = -1.0,
    target_lra: float = 11.0,
    skip_transcribe: bool = False,
    skip_thumbnails: bool = False,
    dry_run: bool = False,
    client: Any | None = None,
    translate_fn: Callable[
        [BeatDubPlan, int, int, Mapping[str, str]], TranslatedBeatResult | Mapping[str, Any]
    ]
    | None = None,
    synth_fn: Callable[[str, tts_align.VoiceConfig, str, str, int], Any] | None = None,
    transcribe_fn: Callable[[bytes, str, list[str]], list[tts_align.AsrWord]] | None = None,
    translate_meta_fn: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute Same-Voice Isochronic Cross-Lingual MLA dubbing for a single target language."""
    t0 = time.monotonic()
    timeline = assemble.build_reconciled_timeline(workspace, storyboard, quality=quality)
    coda_samples = _resolve_master_endscreen_coda_samples(workspace, timeline, quality)
    target_master_samples = timeline.total_samples + coda_samples
    en_dur_s = target_master_samples / float(assemble.MASTER_SAMPLE_RATE)
    voice_cfg = resolve_locked_book_voice(
        workspace,
        target_lang=lang,
        tts_model=tts_model,
        require_existing_lock=not dry_run,
    )
    plans = build_beat_dub_plans(timeline, lang)

    dub_dir = workspace / "05_output" / "dubs" / lang
    cache_trans_dir = dub_dir / ".cache" / "translations"
    cache_audio_dir = dub_dir / ".cache" / "beats"
    work_dir = dub_dir / ".tmp"

    if dry_run:
        return {
            "schema_version": "1.0",
            "dry_run": True,
            "lang": lang,
            "tier": tier,
            "tts_model": voice_cfg.model,
            "tts_mode": tts_mode,
            "voice_id": voice_cfg.voice_id,
            "voice_mode": voice_cfg.mode,
            "bootstrap_voice_called": False,
            "locale_chars_per_sec": resolve_locale_chars_per_sec(lang),
            "target_samples": target_master_samples,
            "english_duration_s": round(en_dur_s, 6),
            "endscreen_coda_s": round(coda_samples / float(assemble.MASTER_SAMPLE_RATE), 6),
            "beats_planned": len(plans),
            "per_beat_plan": [
                {
                    "scene_id": p.scene_id,
                    "beat_id": p.beat_id,
                    "speech_s": round(p.speech_s, 4),
                    "hold_s": round(p.hold_s, 4),
                    "window_s": round(p.window_s, 4),
                    "target_char_budget": p.target_char_budget,
                    "retry_char_budget": p.retry_char_budget,
                    "global_delay_samples": p.global_delay_samples,
                }
                for p in plans
            ],
        }

    dub_dir.mkdir(parents=True, exist_ok=True)
    cache_audio_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    # Lazily initialize live Gemini client for CLI runs (when no offline mock functions were injected)
    live_client = client
    if live_client is None and translate_fn is None and synth_fn is None:
        live_client = gemini_qa.make_v1beta_client()

    ledger = gemini_qa.UsageLedger()
    glossary = dict(storyboard.pronunciation_glossary)
    custom_vocab = tts_align.build_custom_vocabulary(storyboard, workspace)
    warnings: list[str] = []
    tts_audio_seconds_billed = 0.0
    tts_retry_audio_seconds_billed = 0.0
    transcribe_audio_seconds_billed = 0.0
    tts_audio_cache_hits = 0

    def _beat_audio_cache_path(
        plan: BeatDubPlan, tr_obj: TranslatedBeatResult, attempt_no: int
    ) -> Path:
        resolved_style = voice_cfg.resolve_style(plan.style_cue)
        full_h = schemas.compute_tts_chunk_hash(
            model=voice_cfg.model,
            voice_id=voice_cfg.voice_id,
            language=voice_cfg.language,
            style=resolved_style,
            tts_text_clean=tr_obj.spoken_text,
        )
        return cache_audio_dir / f"{plan.beat_id}_a{attempt_no}_{schemas.short_hash(full_h)}.wav"

    # Step 1: Attempt-1 SHA-256 cached isochronic translations
    translated_attempt1: dict[str, TranslatedBeatResult] = {}
    translation_cache_hits = 0
    for plan in plans:
        tr, hit = translate_beat_cached(
            plan,
            lang=lang,
            char_budget=plan.target_char_budget,
            attempt=1,
            cache_dir=cache_trans_dir,
            glossary=glossary,
            custom_vocabulary=custom_vocab,
            client=live_client,
            translate_fn=translate_fn,
            ledger=ledger,
        )
        translated_attempt1[plan.beat_id] = tr
        if hit:
            translation_cache_hits += 1

    # Step 2: Same-Voice TTS synthesis (Batch when requested & no custom synth_fn, else unary)
    batch_results_by_beat: dict[str, tuple[bytes, float]] = {}
    if tts_mode == "batch" and synth_fn is None:
        api_client = live_client or tts_align.make_gemini_client()
        prepared_chunks: list[tts_align.PreparedChunk] = []
        hash_to_beat_id: dict[str, str] = {}
        for plan in plans:
            tr = translated_attempt1[plan.beat_id]
            cached_wav = _beat_audio_cache_path(plan, tr, 1)
            if cached_wav.is_file() and cached_wav.stat().st_size > 44:
                wav_b = cached_wav.read_bytes()
                batch_results_by_beat[plan.beat_id] = (wav_b, _wav_duration_from_bytes(wav_b))
                tts_audio_cache_hits += 1
                continue
            resolved_style = voice_cfg.resolve_style(plan.style_cue)
            full_h = schemas.compute_tts_chunk_hash(
                model=voice_cfg.model,
                voice_id=voice_cfg.voice_id,
                language=voice_cfg.language,
                style=resolved_style,
                tts_text_clean=tr.spoken_text,
            )
            sh = schemas.short_hash(full_h)
            hash_to_beat_id[sh] = plan.beat_id
            prepared_chunks.append(
                tts_align.PreparedChunk(
                    scene_id=plan.scene_id,
                    tts_chunk_id=f"dub_{lang}_{plan.beat_id}",
                    style_cue=plan.style_cue,
                    resolved_style=resolved_style,
                    beats=[],
                    tts_text_clean=tr.spoken_text,
                    clean_words=tr.spoken_text.split(),
                    anchors=[],
                    inline_tags=[],
                    chunk_hash=full_h,
                    short_hash=sh,
                )
            )
        if prepared_chunks:
            batch_work = dub_dir / ".batch_work"
            raw_batch = tts_align.run_batch_synthesis(
                api_client,
                batch_work,
                prepared_chunks,
                voice_cfg,
            )
            for sh, (wav_b, stats) in raw_batch.items():
                bid = hash_to_beat_id.get(sh)
                if bid is not None:
                    dur_val = float(stats.duration_s)
                    batch_results_by_beat[bid] = (wav_b, dur_val)
                    tts_audio_seconds_billed += dur_val
                    plan_match = next((p for p in plans if p.beat_id == bid), None)
                    if plan_match is not None:
                        _beat_audio_cache_path(plan_match, translated_attempt1[bid], 1).write_bytes(
                            wav_b
                        )

    # Step 3: Per-beat time-stretch safety valve (direct / atempo<=1.12 / 1x 0.82x retry + cap)
    final_translated: dict[str, TranslatedBeatResult] = {}
    placed_beats_by_scene: dict[str, list[tuple[Path, int, float]]] = {}
    aligned_caption_words: dict[str, list[schemas.CaptionWordTiming]] = {}
    per_beat_report: list[dict[str, Any]] = []

    beats_direct = 0
    beats_atempo = 0
    beats_retried = 0
    beats_capped = 0
    max_atempo_applied = 1.0

    for plan in plans:
        tr = translated_attempt1[plan.beat_id]
        if plan.beat_id in batch_results_by_beat:
            wav_bytes, raw_dur_s = batch_results_by_beat[plan.beat_id]
        else:
            cached_a1 = _beat_audio_cache_path(plan, tr, 1) if synth_fn is None else None
            if cached_a1 is not None and cached_a1.is_file() and cached_a1.stat().st_size > 44:
                wav_bytes = cached_a1.read_bytes()
                raw_dur_s = _wav_duration_from_bytes(wav_bytes)
                tts_audio_cache_hits += 1
            else:
                wav_bytes, raw_dur_s = _synthesize_single_dub_beat(
                    plan,
                    tr,
                    voice_cfg=voice_cfg,
                    tts_mode=tts_mode,
                    attempt=1,
                    client=live_client,
                    synth_fn=synth_fn,
                )
                if synth_fn is None:
                    tts_audio_seconds_billed += raw_dur_s
                    if cached_a1 is not None:
                        cached_a1.write_bytes(wav_bytes)

        decision = compute_atempo_decision(raw_dur_s, plan.window_s)
        retry_triggered = False
        borrowed_hold = False
        atempo_capped = False
        applied_atempo = 1.0
        final_wav_bytes = wav_bytes
        final_raw_dur_s = raw_dur_s
        final_action: str = decision.action

        if decision.action == "direct":
            beats_direct += 1
        elif decision.action == "atempo":
            beats_atempo += 1
            applied_atempo = decision.atempo
        else:
            # ratio > 1.12 -> trigger EXACTLY 1 automatic 0.82x tighter translation retry
            retry_triggered = True
            beats_retried += 1
            tr_retry, _hit = translate_beat_cached(
                plan,
                lang=lang,
                char_budget=plan.retry_char_budget,
                attempt=2,
                cache_dir=cache_trans_dir,
                glossary=glossary,
                custom_vocabulary=custom_vocab,
                client=live_client,
                translate_fn=translate_fn,
                ledger=ledger,
            )
            tr = tr_retry
            cached_a2 = _beat_audio_cache_path(plan, tr, 2) if synth_fn is None else None
            if cached_a2 is not None and cached_a2.is_file() and cached_a2.stat().st_size > 44:
                retry_wav_bytes = cached_a2.read_bytes()
                retry_dur_s = _wav_duration_from_bytes(retry_wav_bytes)
                tts_audio_cache_hits += 1
            else:
                retry_wav_bytes, retry_dur_s = _synthesize_single_dub_beat(
                    plan,
                    tr,
                    voice_cfg=voice_cfg,
                    tts_mode="flex" if tts_mode == "flex" else "standard",
                    attempt=2,
                    client=live_client,
                    synth_fn=synth_fn,
                )
                if synth_fn is None:
                    tts_retry_audio_seconds_billed += retry_dur_s
                    if cached_a2 is not None:
                        cached_a2.write_bytes(retry_wav_bytes)
            final_wav_bytes = retry_wav_bytes
            final_raw_dur_s = retry_dur_s
            decision2 = compute_atempo_decision(retry_dur_s, plan.window_s)
            if decision2.action == "direct":
                final_action = "retry_direct"
                applied_atempo = 1.0
                beats_direct += 1
            elif decision2.action == "atempo":
                final_action = "retry_atempo"
                applied_atempo = decision2.atempo
                beats_atempo += 1
            else:
                # Extreme outlier after retry: hard-cap atempo <= 1.12x and borrow up to 0.85 * hold_s
                borrowed_hold = True
                atempo_capped = True
                beats_capped += 1
                beats_atempo += 1
                final_action = "retry_capped_borrow_hold"
                borrow_ratio = retry_dur_s / max(0.05, plan.max_borrow_window_s)
                applied_atempo = min(ATEMPO_MAX_SAFE, max(1.0, borrow_ratio))
                warn_msg = (
                    f"[{lang}] Beat {plan.beat_id} remained >{ATEMPO_MAX_SAFE:.2f}x after 0.82x "
                    f"retry ({retry_dur_s:.2f}s vs window {plan.window_s:.2f}s); hard-capped at "
                    f"atempo={applied_atempo:.4f}x borrowing up to 0.85x visual_hold_s "
                    f"({plan.max_borrow_window_s:.2f}s)."
                )
                logger.warning(warn_msg)
                warnings.append(warn_msg)

        # Persist raw beat WAV and apply FFmpeg atempo if > 1.0
        raw_wav_path = cache_audio_dir / f"{plan.beat_id}_raw.wav"
        raw_wav_path.write_bytes(final_wav_bytes)
        final_wav_path = cache_audio_dir / f"{plan.beat_id}_final.wav"
        if applied_atempo > 1.0005:
            applied_atempo = _run_ffmpeg_atempo(raw_wav_path, final_wav_path, applied_atempo)
        else:
            applied_atempo = 1.0
            shutil.copy2(raw_wav_path, final_wav_path)

        max_atempo_applied = max(max_atempo_applied, applied_atempo)
        placed_dur_s = assemble._wav_duration_s(final_wav_path)
        local_delay_samples = max(0, round(plan.scene_local_start_s * timeline.fps)) * (
            timeline.samples_per_frame
        )
        max_slot_s = (
            plan.max_available_slot_s
            if not borrowed_hold
            else min(plan.max_available_slot_s, plan.max_borrow_window_s)
        )
        placed_beats_by_scene.setdefault(plan.scene_id, []).append(
            (final_wav_path, local_delay_samples, max(0.05, max_slot_s))
        )

        # Optional per-beat word alignment for CJK-safe captions
        asr_words: list[tts_align.AsrWord] = []
        if not skip_transcribe and (transcribe_fn is not None or live_client is not None):
            try:
                final_bytes = final_wav_path.read_bytes()
                if transcribe_fn is not None:
                    asr_words = transcribe_fn(final_bytes, lang, custom_vocab)
                elif live_client is not None:
                    asr_words = tts_align.transcribe_with_gemini(
                        live_client,
                        final_bytes,
                        language=lang,
                        custom_vocabulary=custom_vocab,
                    )
                    transcribe_audio_seconds_billed += placed_dur_s
            except Exception as exc:  # noqa: BLE001
                logger.warning("Transcribe skipped for %s (%s): %s", plan.beat_id, lang, exc)

        beat_word_timings = [
            schemas.WordTiming(
                word=aw.text,
                start_s=round(plan.scene_local_start_s + aw.start_s, 6),
                end_s=round(plan.scene_local_start_s + aw.end_s, 6),
            )
            for aw in asr_words
        ]
        aligned_caption_words[plan.beat_id] = tts_align.align_caption_words_to_beat(
            tr.caption_text,
            beat_word_timings,
            plan.scene_local_start_s,
            plan.scene_local_start_s + min(placed_dur_s, max_slot_s),
            glossary,
            locale=lang,
        )
        final_translated[plan.beat_id] = tr

        per_beat_report.append(
            {
                "scene_id": plan.scene_id,
                "beat_id": plan.beat_id,
                "window_s": round(plan.window_s, 4),
                "max_borrow_window_s": round(plan.max_borrow_window_s, 4),
                "attempt1_duration_s": round(raw_dur_s, 4),
                "final_raw_duration_s": round(final_raw_dur_s, 4),
                "placed_duration_s": round(placed_dur_s, 4),
                "initial_ratio": round(decision.ratio, 4),
                "retry_triggered": retry_triggered,
                "borrowed_hold": borrowed_hold,
                "atempo_capped": atempo_capped,
                "atempo_applied": round(applied_atempo, 4),
                "action": final_action,
                "global_delay_samples": plan.global_delay_samples,
            }
        )

    # Step 4: Place sample-exact into 48 kHz voice_master_48k_<lang>.wav (exact target_master_samples)
    use_soxr = assemble.detect_soxr_support()
    dub_voice_master = dub_dir / f"voice_master_48k_{lang}.wav"
    _place_dub_beats_into_voice_master(
        timeline,
        placed_beats_by_scene,
        dub_voice_master,
        work_dir=work_dir,
        use_soxr=use_soxr,
        target_total_samples=target_master_samples,
    )

    # Step 5: Mix over UNTOUCHED 03_audio/music_bed_48k.wav + 03_audio/sfx_bus_48k.wav + loudnorm
    music_bed_cand = workspace / "03_audio" / "music_bed_48k.wav"
    music_bed_path = music_bed_cand if music_bed_cand.is_file() else None
    effective_music_bed_path = music_bed_path
    if coda_samples > 0 and music_bed_path is not None:
        ext_music_path = work_dir / f"music_bed_endscreen_{lang}_48k.wav"
        effective_music_bed_path, _music_coda_meta = assemble.build_endscreen_music_bed(
            workspace,
            music_bed_path,
            lecture_samples=timeline.total_samples,
            coda_samples=coda_samples,
            out_wav_path=ext_music_path,
        )
    sfx_bus_cand = workspace / "03_audio" / "sfx_bus_48k.wav"
    sfx_bus_path = sfx_bus_cand if sfx_bus_cand.is_file() else None

    dub_pre_master = work_dir / f"pre_master_48k_{lang}.wav"
    assemble.mix_pre_master(
        workspace,
        timeline,
        dub_voice_master,
        music_bed_path=effective_music_bed_path,
        enable_ponder_chime=(sfx_bus_path is None),
        sfx_bus_path=sfx_bus_path,
        output_path=dub_pre_master,
        total_samples_override=target_master_samples if coda_samples > 0 else None,
    )

    dub_m4a_path = dub_dir / f"dub_{lang}.m4a"
    loudness_info = assemble.run_two_pass_loudnorm(
        dub_pre_master,
        dub_m4a_path,
        target_lufs=target_lufs,
        target_tp=target_tp,
        target_lra=target_lra,
    )

    dub_wav_path: Path | None = None
    if emit_wav:
        dub_wav_path = _emit_lossless_loudnorm_wav(
            dub_pre_master,
            dub_dir / f"dub_{lang}.wav",
            loudness_info,
            target_lufs=target_lufs,
            target_tp=target_tp,
            target_lra=target_lra,
        )

    dub_dur_s = _probe_audio_duration_s(dub_m4a_path)
    dur_delta_s = abs(dub_dur_s - en_dur_s)

    # Step 6: CJK-safe captions, localized YouTube metadata, optional Tier-B strings & thumbnails
    dub_timeline = _build_localized_timeline_for_captions(
        timeline, final_translated, aligned_caption_words
    )
    cues = assemble.build_caption_cues(dub_timeline, locale=lang)
    srt_path = dub_dir / f"captions_{lang}.srt"
    vtt_path = dub_dir / f"captions_{lang}.vtt"
    assemble.write_captions(cues, srt_path, vtt_path)

    meta_dict = _build_localized_youtube_metadata(
        storyboard,
        timeline,
        lang=lang,
        tier=tier,
        client=live_client,
        translate_meta_fn=translate_meta_fn,
        ledger=ledger,
    )
    meta_path = dub_dir / f"youtube_metadata_{lang}.json"
    schemas.save_json_atomic(meta_path, meta_dict)

    tier_b_strings_path: Path | None = None
    if tier == "B":
        tier_b_strings_path = _write_tier_b_strings_bundle(
            storyboard,
            final_translated,
            dub_dir / f"strings_{lang}.json",
            lang=lang,
        )

    thumbnails_triggered = False
    if not skip_thumbnails:
        thumb_script = _SCRIPT_DIR / "thumbnails.py"
        thumb_plan = workspace / "05_output" / "thumbnails" / "thumbnail_plan.json"
        if thumb_script.is_file() and thumb_plan.is_file():
            # Preserve existing VLM QA packaging_qa_report.json & other locales non-destructively
            try:
                import thumbnails as thumbnails_mod

                thumbnails_triggered = thumbnails_mod.ensure_localized_thumbnails_non_destructive(
                    workspace, lang
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Non-destructive thumbnail localization check failed: %s", exc)
                thumbnails_triggered = False

            if not thumbnails_triggered:
                try:
                    proc = subprocess.run(
                        [
                            sys.executable,
                            str(thumb_script),
                            "--workspace",
                            str(workspace),
                            "--locales",
                            lang,
                            "--skip-vlm-qa",
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    thumbnails_triggered = proc.returncode == 0
                except OSError:
                    thumbnails_triggered = False

    def _rel(p: Path) -> str:
        return p.resolve().relative_to(workspace.resolve()).as_posix()

    ledger_summary = ledger.summary()
    est_tts_usd = round(
        _estimate_tts_usd(tts_audio_seconds_billed, tts_model=voice_cfg.model, tts_mode=tts_mode)
        + _estimate_tts_usd(
            tts_retry_audio_seconds_billed,
            tts_model=voice_cfg.model,
            tts_mode="flex" if tts_mode == "flex" else "standard",
        ),
        6,
    )
    est_transcribe_usd = _estimate_transcribe_usd(transcribe_audio_seconds_billed)
    est_llm_usd = float(ledger_summary.get("total_cost_usd") or 0.0)
    est_total_usd = round(est_llm_usd + est_tts_usd + est_transcribe_usd, 6)

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "mode": "mla_dub",
        "lang": lang,
        "tier": tier,
        "tts_model": voice_cfg.model,
        "tts_mode": tts_mode,
        "voice_id": voice_cfg.voice_id,
        "voice_mode": voice_cfg.mode,
        "bootstrap_voice_called": False,
        "locale_chars_per_sec": resolve_locale_chars_per_sec(lang),
        "target_samples": target_master_samples,
        "english_duration_s": round(en_dur_s, 6),
        "endscreen_coda_s": round(coda_samples / float(assemble.MASTER_SAMPLE_RATE), 6),
        "dub_duration_s": round(dub_dur_s, 6),
        "duration_delta_s": round(dur_delta_s, 6),
        "music_stem_reused": music_bed_path is not None,
        "sfx_stem_reused": sfx_bus_path is not None,
        "beats_total": len(plans),
        "beats_direct_placement": beats_direct,
        "beats_atempo_stretched": beats_atempo,
        "beats_retried_tighter": beats_retried,
        "beats_atempo_capped": beats_capped,
        "max_atempo_applied": round(max_atempo_applied, 4),
        "translation_cache_hits": translation_cache_hits,
        "tts_audio_cache_hits": tts_audio_cache_hits,
        "tts_audio_seconds_billed": round(
            tts_audio_seconds_billed + tts_retry_audio_seconds_billed, 3
        ),
        "transcribe_audio_seconds_billed": round(transcribe_audio_seconds_billed, 3),
        "estimated_tts_usd": est_tts_usd,
        "estimated_transcribe_usd": est_transcribe_usd,
        "estimated_total_usd": est_total_usd,
        "captions_count": len(cues),
        "localized_thumbnails_triggered": thumbnails_triggered,
        "loudness": loudness_info,
        "artifacts": {
            "dub_m4a": _rel(dub_m4a_path),
            "dub_wav": _rel(dub_wav_path) if dub_wav_path is not None else None,
            "voice_master_wav": _rel(dub_voice_master),
            "captions_srt": _rel(srt_path),
            "captions_vtt": _rel(vtt_path),
            "youtube_metadata": _rel(meta_path),
            "tier_b_strings": _rel(tier_b_strings_path)
            if tier_b_strings_path is not None
            else None,
        },
        "per_beat": per_beat_report,
        "warnings": warnings,
        "telemetry": ledger_summary,
        "elapsed_wall_s": round(time.monotonic() - t0, 3),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    report_path = dub_dir / f"dub_report_{lang}.json"
    schemas.save_json_atomic(report_path, report)
    return report


# ---------------------------------------------------------------------------
# Part 2: YouTube Studio Descriptive Audio (`--descriptive-audio`)
# ---------------------------------------------------------------------------


def compute_ad_max_words(gap_s: float) -> int:
    """Hard word cap for an Audio Description cue: ``floor((gap_s - 0.30) * 2.8)``."""
    return max(0, math.floor((float(gap_s) - AD_GAP_HEADROOM_S) * AD_WORDS_PER_SEC))


def scan_descriptive_audio_gaps(
    timeline: assemble.ReconciledTimeline,
    storyboard: schemas.DirectorStoryboard,
    *,
    min_gap_s: float = AD_MIN_GAP_S,
    safety_margin_s: float = AD_SAFETY_MARGIN_S,
) -> list[DescriptiveAudioGap]:
    """Scan natural silent gaps ``>= 1.4s`` across ``ReconciledTimeline`` enforcing ``0.35s`` margins."""
    sb_beat_map: dict[str, tuple[schemas.StoryboardScene, schemas.StoryboardBeat]] = {}
    for sb_scene in storyboard.scenes:
        for sb_beat in sb_scene.beats:
            sb_beat_map[sb_beat.beat_id] = (sb_scene, sb_beat)

    # Collect all narrator speech intervals across the timeline
    speech_intervals: list[tuple[float, float, str, str, str]] = []
    for rs in timeline.scenes:
        for beat in rs.beats:
            clean_spoken = schemas.strip_anchor_tags(beat.spoken_text).strip()
            if not clean_spoken:
                continue
            sp_s = max(0.0, rs.global_start_s + beat.effective_speech_start_s)
            sp_e = min(timeline.total_duration_s, rs.global_start_s + beat.effective_speech_end_s)
            if sp_e > sp_s:
                speech_intervals.append((sp_s, sp_e, rs.scene.scene_id, beat.beat_id, clean_spoken))

    speech_intervals.sort(key=lambda item: (item[0], item[1]))

    # Merge overlapping speech intervals while keeping metadata of surrounding beats
    merged: list[list[Any]] = []
    for sp_s, sp_e, sid, bid, txt in speech_intervals:
        if merged and sp_s <= merged[-1][1] + 1e-4:
            if sp_e > merged[-1][1]:
                merged[-1][1] = sp_e
                merged[-1][2] = sid
                merged[-1][3] = bid
                merged[-1][4] = txt
        else:
            merged.append([sp_s, sp_e, sid, bid, txt])

    def _describe_visual_context(beat_id: str | None, fallback_scene_id: str) -> str:
        if beat_id and beat_id in sb_beat_map:
            sb_scene, sb_beat = sb_beat_map[beat_id]
            vt = sb_beat.visual_track
            parts: list[str] = []
            if vt.layout_zones.main_stage:
                parts.append(vt.layout_zones.main_stage)
            if sb_beat.pedagogical_intent:
                parts.append(sb_beat.pedagogical_intent)
            if vt.display_latex:
                parts.append("equations: " + ", ".join(eq.latex for eq in vt.display_latex[:2]))
            if vt.asset_refs:
                parts.append("assets: " + ", ".join(vt.asset_refs[:3]))
            if vt.visual_events:
                parts.append(
                    "events: "
                    + "; ".join(
                        f"{ev.action} {ev.target_asset or ''}".strip()
                        for ev in vt.visual_events[:3]
                    )
                )
            if parts:
                return " | ".join(parts)
            return sb_scene.title
        for sb_scene in storyboard.scenes:
            if sb_scene.scene_id == fallback_scene_id:
                return sb_scene.title
        return storyboard.title

    raw_gaps: list[tuple[float, float, bool, bool, str, str | None, str]] = []
    total_dur = timeline.total_duration_s
    first_sid = timeline.scenes[0].scene.scene_id if timeline.scenes else "scene_01"

    if not merged:
        if total_dur >= min_gap_s:
            raw_gaps.append((0.0, total_dur, False, False, first_sid, None, ""))
    else:
        # Leading gap before first narrator utterance
        if merged[0][0] >= min_gap_s:
            raw_gaps.append(
                (0.0, merged[0][0], False, True, merged[0][2], merged[0][3], merged[0][4])
            )
        # Inter-utterance gaps
        for idx in range(len(merged) - 1):
            g_start = float(merged[idx][1])
            g_end = float(merged[idx + 1][0])
            if (g_end - g_start) >= min_gap_s:
                raw_gaps.append(
                    (
                        g_start,
                        g_end,
                        True,
                        True,
                        merged[idx][2],
                        merged[idx][3],
                        merged[idx][4],
                    )
                )
        # Trailing gap after final narrator utterance
        if (total_dur - merged[-1][1]) >= min_gap_s:
            raw_gaps.append(
                (
                    float(merged[-1][1]),
                    total_dur,
                    True,
                    False,
                    merged[-1][2],
                    merged[-1][3],
                    merged[-1][4],
                )
            )

    eligible: list[DescriptiveAudioGap] = []
    for idx, (g_start, g_end, has_prev_sp, has_next_sp, sid, bid, adj_narr) in enumerate(
        raw_gaps, start=1
    ):
        raw_gap_s = g_end - g_start
        ad_start = g_start + (safety_margin_s if has_prev_sp else 0.0)
        ad_end = g_end - (safety_margin_s if has_next_sp else 0.0)
        usable_s = ad_end - ad_start
        max_words = compute_ad_max_words(usable_s)
        if usable_s <= 0.35 or max_words < 1:
            continue
        eligible.append(
            DescriptiveAudioGap(
                gap_id=f"ad_gap_{idx:02d}",
                scene_id=sid,
                adjacent_beat_id=bid,
                raw_gap_start_s=round(g_start, 6),
                raw_gap_end_s=round(g_end, 6),
                raw_gap_s=round(raw_gap_s, 6),
                ad_window_start_s=round(ad_start, 6),
                ad_window_end_s=round(ad_end, 6),
                usable_s=round(usable_s, 6),
                max_words=max_words,
                visual_context=_describe_visual_context(bid, sid),
                adjacent_narration=adj_narr,
            )
        )

    return eligible


def _truncate_to_word_budget(text: str, max_words: int) -> str:
    words = [w for w in re.sub(r"\s+", " ", text).strip().split(" ") if w]
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words]).rstrip(",;:") + "."


def _build_offline_ad_fallback_description(gap: DescriptiveAudioGap) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9\s%-]", " ", gap.visual_context)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = "Diagram updates on dark obsidian canvas"
    return _truncate_to_word_budget(cleaned, gap.max_words)


def script_descriptive_audio_cues(
    gaps: Sequence[DescriptiveAudioGap],
    *,
    client: Any | None = None,
    script_ad_fn: Callable[[Sequence[DescriptiveAudioGap]], Mapping[str, str]] | None = None,
    offline_fallback: bool = False,
    ledger: gemini_qa.UsageLedger | None = None,
) -> dict[str, str]:
    """Generate terse neutral visual AD descriptions strictly capped at ``gap.max_words``."""
    if not gaps:
        return {}

    raw_map: dict[str, str] = {}
    if script_ad_fn is not None:
        raw_map = {str(k): str(v) for k, v in script_ad_fn(gaps).items()}
    elif offline_fallback:
        raw_map = {g.gap_id: _build_offline_ad_fallback_description(g) for g in gaps}
    else:
        api_client = client or gemini_qa.make_v1beta_client()
        gap_payload = [
            {
                "gap_id": g.gap_id,
                "max_words": g.max_words,
                "usable_s": g.usable_s,
                "visual_context": g.visual_context,
                "adjacent_narration_do_not_echo": g.adjacent_narration[:160],
            }
            for g in gaps
        ]
        prompt = (
            "Write terse, neutral YouTube Descriptive Audio (AD) visual descriptions for a blind "
            "listener during each natural silent gap below.\n"
            "STRICT RULES:\n"
            "- Each description_text MUST contain <= max_words words.\n"
            "- Describe ONLY objective visual state/layout/motion; NEVER echo adjacent_narration.\n"
            "- Use crisp present tense (e.g., 'Split duplex reveals two emerald passes, one coral fail.').\n\n"
            + json.dumps(gap_payload, ensure_ascii=False, indent=2)
        )
        batch_res, tel = gemini_qa.run_helium_structured_audit(
            api_client,
            [prompt],
            DescriptiveAudioBatchDraft,
            thinking_level="low",
            temperature=0.1,
        )
        if ledger is not None:
            ledger.record(tel)
        for item in batch_res.cues:
            raw_map[item.gap_id] = item.description_text

    # Hard-enforce word cap strictly on every returned AD description
    enforced: dict[str, str] = {}
    for g in gaps:
        raw_text = raw_map.get(g.gap_id, "").strip()
        if not raw_text:
            continue
        capped = _truncate_to_word_budget(raw_text, g.max_words)
        if capped:
            enforced[g.gap_id] = capped
    return enforced


def duck_music_bed_for_ad_windows(
    music_bed_path: Path,
    ad_windows_samples: Sequence[tuple[int, int]],
    out_wav_path: Path,
    *,
    total_samples: int,
    duck_db: float = AD_MUSIC_DUCK_DB,
    ramp_ms: float = 100.0,
) -> Path:
    """Duck ``music_bed_48k.wav`` by ``-10.0 dB`` under AD windows (leaving source untouched)."""
    import numpy as np

    arr, sr = assemble._read_wav_stereo_float32(music_bed_path)
    if sr != assemble.MASTER_SAMPLE_RATE:
        tmp_48k = out_wav_path.with_name(f"{out_wav_path.stem}.sr48.{os.getpid()}.wav")
        try:
            assemble._run_cmd(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(music_bed_path),
                    "-ar",
                    str(assemble.MASTER_SAMPLE_RATE),
                    "-ac",
                    str(assemble.MASTER_CHANNELS),
                    "-c:a",
                    "pcm_s16le",
                    str(tmp_48k),
                ]
            )
            arr, _ = assemble._read_wav_stereo_float32(tmp_48k)
        finally:
            tmp_48k.unlink(missing_ok=True)

    if len(arr) < total_samples:
        pad = np.zeros((total_samples - len(arr), 2), dtype=np.float32)
        arr = np.vstack([arr, pad])
    else:
        arr = arr[:total_samples].copy()

    gain = np.ones(total_samples, dtype=np.float32)
    duck_linear = float(10.0 ** (float(duck_db) / 20.0))
    ramp_n = max(1, round(assemble.MASTER_SAMPLE_RATE * ramp_ms / 1000.0))

    for s0, s1 in ad_windows_samples:
        a = max(0, min(total_samples, int(s0)))
        b = max(a, min(total_samples, int(s1)))
        if b <= a:
            continue
        # Main ducked window
        gain[a:b] = np.minimum(gain[a:b], duck_linear)
        # Smooth pre-attack ramp before AD start
        atk_s = max(0, a - ramp_n)
        if a > atk_s:
            u = np.linspace(0.0, 1.0, a - atk_s, dtype=np.float32)
            ramp_down = 1.0 - (1.0 - duck_linear) * 0.5 * (1.0 - np.cos(math.pi * u))
            gain[atk_s:a] = np.minimum(gain[atk_s:a], ramp_down)
        # Smooth post-release ramp after AD end
        rel_e = min(total_samples, b + ramp_n)
        if rel_e > b:
            u = np.linspace(0.0, 1.0, rel_e - b, dtype=np.float32)
            ramp_up = duck_linear + (1.0 - duck_linear) * 0.5 * (1.0 - np.cos(math.pi * u))
            gain[b:rel_e] = np.minimum(gain[b:rel_e], ramp_up)

    ducked = arr * gain[:, None]
    assemble._write_wav_stereo_pcm16(out_wav_path, ducked, assemble.MASTER_SAMPLE_RATE)
    return out_wav_path


def generate_descriptive_audio(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    *,
    quality: Literal["final", "draft"] = "final",
    ad_voice: Literal["Charon", "Iapetus"] = DEFAULT_AD_VOICE,
    tts_model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = DEFAULT_MLA_TTS_MODEL,
    target_lufs: float = -14.0,
    target_tp: float = -1.0,
    target_lra: float = 11.0,
    dry_run: bool = False,
    client: Any | None = None,
    script_ad_fn: Callable[[Sequence[DescriptiveAudioGap]], Mapping[str, str]] | None = None,
    ad_synth_fn: Callable[[str, tts_align.VoiceConfig, str], Any] | None = None,
) -> dict[str, Any]:
    """Generate YouTube Studio Descriptive Audio track (``05_output/accessibility/audio_description_en.m4a``)."""
    t0 = time.monotonic()
    ad_voice_cfg = validate_ad_voice(ad_voice, tts_model=tts_model)
    timeline = assemble.build_reconciled_timeline(workspace, storyboard, quality=quality)
    coda_samples = _resolve_master_endscreen_coda_samples(workspace, timeline, quality)
    target_master_samples = timeline.total_samples + coda_samples
    en_dur_s = target_master_samples / float(assemble.MASTER_SAMPLE_RATE)
    gaps = scan_descriptive_audio_gaps(timeline, storyboard)

    acc_dir = workspace / "05_output" / "accessibility"
    work_dir = acc_dir / ".tmp"
    cache_dir = acc_dir / ".cache"
    ledger = gemini_qa.UsageLedger()

    cues_text = script_descriptive_audio_cues(
        gaps,
        client=client,
        script_ad_fn=script_ad_fn,
        offline_fallback=dry_run,
        ledger=ledger,
    )

    if dry_run:
        return {
            "schema_version": "1.0",
            "mode": "descriptive_audio",
            "dry_run": True,
            "ad_voice": ad_voice_cfg.voice_id,
            "ad_voice_display_name": ad_voice_cfg.display_name,
            "bootstrap_voice_called": False,
            "min_gap_s": AD_MIN_GAP_S,
            "safety_margin_s": AD_SAFETY_MARGIN_S,
            "music_duck_db": AD_MUSIC_DUCK_DB,
            "target_samples": target_master_samples,
            "english_duration_s": round(en_dur_s, 6),
            "endscreen_coda_s": round(coda_samples / float(assemble.MASTER_SAMPLE_RATE), 6),
            "eligible_gaps": len(gaps),
            "cues": [
                {
                    "gap_id": g.gap_id,
                    "scene_id": g.scene_id,
                    "ad_window_start_s": g.ad_window_start_s,
                    "ad_window_end_s": g.ad_window_end_s,
                    "usable_s": g.usable_s,
                    "max_words": g.max_words,
                    "text": cues_text.get(g.gap_id, ""),
                }
                for g in gaps
                if g.gap_id in cues_text
            ],
        }

    acc_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    # Synthesize each AD cue and place strictly within [ad_window_start_s, ad_window_end_s]
    ad_placements: list[tuple[Path, int, float]] = []
    ad_windows_samples: list[tuple[int, int]] = []
    script_cues_out: list[dict[str, Any]] = []
    ad_tts_audio_seconds_billed = 0.0
    ad_tts_cache_hits = 0

    for g in gaps:
        desc_text = cues_text.get(g.gap_id, "").strip()
        if not desc_text:
            continue
        if ad_synth_fn is not None:
            res = ad_synth_fn(desc_text, ad_voice_cfg, g.gap_id)
            if isinstance(res, tuple):
                wav_bytes = res[0]
                dur_s = float(res[1].duration_s if hasattr(res[1], "duration_s") else res[1])
            else:
                wav_bytes = bytes(res)
                try:
                    dur_s = float(tts_align.inspect_wav_acoustics(wav_bytes).duration_s)
                except ValueError:
                    dur_s = _wav_duration_from_bytes(wav_bytes)
        else:
            cue_hash = schemas.compute_tts_chunk_hash(
                model=ad_voice_cfg.model,
                voice_id=ad_voice_cfg.voice_id,
                language=ad_voice_cfg.language,
                style=ad_voice_cfg.resolve_style("exposition"),
                tts_text_clean=desc_text,
            )
            cached_cue = cache_dir / f"{g.gap_id}_{schemas.short_hash(cue_hash)}.wav"
            if cached_cue.is_file() and cached_cue.stat().st_size > 44:
                wav_bytes = cached_cue.read_bytes()
                dur_s = _wav_duration_from_bytes(wav_bytes)
                ad_tts_cache_hits += 1
            else:
                api_client = client or tts_align.make_gemini_client()
                wav_bytes, stats = tts_align.synthesize_tts_unary(
                    api_client,
                    voice_cfg=ad_voice_cfg,
                    tts_text_clean=desc_text,
                    resolved_style=ad_voice_cfg.resolve_style("exposition"),
                    mode="standard",
                )
                dur_s = float(stats.duration_s)
                ad_tts_audio_seconds_billed += dur_s
                cached_cue.write_bytes(wav_bytes)

        raw_cue_wav = work_dir / f"{g.gap_id}_raw.wav"
        raw_cue_wav.write_bytes(wav_bytes)
        final_cue_wav = work_dir / f"{g.gap_id}_fit.wav"

        # Fit strictly inside usable_s so AD NEVER touches the 0.35s narrator margin
        if dur_s > g.usable_s and g.usable_s > 0.05:
            needed_tempo = min(ATEMPO_MAX_SAFE, dur_s / g.usable_s)
            _run_ffmpeg_atempo(raw_cue_wav, final_cue_wav, needed_tempo)
        else:
            shutil.copy2(raw_cue_wav, final_cue_wav)

        placed_dur = min(assemble._wav_duration_s(final_cue_wav), g.usable_s)
        start_sample = round(g.ad_window_start_s * assemble.MASTER_SAMPLE_RATE)
        end_sample = min(
            timeline.total_samples,
            round((g.ad_window_start_s + placed_dur) * assemble.MASTER_SAMPLE_RATE),
        )
        ad_placements.append((final_cue_wav, start_sample, placed_dur))
        ad_windows_samples.append((start_sample, end_sample))
        script_cues_out.append(
            {
                "gap_id": g.gap_id,
                "scene_id": g.scene_id,
                "adjacent_beat_id": g.adjacent_beat_id,
                "raw_gap_start_s": g.raw_gap_start_s,
                "raw_gap_end_s": g.raw_gap_end_s,
                "raw_gap_s": g.raw_gap_s,
                "ad_start_s": g.ad_window_start_s,
                "ad_end_s": round(g.ad_window_start_s + placed_dur, 6),
                "ad_window_end_s": g.ad_window_end_s,
                "usable_s": g.usable_s,
                "max_words": g.max_words,
                "word_count": len(desc_text.split()),
                "text": desc_text,
            }
        )

    # Render AD-only 48 kHz stereo stem (padded silently across any end-screen coda)
    use_soxr = assemble.detect_soxr_support()
    resample_expr = (
        f"aresample={assemble.MASTER_SAMPLE_RATE}:resampler=soxr"
        if use_soxr
        else f"aresample={assemble.MASTER_SAMPLE_RATE}"
    )
    ad_voice_wav = work_dir / "ad_voice_48k.wav"
    if not ad_placements:
        assemble._run_cmd(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r={assemble.MASTER_SAMPLE_RATE}:cl=stereo",
                "-af",
                f"atrim=end_sample={target_master_samples}",
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(ad_voice_wav),
            ]
        )
    else:
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        parts: list[str] = []
        for idx, (cue_wav, delay_samps, max_dur) in enumerate(ad_placements):
            cmd.extend(["-i", str(cue_wav)])
            trim_d = max(0.03, max_dur)
            fade_d = min(0.015, trim_d / 3.0)
            fade_out_st = max(0.0, trim_d - fade_d)
            parts.append(
                f"[{idx}:a]atrim=start=0:end={trim_d:.6f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d={fade_d:.4f}:curve=qsin,"
                f"afade=t=out:st={fade_out_st:.6f}:d={fade_d:.4f}:curve=qsin,"
                f"{resample_expr},"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"adelay={delay_samps}S:all=1[ad{idx}]"
            )
        if len(ad_placements) == 1:
            parts.append(f"[ad0]apad,atrim=end_sample={target_master_samples}[ad_out]")
        else:
            ins = "".join(f"[ad{i}]" for i in range(len(ad_placements)))
            wts = " ".join("1" for _ in ad_placements)
            parts.append(
                f"{ins}amix=inputs={len(ad_placements)}:duration=longest:"
                f"weights='{wts}':normalize=0,"
                f"apad,atrim=end_sample={target_master_samples}[ad_out]"
            )
        cmd.extend(
            [
                "-filter_complex",
                ";".join(parts),
                "-map",
                "[ad_out]",
                "-c:a",
                "pcm_s24le",
                "-ar",
                str(assemble.MASTER_SAMPLE_RATE),
                "-ac",
                str(assemble.MASTER_CHANNELS),
                str(ad_voice_wav),
            ]
        )
        assemble._run_cmd(cmd)

    # Resolve primary narrator voice master (reuse 03_audio/voice_master_48k.wav if present)
    primary_voice = workspace / "03_audio" / "voice_master_48k.wav"
    if not primary_voice.is_file():
        primary_voice, _ = assemble.render_scene_voice_stems_and_concat(
            workspace,
            timeline,
            use_soxr=use_soxr,
        )

    # Combine primary narrator + AD voice (guaranteed non-overlapping!)
    combined_voice_ad = work_dir / "combined_voice_and_ad_48k.wav"
    assemble._run_cmd(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(primary_voice),
            "-i",
            str(ad_voice_wav),
            "-filter_complex",
            (
                "[0:a][1:a]amix=inputs=2:duration=longest:weights='1 1':normalize=0,"
                f"apad,atrim=end_sample={target_master_samples}[comb]"
            ),
            "-map",
            "[comb]",
            "-c:a",
            "pcm_s24le",
            "-ar",
            str(assemble.MASTER_SAMPLE_RATE),
            "-ac",
            str(assemble.MASTER_CHANNELS),
            str(combined_voice_ad),
        ]
    )

    # Duck untouched music_bed_48k.wav by -10.0 dB under AD windows (+ extend endscreen coda if present)
    music_bed_cand = workspace / "03_audio" / "music_bed_48k.wav"
    ducked_music_path: Path | None = None
    effective_music_path: Path | None = None
    if music_bed_cand.is_file():
        ducked_music_path = duck_music_bed_for_ad_windows(
            music_bed_cand,
            ad_windows_samples,
            work_dir / "music_bed_ad_ducked_48k.wav",
            total_samples=timeline.total_samples,
            duck_db=AD_MUSIC_DUCK_DB,
        )
        effective_music_path = ducked_music_path
        if coda_samples > 0:
            effective_music_path, _ad_coda_meta = assemble.build_endscreen_music_bed(
                workspace,
                ducked_music_path,
                lecture_samples=timeline.total_samples,
                coda_samples=coda_samples,
                out_wav_path=work_dir / "music_bed_ad_endscreen_48k.wav",
            )

    sfx_bus_cand = workspace / "03_audio" / "sfx_bus_48k.wav"
    sfx_bus_path = sfx_bus_cand if sfx_bus_cand.is_file() else None

    ad_pre_master = work_dir / "pre_master_ad_48k.wav"
    assemble.mix_pre_master(
        workspace,
        timeline,
        combined_voice_ad,
        music_bed_path=effective_music_path,
        enable_ponder_chime=(sfx_bus_path is None),
        sfx_bus_path=sfx_bus_path,
        output_path=ad_pre_master,
        total_samples_override=target_master_samples if coda_samples > 0 else None,
    )

    ad_m4a_path = acc_dir / "audio_description_en.m4a"
    loudness_info = assemble.run_two_pass_loudnorm(
        ad_pre_master,
        ad_m4a_path,
        target_lufs=target_lufs,
        target_tp=target_tp,
        target_lra=target_lra,
    )
    ad_dur_s = _probe_audio_duration_s(ad_m4a_path)

    def _rel(p: Path) -> str:
        return p.resolve().relative_to(workspace.resolve()).as_posix()

    ledger_summary = ledger.summary()
    est_ad_tts_usd = _estimate_tts_usd(
        ad_tts_audio_seconds_billed, tts_model=ad_voice_cfg.model, tts_mode="standard"
    )
    est_ad_llm_usd = float(ledger_summary.get("total_cost_usd") or 0.0)
    est_ad_total_usd = round(est_ad_llm_usd + est_ad_tts_usd, 6)

    script_payload: dict[str, Any] = {
        "schema_version": "1.0",
        "mode": "descriptive_audio",
        "language": "en-US",
        "ad_voice": ad_voice_cfg.voice_id,
        "ad_voice_display_name": ad_voice_cfg.display_name,
        "tts_model": ad_voice_cfg.model,
        "bootstrap_voice_called": False,
        "min_gap_s": AD_MIN_GAP_S,
        "safety_margin_s": AD_SAFETY_MARGIN_S,
        "music_duck_db": AD_MUSIC_DUCK_DB,
        "target_samples": target_master_samples,
        "english_duration_s": round(en_dur_s, 6),
        "endscreen_coda_s": round(coda_samples / float(assemble.MASTER_SAMPLE_RATE), 6),
        "ad_duration_s": round(ad_dur_s, 6),
        "duration_delta_s": round(abs(ad_dur_s - en_dur_s), 6),
        "cues_count": len(script_cues_out),
        "cues": script_cues_out,
        "tts_audio_cache_hits": ad_tts_cache_hits,
        "tts_audio_seconds_billed": round(ad_tts_audio_seconds_billed, 3),
        "estimated_tts_usd": est_ad_tts_usd,
        "estimated_total_usd": est_ad_total_usd,
        "loudness": loudness_info,
        "artifacts": {
            "audio_description_m4a": _rel(ad_m4a_path),
            "ad_script_json": _rel(acc_dir / "ad_script_en.json"),
            "ducked_music_bed_wav": _rel(ducked_music_path) if ducked_music_path else None,
        },
        "studio_upload_note": (
            "Upload 05_output/accessibility/audio_description_en.m4a under "
            "YouTube Studio -> Languages -> English -> Descriptive audio."
        ),
        "telemetry": ledger_summary,
        "elapsed_wall_s": round(time.monotonic() - t0, 3),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    schemas.save_json_atomic(acc_dir / "ad_script_en.json", script_payload)
    return script_payload


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dub_lecture.py",
        description=(
            "Milestone 3D: Same-Voice Cross-Lingual MLA Dubbing & YouTube Studio Descriptive Audio."
        ),
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        required=True,
        help="Chapter workspace directory.",
    )
    parser.add_argument(
        "--storyboard",
        default="02_pedagogy/director_storyboard.json",
        help="Storyboard JSON path (relative to workspace or absolute).",
    )
    parser.add_argument(
        "--quality",
        choices=("final", "draft"),
        default="final",
        help="Timeline quality reference (default: final).",
    )
    parser.add_argument(
        "--lang",
        action="append",
        dest="langs",
        default=[],
        help="Target BCP-47 language code for MLA dubbing (repeatable, e.g. --lang es-419 --lang ja-JP).",
    )
    parser.add_argument(
        "--tier",
        choices=("A", "B"),
        default="A",
        help="Localization tier: A (default single-URL MLA) or B (emit strings_<lang>.json for WebScene re-render).",
    )
    parser.add_argument(
        "--tts-mode",
        choices=("batch", "flex", "standard"),
        default="batch",
        help="Gemini TTS synthesis tier (default: batch, 50%% off).",
    )
    parser.add_argument(
        "--tts-model",
        choices=ALLOWED_MLA_TTS_MODELS,
        default=DEFAULT_MLA_TTS_MODEL,
        help=f"Gemini TTS model (default: {DEFAULT_MLA_TTS_MODEL} per Gate 2 Hook 7.1).",
    )
    parser.add_argument(
        "--emit-wav",
        action="store_true",
        help="Also write lossless 48 kHz 24-bit WAV alongside dub_<lang>.m4a.",
    )
    parser.add_argument(
        "--skip-transcribe",
        action="store_true",
        help="Skip gemini-transcribe-1 alignment and use proportional locale-aware caption alignment.",
    )
    parser.add_argument(
        "--skip-thumbnails",
        action="store_true",
        help="Skip triggering thumbnails.py --locales <lang>.",
    )
    parser.add_argument(
        "--descriptive-audio",
        action="store_true",
        help="Generate YouTube Studio Descriptive Audio track (05_output/accessibility/audio_description_en.m4a).",
    )
    parser.add_argument(
        "--ad-voice",
        choices=ALLOWED_AD_VOICES,
        default=DEFAULT_AD_VOICE,
        help=f"Distinct secondary prebuilt voice for Descriptive Audio (default: {DEFAULT_AD_VOICE}).",
    )
    parser.add_argument("--target-lufs", type=float, default=-14.0, help="Target integrated LUFS.")
    parser.add_argument("--target-tp", type=float, default=-1.0, help="Target true peak dBTP.")
    parser.add_argument("--target-lra", type=float, default=11.0, help="Target loudness range LRA.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Plan beat windows / AD gaps without making live Gemini API calls or writing media.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON report on stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if not args.langs and not args.descriptive_audio:
        print(
            "VALIDATION ERROR: Specify at least one --lang <bcp47> and/or --descriptive-audio.",
            file=sys.stderr,
        )
        return EXIT_VALIDATION_ERROR

    workspace = args.workspace.resolve()
    try:
        sb_path = Path(args.storyboard)
        if not sb_path.is_absolute():
            sb_path = workspace / sb_path
        if not sb_path.is_file():
            raise assemble.AssemblyInputError(f"Storyboard not found: {sb_path}")
        storyboard = schemas.DirectorStoryboard.model_validate_json(
            sb_path.read_text(encoding="utf-8")
        )

        results: dict[str, Any] = {
            "schema_version": "1.0",
            "workspace": str(workspace),
            "dubs": {},
            "descriptive_audio": None,
        }
        for lang in args.langs:
            results["dubs"][lang] = dub_lecture_language(
                workspace,
                storyboard,
                lang=lang,
                quality=args.quality,
                tier=args.tier,
                tts_mode=args.tts_mode,
                tts_model=args.tts_model,
                emit_wav=args.emit_wav,
                target_lufs=args.target_lufs,
                target_tp=args.target_tp,
                target_lra=args.target_lra,
                skip_transcribe=args.skip_transcribe,
                skip_thumbnails=args.skip_thumbnails,
                dry_run=args.dry_run,
            )

        if args.descriptive_audio:
            results["descriptive_audio"] = generate_descriptive_audio(
                workspace,
                storyboard,
                quality=args.quality,
                ad_voice=args.ad_voice,
                tts_model=args.tts_model,
                target_lufs=args.target_lufs,
                target_tp=args.target_tp,
                target_lra=args.target_lra,
                dry_run=args.dry_run,
            )

        if args.as_json:
            print(json.dumps(results, indent=2, ensure_ascii=False))
        else:
            for lang, rep in results["dubs"].items():
                print(
                    f"[OK] MLA dub {lang} (tier {rep['tier']}, voice={rep['voice_id']}): "
                    f"{rep.get('beats_total', rep.get('beats_planned', 0))} beat(s)"
                )
            if results["descriptive_audio"] is not None:
                ad_rep = results["descriptive_audio"]
                print(
                    f"[OK] Descriptive Audio (voice={ad_rep['ad_voice']}): "
                    f"{ad_rep.get('cues_count', len(ad_rep.get('cues', [])))} cue(s)"
                )
        return EXIT_OK
    except (
        VoiceLockError,
        assemble.AssemblyInputError,
        assemble.StrictTimingError,
        ValueError,
        ValidationError,
    ) as exc:
        print(f"VALIDATION ERROR: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR
    except (RuntimeError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"RUNTIME ERROR: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
