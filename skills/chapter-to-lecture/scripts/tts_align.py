"""Stage 3a: Audio-first Gemini 3.8 TTS synthesis, Audio QA (Checks #1-#5 + #4b) & alignment.

Implements the locked v2 audio-first narration pipeline for ``chapter-to-lecture``:
  - Pins ``google-genai >= 3.0`` with ``HttpOptions(api_version="v1beta")``.
  - Default narrator: ``Whiteboard Peer Educator`` (``whiteboard-peer`` Gemini Voice Design
    preset, provisioned once per book into canonical ``<BOOK_DIR>/voice_config.json`` and
    mirrored to ``03_audio/voice_config.json``; clean offline/dry-run fallback to prebuilt
    ``Sadaltager``). Supports ``--adopt-voice-id``, ``--voice``, ``--voice-design-preset``,
    ``--design-voice``, ``--remix-from``, ``--list-voices``, ``--delete-voice``, ``--audition-text``.
  - Strict inline tag allowlist (``<short pause>``, ``<breath>``, ``<chuckle>`` by
    default; bans ``<long pause>``, SSML, ``[brackets]``, and raw LaTeX/math glyphs).
  - Direct RIFF WAV write (magic-byte verified; zero double-WAV wrapping; parses
    ``audio/l16`` PCM parameters when headerless).
  - Goldilocks 75-150 word chunking, content-addressed SHA-256 caching
    (``sha256:<64hex>`` in ``project.json``, ``<16hex>.{wav,qa.json}`` on disk,
    cache key excludes ``<anchor id="..."/>`` tags for $0 anchor re-timing).
  - Execution modes: ``standard`` | ``flex`` | ``batch`` (idempotent
    ``03_audio/batch_state.json``) + PT-timezone RPD guard (``03_audio/.rpd_usage.json``).
  - Automated Audio QA gate (Checks #1-#5 + Check #4b untranscribed boundary-speech detector)
    with 3-attempt auto-regeneration and brisk-cadence retry escalation.
  - Local token-level ``SequenceMatcher`` fuzzy alignment mapping ``<anchor/>`` cues
    and ``caption_words[]`` into frame-quantized (``fps=30``) ``SceneAudioManifest``.
    Note on dual ``active_wpm`` metrics: ``QaReport.active_wpm`` excludes ``>160ms`` internal
    pauses (~220 WPM on a ~184 WPM clip; Gate C bound ``[150, 255]``), whereas
    ``SceneAudioManifest.pacing_summary.active_wpm`` divides by ``speech_end_s - speech_start_s``
    (~165-195 WPM across the full spoken span).
"""

from __future__ import annotations

import argparse
import array
import asyncio
import base64
import difflib
import hashlib
import io
import json
import logging
import math
import os
import random
import re
import sys
import time
import wave
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, ValidationError, field_validator, model_validator

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import schemas

logger = logging.getLogger("chapter_to_lecture.tts_align")

# ---------------------------------------------------------------------------
# Constants, Tag Allowlists & Regex Patterns
# ---------------------------------------------------------------------------

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_VALIDATION_ERROR = 2
EXIT_QA_FAILED = 3

FPS = 30
TARGET_SAMPLE_RATE = 24_000
INLINE_AUDIO_MAX_BYTES = 10 * 1024 * 1024  # 10 MB inline threshold for transcribe-1


def _resolve_pt_timezone() -> ZoneInfo | timezone:
    try:
        return ZoneInfo("America/Los_Angeles")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=-8))


PT_TIMEZONE: ZoneInfo | timezone = _resolve_pt_timezone()
TIER1_RPD_WARNING_THRESHOLD = 90
VOICE_PREFLIGHT_CHECK_DAYS = 30
VOICE_STALE_DAYS = VOICE_PREFLIGHT_CHECK_DAYS  # backwards-compatible alias
STORED_VOICE_QUOTA_LIMIT = 200

DEFAULT_VOICE_DESIGN_PRESET = "whiteboard-peer"
DEFAULT_PREBUILT_VOICE = "Sadaltager"
VALID_VOICE_GENDERS: tuple[str, ...] = ("male", "female", "neutral")

VOICE_DESIGN_PRESETS: dict[str, dict[str, str]] = {
    "whiteboard-peer": {
        "display_name": "Whiteboard Peer Educator",
        "gender": "male",
        "language_code": "en-US",
        "prompt": (
            "An approachable, curious computer science educator in his early 30s with a clean "
            "General American accent and a clear, warm medium-register voice. He speaks at a "
            "brisk, natural conversational pace with lively upward inflection and crisp "
            "studio-mic diction, as if eagerly sketching an aha-moment at a whiteboard for a "
            "smart friend."
        ),
        "description": "Default brisk ~180 WPM male STEM whiteboard peer educator.",
    },
    "crisp-seminar": {
        "display_name": "Crisp Seminar Mentor",
        "gender": "female",
        "language_code": "en-US",
        "prompt": (
            "A sharp, warm university lecturer in her mid-30s with a neutral American accent "
            "and a bright, clear mezzo voice. She delivers explanations at an energetic, brisk "
            "conversational cadence with crisp articulation, buoyant curiosity, and intimate "
            "podcast-studio clarity."
        ),
        "description": "Crisp ~178 WPM female university seminar lecturer.",
    },
}

CURATED_PREBUILT_VOICES: dict[str, str] = {
    "Sadaltager": "Sadaltager (Educational Tutor)",
    "Sulafat": "Sulafat (Warm Narrator)",
    "Charon": "Charon (Informative Narrator)",
    "Erinome": "Erinome (Clear Narrator)",
    "Iapetus": "Iapetus (Clear Narrator)",
    "Schedar": "Schedar (Even Narrator)",
    "Despina": "Despina (Smooth Narrator)",
    "Vindemiatrix": "Vindemiatrix (Gentle Narrator)",
}

# Retained strictly for v1 -> v2 style_map auto-migration detection on load
_V1_PREBUILT_STYLE_MAP: dict[str, str] = {
    "exposition": "calm, clear, curious educational narration",
    "puzzle": "engaged, conversational, lightly inquisitive",
    "wonder": "warm, slightly slower, thoughtful wonder",
    "recap": "steady, grounded, reassuring",
}
_V1_DESIGNED_STYLE_MAP: dict[str, str] = {
    "exposition": "",
    "puzzle": "engaged, conversational, lightly inquisitive",
    "wonder": "warm, slightly slower, thoughtful wonder",
    "recap": "steady, grounded, reassuring",
}

PREBUILT_STYLE_MAP: dict[str, str] = dict(schemas.STYLE_CUE_TO_GEMINI_STYLE)
DESIGNED_STYLE_MAP: dict[str, str] = {
    "exposition": "",
    "puzzle": "engaged, lightly inquisitive",
    "wonder": "warm, bright realization",
    "recap": "crisp, confident, grounded",
}

# Strict v1 lecture-safe tag set (matches lint_storyboard.py Rule L03).
LECTURE_SAFE_TAGS: frozenset[str] = frozenset(
    {
        "<short pause>",
        "<breath>",
        "<chuckle>",
    }
)

# Full official Gemini 3.8 allowlist (Dec 23, 2026); <long pause> is ALWAYS excluded.
OFFICIAL_ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "<short pause>",
        "<breath>",
        "<heavy breath>",
        "<exhales>",
        "<sigh>",
        "<sighs>",
        "<chuckle>",
        "<chuckles>",
        "<laugh>",
        "<laughter>",
        "<giggle>",
        "<snicker>",
        "<gasp>",
        "<throat-clearing>",
        "<cough>",
        "<sneeze>",
        "<yawn>",
        "<pant>",
        "<whispers>",
        "<whispering>",
        "<tsk>",
        "<pff>",
        "<phew>",
        "<argh>",
        "<cackle>",
        "<cheer>",
        "<cry>",
        "<groan>",
        "<growl>",
        "<grr>",
        "<hiss>",
        "<moan>",
        "<scream>",
        "<shout>",
        "<shriek>",
        "<snort>",
        "<sob>",
        "<whimper>",
    }
)

ANCHOR_RE = re.compile(r"""<anchor\s+id=["']([a-z0-9_]+)["']\s*/>""")
ANY_ANCHOR_LIKE_RE = re.compile(r"""<\s*anchor\b[^>]*>""", re.IGNORECASE)
LONG_PAUSE_RE = re.compile(r"<\s*long\s+pause\s*>", re.IGNORECASE)
SSML_TAG_RE = re.compile(
    r"</[^>]+>|<\s*(speak|break|prosody|phoneme|say-as|emphasis|sub|audio|p|s)\b[^>]*>",
    re.IGNORECASE,
)
BRACKET_CUE_RE = re.compile(r"\[[^\]]+\]")
STAGE_DIRECTION_PREFIX_RE = re.compile(r"^\s*(Say|Speak|Read)\s+\w+\s*:", re.IGNORECASE)
RAW_LATEX_RE = re.compile(
    r"\\(?:frac|sum|int|sqrt|alpha|beta|gamma|delta|kappa|theta|sigma|lambda|"
    r"cdot|times|left|right|begin|end|text|mathrm|mathbb|mathcal|approx|neq|leq|geq)\b"
    r"|[\^_∫∇∀∈ℝ∑∏∂≤≥≠≈∞$]"
)
ANGLE_TAG_RE = re.compile(r"<[^<>]+>")
SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+")

_CONTRACTION_MAP: dict[str, str] = {
    "don't": "do not",
    "doesn't": "does not",
    "didn't": "did not",
    "can't": "cannot",
    "won't": "will not",
    "wouldn't": "would not",
    "shouldn't": "should not",
    "couldn't": "could not",
    "isn't": "is not",
    "aren't": "are not",
    "wasn't": "was not",
    "weren't": "were not",
    "haven't": "have not",
    "hasn't": "has not",
    "hadn't": "had not",
    "it's": "it is",
    "that's": "that is",
    "there's": "there is",
    "here's": "here is",
    "what's": "what is",
    "who's": "who is",
    "let's": "let us",
    "we're": "we are",
    "they're": "they are",
    "you're": "you are",
    "i'm": "i am",
    "we've": "we have",
    "you've": "you have",
    "they've": "they have",
    "we'll": "we will",
    "you'll": "you will",
    "they'll": "they will",
    "it'll": "it will",
}

# Automated Audio QA WPM anomaly bounds:
# Note on dual active_wpm metrics: QaReport.active_wpm excludes >160ms internal
# pauses (~220 WPM on a brisk ~184 WPM clip; bound [150, 255] or [140, 255] in
# dense math mode), whereas SceneAudioManifest.pacing_summary.active_wpm divides
# by the full speech span (speech_end_s - speech_start_s, ~165-195 WPM).
CHUNK_WPM_MIN = 135.0
CHUNK_WPM_MIN_DENSE_MATH = 125.0
CHUNK_WPM_MAX = 225.0
ACTIVE_WPM_MIN = 150.0
ACTIVE_WPM_MIN_DENSE_MATH = 140.0
ACTIVE_WPM_MAX = 255.0

BRISK_CADENCE_RETRY_HINT = "brisk, lively conversational pace"

# Check #4b: Acoustic untranscribed boundary-speech detector constants
BOUNDARY_SPEECH_THRESHOLD_DBFS = -40.0
BOUNDARY_SPEECH_GUARD_S = 0.35
BOUNDARY_SPEECH_MAX_S = 0.60

_DIGIT_WORDS: dict[str, str] = {
    "0": "zero",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
}

_ONES_WORDS: tuple[str, ...] = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)

_TENS_WORDS: tuple[str, ...] = (
    "",
    "",
    "twenty",
    "thirty",
    "forty",
    "fifty",
    "sixty",
    "seventy",
    "eighty",
    "ninety",
)

_ORDINAL_WORDS: dict[str, str] = {
    "1st": "first",
    "2nd": "second",
    "3rd": "third",
    "4th": "fourth",
    "5th": "fifth",
    "6th": "sixth",
    "7th": "seventh",
    "8th": "eighth",
    "9th": "ninth",
    "10th": "tenth",
}

_COMMA_INT_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
_DECIMAL_RE = re.compile(r"\b(\d+)\.(\d+)\b")
_LEADING_DECIMAL_RE = re.compile(r"(?<!\w)\.(\d+)\b")

_SYMBOL_EQUIV: dict[str, str] = {
    "κ": "kappa",
    "α": "alpha",
    "β": "beta",
    "γ": "gamma",
    "δ": "delta",
    "θ": "theta",
    "λ": "lambda",
    "μ": "mu",
    "π": "pi",
    "σ": "sigma",
    "%": "percent",
}


# ---------------------------------------------------------------------------
# Exceptions & Data Models
# ---------------------------------------------------------------------------


class ConfigError(RuntimeError):
    """Raised when required configuration (e.g., GEMINI_API_KEY) is missing."""


class PreFlightValidationError(ValueError):
    """Raised when storyboard spoken text violates tag/anchor/format contracts."""


class ContentFilterError(RuntimeError):
    """Raised on HTTP 400 content-filter false positives (stop retrying immediately)."""


class AudioQaExhaustedError(RuntimeError):
    """Raised when one or more chunks fail the 5-point Audio QA gate after retries."""

    def __init__(
        self,
        message: str,
        failures: list[dict[str, Any]],
        *,
        tts_calls_sent: int = 0,
    ) -> None:
        super().__init__(message)
        self.failures = failures
        self.tts_calls_sent = tts_calls_sent


class VoiceConfig(schemas.StrictModel):
    """Locked schema for ``<BOOK_DIR>/voice_config.json`` and ``03_audio/voice_config.json``."""

    schema_version: Literal["1.0", "2.0"] = "2.0"
    mode: Literal["prebuilt", "designed"] = "prebuilt"
    model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = "gemini-3.8-flash-tts"
    voice_id: str = DEFAULT_PREBUILT_VOICE
    display_name: str = CURATED_PREBUILT_VOICES[DEFAULT_PREBUILT_VOICE]
    language: str = "en-US"
    design_prompt: str | None = None
    voice_source_preset: str | None = None
    base_voice: str | None = None
    design_model: str | None = None
    expire_time: datetime | None = None
    omit_language_on_synth: bool = False
    sample_preview_path: str | None = None
    style_map_version: int = 2
    style_map: dict[str, str] = Field(default_factory=lambda: dict(PREBUILT_STYLE_MAP))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_used_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    synthid_watermarked: bool = True

    @model_validator(mode="before")
    @classmethod
    def _migrate_v1_voice_config(cls, raw: Any) -> Any:
        if not isinstance(raw, dict):
            return raw
        data = dict(raw)
        mode = data.get("mode", "prebuilt")

        # Bare-ID normalization (strip optional "voices/" prefix on designed voices)
        if mode == "designed" and isinstance(data.get("voice_id"), str):
            data["voice_id"] = data["voice_id"].strip().removeprefix("voices/")
        if isinstance(data.get("base_voice"), str):
            norm_base = data["base_voice"].strip().removeprefix("voices/")
            data["base_voice"] = norm_base or None

        # Normalize naive ISO timestamps/datetimes to UTC so hand-edited JSON never hits TypeError
        for ts_key in ("expire_time", "created_at", "last_used_at"):
            val = data.get(ts_key)
            if isinstance(val, datetime):
                data[ts_key] = (
                    val.replace(tzinfo=UTC) if val.tzinfo is None else val.astimezone(UTC)
                )
            elif isinstance(val, str):
                s = val.strip()
                if s:
                    parsed = _parse_optional_datetime(s)
                    if parsed is not None:
                        data[ts_key] = parsed.astimezone(UTC)

        # Mode-aware default style_map when omitted
        if "style_map" not in data and mode == "designed":
            data["style_map"] = dict(DESIGNED_STYLE_MAP)

        # Auto-migrate unmodified v1 style_map entries to v2 while preserving custom overrides
        raw_sm_ver = data.get("style_map_version")
        is_v1_sm = False
        if raw_sm_ver is not None:
            try:
                is_v1_sm = int(raw_sm_ver) < 2
            except (TypeError, ValueError):
                is_v1_sm = False
        elif data.get("schema_version") == "1.0" and isinstance(data.get("style_map"), dict):
            is_v1_sm = True

        if is_v1_sm and isinstance(data.get("style_map"), dict):
            v1_defaults = _V1_DESIGNED_STYLE_MAP if mode == "designed" else _V1_PREBUILT_STYLE_MAP
            v2_defaults = DESIGNED_STYLE_MAP if mode == "designed" else PREBUILT_STYLE_MAP
            migrated: dict[str, str] = {}
            for cue, val in data["style_map"].items():
                if cue in v1_defaults and val == v1_defaults[cue]:
                    migrated[cue] = v2_defaults[cue]
                else:
                    migrated[cue] = val
            for cue, val in v2_defaults.items():
                migrated.setdefault(cue, val)
            data["style_map"] = migrated
            data["style_map_version"] = 2
            data["schema_version"] = "2.0"
        elif raw_sm_ver is None and data.get("schema_version") == "1.0":
            data["style_map_version"] = 2
            data["schema_version"] = "2.0"

        return data

    @field_validator("expire_time", "created_at", "last_used_at", mode="after")
    @classmethod
    def _ensure_utc_datetime(cls, val: datetime | None) -> datetime | None:
        if val is None:
            return None
        if val.tzinfo is None:
            return val.replace(tzinfo=UTC)
        return val.astimezone(UTC)

    def resolve_style(self, style_cue: str) -> str:
        default_map = DESIGNED_STYLE_MAP if self.mode == "designed" else PREBUILT_STYLE_MAP
        if style_cue in self.style_map:
            return self.style_map[style_cue]
        return default_map.get(style_cue, default_map["exposition"])


@dataclass(frozen=True)
class AnchorRef:
    anchor_id: str
    beat_id: str
    clean_word_idx: int


@dataclass(frozen=True)
class InlineTagRef:
    tag: str
    words: tuple[str, ...]
    clean_word_idx: int


@dataclass
class PreparedBeat:
    beat: schemas.StoryboardBeat
    tts_text_clean: str
    clean_words: list[str]
    anchors: list[AnchorRef]
    inline_tags: list[InlineTagRef]


@dataclass
class PreparedChunk:
    scene_id: str
    tts_chunk_id: str
    style_cue: schemas.StyleCue
    resolved_style: str
    beats: list[PreparedBeat]
    tts_text_clean: str
    clean_words: list[str]
    beat_word_spans: list[tuple[int, int]]  # (start_idx, end_idx) per beat in clean_words
    anchors: list[AnchorRef]  # chunk-relative clean_word_idx
    inline_tags: list[InlineTagRef]  # chunk-relative clean_word_idx
    full_hash: str
    short_hash: str
    wav_rel_path: str
    qa_rel_path: str


@dataclass(frozen=True)
class WavAcousticStats:
    sample_rate: int
    channels: int
    sampwidth: int
    nframes: int
    duration_s: float
    peak_abs: int
    peak_dbfs: float
    rms_dbfs: float
    active_speech_s: float
    active_speech_ratio: float
    max_consecutive_clipped: int
    max_internal_silence_s: float
    frame_rms_dbfs: tuple[float, ...] = ()
    frame_step_s: float = 0.02


@dataclass(frozen=True)
class AsrWord:
    text: str
    start_s: float
    end_s: float


@dataclass
class QaReport:
    passed: bool
    failure_reasons: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    wav_duration_s: float = 0.0
    active_speech_s: float = 0.0
    active_speech_ratio: float = 0.0
    rms_dbfs: float = -120.0
    peak_dbfs: float = -120.0
    max_consecutive_clipped: int = 0
    max_internal_silence_s: float = 0.0
    expected_words: int = 0
    asr_word_count: int = 0
    chunk_wpm: float = 0.0
    active_wpm: float = 0.0
    wer: float = 0.0
    tail_active_speech_s: float = 0.0
    head_active_speech_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "failure_reasons": list(self.failure_reasons),
            "details": list(self.details),
            "wav_duration_s": round(self.wav_duration_s, 6),
            "active_speech_s": round(self.active_speech_s, 6),
            "active_speech_ratio": round(self.active_speech_ratio, 6),
            "rms_dbfs": round(self.rms_dbfs, 3),
            "peak_dbfs": round(self.peak_dbfs, 3),
            "max_consecutive_clipped": self.max_consecutive_clipped,
            "max_internal_silence_s": round(self.max_internal_silence_s, 6),
            "expected_words": self.expected_words,
            "asr_word_count": self.asr_word_count,
            "chunk_wpm": round(self.chunk_wpm, 2),
            "active_wpm": round(self.active_wpm, 2),
            "wer": round(self.wer, 6),
            "tail_active_speech_s": round(self.tail_active_speech_s, 6),
            "head_active_speech_s": round(self.head_active_speech_s, 6),
        }


# ---------------------------------------------------------------------------
# Frame Quantization & Atomic Binary Persistence
# ---------------------------------------------------------------------------


def q30(t: float, fps: int = FPS) -> float:
    """Quantize a timestamp in seconds to exact integer frames at ``fps`` (default 30)."""
    return round(round(t * fps) / fps, 6)


def _save_bytes_atomic(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    try:
        with tmp_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


# ---------------------------------------------------------------------------
# Gemini Client Factory (`google-genai >= 3.0`, strictly `v1beta`)
# ---------------------------------------------------------------------------


def make_gemini_client(*, timeout_ms: int = 120_000) -> Any:
    """Create a ``google.genai.Client`` strictly pinned to ``api_version="v1beta"``."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ConfigError(
            "GEMINI_API_KEY is unset. Export a Paid-tier Gemini API key before running TTS."
        )
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(api_version="v1beta", timeout=timeout_ms),
    )


# ---------------------------------------------------------------------------
# Voice Bootstrap, Adoption, Inheritance & Management (`voice_config.json`)
# ---------------------------------------------------------------------------


def _resolve_book_memory_path(workspace: Path) -> Path:
    project_path = workspace / "project.json"
    if project_path.is_file():
        try:
            proj = schemas.load_project_manifest(project_path)
            return (workspace / proj.book_memory_path).resolve()
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Falling back to ../book_memory.json (%s)", exc)
    return (workspace / ".." / "book_memory.json").resolve()


def _record_voice_ref_in_book_memory(
    workspace: Path, voice_config_path: Path, *, overwrite: bool = False
) -> None:
    bm_path = _resolve_book_memory_path(workspace)
    if not bm_path.is_file():
        return
    try:
        bm = schemas.load_book_memory(bm_path)
    except (OSError, ValueError, ValidationError) as exc:
        logger.warning("Could not load book_memory.json at %s: %s", bm_path, exc)
        return
    if bm.voice_config_ref and not overwrite:
        return
    try:
        rel_ref = voice_config_path.resolve().relative_to(bm_path.parent.resolve()).as_posix()
    except ValueError:
        rel_ref = voice_config_path.resolve().as_posix()
    bm.voice_config_ref = rel_ref
    schemas.save_book_memory(bm, bm_path)


def _extract_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _normalize_bare_voice_id(voice_id: str) -> str:
    return voice_id.strip().removeprefix("voices/")


def _parse_optional_datetime(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=UTC)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _infer_voice_source_preset(
    design_prompt: str | None,
    display_name: str | None,
) -> str | None:
    norm_prompt = " ".join(design_prompt.split()) if design_prompt else ""
    norm_name = display_name.strip().lower() if display_name else ""
    for key, spec in VOICE_DESIGN_PRESETS.items():
        if norm_prompt and norm_prompt == " ".join(spec["prompt"].split()):
            return key
    for key, spec in VOICE_DESIGN_PRESETS.items():
        if norm_name and norm_name == spec["display_name"].strip().lower():
            return key
    return None


def _load_and_maybe_upgrade_voice_config(path: Path) -> tuple[VoiceConfig, bool]:
    raw_text = path.read_text(encoding="utf-8")
    raw_data = json.loads(raw_text)
    needs_upgrade = False
    if isinstance(raw_data, dict):
        raw_sm_ver = raw_data.get("style_map_version")
        if raw_data.get("schema_version") == "1.0" or (
            raw_sm_ver is not None and isinstance(raw_sm_ver, int) and raw_sm_ver < 2
        ):
            needs_upgrade = True
        if (
            raw_data.get("mode") == "designed"
            and isinstance(raw_data.get("voice_id"), str)
            and raw_data["voice_id"].strip().startswith("voices/")
        ):
            needs_upgrade = True
    cfg = VoiceConfig.model_validate(raw_data)
    return cfg, needs_upgrade


def _find_existing_voice_config(workspace: Path) -> tuple[VoiceConfig | None, Path | None]:
    """Check ONLY `<CH>/03_audio/voice_config.json` and canonical `<BOOK_DIR>/voice_config.json`.

    Deliberately ignores legacy `book_memory.voice_config_ref` pointing to sibling chapters so
    adopting/bootstrapping a v2 sibling chapter never collides with an untouched v1 chapter.
    """
    local_cfg_path = workspace / "03_audio" / "voice_config.json"
    if local_cfg_path.is_file():
        cfg, _ = _load_and_maybe_upgrade_voice_config(local_cfg_path)
        return cfg, local_cfg_path

    bm_path = _resolve_book_memory_path(workspace)
    if bm_path.is_file():
        book_cfg_path = bm_path.parent / "voice_config.json"
        if book_cfg_path.is_file():
            cfg, _ = _load_and_maybe_upgrade_voice_config(book_cfg_path)
            return cfg, book_cfg_path
    return None, None


def _locate_preview_bytes(config_path: Path, cfg: VoiceConfig) -> bytes | None:
    """Locate a companion voice_preview.wav alongside canonical or legacy v1 configs."""
    candidates: list[Path] = [config_path.parent / "voice_preview.wav"]
    if cfg.sample_preview_path:
        candidates.append(config_path.parent / cfg.sample_preview_path)
        candidates.append(config_path.parent.parent / cfg.sample_preview_path)
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved.is_file():
            return resolved.read_bytes()
    return None


def _persist_voice_config_and_preview(
    workspace: Path,
    cfg: VoiceConfig,
    *,
    preview_bytes: bytes | None = None,
    overwrite_book_ref: bool = True,
) -> tuple[VoiceConfig, Path | None]:
    """Persist voice_config.json + optional preview to `<CH>/03_audio/` and canonical `<BOOK_DIR>/`."""
    audio_dir = workspace / "03_audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    local_cfg_path = audio_dir / "voice_config.json"
    local_preview_path = audio_dir / "voice_preview.wav"

    if preview_bytes is not None:
        _save_bytes_atomic(local_preview_path, preview_bytes)
        has_local_preview = True
    else:
        has_local_preview = (
            cfg.mode == "designed"
            and bool(cfg.sample_preview_path)
            and local_preview_path.is_file()
        )

    local_cfg = cfg.model_copy(
        update={"sample_preview_path": "03_audio/voice_preview.wav" if has_local_preview else None}
    )
    schemas.save_json_atomic(local_cfg_path, local_cfg)

    book_cfg_path: Path | None = None
    bm_path = _resolve_book_memory_path(workspace)
    if bm_path.is_file():
        book_dir = bm_path.parent
        book_cfg_path = book_dir / "voice_config.json"
        book_preview_path = book_dir / "voice_preview.wav"
        if preview_bytes is not None:
            _save_bytes_atomic(book_preview_path, preview_bytes)
            has_book_preview = True
        else:
            has_book_preview = (
                cfg.mode == "designed"
                and bool(cfg.sample_preview_path)
                and book_preview_path.is_file()
            )
        book_cfg = cfg.model_copy(
            update={"sample_preview_path": "voice_preview.wav" if has_book_preview else None}
        )
        schemas.save_json_atomic(book_cfg_path, book_cfg)
        _record_voice_ref_in_book_memory(workspace, book_cfg_path, overwrite=overwrite_book_ref)

    return local_cfg, book_cfg_path


def _persist_voice_config_update(workspace: Path, cfg: VoiceConfig) -> VoiceConfig:
    """Atomically update existing local and canonical book-root voice configs (e.g. TTL/last_used_at)."""
    audio_dir = workspace / "03_audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    local_cfg_path = audio_dir / "voice_config.json"
    local_preview_path = audio_dir / "voice_preview.wav"
    has_local_preview = cfg.mode == "designed" and local_preview_path.is_file()
    local_cfg = cfg.model_copy(
        update={"sample_preview_path": "03_audio/voice_preview.wav" if has_local_preview else None}
    )
    schemas.save_json_atomic(local_cfg_path, local_cfg)

    bm_path = _resolve_book_memory_path(workspace)
    if bm_path.is_file():
        book_cfg_path = bm_path.parent / "voice_config.json"
        if book_cfg_path.is_file():
            book_preview_path = bm_path.parent / "voice_preview.wav"
            has_book_preview = cfg.mode == "designed" and book_preview_path.is_file()
            book_cfg = cfg.model_copy(
                update={"sample_preview_path": "voice_preview.wav" if has_book_preview else None}
            )
            schemas.save_json_atomic(book_cfg_path, book_cfg)

    return local_cfg


def _mirror_inherited_voice(
    workspace: Path,
    inherited_path: Path,
    cfg: VoiceConfig,
    *,
    dry_run: bool = False,
) -> VoiceConfig:
    preview_bytes = _locate_preview_bytes(inherited_path, cfg) if cfg.mode == "designed" else None
    has_preview = preview_bytes is not None
    local_cfg = cfg.model_copy(
        update={"sample_preview_path": "03_audio/voice_preview.wav" if has_preview else None}
    )
    if dry_run:
        return local_cfg
    audio_dir = workspace / "03_audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    if preview_bytes is not None:
        _save_bytes_atomic(audio_dir / "voice_preview.wav", preview_bytes)
    schemas.save_json_atomic(audio_dir / "voice_config.json", local_cfg)
    return local_cfg


def bootstrap_voice(
    workspace: Path,
    *,
    voice_preset: str | None = None,
    voice_design_preset: str | None = None,
    design_voice_prompt: str | None = None,
    base_voice: str | None = None,
    voice_gender: Literal["male", "female", "neutral"] | None = None,
    display_name: str | None = None,
    language: str = "en-US",
    model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = "gemini-3.8-flash-tts",
    omit_language_on_synth: bool = False,
    force: bool = False,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> VoiceConfig:
    """Bootstrap canonical book-root & local ``voice_config.json`` (Voice Design or prebuilt)."""
    if voice_gender is not None and voice_gender not in VALID_VOICE_GENDERS:
        raise PreFlightValidationError(
            f"Invalid --voice-gender {voice_gender!r}; expected one of {VALID_VOICE_GENDERS}."
        )
    if base_voice and not design_voice_prompt:
        raise PreFlightValidationError(
            "--remix-from requires --design-voice with edit instructions."
        )
    if voice_preset and (voice_design_preset or design_voice_prompt or base_voice):
        raise PreFlightValidationError(
            "Cannot combine --voice/--voice-preset with Voice Design options "
            "(--voice-design-preset, --design-voice, --remix-from)."
        )

    is_prebuilt = voice_preset is not None
    resolved_prompt: str | None = None
    resolved_gender: str | None = voice_gender
    resolved_display: str | None = display_name
    resolved_language: str = language
    resolved_description: str | None = None
    resolved_source_preset: str | None = voice_design_preset
    norm_base: str | None = _normalize_bare_voice_id(base_voice) if base_voice else None

    if not is_prebuilt:
        if voice_design_preset is None and design_voice_prompt is None:
            resolved_source_preset = DEFAULT_VOICE_DESIGN_PRESET
        if resolved_source_preset is not None:
            if resolved_source_preset not in VOICE_DESIGN_PRESETS:
                raise PreFlightValidationError(
                    f"Unknown --voice-design-preset {resolved_source_preset!r}; "
                    f"choose from {sorted(VOICE_DESIGN_PRESETS)}."
                )
            preset_spec = VOICE_DESIGN_PRESETS[resolved_source_preset]
            resolved_prompt = design_voice_prompt or preset_spec["prompt"]
            resolved_gender = voice_gender or preset_spec["gender"]
            resolved_display = display_name or preset_spec["display_name"]
            resolved_language = language or preset_spec["language_code"]
            resolved_description = preset_spec.get("description")
        else:
            assert design_voice_prompt is not None
            resolved_prompt = design_voice_prompt
            resolved_display = display_name or "Warm STEM Lecturer"
            resolved_source_preset = _infer_voice_source_preset(resolved_prompt, resolved_display)

    existing, existing_path = _find_existing_voice_config(workspace)
    if existing is not None and not force:
        if not is_prebuilt:
            assert resolved_prompt is not None
            if (
                existing.mode == "designed"
                and existing.voice_id.startswith("voice_")
                and (existing.design_prompt or "").strip() == resolved_prompt.strip()
                and existing.base_voice == norm_base
            ):
                logger.info(
                    "Reusing existing Voice Design resource %s (pass --force to recreate).",
                    existing.voice_id,
                )
                local_cfg_path = workspace / "03_audio" / "voice_config.json"
                if (
                    existing_path is not None
                    and existing_path.resolve() != local_cfg_path.resolve()
                ):
                    return _mirror_inherited_voice(workspace, existing_path, existing)
                return existing
            raise PreFlightValidationError(
                f"Existing voice configuration ({existing.mode}: {existing.voice_id}) differs "
                "from requested Voice Design settings. Pass --force to replace it."
            )
        # Target is prebuilt
        if existing.mode == "designed" or existing.voice_id != voice_preset:
            raise PreFlightValidationError(
                f"Existing voice configuration is locked to {existing.voice_id!r} ({existing.mode}); "
                f"pass --force to switch to prebuilt voice {voice_preset!r}."
            )
        local_cfg_path = workspace / "03_audio" / "voice_config.json"
        if existing_path is not None and existing_path.resolve() != local_cfg_path.resolve():
            return _mirror_inherited_voice(workspace, existing_path, existing)
        return existing

    now = datetime.now(UTC)
    if not is_prebuilt:
        assert resolved_prompt is not None
        api_client = client or make_gemini_client(timeout_ms=120_000)
        prompted_spec: dict[str, Any] = {"input": resolved_prompt}
        if norm_base:
            prompted_spec["base_voice"] = norm_base
        # Deliberately omit "model" from voice_spec for Vertex v1beta1 compatibility;
        # Developer API v1beta defaults to models/gemini-3.8-flash-tts identically.
        voice_spec: dict[str, Any] = {
            "type": "prompted",
            "display_name": resolved_display or "Warm STEM Lecturer",
            "language_code": resolved_language,
            "prompted": prompted_spec,
        }
        if resolved_gender:
            voice_spec["gender"] = resolved_gender
        if resolved_description:
            voice_spec["description"] = resolved_description

        created = _call_with_transport_retry(
            lambda: api_client.voices.create(store=True, voice=voice_spec, timeout=60),
            sleep_fn=sleep_fn,
        )
        raw_created_id = _extract_attr_or_key(created, "id")
        if not raw_created_id:
            raise RuntimeError("Gemini voices.create() returned no voice id.")
        created_id = _normalize_bare_voice_id(str(raw_created_id))
        expire_time = _parse_optional_datetime(_extract_attr_or_key(created, "expire_time"))
        raw_design_model = _extract_attr_or_key(created, "model")
        design_model = str(raw_design_model) if raw_design_model else None

        # Decode preview without Check #1 clipping QA (server-normalized previews peak at 0 dBFS).
        preview_bytes: bytes | None = None
        sample_audio = _extract_attr_or_key(created, "sample_audio")
        sample_data = _extract_attr_or_key(sample_audio, "data")
        sample_mime = _extract_attr_or_key(sample_audio, "mime_type")
        if sample_data:
            preview_bytes, _ = decode_and_normalize_wav(sample_data, mime_type=sample_mime)

        final_display = (
            display_name
            or str(_extract_attr_or_key(created, "display_name") or "")
            or resolved_display
            or created_id
        )
        cfg = VoiceConfig(
            schema_version="2.0",
            mode="designed",
            model=model,
            voice_id=created_id,
            display_name=final_display,
            language=resolved_language,
            design_prompt=resolved_prompt,
            voice_source_preset=resolved_source_preset,
            base_voice=norm_base,
            design_model=design_model,
            expire_time=expire_time,
            omit_language_on_synth=omit_language_on_synth,
            sample_preview_path=None,
            style_map_version=2,
            style_map=dict(DESIGNED_STYLE_MAP),
            created_at=now,
            last_used_at=now,
            synthid_watermarked=True,
        )
        local_cfg, _ = _persist_voice_config_and_preview(
            workspace, cfg, preview_bytes=preview_bytes, overwrite_book_ref=True
        )
        return local_cfg

    assert voice_preset is not None
    prebuilt_display = display_name or CURATED_PREBUILT_VOICES.get(
        voice_preset, f"{voice_preset} (Narrator)"
    )
    cfg = VoiceConfig(
        schema_version="2.0",
        mode="prebuilt",
        model=model,
        voice_id=voice_preset,
        display_name=prebuilt_display,
        language=language,
        design_prompt=None,
        voice_source_preset=None,
        base_voice=None,
        design_model=None,
        expire_time=None,
        omit_language_on_synth=omit_language_on_synth,
        sample_preview_path=None,
        style_map_version=2,
        style_map=dict(PREBUILT_STYLE_MAP),
        created_at=now,
        last_used_at=now,
        synthid_watermarked=True,
    )
    local_cfg, _ = _persist_voice_config_and_preview(
        workspace, cfg, preview_bytes=None, overwrite_book_ref=True
    )
    return local_cfg


def adopt_voice(
    workspace: Path,
    *,
    voice_id: str,
    model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = "gemini-3.8-flash-tts",
    language: str = "en-US",
    display_name: str | None = None,
    omit_language_on_synth: bool = False,
    force: bool = False,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> VoiceConfig:
    """Adopt an already-stored Gemini Voice Design ID via ``voices.get()`` ($0 creation cost)."""
    bare_id = _normalize_bare_voice_id(voice_id)
    if not bare_id.startswith("voice_"):
        raise PreFlightValidationError(
            f"--adopt-voice-id requires a stored voice ID starting with 'voice_', got {voice_id!r}."
        )

    existing, _ = _find_existing_voice_config(workspace)
    if existing is not None and not force and existing.voice_id != bare_id:
        raise PreFlightValidationError(
            f"Existing voice configuration is locked to {existing.voice_id!r}; "
            f"pass --force to adopt {bare_id!r}."
        )

    api_client = client or make_gemini_client(timeout_ms=120_000)
    try:
        remote = _call_with_transport_retry(
            lambda: api_client.voices.get(id=bare_id),
            sleep_fn=sleep_fn,
        )
    except Exception as exc:
        if _is_not_found_error(exc):
            raise ConfigError(
                f"Stored voice {bare_id!r} not found (404). "
                "Run --list-voices to inspect available voices."
            ) from exc
        raise

    remote_display = _extract_attr_or_key(remote, "display_name")
    resolved_display = display_name or (str(remote_display) if remote_display else bare_id)

    prompted = _extract_attr_or_key(remote, "prompted")
    raw_prompt = _extract_attr_or_key(prompted, "input")
    design_prompt = str(raw_prompt) if raw_prompt else None
    raw_base = _extract_attr_or_key(prompted, "base_voice")
    base_voice = _normalize_bare_voice_id(str(raw_base)) if raw_base else None

    expire_time = _parse_optional_datetime(_extract_attr_or_key(remote, "expire_time"))
    raw_design_model = _extract_attr_or_key(remote, "model")
    design_model = str(raw_design_model) if raw_design_model else None
    remote_lang = _extract_attr_or_key(remote, "language_code")
    resolved_language = str(remote_lang) if remote_lang else language
    source_preset = _infer_voice_source_preset(design_prompt, resolved_display)

    preview_bytes: bytes | None = None
    sample_audio = _extract_attr_or_key(remote, "sample_audio")
    sample_data = _extract_attr_or_key(sample_audio, "data")
    sample_mime = _extract_attr_or_key(sample_audio, "mime_type")
    if sample_data:
        preview_bytes, _ = decode_and_normalize_wav(sample_data, mime_type=sample_mime)

    now = datetime.now(UTC)
    cfg = VoiceConfig(
        schema_version="2.0",
        mode="designed",
        model=model,
        voice_id=bare_id,
        display_name=resolved_display,
        language=resolved_language,
        design_prompt=design_prompt,
        voice_source_preset=source_preset,
        base_voice=base_voice,
        design_model=design_model,
        expire_time=expire_time,
        omit_language_on_synth=omit_language_on_synth,
        sample_preview_path=None,
        style_map_version=2,
        style_map=dict(DESIGNED_STYLE_MAP),
        created_at=now,
        last_used_at=now,
        synthid_watermarked=True,
    )
    local_cfg, _ = _persist_voice_config_and_preview(
        workspace, cfg, preview_bytes=preview_bytes, overwrite_book_ref=True
    )
    return local_cfg


def resolve_voice_config(
    workspace: Path,
    *,
    model_override: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] | None = None,
    voice_preset_override: str | None = None,
    dry_run: bool = False,
    auto_design_default: bool = True,
    force: bool = False,
    client: Any | None = None,
) -> VoiceConfig:
    """Resolve voice config with book-root inheritance & automatic Whiteboard Peer default."""
    local_cfg_path = workspace / "03_audio" / "voice_config.json"

    cfg: VoiceConfig | None = None
    if local_cfg_path.is_file():
        loaded, needs_upgrade = _load_and_maybe_upgrade_voice_config(local_cfg_path)
        if voice_preset_override and loaded.voice_id != voice_preset_override:
            if not force:
                raise PreFlightValidationError(
                    f"Workspace is locked to voice {loaded.voice_id!r} ({loaded.mode}); "
                    f"pass --force to override with --voice {voice_preset_override!r}."
                )
            cfg = None
        else:
            cfg = loaded
            if needs_upgrade and not dry_run:
                schemas.save_json_atomic(local_cfg_path, cfg)
    else:
        bm_path = _resolve_book_memory_path(workspace)
        if bm_path.is_file():
            inherited_path: Path | None = None
            backfill_ref = False
            try:
                bm = schemas.load_book_memory(bm_path)
                if bm.voice_config_ref:
                    cand = (bm_path.parent / bm.voice_config_ref).resolve()
                    if cand.is_file():
                        inherited_path = cand
                if inherited_path is None:
                    direct_book_cfg = (bm_path.parent / "voice_config.json").resolve()
                    if direct_book_cfg.is_file():
                        inherited_path = direct_book_cfg
                        backfill_ref = True
            except (OSError, ValueError, ValidationError) as exc:
                logger.warning("Could not inherit voice_config_ref from book_memory: %s", exc)

            if inherited_path is not None:
                try:
                    loaded, needs_upgrade = _load_and_maybe_upgrade_voice_config(inherited_path)
                    if voice_preset_override and loaded.voice_id != voice_preset_override:
                        if not force:
                            raise PreFlightValidationError(
                                f"Book voice is locked to {loaded.voice_id!r} ({loaded.mode}); "
                                f"pass --force to override with --voice {voice_preset_override!r}."
                            )
                        cfg = None
                    else:
                        if (
                            needs_upgrade
                            and not dry_run
                            and inherited_path == (bm_path.parent / "voice_config.json").resolve()
                        ):
                            schemas.save_json_atomic(inherited_path, loaded)
                        cfg = _mirror_inherited_voice(
                            workspace, inherited_path, loaded, dry_run=dry_run
                        )
                        if backfill_ref and not dry_run:
                            _record_voice_ref_in_book_memory(
                                workspace, inherited_path, overwrite=False
                            )
                        logger.info("Inherited voice_config.json from %s", inherited_path)
                except PreFlightValidationError:
                    raise
                except (OSError, ValueError, ValidationError) as exc:
                    logger.warning("Could not load inherited voice_config.json: %s", exc)

    if cfg is None:
        default_model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = (
            model_override or "gemini-3.8-flash-tts"
        )
        proj_path = workspace / "project.json"
        if model_override is None and proj_path.is_file():
            try:
                proj = schemas.load_project_manifest(proj_path)
                default_model = proj.config.tts_model
            except (OSError, ValueError, ValidationError) as exc:
                logger.debug("Using default TTS model (project.json unreadable): %s", exc)

        if voice_preset_override is not None:
            if dry_run:
                cfg = VoiceConfig(
                    schema_version="2.0",
                    mode="prebuilt",
                    model=default_model,
                    voice_id=voice_preset_override,
                    display_name=CURATED_PREBUILT_VOICES.get(
                        voice_preset_override, f"{voice_preset_override} (Narrator)"
                    ),
                    style_map_version=2,
                    style_map=dict(PREBUILT_STYLE_MAP),
                )
            else:
                cfg = bootstrap_voice(
                    workspace,
                    voice_preset=voice_preset_override,
                    model=default_model,
                    force=force,
                )
        elif dry_run:
            # Never call voices.create() AND never lock a fallback config to disk during --dry-run.
            cfg = VoiceConfig(
                schema_version="2.0",
                mode="prebuilt",
                model=default_model,
                voice_id=DEFAULT_PREBUILT_VOICE,
                display_name=CURATED_PREBUILT_VOICES[DEFAULT_PREBUILT_VOICE],
                style_map_version=2,
                style_map=dict(PREBUILT_STYLE_MAP),
            )
        elif auto_design_default:
            can_auto_design = (
                hasattr(client, "voices")
                if client is not None
                else bool(os.environ.get("GEMINI_API_KEY", "").strip())
            )
            if can_auto_design:
                cfg = bootstrap_voice(
                    workspace,
                    voice_design_preset=DEFAULT_VOICE_DESIGN_PRESET,
                    model=default_model,
                    client=client,
                )
            else:
                logger.info(
                    "No GEMINI_API_KEY or Voices client available; falling back to prebuilt %s.",
                    DEFAULT_PREBUILT_VOICE,
                )
                cfg = bootstrap_voice(
                    workspace,
                    voice_preset=DEFAULT_PREBUILT_VOICE,
                    model=default_model,
                )
        else:
            cfg = bootstrap_voice(
                workspace,
                voice_preset=DEFAULT_PREBUILT_VOICE,
                model=default_model,
            )

    if model_override is not None and cfg.model != model_override:
        cfg = cfg.model_copy(update={"model": model_override})

    return cfg


def list_stored_voices(
    *,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> dict[str, Any]:
    """Paginate stored Gemini Voice Design resources and report 200-voice quota usage."""
    api_client = client or make_gemini_client(timeout_ms=120_000)
    stored: list[dict[str, Any]] = []
    page_token: str | None = None

    for _ in range(20):
        list_kwargs: dict[str, Any] = {
            "type_": ["prompted", "replicated"],
            "page_size": 100,
        }
        if page_token:
            list_kwargs["page_token"] = page_token
        resp = _call_with_transport_retry(
            lambda kw=list_kwargs: api_client.voices.list(**kw),
            sleep_fn=sleep_fn,
        )
        for v in _extract_attr_or_key(resp, "voices") or []:
            raw_id = str(_extract_attr_or_key(v, "id") or "")
            prompted = _extract_attr_or_key(v, "prompted")
            raw_base = _extract_attr_or_key(prompted, "base_voice")
            exp_dt = _parse_optional_datetime(_extract_attr_or_key(v, "expire_time"))
            stored.append(
                {
                    "id": _normalize_bare_voice_id(raw_id),
                    "display_name": _extract_attr_or_key(v, "display_name"),
                    "type": _extract_attr_or_key(v, "type"),
                    "expire_time": exp_dt.isoformat() if exp_dt else None,
                    "base_voice": _normalize_bare_voice_id(str(raw_base)) if raw_base else None,
                }
            )
        next_token = _extract_attr_or_key(resp, "next_page_token")
        if not next_token:
            break
        page_token = str(next_token)

    return {
        "status": "ok",
        "stored_count": len(stored),
        "quota_limit": STORED_VOICE_QUOTA_LIMIT,
        "quota_usage": f"{len(stored)}/{STORED_VOICE_QUOTA_LIMIT}",
        "stored_voices": stored,
        "voice_design_presets": {
            k: {
                "display_name": v["display_name"],
                "gender": v["gender"],
                "language_code": v["language_code"],
                "description": v["description"],
            }
            for k, v in VOICE_DESIGN_PRESETS.items()
        },
        "curated_prebuilt_voices": dict(CURATED_PREBUILT_VOICES),
    }


def delete_stored_voice(
    voice_id: str,
    *,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> dict[str, Any]:
    """Delete a stored Gemini Voice Design resource by bare ID (strips ``voices/`` prefix)."""
    bare_id = _normalize_bare_voice_id(voice_id)
    if not bare_id:
        raise PreFlightValidationError("--delete-voice requires a non-empty voice ID.")
    api_client = client or make_gemini_client(timeout_ms=120_000)
    _call_with_transport_retry(
        lambda: api_client.voices.delete(id=bare_id),
        sleep_fn=sleep_fn,
    )
    return {
        "status": "ok",
        "deleted_voice_id": bare_id,
    }


def audition_voice(
    workspace: Path,
    voice_cfg: VoiceConfig,
    audition_text: str,
    *,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> dict[str, Any]:
    """Synthesize a single audition clip to ``03_audio/voice_audition.wav`` and report WPM."""
    tts_clean, clean_words, _, _ = extract_anchors_and_validate_text(
        audition_text, "voice_audition"
    )
    api_client = client or make_gemini_client(timeout_ms=120_000)
    wav_bytes, stats = synthesize_tts_unary(
        api_client,
        voice_cfg=voice_cfg,
        tts_text_clean=tts_clean,
        resolved_style=voice_cfg.resolve_style("exposition"),
        mode="standard",
        sleep_fn=sleep_fn,
    )
    out_path = workspace / "03_audio" / "voice_audition.wav"
    _save_bytes_atomic(out_path, wav_bytes)
    word_count = len(clean_words)
    chunk_wpm = round(word_count / (stats.duration_s / 60.0), 2) if stats.duration_s > 0 else 0.0
    active_wpm = (
        round(word_count / (stats.active_speech_s / 60.0), 2) if stats.active_speech_s > 0 else 0.0
    )
    return {
        "audition_wav_path": "03_audio/voice_audition.wav",
        "duration_s": round(stats.duration_s, 3),
        "chunk_wpm": chunk_wpm,
        "active_wpm": active_wpm,
    }


# ---------------------------------------------------------------------------
# Inline Tag Allowlist Validator & `<anchor id="..."/>` Pre-Processor
# ---------------------------------------------------------------------------


def strip_allowed_tags(text: str) -> str:
    """Remove all official Gemini 3.8 inline tags from ``text``."""

    def _replace(match: re.Match[str]) -> str:
        if match.group(0) in OFFICIAL_ALLOWED_TAGS:
            return " "
        return match.group(0)

    cleaned = ANGLE_TAG_RE.sub(_replace, text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def tokenize_spoken_words(text: str) -> list[str]:
    """Tokenize tag-stripped spoken prose into whitespace-delimited words."""
    stripped = strip_allowed_tags(text)
    return [tok for tok in stripped.split() if tok]


def extract_anchors_and_validate_text(
    spoken_text: str,
    beat_id: str,
    *,
    allow_extended_tags: bool = False,
) -> tuple[str, list[str], list[AnchorRef], list[InlineTagRef]]:
    """Strip ``<anchor id="..."/>`` tags and strictly validate ``spoken_text``.

    Raises ``PreFlightValidationError`` on any banned tag, malformed anchor,
    SSML, legacy bracket syntax, raw LaTeX/math glyph, or stray angle bracket.
    """
    if not spoken_text or not spoken_text.strip():
        raise PreFlightValidationError(f"[{beat_id}] spoken_text must be non-empty.")

    # Step 1: Validate & extract <anchor id="..."/> sequentially
    anchors: list[AnchorRef] = []
    valid_spans: set[tuple[int, int]] = set()
    for match in ANCHOR_RE.finditer(spoken_text):
        valid_spans.add((match.start(), match.end()))
        prefix_raw = spoken_text[: match.start()]
        prefix_no_anchors = ANCHOR_RE.sub(" ", prefix_raw)
        clean_word_idx = len(tokenize_spoken_words(prefix_no_anchors))
        anchors.append(
            AnchorRef(
                anchor_id=match.group(1),
                beat_id=beat_id,
                clean_word_idx=clean_word_idx,
            )
        )

    # Reject malformed <anchor ...> tags (e.g. uppercase id or missing self-closing slash)
    for bad_anchor in ANY_ANCHOR_LIKE_RE.finditer(spoken_text):
        if (bad_anchor.start(), bad_anchor.end()) not in valid_spans:
            raise PreFlightValidationError(
                f"[{beat_id}] Malformed anchor tag {bad_anchor.group(0)!r}; "
                'expected <anchor id="[a-z0-9_]+"/>.'
            )

    tts_text_clean = re.sub(r"\s{2,}", " ", ANCHOR_RE.sub(" ", spoken_text)).strip()

    # Step 2: Hard Rejection Rules
    if LONG_PAUSE_RE.search(tts_text_clean):
        raise PreFlightValidationError(
            f"[{beat_id}] Use storyboard visual_hold_s / pause_and_ponder instead of "
            "<long pause> (imprecise ~2.2s, bills 25 tok/s, triggers Flash-Lite bug #217206)."
        )

    ssml_match = SSML_TAG_RE.search(tts_text_clean)
    if ssml_match:
        raise PreFlightValidationError(
            f"[{beat_id}] SSML/closing tags are banned in Gemini 3.8 TTS: {ssml_match.group(0)!r}."
        )

    bracket_match = BRACKET_CUE_RE.search(tts_text_clean)
    if bracket_match:
        raise PreFlightValidationError(
            f"[{beat_id}] Legacy [bracket] cue syntax is banned in Gemini 3.8 TTS: "
            f"{bracket_match.group(0)!r}."
        )

    prefix_match = STAGE_DIRECTION_PREFIX_RE.search(tts_text_clean)
    if prefix_match:
        raise PreFlightValidationError(
            f"[{beat_id}] Prose stage-direction prefix banned: {prefix_match.group(0)!r}. "
            "Use storyboard audio_track.style_cue instead."
        )

    # Step 3: Strict Official Tag Allowlist & Inline Tag Positions
    allowed_set = OFFICIAL_ALLOWED_TAGS if allow_extended_tags else LECTURE_SAFE_TAGS
    inline_tags: list[InlineTagRef] = []
    for tag_match in ANGLE_TAG_RE.finditer(tts_text_clean):
        tag_str = tag_match.group(0)
        if tag_str not in OFFICIAL_ALLOWED_TAGS:
            raise PreFlightValidationError(
                f"[{beat_id}] Unknown or disallowed inline tag {tag_str!r}. "
                f"Allowed tags: {sorted(allowed_set)}."
            )
        if tag_str not in allowed_set:
            raise PreFlightValidationError(
                f"[{beat_id}] Tag {tag_str!r} is outside the default lecture-safe set "
                f"{sorted(LECTURE_SAFE_TAGS)} (pass --allow-extended-tags to opt in)."
            )
        prefix_words = tokenize_spoken_words(tts_text_clean[: tag_match.start()])
        tag_inner_words = tuple(
            w for w in re.sub(r"[^a-z0-9\s]", " ", tag_str[1:-1].lower()).split() if w
        )
        inline_tags.append(
            InlineTagRef(
                tag=tag_str,
                words=tag_inner_words,
                clean_word_idx=len(prefix_words),
            )
        )

    # Step 4: Stray Angle-Bracket & Raw LaTeX/Math Check on tag-stripped prose
    stripped_prose = strip_allowed_tags(tts_text_clean)
    if "<" in stripped_prose or ">" in stripped_prose:
        raise PreFlightValidationError(
            f"[{beat_id}] Stray '<' or '>' character found in spoken_text; "
            "unescaped angle brackets break Gemini 3.8 tag parsing."
        )

    latex_match = RAW_LATEX_RE.search(stripped_prose)
    if latex_match:
        raise PreFlightValidationError(
            f"[{beat_id}] Raw LaTeX/math glyph found in spoken_text: {latex_match.group(0)!r}. "
            "Spell out mathematics in spoken_text and keep symbols in caption_text."
        )

    clean_words = tokenize_spoken_words(tts_text_clean)
    if not clean_words:
        raise PreFlightValidationError(
            f"[{beat_id}] spoken_text has zero spoken words after stripping tags/anchors."
        )

    return tts_text_clean, clean_words, anchors, inline_tags


# ---------------------------------------------------------------------------
# Goldilocks Chunking & Canonical SHA-256 Cache Key
# ---------------------------------------------------------------------------


def _split_sentences_balanced(text: str, target_max_words: int = 140) -> list[str]:
    """Split oversized prose (>165w) cleanly at sentence boundaries into balanced chunks."""
    sentences = [s.strip() for s in SENTENCE_BOUNDARY_RE.split(text.strip()) if s.strip()]
    if len(sentences) <= 1:
        # Fallback: split near midpoint on whitespace
        words = text.split()
        mid = len(words) // 2
        return [" ".join(words[:mid]), " ".join(words[mid:])]

    total_words = sum(len(tokenize_spoken_words(s)) for s in sentences)
    num_parts = max(2, math.ceil(total_words / target_max_words))
    target_per_part = total_words / num_parts

    parts: list[str] = []
    current: list[str] = []
    current_words = 0
    for idx, sent in enumerate(sentences):
        sent_words = len(tokenize_spoken_words(sent))
        remaining_parts = num_parts - len(parts)
        remaining_sents = len(sentences) - idx
        if (
            current
            and remaining_parts > 1
            and (
                current_words + sent_words > target_max_words
                or (
                    current_words >= target_per_part * 0.75
                    and abs((current_words + sent_words) - target_per_part)
                    > abs(current_words - target_per_part)
                    and remaining_sents >= remaining_parts
                )
            )
        ):
            parts.append(" ".join(current))
            current = [sent]
            current_words = sent_words
        else:
            current.append(sent)
            current_words += sent_words
    if current:
        parts.append(" ".join(current))
    return parts


def _finalize_prepared_chunk(
    scene_id: str,
    chunk_id: str,
    style_cue: schemas.StyleCue,
    beats: list[PreparedBeat],
    voice_cfg: VoiceConfig,
) -> PreparedChunk:
    resolved_style = voice_cfg.resolve_style(style_cue)
    joined_clean_text = " ".join(pb.tts_text_clean for pb in beats)
    clean_words: list[str] = []
    beat_word_spans: list[tuple[int, int]] = []
    anchors: list[AnchorRef] = []
    inline_tags: list[InlineTagRef] = []

    offset = 0
    for pb in beats:
        start_idx = offset
        clean_words.extend(pb.clean_words)
        end_idx = len(clean_words)
        beat_word_spans.append((start_idx, end_idx))
        for anc in pb.anchors:
            anchors.append(
                AnchorRef(
                    anchor_id=anc.anchor_id,
                    beat_id=anc.beat_id,
                    clean_word_idx=start_idx + anc.clean_word_idx,
                )
            )
        for tag in pb.inline_tags:
            inline_tags.append(
                InlineTagRef(
                    tag=tag.tag,
                    words=tag.words,
                    clean_word_idx=start_idx + tag.clean_word_idx,
                )
            )
        offset = end_idx

    if len(clean_words) < 10:
        logger.warning(
            "Chunk %s in %s has only %d words (<10w); short fragments risk prosody artifacts.",
            chunk_id,
            scene_id,
            len(clean_words),
        )

    full_hash = schemas.compute_tts_chunk_hash(
        model=voice_cfg.model,
        voice_id=voice_cfg.voice_id,
        language="" if voice_cfg.omit_language_on_synth else voice_cfg.language,
        style=resolved_style,
        tts_text_clean=joined_clean_text,
    )
    sh = schemas.short_hash(full_hash)
    return PreparedChunk(
        scene_id=scene_id,
        tts_chunk_id=chunk_id,
        style_cue=style_cue,
        resolved_style=resolved_style,
        beats=beats,
        tts_text_clean=joined_clean_text,
        clean_words=clean_words,
        beat_word_spans=beat_word_spans,
        anchors=anchors,
        inline_tags=inline_tags,
        full_hash=full_hash,
        short_hash=sh,
        wav_rel_path=f"03_audio/{scene_id}/{sh}.wav",
        qa_rel_path=f"03_audio/{scene_id}/{sh}.qa.json",
    )


def prepare_scene_chunks(
    scene: schemas.StoryboardScene,
    voice_cfg: VoiceConfig,
    *,
    allow_extended_tags: bool = False,
) -> list[PreparedChunk]:
    """Validate beats, assert unique scene anchors, and group into Goldilocks chunks."""
    seen_anchors: set[str] = set()
    prepared_beats: list[PreparedBeat] = []
    for beat in scene.beats:
        tts_clean, words, anchors, tags = extract_anchors_and_validate_text(
            beat.audio_track.spoken_text,
            beat.beat_id,
            allow_extended_tags=allow_extended_tags,
        )
        for anc in anchors:
            if anc.anchor_id in seen_anchors:
                raise PreFlightValidationError(
                    f"[{scene.scene_id}] Duplicate anchor_id {anc.anchor_id!r} in beat "
                    f"{beat.beat_id}."
                )
            seen_anchors.add(anc.anchor_id)
        prepared_beats.append(
            PreparedBeat(
                beat=beat,
                tts_text_clean=tts_clean,
                clean_words=words,
                anchors=anchors,
                inline_tags=tags,
            )
        )

    # Group contiguous beats sharing (tts_chunk_id, style_cue)
    raw_groups: list[tuple[str, schemas.StyleCue, list[PreparedBeat]]] = []
    for pb in prepared_beats:
        cid = pb.beat.tts_chunk_id
        sc = pb.beat.audio_track.style_cue
        if raw_groups and raw_groups[-1][0] == cid and raw_groups[-1][1] == sc:
            raw_groups[-1][2].append(pb)
        else:
            raw_groups.append((cid, sc, [pb]))

    # Disambiguate chunk IDs when style switches or non-contiguous runs split a chunk_id
    id_counts: dict[str, int] = {}
    for cid, _, _ in raw_groups:
        id_counts[cid] = id_counts.get(cid, 0) + 1
    id_seen: dict[str, int] = {}

    chunks: list[PreparedChunk] = []
    for base_cid, style_cue, group_beats in raw_groups:
        if id_counts[base_cid] > 1:
            idx = id_seen.get(base_cid, 0) + 1
            id_seen[base_cid] = idx
            eff_cid = f"{base_cid}__s{idx}"
        else:
            eff_cid = base_cid

        total_words = sum(len(pb.clean_words) for pb in group_beats)
        if total_words > 165 and len(group_beats) > 1:
            # Auto-split multi-beat oversized chunk at beat boundaries into balanced <=140w groups
            sub_groups: list[list[PreparedBeat]] = []
            curr: list[PreparedBeat] = []
            curr_w = 0
            for pb in group_beats:
                pw = len(pb.clean_words)
                if curr and curr_w + pw > 140:
                    sub_groups.append(curr)
                    curr = [pb]
                    curr_w = pw
                else:
                    curr.append(pb)
                    curr_w += pw
            if curr:
                sub_groups.append(curr)
            for s_idx, sg in enumerate(sub_groups, start=1):
                chunks.append(
                    _finalize_prepared_chunk(
                        scene.scene_id,
                        f"{eff_cid}__p{s_idx}" if len(sub_groups) > 1 else eff_cid,
                        style_cue,
                        sg,
                        voice_cfg,
                    )
                )
        else:
            chunks.append(
                _finalize_prepared_chunk(
                    scene.scene_id,
                    eff_cid,
                    style_cue,
                    group_beats,
                    voice_cfg,
                )
            )
    return chunks


# ---------------------------------------------------------------------------
# RIFF WAV Direct Write & Acoustic Inspection (Zero Double-WAV Bug)
# ---------------------------------------------------------------------------


def inspect_wav_acoustics(wav_bytes: bytes) -> WavAcousticStats:
    """Validate 24 kHz mono 16-bit RIFF WAV and compute acoustic QA metrics."""
    if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        raise ValueError("Invalid WAV bytes: missing RIFF/WAVE header.")

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        nframes = wf.getnframes()
        raw_frames = wf.readframes(nframes)

    if channels != 1 or sampwidth != 2 or sample_rate != TARGET_SAMPLE_RATE:
        raise ValueError(
            f"Unexpected WAV format: {sample_rate}Hz {channels}ch {sampwidth * 8}-bit "
            f"(expected {TARGET_SAMPLE_RATE}Hz 1ch 16-bit)."
        )
    if nframes <= 0 or len(raw_frames) < nframes * 2:
        raise ValueError("WAV contains zero audio frames.")

    samples = array.array("h")
    samples.frombytes(raw_frames[: nframes * 2])
    if sys.byteorder == "big":
        samples.byteswap()

    duration_s = nframes / float(sample_rate)

    # Peak & consecutive clipping check (abs(sample) >= 31690 / > -0.3 dBFS)
    peak_abs = 0
    max_consec_clip = 0
    curr_clip = 0
    for s in samples:
        a = -s if s < 0 else s
        peak_abs = max(peak_abs, a)
        if a >= 31690:
            curr_clip += 1
            max_consec_clip = max(max_consec_clip, curr_clip)
        else:
            curr_clip = 0

    peak_dbfs = 20.0 * math.log10(peak_abs / 32768.0) if peak_abs > 0 else -120.0

    # 20 ms frame energy analysis (480 samples @ 24 kHz)
    frame_len = max(1, int(sample_rate * 0.02))
    frame_step_s = frame_len / float(sample_rate)
    frame_active: list[bool] = []
    frame_rms_dbfs_list: list[float] = []
    active_sq_sum = 0.0
    active_sample_count = 0
    total_sq_sum = 0.0

    # -42 dBFS RMS threshold cleanly separates speech from background floor / dead air
    active_rms_linear = 32768.0 * (10.0 ** (-42.0 / 20.0))

    for start in range(0, len(samples), frame_len):
        chunk = samples[start : start + frame_len]
        if not chunk:
            continue
        sq = sum(float(x) * float(x) for x in chunk)
        total_sq_sum += sq
        frame_rms = math.sqrt(sq / len(chunk))
        frame_dbfs = 20.0 * math.log10(frame_rms / 32768.0) if frame_rms > 0.0 else -120.0
        frame_rms_dbfs_list.append(frame_dbfs)
        is_act = frame_rms >= active_rms_linear
        frame_active.append(is_act)
        if is_act:
            active_sq_sum += sq
            active_sample_count += len(chunk)

    # Bridge tiny intra-word plosive gaps <= 160 ms (8 frames) for accurate active_speech_s
    bridged = list(frame_active)
    max_bridge_frames = 8
    idx = 0
    n_fr = len(bridged)
    while idx < n_fr:
        if not bridged[idx]:
            gap_start = idx
            while idx < n_fr and not bridged[idx]:
                idx += 1
            gap_end = idx
            if gap_start > 0 and gap_end < n_fr and (gap_end - gap_start) <= max_bridge_frames:
                for k in range(gap_start, gap_end):
                    bridged[k] = True
        else:
            idx += 1

    active_frame_count = sum(1 for a in bridged if a)
    active_speech_s = min(duration_s, active_frame_count * frame_step_s)
    active_speech_ratio = active_speech_s / duration_s if duration_s > 0 else 0.0

    # Measure longest unprompted internal silence between first and last active frames
    first_active = next((i for i, a in enumerate(frame_active) if a), None)
    last_active = next((i for i in range(len(frame_active) - 1, -1, -1) if frame_active[i]), None)
    max_internal_silence_frames = 0
    if first_active is not None and last_active is not None and last_active > first_active:
        run = 0
        for i in range(first_active, last_active + 1):
            if not frame_active[i]:
                run += 1
                max_internal_silence_frames = max(max_internal_silence_frames, run)
            else:
                run = 0
    max_internal_silence_s = max_internal_silence_frames * frame_step_s

    if active_sample_count > 0:
        rms_linear = math.sqrt(active_sq_sum / active_sample_count)
    else:
        rms_linear = math.sqrt(total_sq_sum / max(1, len(samples)))
    rms_dbfs = 20.0 * math.log10(rms_linear / 32768.0) if rms_linear > 0 else -120.0

    return WavAcousticStats(
        sample_rate=sample_rate,
        channels=channels,
        sampwidth=sampwidth,
        nframes=nframes,
        duration_s=duration_s,
        peak_abs=peak_abs,
        peak_dbfs=peak_dbfs,
        rms_dbfs=rms_dbfs,
        active_speech_s=active_speech_s,
        active_speech_ratio=active_speech_ratio,
        max_consecutive_clipped=max_consec_clip,
        max_internal_silence_s=max_internal_silence_s,
        frame_rms_dbfs=tuple(frame_rms_dbfs_list),
        frame_step_s=frame_step_s,
    )


def _parse_pcm_mime_params(mime_type: str | None) -> tuple[int, int, bool]:
    """Parse ``(sample_rate, channels, big_endian)`` from e.g. ``audio/l16; rate=24000; channels=1``."""
    sr = TARGET_SAMPLE_RATE
    ch = 1
    big_endian = False
    if mime_type:
        m_rate = re.search(r"rate\s*=\s*(\d+)", mime_type, re.IGNORECASE)
        if m_rate:
            sr = max(8_000, int(m_rate.group(1)))
        m_ch = re.search(r"channels\s*=\s*(\d+)", mime_type, re.IGNORECASE)
        if m_ch:
            ch = max(1, min(2, int(m_ch.group(1))))
        if re.search(r"endian(?:ness)?\s*=\s*big", mime_type, re.IGNORECASE):
            big_endian = True
    return sr, ch, big_endian


def decode_and_normalize_wav(
    payload: bytes | str,
    *,
    mime_type: str | None = None,
) -> tuple[bytes, WavAcousticStats]:
    """Decode TTS/preview audio directly without double-wrapping existing RIFF WAVs."""
    raw = base64.b64decode(payload) if isinstance(payload, str) else bytes(payload)
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        wav_bytes = raw
    else:
        sr, ch, big_endian = _parse_pcm_mime_params(mime_type)
        frame_bytes = 2 * ch
        usable_len = (len(raw) // frame_bytes) * frame_bytes
        pcm_bytes = raw[:usable_len]

        samples = array.array("h")
        samples.frombytes(pcm_bytes)
        need_swap = (big_endian and sys.byteorder == "little") or (
            not big_endian and sys.byteorder == "big"
        )
        if need_swap:
            samples.byteswap()

        if ch == 2:
            samples = array.array(
                "h",
                ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples) - 1, 2)),
            )

        if sr != TARGET_SAMPLE_RATE and len(samples) > 0:
            src_len = len(samples)
            dst_len = max(1, round(src_len * TARGET_SAMPLE_RATE / float(sr)))
            resampled = array.array("h")
            scale = sr / float(TARGET_SAMPLE_RATE)
            for i in range(dst_len):
                src_pos = i * scale
                lo = int(src_pos)
                if lo >= src_len - 1:
                    resampled.append(samples[src_len - 1])
                else:
                    frac = src_pos - lo
                    val = round(samples[lo] * (1.0 - frac) + samples[lo + 1] * frac)
                    resampled.append(max(-32768, min(32767, val)))
            samples = resampled

        if sys.byteorder == "big":
            samples.byteswap()

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SAMPLE_RATE)
            wf.writeframes(samples.tobytes())
        wav_bytes = buf.getvalue()
        logger.warning(
            "Received headerless PCM (mime_type=%r, sr=%d, ch=%d); normalized once to 24kHz mono s16le WAV.",
            mime_type,
            sr,
            ch,
        )

    stats = inspect_wav_acoustics(wav_bytes)
    return wav_bytes, stats


def concat_pcm_wavs(
    wav_parts: list[bytes], crossfade_ms: float = 15.0
) -> tuple[bytes, list[float]]:
    """Concatenate 24 kHz mono 16-bit WAV parts cleanly, returning (wav_bytes, part_offsets_s)."""
    if len(wav_parts) == 1:
        return wav_parts[0], [0.0]

    part_samples: list[array.array] = []
    for part in wav_parts:
        with wave.open(io.BytesIO(part), "rb") as wf:
            if (
                wf.getnchannels() != 1
                or wf.getsampwidth() != 2
                or wf.getframerate() != TARGET_SAMPLE_RATE
            ):
                raise ValueError("concat_pcm_wavs requires 24kHz mono 16-bit WAV parts.")
            arr = array.array("h")
            arr.frombytes(wf.readframes(wf.getnframes()))
            if sys.byteorder == "big":
                arr.byteswap()
            part_samples.append(arr)

    xfade_n = max(0, int(TARGET_SAMPLE_RATE * crossfade_ms / 1000.0))
    merged = array.array("h", part_samples[0])
    offsets_s: list[float] = [0.0]

    for nxt in part_samples[1:]:
        n_overlap = min(xfade_n, len(merged) // 4, len(nxt) // 4)
        start_sample = len(merged) - n_overlap
        offsets_s.append(start_sample / float(TARGET_SAMPLE_RATE))
        if n_overlap > 0:
            for k in range(n_overlap):
                frac = k / float(n_overlap)
                w_out = math.cos(frac * math.pi * 0.5)
                w_in = math.sin(frac * math.pi * 0.5)
                val = round(merged[start_sample + k] * w_out + nxt[k] * w_in)
                merged[start_sample + k] = max(-32768, min(32767, val))
            merged.extend(nxt[n_overlap:])
        else:
            merged.extend(nxt)

    if sys.byteorder == "big":
        merged.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(TARGET_SAMPLE_RATE)
        wf.writeframes(merged.tobytes())
    return buf.getvalue(), offsets_s


_SPLIT_SILENCE_DBFS: float = -42.0
_SPLIT_HOT_WARN_DBFS: float = -36.0
_PCM16_FULL_SCALE_SQ: float = 32768.0 * 32768.0


def _energy_to_dbfs(energy: float) -> float:
    """Convert mean-square PCM16 sample energy to dBFS (floored at -120.0 dBFS)."""
    if energy <= 0.0:
        return -120.0
    return 10.0 * math.log10(energy / _PCM16_FULL_SCALE_SQ)


def measure_split_rms_dbfs(
    wav_bytes: bytes,
    split_s: float,
    half_window_s: float = 0.025,
) -> float:
    """Measure local RMS level (dBFS) across ``[split_s - half_window_s, split_s + half_window_s]``."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if sr <= 0 or nframes <= 0 or half_window_s <= 0.0:
        return -120.0

    samples = array.array("h")
    samples.frombytes(raw[: nframes * 2])
    if sys.byteorder == "big":
        samples.byteswap()

    lo = max(0, int((split_s - half_window_s) * sr))
    hi = min(len(samples), int((split_s + half_window_s) * sr))
    if hi <= lo:
        return -120.0

    seg = samples[lo:hi]
    energy = sum(float(x) * float(x) for x in seg) / len(seg)
    return _energy_to_dbfs(energy)


def find_rms_valley_s(
    wav_bytes: bytes,
    window_start_s: float,
    window_end_s: float,
    *,
    min_bound_s: float | None = None,
    max_bound_s: float | None = None,
) -> float:
    """Find the centered lowest-RMS 10 ms valley inside ``[window_start_s, window_end_s]``.

    Adaptively widens narrow or speech-drifted ASR boundaries (`best_db > -42 dBFS`,
    quiet run `< 30 ms` / `< 5` 5 ms frames, or clipped quiet run at window edge) first to
    ``[min_bound_s, max_bound_s]`` and then up to ``[mid - 0.65, mid + 0.45]`` so
    late-drifted ASR timestamps snap cleanly back into the true inter-sentence silence
    valley with symmetric breathing room for FFmpeg's 15 ms edge fades.
    """
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if sr <= 0 or nframes <= 0:
        return max(0.0, 0.5 * (window_start_s + window_end_s))

    duration_s = nframes / float(sr)
    mid = max(0.0, min(duration_s, 0.5 * (window_start_s + window_end_s)))
    lo_limit = max(0.0, min_bound_s) if min_bound_s is not None else 0.0
    hi_limit = min(duration_s, max_bound_s) if max_bound_s is not None else duration_s
    if hi_limit <= lo_limit:
        lo_limit, hi_limit = 0.0, duration_s

    eff_start = max(lo_limit, min(duration_s, window_start_s))
    eff_end = min(hi_limit, max(0.0, window_end_s))
    if eff_end - eff_start < 0.12:
        eff_start = max(lo_limit, mid - 0.06)
        eff_end = min(hi_limit, mid + 0.06)
    if eff_end <= eff_start:
        return mid

    samples = array.array("h")
    samples.frombytes(raw[: nframes * 2])
    if sys.byteorder == "big":
        samples.byteswap()

    win_n = max(1, int(sr * 0.01))  # 10 ms = 240 samples @ 24 kHz
    step_n = max(1, win_n // 2)  # 5 ms step
    win_s = win_n / float(sr)

    silence_42_energy = _PCM16_FULL_SCALE_SQ * (10.0 ** (_SPLIT_SILENCE_DBFS / 10.0))
    noise_floor_52_energy = _PCM16_FULL_SCALE_SQ * (10.0 ** (-52.0 / 10.0))

    def _scan_window(lo_s: float, hi_s: float) -> list[tuple[float, float]]:
        start_idx = max(0, min(len(samples) - win_n, int(lo_s * sr)))
        end_idx = max(start_idx + 1, min(len(samples) - win_n + 1, int(hi_s * sr)))
        cands: list[tuple[float, float]] = []
        for pos in range(start_idx, end_idx, step_n):
            seg = samples[pos : pos + win_n]
            if not seg:
                continue
            energy = sum(float(x) * float(x) for x in seg) / len(seg)
            center_s = (pos + win_n * 0.5) / float(sr)
            cands.append((center_s, energy))
        return cands

    # Run tuple: (r_start_idx, r_end_idx, t_start, t_end, dur_s, center_s, edge_dist_s, center_dist_s, min_e)
    def _extract_runs(
        cands: list[tuple[float, float]],
        thresh: float,
    ) -> list[tuple[int, int, float, float, float, float, float, float, float]]:
        runs: list[tuple[int, int, float, float, float, float, float, float, float]] = []
        idx = 0
        n_c = len(cands)
        while idx < n_c:
            if cands[idx][1] <= thresh:
                r0 = idx
                min_e = cands[idx][1]
                while idx < n_c and cands[idx][1] <= thresh:
                    min_e = min(min_e, cands[idx][1])
                    idx += 1
                r1 = idx - 1
                t0, t1 = cands[r0][0], cands[r1][0]
                dur_s = (t1 - t0) + win_s
                center_s = 0.5 * (t0 + t1)
                edge_dist = 0.0 if t0 <= mid <= t1 else min(abs(mid - t0), abs(mid - t1))
                runs.append(
                    (r0, r1, t0, t1, dur_s, center_s, edge_dist, abs(center_s - mid), min_e)
                )
            else:
                idx += 1
        return runs

    candidates = _scan_window(eff_start, eff_end)
    if not candidates:
        return max(eff_start, min(eff_end, 0.5 * (eff_start + eff_end)))

    best_energy = min(e for _, e in candidates)
    best_db = _energy_to_dbfs(best_energy)
    init_runs_42 = _extract_runs(candidates, silence_42_energy)
    longest_init_frames = max((r[1] - r[0] + 1 for r in init_runs_42), default=0)
    touches_clipped_edge = any(
        (r[0] == 0 and eff_start > lo_limit + 1e-4)
        or (r[1] == len(candidates) - 1 and eff_end < hi_limit - 1e-4)
        for r in init_runs_42
    )

    # Adaptive silent-valley expansion when initial window lacks a clean >= 30ms silence
    # (or when the silence run is truncated at the narrow initial-window boundary).
    if best_db > _SPLIT_SILENCE_DBFS or longest_init_frames < 5 or touches_clipped_edge:
        eff_start, eff_end = lo_limit, hi_limit
        candidates = _scan_window(eff_start, eff_end)
        if candidates:
            best_energy = min(e for _, e in candidates)
            best_db = _energy_to_dbfs(best_energy)
            bound_runs_42 = _extract_runs(candidates, silence_42_energy)
            longest_bound_frames = max((r[1] - r[0] + 1 for r in bound_runs_42), default=0)
        else:
            longest_bound_frames = 0

        # Second-stage rescue when ASR word bounds themselves drifted past the pause (> 150ms)
        if best_db > _SPLIT_SILENCE_DBFS or longest_bound_frames < 5:
            exp_lo = max(0.0, min(lo_limit, mid - 0.65))
            exp_hi = min(duration_s, max(hi_limit, mid + 0.45))
            if exp_lo < eff_start - 1e-4 or exp_hi > eff_end + 1e-4:
                eff_start, eff_end = exp_lo, exp_hi
                candidates = _scan_window(eff_start, eff_end)
                if candidates:
                    best_energy = min(e for _, e in candidates)

    if not candidates:
        return max(eff_start, min(eff_end, 0.5 * (eff_start + eff_end)))

    # Smart valley selection: prefer a genuine inter-sentence silence closest to `mid`
    # rather than a short intra-word stop closure or a distant breath.
    quiet_thresh = max(best_energy * 2.5, silence_42_energy)
    runs = [r for r in _extract_runs(candidates, quiet_thresh) if r[4] >= 0.025]
    if not runs:
        fallback_thresh = max(best_energy * 2.0, noise_floor_52_energy)
        runs = _extract_runs(candidates, fallback_thresh)

    if runs:
        near_inter_sentence = [r for r in runs if r[4] >= 0.080 and r[6] <= 0.30]
        if near_inter_sentence:
            pool = near_inter_sentence
        else:
            runs_40ms = [r for r in runs if r[4] >= 0.040]
            pool = runs_40ms if runs_40ms else runs
        min_edge_dist = min(r[6] for r in pool)
        close_pool = [r for r in pool if r[6] <= min_edge_dist + 0.025]
        chosen = min(close_pool, key=lambda r: (-r[4], r[7], r[8]))
        best_center = chosen[5]
    else:
        best_center = min(candidates, key=lambda item: item[1])[0]

    return max(eff_start, min(eff_end, best_center))


# ---------------------------------------------------------------------------
# Text Normalization, Glossary Equivalence & 5-Point Audio QA Gate
# ---------------------------------------------------------------------------


def build_glossary_alias_map(pronunciation_glossary: dict[str, str]) -> dict[str, str]:
    """Build normalized equivalence aliases mapping phonetic spellings to canonical keys."""
    aliases: dict[str, str] = {}
    for canonical, phonetic in pronunciation_glossary.items():
        c_norm = _basic_clean_phrase(canonical)
        p_norm = _basic_clean_phrase(phonetic)
        if c_norm and p_norm and c_norm != p_norm:
            aliases[p_norm] = c_norm
            # Also map individual distinctive tokens when both are single tokens
            if " " not in p_norm and " " not in c_norm:
                aliases[p_norm] = c_norm
    return aliases


def _basic_clean_phrase(text: str) -> str:
    s = text.lower().strip()
    for sym, word in _SYMBOL_EQUIV.items():
        s = s.replace(sym, f" {word} ")
    s = s.replace("-", " ").replace("—", " ").replace("–", " ")
    s = re.sub(r"[^a-z0-9'\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _int_to_words(n: int) -> list[str]:
    """Convert a non-negative integer into canonical spoken English words."""
    if n < 0:
        return ["minus", *_int_to_words(-n)]
    if n < 20:
        return [_ONES_WORDS[n]]
    if n < 100:
        tens = _TENS_WORDS[n // 10]
        rem = n % 10
        return [tens, _ONES_WORDS[rem]] if rem else [tens]
    if n < 1000:
        head = [_ONES_WORDS[n // 100], "hundred"]
        rem = n % 100
        return head + _int_to_words(rem) if rem else head
    if n < 1_000_000:
        head = _int_to_words(n // 1000) + ["thousand"]
        rem = n % 1000
        return head + _int_to_words(rem) if rem else head
    if n < 1_000_000_000:
        head = _int_to_words(n // 1_000_000) + ["million"]
        rem = n % 1_000_000
        return head + _int_to_words(rem) if rem else head
    return [_DIGIT_WORDS[d] for d in str(n)]


def _expand_decimal_match(match: re.Match[str]) -> str:
    int_words = _int_to_words(int(match.group(1)))
    frac_words = [_DIGIT_WORDS[d] for d in match.group(2)]
    return " ".join([*int_words, "point", *frac_words])


def _expand_leading_decimal_match(match: re.Match[str]) -> str:
    frac_words = [_DIGIT_WORDS[d] for d in match.group(1)]
    return " ".join(["point", *frac_words])


def normalize_token_to_words(
    token: str,
    aliases: dict[str, str] | None = None,
) -> list[str]:
    """Normalize a single spoken or ASR token into canonical comparison word(s)."""
    s = token.lower().strip()
    if not s:
        return []
    for sym, word in _SYMBOL_EQUIV.items():
        if sym in s:
            s = s.replace(sym, f" {word} ")
    # Collapse thousand-separator commas inside numerals ("1,250" -> "1250")
    s = _COMMA_INT_RE.sub("", s)
    # Expand contractions before stripping punctuation; preserve leading '.' for ".6"
    cleaned = re.sub(r"^[^a-z0-9.]+|[^a-z0-9']+$", "", s)
    if cleaned in _CONTRACTION_MAP:
        s = _CONTRACTION_MAP[cleaned]
    elif cleaned.endswith("'s") and len(cleaned) > 2:
        # Keep possessive stem consistent ("cohen's" -> "cohens")
        s = cleaned[:-2] + "s"
    else:
        s = cleaned

    # Expand decimals before punctuation stripping ("0.85" -> "zero point eight five")
    s = _DECIMAL_RE.sub(_expand_decimal_match, s)
    s = _LEADING_DECIMAL_RE.sub(_expand_leading_decimal_match, s)

    s = s.replace("-", " ").replace("'", "")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    parts: list[str] = []
    for part in s.split():
        if part.isdigit():
            parts.extend(_int_to_words(int(part)))
        elif part in _ORDINAL_WORDS:
            parts.extend(_ORDINAL_WORDS[part].split())
        else:
            parts.append(part)

    if aliases and parts:
        joined = " ".join(parts)
        if joined in aliases:
            return aliases[joined].split()
        mapped: list[str] = []
        for p in parts:
            if p in aliases:
                mapped.extend(aliases[p].split())
            else:
                mapped.append(p)
        return mapped
    return parts


def normalize_word_sequence(
    words: list[str],
    aliases: dict[str, str] | None = None,
) -> list[str]:
    """Normalize a list of words into flat canonical tokens with multi-word alias rewrite."""
    flat: list[str] = []
    for w in words:
        flat.extend(normalize_token_to_words(w, aliases=aliases))

    if not aliases:
        return flat

    # Apply multi-word phrase aliases (longest first)
    multi = sorted(
        ((k.split(), v.split()) for k, v in aliases.items() if " " in k),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    if not multi:
        return flat

    out: list[str] = []
    i = 0
    n = len(flat)
    while i < n:
        matched = False
        for src_seq, dst_seq in multi:
            m = len(src_seq)
            if i + m <= n and flat[i : i + m] == src_seq:
                out.extend(dst_seq)
                i += m
                matched = True
                break
        if not matched:
            out.append(flat[i])
            i += 1
    return out


def compute_token_wer(expected_tokens: list[str], asr_tokens: list[str]) -> float:
    """Compute token-level Levenshtein WER ``(S + D + I) / max(1, N)``."""
    n = len(expected_tokens)
    m = len(asr_tokens)
    if n == 0:
        return 0.0 if m == 0 else 1.0
    prev = list(range(m + 1))
    curr = [0] * (m + 1)
    for i in range(1, n + 1):
        curr[0] = i
        e_tok = expected_tokens[i - 1]
        for j in range(1, m + 1):
            cost = 0 if e_tok == asr_tokens[j - 1] else 1
            curr[j] = min(
                prev[j] + 1,  # deletion
                curr[j - 1] + 1,  # insertion
                prev[j - 1] + cost,  # substitution
            )
        prev, curr = curr, prev
    return prev[m] / float(max(1, n))


def _detect_trailing_repeat(
    expected_norm: list[str],
    asr_norm: list[str],
) -> tuple[bool, str | None]:
    """Check #4: hallmarked trailing phrase repetition or hallucinated tail."""
    if expected_norm and len(asr_norm) > 1.25 * len(expected_norm):
        return (
            True,
            f"ASR word count ({len(asr_norm)}) exceeds 1.25x expected ({len(expected_norm)}).",
        )

    # Check if final k >= 6 ASR words repeat an earlier window in the last 50% of asr_norm
    n = len(asr_norm)
    if n >= 12:
        half_start = max(0, n // 2 - 6) if n >= 24 else 0
        max_k = min(24, n // 2)
        for k in range(6, max_k + 1):
            tail = asr_norm[n - k : n]
            search_end = n - k
            for start in range(half_start, max(half_start, search_end - k + 1)):
                window = asr_norm[start : start + k]
                ratio = difflib.SequenceMatcher(a=window, b=tail, autojunk=False).ratio()
                if ratio >= 0.85:
                    return (
                        True,
                        (
                            f"Repeated trailing {k}-word phrase detected (similarity={ratio:.2f}): "
                            f"{' '.join(tail)!r}."
                        ),
                    )

    # Check >= 5 unmatched ASR words trailing after final aligned expected word
    if expected_norm and asr_norm:
        opcodes = difflib.SequenceMatcher(a=expected_norm, b=asr_norm, autojunk=False).get_opcodes()
        if opcodes and opcodes[-1][0] == "insert":
            _, _, _, j1, j2 = opcodes[-1]
            trailing_ins = j2 - j1
            if trailing_ins >= 5:
                return (
                    True,
                    (
                        f"{trailing_ins} unmatched ASR words trail after final aligned word: "
                        f"{' '.join(asr_norm[j1:j2])!r}."
                    ),
                )

    return False, None


def _detect_untranscribed_boundary_speech(
    frame_rms_dbfs: Sequence[float],
    frame_step_s: float,
    asr_words: list[AsrWord],
    *,
    threshold_dbfs: float = BOUNDARY_SPEECH_THRESHOLD_DBFS,
    guard_margin_s: float = BOUNDARY_SPEECH_GUARD_S,
    max_boundary_speech_s: float = BOUNDARY_SPEECH_MAX_S,
) -> tuple[bool, bool, float, float, list[str]]:
    """Check #4b: detect untranscribed active tail/head speech outside ASR span +/- guard."""
    if not frame_rms_dbfs or not asr_words or frame_step_s <= 0.0:
        return False, False, 0.0, 0.0, []

    first_asr_start = min(w.start_s for w in asr_words)
    last_asr_end = max(w.end_s for w in asr_words)

    tail_start_s = last_asr_end + guard_margin_s
    head_end_s = max(0.0, first_asr_start - guard_margin_s)

    tail_frames = 0
    head_frames = 0
    for idx, dbfs in enumerate(frame_rms_dbfs):
        if dbfs <= threshold_dbfs:
            continue
        t_start = idx * frame_step_s
        t_end = (idx + 1) * frame_step_s
        if t_start >= tail_start_s:
            tail_frames += 1
        if t_end <= head_end_s:
            head_frames += 1

    tail_active_s = tail_frames * frame_step_s
    head_active_s = head_frames * frame_step_s

    details: list[str] = []
    tail_fail = tail_active_s > max_boundary_speech_s
    head_fail = head_active_s > max_boundary_speech_s
    if tail_fail:
        details.append(
            f"Untranscribed active tail speech ({tail_active_s:.2f}s > {max_boundary_speech_s:.2f}s "
            f"above {threshold_dbfs:.0f} dBFS after last ASR word at {last_asr_end:.2f}s + {guard_margin_s:.2f}s)."
        )
    if head_fail:
        details.append(
            f"Untranscribed active head speech ({head_active_s:.2f}s > {max_boundary_speech_s:.2f}s "
            f"above {threshold_dbfs:.0f} dBFS before first ASR word at {first_asr_start:.2f}s - {guard_margin_s:.2f}s)."
        )
    return tail_fail, head_fail, tail_active_s, head_active_s, details


def _detect_spoken_inline_tag(
    clean_words: list[str],
    inline_tags: list[InlineTagRef],
    asr_words: list[AsrWord],
    aliases: dict[str, str],
) -> tuple[bool, list[str]]:
    """Check #5: detect Gemini reading inline ``<short pause>`` / ``<breath>`` tags aloud."""
    if not inline_tags or not asr_words:
        return False, []

    expected_norm_per_word = [normalize_token_to_words(w, aliases) for w in clean_words]
    expected_flat: list[str] = []
    word_to_flat_pos: list[int] = []
    for toks in expected_norm_per_word:
        word_to_flat_pos.append(len(expected_flat))
        expected_flat.extend(toks)
    word_to_flat_pos.append(len(expected_flat))

    asr_flat = normalize_word_sequence([w.text for w in asr_words], aliases)
    if not asr_flat:
        return False, []

    # Map expected flat index -> approximate ASR flat index via SequenceMatcher
    opcodes = difflib.SequenceMatcher(a=expected_flat, b=asr_flat, autojunk=False).get_opcodes()

    def _expected_to_asr_idx(exp_idx: int) -> int:
        for _, i1, i2, j1, j2 in opcodes:
            if i1 <= exp_idx <= i2:
                if i2 == i1:
                    return j1
                frac = (exp_idx - i1) / float(i2 - i1)
                return round(j1 + frac * (j2 - j1))
        return len(asr_flat)

    offending: list[str] = []
    for tag_ref in inline_tags:
        tag_seq = list(tag_ref.words)
        if not tag_seq:
            continue
        exp_pos = word_to_flat_pos[min(tag_ref.clean_word_idx, len(word_to_flat_pos) - 1)]
        # Skip if literal prose already contains the exact phrase within +/- 4 tokens
        lit_lo = max(0, exp_pos - 4)
        lit_hi = min(len(expected_flat), exp_pos + 4 + len(tag_seq))
        lit_window = expected_flat[lit_lo:lit_hi]
        in_literal = any(
            lit_window[i : i + len(tag_seq)] == tag_seq
            for i in range(max(0, len(lit_window) - len(tag_seq) + 1))
        )
        if in_literal:
            continue

        asr_pos = _expected_to_asr_idx(exp_pos)
        lo = max(0, asr_pos - 4)
        hi = min(len(asr_flat), asr_pos + 4 + len(tag_seq))
        asr_window = asr_flat[lo:hi]
        for i in range(max(0, len(asr_window) - len(tag_seq) + 1)):
            if asr_window[i : i + len(tag_seq)] == tag_seq:
                offending.append(tag_ref.tag)
                break

    return bool(offending), offending


def evaluate_audio_qa(
    stats: WavAcousticStats,
    clean_words: list[str],
    inline_tags: list[InlineTagRef],
    asr_words: list[AsrWord],
    pronunciation_glossary: dict[str, str],
    *,
    dense_math_mode: bool = False,
    wav_bytes: bytes | None = None,
) -> QaReport:
    """Run the Automated Audio QA Gate (Checks #1-#5 + Check #4b boundary speech)."""
    reasons: list[str] = []
    details: list[str] = []

    # Check 1: Acoustic & WAV Sanity
    if stats.duration_s <= 0.25:
        reasons.append("acoustic_duration")
        details.append(f"WAV duration too short ({stats.duration_s:.3f}s <= 0.25s).")
    if stats.max_consecutive_clipped >= 4:
        reasons.append("acoustic_clipping")
        details.append(
            f"Digital clipping detected ({stats.max_consecutive_clipped} consecutive samples "
            f">= 31690; peak={stats.peak_dbfs:.2f} dBFS)."
        )
    if stats.rms_dbfs < -45.0:
        reasons.append("acoustic_low_rms")
        details.append(f"Speech RMS too quiet ({stats.rms_dbfs:.2f} dBFS < -45.0 dBFS).")
    if stats.active_speech_ratio < 0.55:
        reasons.append("acoustic_dead_air")
        details.append(f"Active speech ratio too low ({stats.active_speech_ratio:.3f} < 0.55).")
    if stats.max_internal_silence_s > 3.0:
        reasons.append("acoustic_dead_air")
        details.append(
            f"Unprompted internal dead-air gap ({stats.max_internal_silence_s:.2f}s > 3.0s)."
        )

    # Check 2: WPM Anomaly Bound
    chunk_min = CHUNK_WPM_MIN_DENSE_MATH if dense_math_mode else CHUNK_WPM_MIN
    active_min = ACTIVE_WPM_MIN_DENSE_MATH if dense_math_mode else ACTIVE_WPM_MIN
    expected_n = len(clean_words)
    chunk_wpm = expected_n / (stats.duration_s / 60.0) if stats.duration_s > 0 else 0.0
    active_wpm = expected_n / (stats.active_speech_s / 60.0) if stats.active_speech_s > 0 else 0.0
    if not (chunk_min <= chunk_wpm <= CHUNK_WPM_MAX) or not (
        active_min <= active_wpm <= ACTIVE_WPM_MAX
    ):
        reasons.append("wpm_anomaly")
        details.append(
            f"WPM out of bounds (chunk [{chunk_min:.0f}, {CHUNK_WPM_MAX:.0f}], "
            f"active [{active_min:.0f}, {ACTIVE_WPM_MAX:.0f}]): "
            f"chunk_wpm={chunk_wpm:.1f}, active_wpm={active_wpm:.1f}."
        )

    # Check 3: Normalized WER (<= 8%)
    aliases = build_glossary_alias_map(pronunciation_glossary)
    expected_norm = normalize_word_sequence(clean_words, aliases)
    asr_norm = normalize_word_sequence([w.text for w in asr_words], aliases)
    wer = compute_token_wer(expected_norm, asr_norm)
    if wer > 0.08:
        reasons.append("high_wer")
        details.append(f"Normalized WER {wer:.3%} exceeds 8.0% threshold.")

    # Check 4: Repeated Trailing Phrases / Hallucinated Tail
    has_repeat, repeat_detail = _detect_trailing_repeat(expected_norm, asr_norm)
    if has_repeat:
        reasons.append("trailing_repeat")
        if repeat_detail:
            details.append(repeat_detail)

    # Check 4b: Untranscribed Acoustic Tail / Head Boundary Speech
    frame_rms = stats.frame_rms_dbfs
    frame_step = stats.frame_step_s
    if not frame_rms and wav_bytes is not None:
        re_stats = inspect_wav_acoustics(wav_bytes)
        frame_rms = re_stats.frame_rms_dbfs
        frame_step = re_stats.frame_step_s
    tail_fail, head_fail, tail_active_s, head_active_s, boundary_details = (
        _detect_untranscribed_boundary_speech(frame_rms, frame_step, asr_words)
    )
    if tail_fail:
        reasons.append("trailing_repeat")
        reasons.append("untranscribed_tail")
    if head_fail:
        reasons.append("trailing_repeat")
        reasons.append("untranscribed_head")
    details.extend(boundary_details)

    # Check 5: Spoken Inline Tag Check
    has_spoken_tag, offending_tags = _detect_spoken_inline_tag(
        clean_words, inline_tags, asr_words, aliases
    )
    if has_spoken_tag:
        reasons.append("spoken_tag")
        details.append(f"Inline tag(s) spoken aloud by TTS: {offending_tags}.")

    # Deduplicate reasons while preserving order
    unique_reasons = list(dict.fromkeys(reasons))
    return QaReport(
        passed=len(unique_reasons) == 0,
        failure_reasons=unique_reasons,
        details=details,
        wav_duration_s=stats.duration_s,
        active_speech_s=stats.active_speech_s,
        active_speech_ratio=stats.active_speech_ratio,
        rms_dbfs=stats.rms_dbfs,
        peak_dbfs=stats.peak_dbfs,
        max_consecutive_clipped=stats.max_consecutive_clipped,
        max_internal_silence_s=stats.max_internal_silence_s,
        expected_words=expected_n,
        asr_word_count=len(asr_words),
        chunk_wpm=chunk_wpm,
        active_wpm=active_wpm,
        wer=wer,
        tail_active_speech_s=tail_active_s,
        head_active_speech_s=head_active_s,
    )


# ---------------------------------------------------------------------------
# Local Token-Level Fuzzy Aligner (Clean Words, Anchors & Caption Words)
# ---------------------------------------------------------------------------


def align_clean_words_to_asr(
    clean_words: list[str],
    asr_words: list[AsrWord],
    wav_duration_s: float,
    pronunciation_glossary: dict[str, str],
) -> list[schemas.WordTiming]:
    """Align ``clean_words`` to ``asr_words`` via flat normalized-part ``SequenceMatcher``."""
    if not clean_words:
        return []
    if not asr_words:
        step = wav_duration_s / len(clean_words)
        return [
            schemas.WordTiming(
                word=w,
                start_s=round(i * step, 6),
                end_s=round((i + 1) * step, 6),
            )
            for i, w in enumerate(clean_words)
        ]

    aliases = build_glossary_alias_map(pronunciation_glossary)
    clean_flat: list[str] = []
    clean_owner: list[int] = []
    for idx, w in enumerate(clean_words):
        parts = normalize_token_to_words(w, aliases) or [w.lower()]
        for p in parts:
            clean_flat.append(p)
            clean_owner.append(idx)

    asr_flat: list[str] = []
    asr_times: list[tuple[float, float]] = []
    for aw in asr_words:
        parts = normalize_token_to_words(aw.text, aliases) or [aw.text.lower()]
        aw_end = max(aw.start_s, aw.end_s)
        step = (aw_end - aw.start_s) / float(len(parts))
        for k, p in enumerate(parts):
            asr_flat.append(p)
            asr_times.append((aw.start_s + k * step, aw.start_s + (k + 1) * step))

    opcodes = difflib.SequenceMatcher(a=clean_flat, b=asr_flat, autojunk=False).get_opcodes()
    part_times: list[tuple[float, float] | None] = [None] * len(clean_flat)

    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            for offset in range(i2 - i1):
                part_times[i1 + offset] = asr_times[j1 + offset]
        elif tag == "replace":
            t_lo = asr_times[j1][0]
            t_hi = max(t_lo, asr_times[j2 - 1][1])
            weights = [len(clean_flat[k]) + 1 for k in range(i1, i2)]
            total_w = float(sum(weights))
            cursor = t_lo
            span = t_hi - t_lo
            for k, weight in zip(range(i1, i2), weights, strict=True):
                nxt = cursor + span * (weight / total_w)
                part_times[k] = (cursor, max(cursor, nxt))
                cursor = nxt
        elif tag == "delete":
            # Fill in pass 2 using exact neighboring timestamps
            pass
        elif tag == "insert":
            # Ignored for clean_words indexing (bounded by 8% WER gate)
            pass

    # Pass 2: distribute deleted normalized parts monotonically inside [prev_end_s, next_start_s]
    i = 0
    n_parts = len(clean_flat)
    while i < n_parts:
        if part_times[i] is None:
            gap_start = i
            while i < n_parts and part_times[i] is None:
                i += 1
            gap_end = i
            prev_end = (
                part_times[gap_start - 1][1] if gap_start > 0 and part_times[gap_start - 1] else 0.0
            )
            next_start = (
                part_times[gap_end][0]
                if gap_end < n_parts and part_times[gap_end]
                else wav_duration_s
            )
            next_start = max(next_start, prev_end)
            count = gap_end - gap_start
            step = (next_start - prev_end) / float(count)
            for idx_off in range(count):
                s = prev_end + idx_off * step
                e = prev_end + (idx_off + 1) * step
                part_times[gap_start + idx_off] = (s, max(s, e))
        else:
            i += 1

    # Aggregate aligned part spans back onto clean_words indices
    grouped: list[list[tuple[float, float]]] = [[] for _ in clean_words]
    for owner_idx, pair in zip(clean_owner, part_times, strict=True):
        if pair is not None:
            grouped[owner_idx].append(pair)

    # Enforce monotonicity within [0, wav_duration_s]
    result: list[schemas.WordTiming] = []
    prev_t = 0.0
    for w, spans in zip(clean_words, grouped, strict=True):
        if spans:
            raw_s = min(p[0] for p in spans)
            raw_e = max(p[1] for p in spans)
        else:
            raw_s = prev_t
            raw_e = prev_t
        s = max(prev_t, min(wav_duration_s, raw_s))
        e = max(s, min(wav_duration_s, raw_e))
        result.append(schemas.WordTiming(word=w, start_s=round(s, 6), end_s=round(e, 6)))
        prev_t = e
    return result


_CJK_NOSPACE_LANGS: frozenset[str] = frozenset({"ja", "zh", "yue"})
_CJK_CAPTION_TOKEN_RE = re.compile(r"[A-Za-z0-9_α-ωΑ-Ω][A-Za-z0-9_'’._%+\-α-ωΑ-Ω]*|[^\s]")


def _is_cjk_nospace_char(ch: str) -> bool:
    cp = ord(ch)
    return (0x3040 <= cp <= 0x30FF) or (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF)


def _is_cjk_nospace_locale(locale: str | None, text: str = "") -> bool:
    """Return True for no-space CJK locales (ja/zh/yue) or >=35% CJK text when locale unset."""
    if locale and locale.strip():
        primary = locale.strip().replace("_", "-").split("-", 1)[0].lower()
        return primary in _CJK_NOSPACE_LANGS
    non_ws = [ch for ch in text if not ch.isspace()]
    if not non_ws:
        return False
    cjk_count = sum(1 for ch in non_ws if _is_cjk_nospace_char(ch))
    return (cjk_count / float(len(non_ws))) >= 0.35


def _tokenize_caption_text_for_locale(caption_text: str, locale: str | None = "en-US") -> list[str]:
    """Tokenize ``caption_text`` using legacy ``.split()`` for Latin/Korean and char-tokens for CJK."""
    if not _is_cjk_nospace_locale(locale, caption_text):
        return [tok for tok in caption_text.split() if tok]
    tokens: list[str] = []
    for match in _CJK_CAPTION_TOKEN_RE.finditer(caption_text):
        tok = match.group(0).strip()
        if tok:
            tokens.append(tok)
    return tokens


def align_caption_words_to_beat(
    caption_text: str,
    beat_words: list[schemas.WordTiming],
    speech_start_s: float,
    speech_end_s: float,
    pronunciation_glossary: dict[str, str],
    locale: str = "en-US",
) -> list[schemas.CaptionWordTiming]:
    """Align clean ``caption_text`` tokens to scene-relative beat word timestamps."""
    is_cjk = _is_cjk_nospace_locale(locale, caption_text)
    cap_tokens = (
        _tokenize_caption_text_for_locale(caption_text, locale=locale)
        if is_cjk
        else [tok for tok in caption_text.split() if tok]
    )
    if not cap_tokens:
        return []
    if not beat_words:
        step = (speech_end_s - speech_start_s) / len(cap_tokens)
        return [
            schemas.CaptionWordTiming(
                text=tok,
                start_s=q30(speech_start_s + i * step),
                end_s=q30(speech_start_s + (i + 1) * step),
            )
            for i, tok in enumerate(cap_tokens)
        ]

    aliases = build_glossary_alias_map(pronunciation_glossary)
    # Build bidirectional token normalization for caption vs spoken tokens
    cap_norm: list[str] = []
    cap_owner: list[int] = []
    for idx, tok in enumerate(cap_tokens):
        parts = normalize_token_to_words(tok, aliases) or [tok.lower()]
        for p in parts:
            cap_norm.append(p)
            cap_owner.append(idx)

    spk_norm: list[str] = []
    spk_times: list[tuple[float, float]] = []
    for bw in beat_words:
        norm_parts = normalize_token_to_words(bw.word, aliases)
        if norm_parts:
            parts = norm_parts
        elif is_cjk:
            cjk_parts = _tokenize_caption_text_for_locale(bw.word, locale=locale)
            parts = [p.lower() for p in cjk_parts] if cjk_parts else [bw.word.lower()]
        else:
            parts = [bw.word.lower()]
        step = (bw.end_s - bw.start_s) / float(len(parts))
        for k, p in enumerate(parts):
            spk_norm.append(p)
            spk_times.append((bw.start_s + k * step, bw.start_s + (k + 1) * step))

    opcodes = difflib.SequenceMatcher(a=cap_norm, b=spk_norm, autojunk=False).get_opcodes()
    cap_part_times: list[tuple[float, float] | None] = [None] * len(cap_norm)

    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            for off in range(i2 - i1):
                cap_part_times[i1 + off] = spk_times[j1 + off]
        elif tag == "replace":
            t_lo = spk_times[j1][0]
            t_hi = max(t_lo, spk_times[j2 - 1][1])
            weights = [len(cap_norm[k]) + 1 for k in range(i1, i2)]
            total_w = float(sum(weights))
            cur = t_lo
            span = t_hi - t_lo
            for k, weight in zip(range(i1, i2), weights, strict=True):
                nxt = cur + span * (weight / total_w)
                cap_part_times[k] = (cur, max(cur, nxt))
                cur = nxt

    # Fill deleted caption parts monotonically
    i = 0
    n = len(cap_part_times)
    while i < n:
        if cap_part_times[i] is None:
            g_start = i
            while i < n and cap_part_times[i] is None:
                i += 1
            g_end = i
            prev_e = (
                cap_part_times[g_start - 1][1]
                if g_start > 0 and cap_part_times[g_start - 1]
                else speech_start_s
            )
            next_s = (
                cap_part_times[g_end][0] if g_end < n and cap_part_times[g_end] else speech_end_s
            )
            next_s = max(next_s, prev_e)
            step = (next_s - prev_e) / float(g_end - g_start)
            for k in range(g_end - g_start):
                cap_part_times[g_start + k] = (prev_e + k * step, prev_e + (k + 1) * step)
        else:
            i += 1

    # Collapse back to original display caption tokens
    per_token_lo: list[float] = [float("inf")] * len(cap_tokens)
    per_token_hi: list[float] = [0.0] * len(cap_tokens)
    for part_idx, owner in enumerate(cap_owner):
        pair = cap_part_times[part_idx]
        assert pair is not None
        per_token_lo[owner] = min(per_token_lo[owner], pair[0])
        per_token_hi[owner] = max(per_token_hi[owner], pair[1])

    out: list[schemas.CaptionWordTiming] = []
    prev_end = speech_start_s
    for idx, tok in enumerate(cap_tokens):
        s_raw = per_token_lo[idx] if math.isfinite(per_token_lo[idx]) else prev_end
        e_raw = max(per_token_hi[idx], s_raw)
        s = max(speech_start_s, min(speech_end_s, q30(max(prev_end, s_raw))))
        e = max(s, min(speech_end_s, q30(max(s, e_raw))))
        out.append(schemas.CaptionWordTiming(text=tok, start_s=s, end_s=e))
        prev_end = e
    return out


# ---------------------------------------------------------------------------
# Custom Vocabulary Builder (`gemini-transcribe-1`)
# ---------------------------------------------------------------------------


def build_custom_vocabulary(
    storyboard: schemas.DirectorStoryboard,
    workspace: Path,
) -> list[str]:
    """Assemble up to 1,000 deduplicated domain terms for ``gemini-transcribe-1``."""
    terms: list[str] = []
    seen: set[str] = set()

    def _add(term: str | None) -> None:
        if not term:
            return
        cleaned = term.strip()
        if not cleaned or len(cleaned) > 80:
            return
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            terms.append(cleaned)

    for k, v in storyboard.pronunciation_glossary.items():
        _add(k)
        _add(v)
    for item in storyboard.custom_vocabulary:
        _add(item)
    for sym, entry in storyboard.symbol_palette.items():
        _add(sym)
        _add(entry.spoken_as)
        _add(entry.meaning)
    for scene in storyboard.scenes:
        for t in scene.new_technical_terms:
            _add(t)

    # Pull domain terms / proper nouns from 01_ingested/chapter_knowledge.json if present
    ck_path = workspace / "01_ingested" / "chapter_knowledge.json"
    if ck_path.is_file():
        try:
            ck = schemas.ChapterKnowledge.model_validate_json(ck_path.read_text(encoding="utf-8"))
            for node in ck.concept_dag.nodes:
                _add(node.label)
            for prereq in ck.implicit_prerequisites:
                _add(prereq.name)
            for sec in ck.sections:
                _add(sec.title)
                for blk in sec.blocks:
                    _add(blk.title)
                    for eq in blk.equations:
                        _add(eq.label)
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Skipping chapter_knowledge custom_vocabulary enrichment: %s", exc)

    return terms[:1000]


# ---------------------------------------------------------------------------
# Gemini API Calls (TTS Interactions, Batch, Transcribe-1) + Retries & RPD
# ---------------------------------------------------------------------------


def _status_code_from_exc(exc: BaseException) -> int | None:
    for attr in ("code", "status_code", "http_status"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        sc = getattr(resp, "status_code", None)
        if isinstance(sc, int):
            return sc
    return None


def _retry_after_from_exc(exc: BaseException) -> float | None:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else None
    if headers and hasattr(headers, "get"):
        raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw is not None:
            try:
                return max(0.0, float(raw))
            except ValueError:
                return None
    return None


def _is_content_filter_error(exc: BaseException) -> bool:
    code = _status_code_from_exc(exc)
    msg = str(exc).lower()
    return bool(
        code == 400
        and any(
            tok in msg for tok in ("safety", "content", "filter", "blocked", "prohibited", "policy")
        )
    )


def _is_timeout_or_connection_error(exc: BaseException) -> bool:
    """True for stdlib TimeoutError/ConnectionError and google-genai APITimeoutError/APIConnectionError."""
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    try:
        from google.genai import _interactions_errors as ie

        err_types = tuple(
            cls
            for name in ("APITimeoutError", "APIConnectionError")
            if isinstance((cls := getattr(ie, name, None)), type)
        )
        if err_types and isinstance(exc, err_types):
            return True
    except ImportError:
        pass
    mro_names = {c.__name__ for c in type(exc).__mro__}
    return bool(
        mro_names & {"APITimeoutError", "APIConnectionError", "TimeoutException", "ConnectError"}
    )


def _is_api_error(exc: BaseException) -> bool:
    """True for google-genai Interactions/Voices or Files/Batches APIError hierarchies."""
    if _is_timeout_or_connection_error(exc):
        return True
    for mod_path, cls_names in (
        ("google.genai._interactions_errors", ("GeminiNextGenAPIClientError", "APIError")),
        ("google.genai.errors", ("APIError",)),
    ):
        try:
            mod = __import__(mod_path, fromlist=list(cls_names))
            for name in cls_names:
                cls = getattr(mod, name, None)
                if isinstance(cls, type) and isinstance(exc, cls):
                    return True
        except ImportError:
            pass
    return False


def _is_not_found_error(exc: BaseException) -> bool:
    """True for HTTP 404 NotFoundError from Voices or Interactions APIs."""
    if _status_code_from_exc(exc) == 404:
        return True
    try:
        from google.genai import _interactions_errors as ie

        nf = getattr(ie, "NotFoundError", None)
        if isinstance(nf, type) and isinstance(exc, nf):
            return True
    except ImportError:
        pass
    return type(exc).__name__ == "NotFoundError"


def _call_with_transport_retry(
    fn: Any,
    *,
    max_retries: int = 5,
    sleep_fn: Any = time.sleep,
) -> Any:
    """Execute ``fn()`` with exponential backoff + full jitter on transient HTTP errors."""
    retryable_codes = {429, 500, 503, 504}
    attempt = 0
    while True:
        try:
            return fn()
        except Exception as exc:
            if _is_content_filter_error(exc):
                raise ContentFilterError(str(exc)) from exc
            code = _status_code_from_exc(exc)
            # Fast-fail on 200 stored-voice quota cap (retrying 429 wastes backoff budget)
            if code == 429 and "maximum number of voices" in str(exc).lower():
                raise ConfigError(
                    "Project reached the 200 stored-voice cap (429). "
                    "Run --list-voices and --delete-voice <voice_id> to free slots."
                ) from exc
            is_retryable = _is_timeout_or_connection_error(exc) or (code in retryable_codes)
            if not is_retryable or attempt >= max_retries:
                raise
            retry_after = _retry_after_from_exc(exc)
            delay = (
                retry_after
                if retry_after is not None
                else min(60.0, float(2**attempt)) * random.uniform(0.5, 1.0)
            )
            logger.warning(
                "Transient API error (%s); retrying attempt %d/%d in %.2fs.",
                code or type(exc).__name__,
                attempt + 1,
                max_retries,
                delay,
            )
            sleep_fn(delay)
            attempt += 1


def build_tts_interaction_kwargs(
    *,
    model: str,
    voice_id: str,
    language: str | None,
    tts_text_clean: str,
    resolved_style: str,
    mode: Literal["standard", "flex"] = "standard",
) -> dict[str, Any]:
    """Construct the exact single-speaker Gemini 3.8 TTS ``interactions.create`` kwargs."""
    annotations: list[dict[str, Any]] = (
        [{"type": "speech_metadata", "style": resolved_style}] if resolved_style else []
    )
    speech_entry: dict[str, Any] = {"voice": voice_id}
    if language:
        speech_entry["language"] = language
    kwargs: dict[str, Any] = {
        "model": model,
        "input": [
            {
                "type": "user_input",
                "content": [
                    {
                        "type": "text",
                        "text": tts_text_clean,
                        "annotations": annotations,
                    }
                ],
            }
        ],
        "response_format": {"type": "audio"},
        "generation_config": {
            "speech_config": [speech_entry],
        },
    }
    if mode == "flex":
        kwargs["service_tier"] = "flex"
    return kwargs


def extract_audio_payload_and_mime_from_interaction(
    interaction: Any,
) -> tuple[bytes | str, str | None]:
    """Extract ``(data, mime_type)`` from a Gemini Interactions response."""
    output_audio = _extract_attr_or_key(interaction, "output_audio")
    if output_audio is not None:
        data = _extract_attr_or_key(output_audio, "data")
        if data is not None:
            return data, _extract_attr_or_key(output_audio, "mime_type")

    # Walk interaction.steps[].content[]
    steps = _extract_attr_or_key(interaction, "steps") or []
    for step in steps:
        contents = _extract_attr_or_key(step, "content") or []
        for item in contents:
            if _extract_attr_or_key(item, "type") == "audio":
                data = _extract_attr_or_key(item, "data")
                if data is not None:
                    return data, _extract_attr_or_key(item, "mime_type")

    # Fallback: interaction.outputs[]
    outputs = _extract_attr_or_key(interaction, "outputs") or []
    for item in outputs:
        if _extract_attr_or_key(item, "type") == "audio":
            data = _extract_attr_or_key(item, "data")
            if data is not None:
                return data, _extract_attr_or_key(item, "mime_type")

    raise RuntimeError("Gemini interaction response contained no audio payload.")


def extract_audio_payload_from_interaction(interaction: Any) -> bytes | str:
    """Extract base64 or raw audio bytes from a Gemini Interactions response."""
    data, _ = extract_audio_payload_and_mime_from_interaction(interaction)
    return data


def synthesize_tts_unary(
    client: Any,
    *,
    voice_cfg: VoiceConfig,
    tts_text_clean: str,
    resolved_style: str,
    mode: Literal["standard", "flex"] = "standard",
    flex_fallback_standard: bool = False,
    sleep_fn: Any = time.sleep,
) -> tuple[bytes, WavAcousticStats]:
    """Synthesize a single chunk via ``client.interactions.create()``."""
    synth_lang = None if voice_cfg.omit_language_on_synth else voice_cfg.language
    kwargs = build_tts_interaction_kwargs(
        model=voice_cfg.model,
        voice_id=voice_cfg.voice_id,
        language=synth_lang,
        tts_text_clean=tts_text_clean,
        resolved_style=resolved_style,
        mode=mode,
    )
    try:
        interaction = _call_with_transport_retry(
            lambda: client.interactions.create(**kwargs),
            sleep_fn=sleep_fn,
        )
    except Exception as exc:
        code = _status_code_from_exc(exc)
        if (
            mode == "flex"
            and flex_fallback_standard
            and (_is_timeout_or_connection_error(exc) or code in {429, 503, 504})
        ):
            logger.warning(
                "Flex tier shed/timed out (%s); falling back to standard tier.",
                code or type(exc).__name__,
            )
            std_kwargs = build_tts_interaction_kwargs(
                model=voice_cfg.model,
                voice_id=voice_cfg.voice_id,
                language=synth_lang,
                tts_text_clean=tts_text_clean,
                resolved_style=resolved_style,
                mode="standard",
            )
            interaction = _call_with_transport_retry(
                lambda: client.interactions.create(**std_kwargs),
                sleep_fn=sleep_fn,
            )
        else:
            raise

    payload, mime_type = extract_audio_payload_and_mime_from_interaction(interaction)
    return decode_and_normalize_wav(payload, mime_type=mime_type)


def _parse_offset_s(val: Any) -> float:
    """Parse protobuf duration strings (e.g. ``'1.250s'``) or numeric seconds to float."""
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    s = s.removesuffix("s")
    return float(s)


def extract_words_from_transcribe_response(resp: Any) -> list[AsrWord]:
    """Extract ``AsrWord`` entries from ``gemini-transcribe-1`` response annotations."""
    words: list[AsrWord] = []

    def _scan_contents(contents: Any) -> None:
        for content in contents or []:
            annotations = _extract_attr_or_key(content, "annotations") or []
            for ann in annotations:
                if _extract_attr_or_key(ann, "type") == "word_info":
                    text = str(_extract_attr_or_key(ann, "text") or "").strip()
                    if not text:
                        continue
                    start_s = _parse_offset_s(_extract_attr_or_key(ann, "start_offset"))
                    end_s = _parse_offset_s(_extract_attr_or_key(ann, "end_offset"))
                    words.append(AsrWord(text=text, start_s=start_s, end_s=max(start_s, end_s)))

    for step in _extract_attr_or_key(resp, "steps") or []:
        _scan_contents(_extract_attr_or_key(step, "content"))
    if not words:
        _scan_contents(_extract_attr_or_key(resp, "outputs"))

    return words


def transcribe_with_gemini(
    client: Any,
    wav_bytes: bytes,
    *,
    language: str,
    custom_vocabulary: list[str],
    sleep_fn: Any = time.sleep,
) -> list[AsrWord]:
    """Run ``gemini-transcribe-1`` verbatim word-level alignment via Interactions API."""
    uploaded_name: str | None = None
    tmp_upload_path: Path | None = None
    try:
        if len(wav_bytes) <= INLINE_AUDIO_MAX_BYTES:
            audio_input: dict[str, Any] = {
                "type": "audio",
                "data": base64.b64encode(wav_bytes).decode("ascii"),
                "mime_type": "audio/wav",
            }
        else:
            import tempfile

            fd, tmp_name = tempfile.mkstemp(suffix=".wav", prefix="ctl_transcribe_")
            os.close(fd)
            tmp_upload_path = Path(tmp_name)
            tmp_upload_path.write_bytes(wav_bytes)
            uploaded = _call_with_transport_retry(
                lambda: client.files.upload(
                    file=str(tmp_upload_path), config={"mime_type": "audio/wav"}
                ),
                sleep_fn=sleep_fn,
            )
            uploaded_name = _extract_attr_or_key(uploaded, "name")
            uri = _extract_attr_or_key(uploaded, "uri") or uploaded_name
            audio_input = {"type": "audio", "uri": uri, "mime_type": "audio/wav"}

        resp = _call_with_transport_retry(
            lambda: client.interactions.create(
                model="gemini-transcribe-1",
                input=[audio_input],
                generation_config={
                    "transcription_config": {
                        "language_codes": [language],
                        "custom_vocabulary": custom_vocabulary[:1000],
                        "mode": {
                            "type": "verbatim",
                            "timestamp_granularities": ["word"],
                        },
                    }
                },
            ),
            sleep_fn=sleep_fn,
        )
        return extract_words_from_transcribe_response(resp)
    finally:
        if uploaded_name is not None:
            try:
                client.files.delete(name=uploaded_name)
            except Exception as exc:
                if isinstance(
                    exc, (OSError, RuntimeError, ValueError, AttributeError)
                ) or _is_api_error(exc):
                    logger.warning(
                        "Failed to delete temporary uploaded file %s: %s", uploaded_name, exc
                    )
                else:
                    raise
        if tmp_upload_path is not None:
            tmp_upload_path.unlink(missing_ok=True)


def transcribe_with_faster_whisper(wav_bytes: bytes, *, language: str = "en-US") -> list[AsrWord]:
    """Optional offline alignment via ``faster-whisper`` (``[local-align]`` extra)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ConfigError(
            "Aligner 'faster-whisper' requires the optional [local-align] extra: "
            "run `uv sync --extra local-align`."
        ) from exc

    lang_code = language.split("-")[0].lower()
    model = WhisperModel(
        "small.en" if lang_code == "en" else "small", device="cpu", compute_type="int8"
    )
    segments, _ = model.transcribe(io.BytesIO(wav_bytes), word_timestamps=True, language=lang_code)
    words: list[AsrWord] = []
    for seg in segments:
        for w in getattr(seg, "words", None) or []:
            txt = str(getattr(w, "word", "")).strip()
            if txt:
                s = float(getattr(w, "start", 0.0))
                e = float(getattr(w, "end", s))
                words.append(AsrWord(text=txt, start_s=s, end_s=max(s, e)))
    return words


def align_with_mms_fa(wav_bytes: bytes, clean_words: list[str]) -> list[AsrWord]:
    """Optional offline CTC forced alignment via ``torchaudio.pipelines.MMS_FA``."""
    try:
        import torch
        import torchaudio
    except ImportError as exc:
        raise ConfigError(
            "Aligner 'mms-fa' requires the optional [local-align] extra: "
            "run `uv sync --extra local-align`."
        ) from exc

    bundle = torchaudio.pipelines.MMS_FA
    model = bundle.get_model()
    tokenizer = bundle.get_tokenizer()
    aligner = bundle.get_aligner()

    waveform, sr = torchaudio.load(io.BytesIO(wav_bytes))
    if sr != bundle.sample_rate:
        waveform = torchaudio.functional.resample(waveform, sr, bundle.sample_rate)
    if waveform.shape[0] > 1:
        waveform = waveform.mean(dim=0, keepdim=True)

    with torch.inference_mode():
        emission, _ = model(waveform)

    normalized = [re.sub(r"[^a-z']", "", w.lower()) or "a" for w in clean_words]
    tokens = tokenizer(normalized)
    spans = aligner(emission[0], tokens)
    ratio = waveform.shape[1] / float(emission.shape[1] * bundle.sample_rate)

    out: list[AsrWord] = []
    for orig_word, token_spans in zip(clean_words, spans, strict=True):
        if token_spans:
            s = token_spans[0].start * ratio
            e = token_spans[-1].end * ratio
        else:
            s = out[-1].end_s if out else 0.0
            e = s
        out.append(AsrWord(text=orig_word, start_s=round(s, 6), end_s=round(max(s, e), 6)))
    return out


def align_audio_chunk(
    wav_bytes: bytes,
    clean_words: list[str],
    *,
    aligner: Literal["gemini-transcribe-1", "faster-whisper", "mms-fa"],
    language: str,
    custom_vocabulary: list[str],
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> list[AsrWord]:
    """Dispatch word alignment to ``gemini-transcribe-1`` or optional local aligners."""
    if aligner == "gemini-transcribe-1":
        if client is None:
            raise ConfigError("Gemini client is required for aligner='gemini-transcribe-1'.")
        return transcribe_with_gemini(
            client,
            wav_bytes,
            language=language,
            custom_vocabulary=custom_vocabulary,
            sleep_fn=sleep_fn,
        )
    if aligner == "faster-whisper":
        return transcribe_with_faster_whisper(wav_bytes, language=language)
    if aligner == "mms-fa":
        return align_with_mms_fa(wav_bytes, clean_words)
    raise ValueError(f"Unsupported aligner: {aligner!r}")


# ---------------------------------------------------------------------------
# PT-Timezone RPD Guard (`03_audio/.rpd_usage.json`)
# ---------------------------------------------------------------------------


def get_today_pt_date(now: datetime | None = None) -> str:
    current = now if now is not None else datetime.now(PT_TIMEZONE)
    return current.astimezone(PT_TIMEZONE).strftime("%Y-%m-%d")


def load_rpd_usage(workspace: Path, *, now: datetime | None = None) -> tuple[str, int]:
    ledger_path = workspace / "03_audio" / ".rpd_usage.json"
    today = get_today_pt_date(now)
    if not ledger_path.is_file():
        return today, 0
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
        return today, int(data.get(today, 0))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return today, 0


def increment_rpd_usage(workspace: Path, delta: int, *, now: datetime | None = None) -> int:
    if delta <= 0:
        _, count = load_rpd_usage(workspace, now=now)
        return count
    ledger_path = workspace / "03_audio" / ".rpd_usage.json"
    today = get_today_pt_date(now)
    data: dict[str, int] = {}
    if ledger_path.is_file():
        try:
            loaded = json.loads(ledger_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = {str(k): int(v) for k, v in loaded.items()}
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            data = {}
    data[today] = data.get(today, 0) + delta
    schemas.save_json_atomic(ledger_path, data)
    return data[today]


def check_rpd_budget_warning(
    workspace: Path,
    uncached_chunks: int,
    *,
    mode: Literal["standard", "flex", "batch"],
    now: datetime | None = None,
) -> str | None:
    """Return a clear warning string if Standard/Flex usage would exceed Tier 1 90/100 RPD."""
    if mode == "batch" or uncached_chunks <= 0:
        return None
    today, used = load_rpd_usage(workspace, now=now)
    projected = used + uncached_chunks
    if projected > TIER1_RPD_WARNING_THRESHOLD:
        msg = (
            f"PT RPD warning ({today} America/Los_Angeles): {used} TTS calls already sent today "
            f"+ {uncached_chunks} uncached chunks = {projected} > {TIER1_RPD_WARNING_THRESHOLD} "
            "(Tier 1 cap is 100 RPD). Consider switching to `--mode batch` (separate quota pool, "
            "50% cheaper)."
        )
        logger.warning(msg)
        return msg
    return None


# ---------------------------------------------------------------------------
# Batch Mode JSONL Builder & Idempotent State (`03_audio/batch_state.json`)
# ---------------------------------------------------------------------------


def build_batch_jsonl_line(chunk: PreparedChunk, voice_cfg: VoiceConfig) -> dict[str, Any]:
    """Build exact ``generateContent`` JSONL line for ``--mode batch``."""
    part: dict[str, Any] = {"text": chunk.tts_text_clean}
    if chunk.resolved_style:
        part["speechMetadata"] = {"style": chunk.resolved_style}
    speech_cfg: dict[str, Any] = {
        "voiceConfig": {"voice": voice_cfg.voice_id},
    }
    if not voice_cfg.omit_language_on_synth and voice_cfg.language:
        speech_cfg["languageCode"] = voice_cfg.language
    return {
        "key": chunk.short_hash,
        "request": {
            "contents": [{"role": "user", "parts": [part]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": speech_cfg,
            },
        },
    }


def _compute_batch_fingerprint(chunks: list[PreparedChunk], voice_cfg: VoiceConfig) -> str:
    payload = {
        "model": voice_cfg.model,
        "voice_id": voice_cfg.voice_id,
        "language": "" if voice_cfg.omit_language_on_synth else voice_cfg.language,
        "keys": sorted(c.short_hash for c in chunks),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _extract_batch_audio_from_record(
    rec: dict[str, Any],
) -> tuple[str | None, bytes | str | None, str | None]:
    key = rec.get("key")
    resp = rec.get("response") or {}
    candidates = resp.get("candidates") or []
    for cand in candidates:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                mime_type = inline.get("mimeType") or inline.get("mime_type")
                return key, inline["data"], mime_type
    return key, None, None


def run_batch_synthesis(
    client: Any,
    workspace: Path,
    chunks: list[PreparedChunk],
    voice_cfg: VoiceConfig,
    *,
    force: bool = False,
    poll_interval_s: float = 5.0,
    max_polls: int = 360,
    sleep_fn: Any = time.sleep,
) -> dict[str, tuple[bytes, WavAcousticStats]]:
    """Idempotently submit or resume a Gemini Batch API TTS job via ``batch_state.json``."""
    if not chunks:
        return {}

    audio_dir = workspace / "03_audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    state_path = audio_dir / "batch_state.json"
    fingerprint = _compute_batch_fingerprint(chunks, voice_cfg)

    state: dict[str, Any] = {}
    if state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state = loaded
        except (OSError, ValueError, json.JSONDecodeError):
            state = {}

    job_name: str | None = None
    existing = state.get(fingerprint)
    if isinstance(existing, dict) and existing.get("batch_job_name") and not force:
        existing_status = str(existing.get("state", ""))
        if existing_status not in {
            "JOB_STATE_FAILED",
            "JOB_STATE_CANCELLED",
            "JOB_STATE_EXPIRED",
        }:
            job_name = str(existing["batch_job_name"])
            logger.info("Resuming existing batch job %s from batch_state.json.", job_name)

    if job_name is None:
        jsonl_path = audio_dir / f".batch_{fingerprint[:12]}.jsonl"
        lines = [
            json.dumps(build_batch_jsonl_line(c, voice_cfg), ensure_ascii=False) for c in chunks
        ]
        _save_bytes_atomic(jsonl_path, ("\n".join(lines) + "\n").encode("utf-8"))

        uploaded = _call_with_transport_retry(
            lambda: client.files.upload(
                file=str(jsonl_path), config={"mime_type": "application/jsonl"}
            ),
            sleep_fn=sleep_fn,
        )
        src_name = _extract_attr_or_key(uploaded, "name") or str(jsonl_path)
        job = _call_with_transport_retry(
            lambda: client.batches.create(
                model=voice_cfg.model,
                src=src_name,
                config={"display_name": f"ctl_tts_{fingerprint[:12]}"},
            ),
            sleep_fn=sleep_fn,
        )
        job_name = str(_extract_attr_or_key(job, "name"))
        job_state = str(_extract_attr_or_key(job, "state") or "JOB_STATE_PENDING")
        state[fingerprint] = {
            "batch_job_name": job_name,
            "state": job_state,
            "jsonl_path": jsonl_path.name,
            "chunk_keys": [c.short_hash for c in chunks],
            "created_at": datetime.now(UTC).isoformat(),
            "updated_at": datetime.now(UTC).isoformat(),
        }
        schemas.save_json_atomic(state_path, state)
    else:
        job = _call_with_transport_retry(
            lambda: client.batches.get(name=job_name),
            sleep_fn=sleep_fn,
        )

    # Poll until terminal state
    terminal_states = {
        "JOB_STATE_SUCCEEDED",
        "JOB_STATE_FAILED",
        "JOB_STATE_CANCELLED",
        "JOB_STATE_EXPIRED",
    }
    polls = 0
    while True:
        cur_state = str(_extract_attr_or_key(job, "state") or "")
        # Enum values may stringify as "JobState.JOB_STATE_SUCCEEDED" or "JOB_STATE_SUCCEEDED"
        if "." in cur_state:
            cur_state = cur_state.split(".")[-1]
        state[fingerprint]["state"] = cur_state
        state[fingerprint]["updated_at"] = datetime.now(UTC).isoformat()
        schemas.save_json_atomic(state_path, state)

        if cur_state in terminal_states:
            break
        polls += 1
        if polls >= max_polls:
            raise TimeoutError(f"Batch job {job_name} did not finish after {max_polls} polls.")
        sleep_fn(poll_interval_s)
        job = _call_with_transport_retry(
            lambda: client.batches.get(name=job_name),
            sleep_fn=sleep_fn,
        )

    if cur_state != "JOB_STATE_SUCCEEDED":
        err = _extract_attr_or_key(job, "error")
        raise RuntimeError(f"Batch job {job_name} terminated with {cur_state}: {err}")

    results: dict[str, tuple[bytes, WavAcousticStats]] = {}
    dest = _extract_attr_or_key(job, "dest")
    result_file = _extract_attr_or_key(dest, "file_name")
    inlined = _extract_attr_or_key(dest, "inlined_responses")

    if result_file:
        raw_jsonl = _call_with_transport_retry(
            lambda: client.files.download(file=result_file),
            sleep_fn=sleep_fn,
        )
        text = (
            raw_jsonl.decode("utf-8")
            if isinstance(raw_jsonl, (bytes, bytearray))
            else str(raw_jsonl)
        )
        for line in text.splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            k, payload, mime_type = _extract_batch_audio_from_record(rec)
            if k and payload is not None:
                results[k] = decode_and_normalize_wav(payload, mime_type=mime_type)
    elif inlined:
        for idx, item in enumerate(inlined):
            rec_dict = item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
            k, payload, mime_type = _extract_batch_audio_from_record(rec_dict)
            if k is None and idx < len(chunks):
                k = chunks[idx].short_hash
            if k and payload is not None:
                results[k] = decode_and_normalize_wav(payload, mime_type=mime_type)

    return results


# ---------------------------------------------------------------------------
# Chunk Synthesis + 3-Attempt QA Escalation Loop
# ---------------------------------------------------------------------------


def _quarantine_rejected_wav(
    workspace: Path, scene_id: str, short_hash: str, attempt: int, wav_bytes: bytes
) -> None:
    rej_dir = workspace / "03_audio" / scene_id / ".rejected"
    rej_dir.mkdir(parents=True, exist_ok=True)
    _save_bytes_atomic(rej_dir / f"{short_hash}_try{attempt}.wav", wav_bytes)


def _strip_offending_tags(text: str) -> str:
    """Replace inline allowed tags with '...' on Attempt 2 spoken_tag recovery."""

    def _repl(match: re.Match[str]) -> str:
        if match.group(0) in OFFICIAL_ALLOWED_TAGS:
            return "..."
        return match.group(0)

    return re.sub(r"\s{2,}", " ", ANGLE_TAG_RE.sub(_repl, text)).strip()


def _load_cached_chunk(
    workspace: Path, chunk: PreparedChunk
) -> tuple[bytes, WavAcousticStats, list[AsrWord], dict[str, Any]] | None:
    wav_path = workspace / chunk.wav_rel_path
    qa_path = workspace / chunk.qa_rel_path
    if not (wav_path.is_file() and qa_path.is_file()):
        return None
    try:
        qa_data = json.loads(qa_path.read_text(encoding="utf-8"))
        if qa_data.get("full_hash") != chunk.full_hash or not qa_data.get("qa_passed"):
            return None
        wav_bytes = wav_path.read_bytes()
        stats = inspect_wav_acoustics(wav_bytes)
        asr_words = [
            AsrWord(
                text=str(w["text"]),
                start_s=float(w["start_s"]),
                end_s=float(w["end_s"]),
            )
            for w in qa_data.get("asr_words", [])
        ]
        return wav_bytes, stats, asr_words, qa_data
    except (OSError, ValueError, KeyError, TypeError, wave.Error, json.JSONDecodeError) as exc:
        logger.warning("Corrupt cache entry for %s (%s); regenerating.", chunk.short_hash, exc)
        return None


def _save_chunk_cache(
    workspace: Path,
    chunk: PreparedChunk,
    wav_bytes: bytes,
    qa_report: QaReport,
    asr_words: list[AsrWord],
    *,
    attempts: int,
    aligner: str,
) -> dict[str, Any]:
    wav_path = workspace / chunk.wav_rel_path
    qa_path = workspace / chunk.qa_rel_path
    _save_bytes_atomic(wav_path, wav_bytes)
    qa_payload: dict[str, Any] = {
        "schema_version": "1.0",
        "tts_chunk_id": chunk.tts_chunk_id,
        "scene_id": chunk.scene_id,
        "full_hash": chunk.full_hash,
        "short_hash": chunk.short_hash,
        "qa_passed": qa_report.passed,
        "attempts": attempts,
        "aligner": aligner,
        "metrics": qa_report.to_dict(),
        "rms_dbfs": round(qa_report.rms_dbfs, 3),
        "duration_s": round(qa_report.wav_duration_s, 6),
        "asr_words": [
            {"text": w.text, "start_s": round(w.start_s, 6), "end_s": round(w.end_s, 6)}
            for w in asr_words
        ],
        "updated_at": datetime.now(UTC).isoformat(),
    }
    schemas.save_json_atomic(qa_path, qa_payload)
    return qa_payload


def _append_brisk_cadence_hint(style: str) -> str:
    cleaned = style.strip()
    if not cleaned:
        return BRISK_CADENCE_RETRY_HINT
    if BRISK_CADENCE_RETRY_HINT in cleaned.lower():
        return cleaned
    return f"{cleaned}, {BRISK_CADENCE_RETRY_HINT}"


def process_chunk_with_qa(
    workspace: Path,
    chunk: PreparedChunk,
    voice_cfg: VoiceConfig,
    *,
    pronunciation_glossary: dict[str, str],
    custom_vocabulary: list[str],
    mode: Literal["standard", "flex", "batch"],
    aligner: Literal["gemini-transcribe-1", "faster-whisper", "mms-fa"],
    max_qa_retries: int = 3,
    flex_fallback_standard: bool = False,
    dense_math_mode: bool = False,
    force: bool = False,
    client: Any | None = None,
    pre_synthesized: tuple[bytes, WavAcousticStats] | None = None,
    sleep_fn: Any = time.sleep,
) -> tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool, int]:
    """Synthesize (or load cached) chunk and run the Audio QA gate with retry escalation.

    Returns ``(wav_bytes, stats, asr_words, qa_report, attempts, cache_hit, tts_calls_sent)``.
    """
    if not force:
        cached = _load_cached_chunk(workspace, chunk)
        if cached is not None:
            wav_bytes, stats, asr_words, qa_data = cached
            metrics = qa_data.get("metrics") or {}
            report = QaReport(
                passed=True,
                wav_duration_s=stats.duration_s,
                active_speech_s=stats.active_speech_s,
                active_speech_ratio=stats.active_speech_ratio,
                rms_dbfs=stats.rms_dbfs,
                peak_dbfs=stats.peak_dbfs,
                max_consecutive_clipped=stats.max_consecutive_clipped,
                max_internal_silence_s=stats.max_internal_silence_s,
                expected_words=len(chunk.clean_words),
                asr_word_count=len(asr_words),
                chunk_wpm=float(metrics.get("chunk_wpm", 0.0)),
                active_wpm=float(metrics.get("active_wpm", 0.0)),
                wer=float(metrics.get("wer", 0.0)),
                tail_active_speech_s=float(metrics.get("tail_active_speech_s", 0.0)),
                head_active_speech_s=float(metrics.get("head_active_speech_s", 0.0)),
            )
            return wav_bytes, stats, asr_words, report, int(qa_data.get("attempts", 1)), True, 0

    current_text = chunk.tts_text_clean
    current_style = chunk.resolved_style
    current_inline_tags = chunk.inline_tags
    synth_mode: Literal["standard", "flex"] = "flex" if mode == "flex" else "standard"
    split_midpoint = False
    tts_calls_sent = 0
    last_report: QaReport | None = None
    last_asr_words: list[AsrWord] = []

    chunk_min = CHUNK_WPM_MIN_DENSE_MATH if dense_math_mode else CHUNK_WPM_MIN
    active_min = ACTIVE_WPM_MIN_DENSE_MATH if dense_math_mode else ACTIVE_WPM_MIN

    def _escalate_after_failure(attempt_idx: int, qa_rep: QaReport) -> None:
        nonlocal current_text, current_style, current_inline_tags, split_midpoint
        is_sluggish = "wpm_anomaly" in qa_rep.failure_reasons and (
            qa_rep.chunk_wpm < chunk_min or qa_rep.active_wpm < active_min
        )
        is_too_fast = "wpm_anomaly" in qa_rep.failure_reasons and (
            qa_rep.chunk_wpm > CHUNK_WPM_MAX or qa_rep.active_wpm > ACTIVE_WPM_MAX
        )
        if attempt_idx == 1:
            if is_sluggish and not is_too_fast:
                current_style = _append_brisk_cadence_hint(current_style)
                logger.warning(
                    "Sluggish WPM on attempt 1 for %s/%s (chunk=%.1f, active=%.1f); "
                    "escalating style cue to %r.",
                    chunk.scene_id,
                    chunk.tts_chunk_id,
                    qa_rep.chunk_wpm,
                    qa_rep.active_wpm,
                    current_style,
                )
        elif attempt_idx >= 2:
            if "spoken_tag" in qa_rep.failure_reasons:
                current_text = _strip_offending_tags(current_text)
                current_inline_tags = []
            elif (
                "trailing_repeat" in qa_rep.failure_reasons
                or "untranscribed_tail" in qa_rep.failure_reasons
                or "wpm_anomaly" in qa_rep.failure_reasons
            ) and len(chunk.clean_words) > 110:
                split_midpoint = True
                if is_sluggish and not is_too_fast:
                    current_style = _append_brisk_cadence_hint(current_style)
            elif is_sluggish and not is_too_fast:
                current_style = _append_brisk_cadence_hint(current_style)
            elif is_too_fast or "wpm_anomaly" in qa_rep.failure_reasons:
                current_style = ""

    try:
        for attempt in range(1, max(1, max_qa_retries) + 1):
            try:
                if attempt == 1 and pre_synthesized is not None:
                    wav_bytes, stats = pre_synthesized
                elif split_midpoint:
                    sub_texts = _split_sentences_balanced(current_text, target_max_words=95)
                    sub_wavs: list[bytes] = []
                    sub_asr_lists: list[list[AsrWord]] = []
                    for sub_txt in sub_texts:
                        tts_calls_sent += 1
                        sw, _ = synthesize_tts_unary(
                            client,
                            voice_cfg=voice_cfg,
                            tts_text_clean=sub_txt,
                            resolved_style=current_style,
                            mode=synth_mode,
                            flex_fallback_standard=flex_fallback_standard,
                            sleep_fn=sleep_fn,
                        )
                        sub_wavs.append(sw)
                        sub_asr_lists.append(
                            align_audio_chunk(
                                sw,
                                tokenize_spoken_words(sub_txt),
                                aligner=aligner,
                                language=voice_cfg.language,
                                custom_vocabulary=custom_vocabulary,
                                client=client,
                                sleep_fn=sleep_fn,
                            )
                        )
                    wav_bytes, part_offsets = concat_pcm_wavs(sub_wavs)
                    stats = inspect_wav_acoustics(wav_bytes)
                    asr_words = [
                        AsrWord(
                            text=w.text,
                            start_s=round(w.start_s + offset, 6),
                            end_s=round(w.end_s + offset, 6),
                        )
                        for part_words, offset in zip(sub_asr_lists, part_offsets, strict=True)
                        for w in part_words
                    ]
                    report = evaluate_audio_qa(
                        stats,
                        chunk.clean_words,
                        current_inline_tags,
                        asr_words,
                        pronunciation_glossary,
                        dense_math_mode=dense_math_mode,
                    )
                    last_report = report
                    last_asr_words = asr_words
                    if report.passed:
                        _save_chunk_cache(
                            workspace,
                            chunk,
                            wav_bytes,
                            report,
                            asr_words,
                            attempts=attempt,
                            aligner=aligner,
                        )
                        return wav_bytes, stats, asr_words, report, attempt, False, tts_calls_sent
                    _quarantine_rejected_wav(
                        workspace, chunk.scene_id, chunk.short_hash, attempt, wav_bytes
                    )
                    _escalate_after_failure(attempt, report)
                    continue
                else:
                    # Single-beat >165w oversize guard: split at sentence boundaries proactively
                    if len(chunk.clean_words) > 165 and attempt == 1:
                        sub_texts = _split_sentences_balanced(current_text, target_max_words=135)
                        if len(sub_texts) > 1:
                            sub_wavs = []
                            sub_asr_lists = []
                            for sub_txt in sub_texts:
                                tts_calls_sent += 1
                                sw, _ = synthesize_tts_unary(
                                    client,
                                    voice_cfg=voice_cfg,
                                    tts_text_clean=sub_txt,
                                    resolved_style=current_style,
                                    mode=synth_mode,
                                    flex_fallback_standard=flex_fallback_standard,
                                    sleep_fn=sleep_fn,
                                )
                                sub_wavs.append(sw)
                                sub_asr_lists.append(
                                    align_audio_chunk(
                                        sw,
                                        tokenize_spoken_words(sub_txt),
                                        aligner=aligner,
                                        language=voice_cfg.language,
                                        custom_vocabulary=custom_vocabulary,
                                        client=client,
                                        sleep_fn=sleep_fn,
                                    )
                                )
                            wav_bytes, part_offsets = concat_pcm_wavs(sub_wavs)
                            stats = inspect_wav_acoustics(wav_bytes)
                            asr_words = [
                                AsrWord(
                                    text=w.text,
                                    start_s=round(w.start_s + offset, 6),
                                    end_s=round(w.end_s + offset, 6),
                                )
                                for part_words, offset in zip(
                                    sub_asr_lists, part_offsets, strict=True
                                )
                                for w in part_words
                            ]
                            report = evaluate_audio_qa(
                                stats,
                                chunk.clean_words,
                                current_inline_tags,
                                asr_words,
                                pronunciation_glossary,
                                dense_math_mode=dense_math_mode,
                            )
                            last_report = report
                            last_asr_words = asr_words
                            if report.passed:
                                _save_chunk_cache(
                                    workspace,
                                    chunk,
                                    wav_bytes,
                                    report,
                                    asr_words,
                                    attempts=attempt,
                                    aligner=aligner,
                                )
                                return (
                                    wav_bytes,
                                    stats,
                                    asr_words,
                                    report,
                                    attempt,
                                    False,
                                    tts_calls_sent,
                                )
                            _quarantine_rejected_wav(
                                workspace, chunk.scene_id, chunk.short_hash, attempt, wav_bytes
                            )
                            _escalate_after_failure(attempt, report)
                            continue

                    tts_calls_sent += 1
                    wav_bytes, stats = synthesize_tts_unary(
                        client,
                        voice_cfg=voice_cfg,
                        tts_text_clean=current_text,
                        resolved_style=current_style,
                        mode=synth_mode,
                        flex_fallback_standard=flex_fallback_standard,
                        sleep_fn=sleep_fn,
                    )
            except ContentFilterError as exc:
                failure = {
                    "scene_id": chunk.scene_id,
                    "tts_chunk_id": chunk.tts_chunk_id,
                    "beat_ids": [pb.beat.beat_id for pb in chunk.beats],
                    "attempts": attempt,
                    "failure_reasons": ["content_filter"],
                    "details": [str(exc)],
                    "expected_text": chunk.tts_text_clean,
                    "asr_text": "",
                }
                raise AudioQaExhaustedError(
                    f"Content filter rejected chunk {chunk.tts_chunk_id} in {chunk.scene_id}",
                    failures=[failure],
                    tts_calls_sent=tts_calls_sent,
                ) from exc

            asr_words = align_audio_chunk(
                wav_bytes,
                chunk.clean_words,
                aligner=aligner,
                language=voice_cfg.language,
                custom_vocabulary=custom_vocabulary,
                client=client,
                sleep_fn=sleep_fn,
            )
            report = evaluate_audio_qa(
                stats,
                chunk.clean_words,
                current_inline_tags,
                asr_words,
                pronunciation_glossary,
                dense_math_mode=dense_math_mode,
            )
            last_report = report
            last_asr_words = asr_words

            if report.passed:
                _save_chunk_cache(
                    workspace,
                    chunk,
                    wav_bytes,
                    report,
                    asr_words,
                    attempts=attempt,
                    aligner=aligner,
                )
                return wav_bytes, stats, asr_words, report, attempt, False, tts_calls_sent

            _quarantine_rejected_wav(
                workspace, chunk.scene_id, chunk.short_hash, attempt, wav_bytes
            )
            logger.warning(
                "Audio QA failed for %s/%s (attempt %d/%d): %s",
                chunk.scene_id,
                chunk.tts_chunk_id,
                attempt,
                max_qa_retries,
                ", ".join(report.failure_reasons),
            )
            _escalate_after_failure(attempt, report)
    except Exception as exc:
        if not isinstance(exc, AudioQaExhaustedError) and tts_calls_sent > 0:
            try:
                exc._ctl_tts_calls_sent = tts_calls_sent  # type: ignore[attr-defined]
            except (AttributeError, TypeError):
                pass
        raise

    assert last_report is not None
    failure_record = {
        "scene_id": chunk.scene_id,
        "tts_chunk_id": chunk.tts_chunk_id,
        "beat_ids": [pb.beat.beat_id for pb in chunk.beats],
        "attempts": max_qa_retries,
        "failure_reasons": last_report.failure_reasons,
        "details": last_report.details,
        "metrics": last_report.to_dict(),
        "expected_text": chunk.tts_text_clean,
        "asr_text": " ".join(w.text for w in last_asr_words),
    }
    raise AudioQaExhaustedError(
        f"Audio QA failed for {chunk.scene_id}/{chunk.tts_chunk_id} after {max_qa_retries} attempts.",
        failures=[failure_record],
        tts_calls_sent=tts_calls_sent,
    )


# ---------------------------------------------------------------------------
# Scene Audio Manifest Assembly & Hard Invariant Assertions
# ---------------------------------------------------------------------------


def assert_scene_audio_manifest_invariants(
    manifest: schemas.SceneAudioManifest,
    scene: schemas.StoryboardScene,
) -> None:
    """Assert the 4 hard SceneAudioManifest invariants before persisting to disk."""
    assert manifest.fps == FPS, f"Expected fps={FPS}, got {manifest.fps}"
    expected_frames = round(manifest.total_scene_duration_s * FPS)
    assert manifest.total_frames == expected_frames, (
        f"total_frames ({manifest.total_frames}) != round(total_scene_duration_s * 30) "
        f"({expected_frames})"
    )

    assert manifest.beats, "Manifest must contain at least one beat."
    assert abs(manifest.beats[0].timeline_start_s - 0.0) <= 1e-6, (
        f"First beat must start at 0.0, got {manifest.beats[0].timeline_start_s}"
    )

    for idx, beat in enumerate(manifest.beats):
        for field_name in ("timeline_start_s", "speech_start_s", "speech_end_s", "timeline_end_s"):
            val = getattr(beat, field_name)
            assert abs(val - q30(val)) <= 1e-6, (
                f"{beat.beat_id}.{field_name}={val} is not frame-quantized to 1/30s"
            )
        if idx > 0:
            prev_end = manifest.beats[idx - 1].timeline_end_s
            assert abs(prev_end - beat.timeline_start_s) <= 1e-6, (
                f"Non-contiguous tiling between beat {idx - 1} ({prev_end}) and {idx} "
                f"({beat.timeline_start_s})"
            )
        for cue_id, cue_t in beat.cues.items():
            assert abs(cue_t - q30(cue_t)) <= 1e-6, (
                f"Cue {cue_id!r} ({cue_t}) is not frame-quantized to 1/30s"
            )
            assert beat.speech_start_s - 1e-6 <= cue_t <= beat.speech_end_s + 1e-6, (
                f"Cue {cue_id!r} ({cue_t}) outside beat speech window "
                f"[{beat.speech_start_s}, {beat.speech_end_s}]"
            )

    last_end = manifest.beats[-1].timeline_end_s
    assert abs(last_end - manifest.total_scene_duration_s) <= 1e-6, (
        f"Last beat timeline_end_s ({last_end}) != total_scene_duration_s "
        f"({manifest.total_scene_duration_s})"
    )

    # Cue completeness against storyboard anchors
    beat_map = {b.beat_id: b for b in manifest.beats}
    for sb_beat in scene.beats:
        expected_ids = [m.group(1) for m in ANCHOR_RE.finditer(sb_beat.audio_track.spoken_text)]
        manifest_beat = beat_map[sb_beat.beat_id]
        for aid in expected_ids:
            assert aid in manifest_beat.cues, (
                f"Missing cue {aid!r} in manifest beat {sb_beat.beat_id}"
            )


def build_scene_audio_manifest(
    scene: schemas.StoryboardScene,
    chunks: list[PreparedChunk],
    chunk_results: dict[str, tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool]],
    pronunciation_glossary: dict[str, str],
) -> schemas.SceneAudioManifest:
    """Build and strictly validate ``SceneAudioManifest`` for one scene."""
    cursor_frame = 0
    beat_timings: list[schemas.BeatAudioTiming] = []
    total_spoken_words = 0
    total_active_speech_frames = 0

    for chunk_idx, chunk in enumerate(chunks):
        wav_bytes, stats, asr_words, qa_report, _attempts, _hit = chunk_results[chunk.tts_chunk_id]
        aligned_chunk_words = align_clean_words_to_asr(
            chunk.clean_words,
            asr_words,
            stats.duration_s,
            pronunciation_glossary,
        )

        # Compute WAV-relative [chunk_audio_start_s, chunk_audio_end_s] per beat in this chunk.
        # Always snap internal multi-beat boundaries via centered RMS valley search even when
        # visual_hold_s == 0.0 so a minor downstream overrun never slices mid-phoneme.
        n_beats = len(chunk.beats)
        split_points: list[float] = [0.0]
        for b_idx in range(n_beats - 1):
            w_start, w_end = chunk.beat_word_spans[b_idx]
            next_start, _ = chunk.beat_word_spans[b_idx + 1]
            prev_word = aligned_chunk_words[w_end - 1] if w_end > w_start else None
            next_word = (
                aligned_chunk_words[next_start] if next_start < len(aligned_chunk_words) else None
            )
            t_prev_end = prev_word.end_s if prev_word is not None else 0.0
            t_next_start = next_word.start_s if next_word is not None else stats.duration_s
            min_bound_s = max(
                split_points[-1] + 0.15,
                prev_word.start_s if prev_word is not None else 0.0,
            )
            max_bound_s = min(
                stats.duration_s,
                next_word.end_s if next_word is not None else stats.duration_s,
            )
            if min_bound_s >= max_bound_s:
                min_bound_s = split_points[-1]
                max_bound_s = stats.duration_s
            split_s = find_rms_valley_s(
                wav_bytes,
                t_prev_end,
                t_next_start,
                min_bound_s=min_bound_s,
                max_bound_s=max_bound_s,
            )
            split_s = max(split_points[-1], min(stats.duration_s, split_s))
            split_rms_db = measure_split_rms_dbfs(wav_bytes, split_s)
            if split_rms_db > _SPLIT_HOT_WARN_DBFS:
                logger.warning(
                    "Hot multi-beat split in %s/%s (%s -> %s) at %.4fs: RMS=%.2f dBFS (> %.1f dBFS)",
                    scene.scene_id,
                    chunk.tts_chunk_id,
                    chunk.beats[b_idx].beat.beat_id,
                    chunk.beats[b_idx + 1].beat.beat_id,
                    split_s,
                    split_rms_db,
                    _SPLIT_HOT_WARN_DBFS,
                )
            split_points.append(split_s)
        split_points.append(stats.duration_s)

        # Track contiguous zero-hold run anchors so consecutive 0.0s-hold beats sharing one
        # WAV placement never accumulate per-beat frame rounding drift (> 0.5 frame).
        run_start_frame = cursor_frame
        run_wav_start_s = split_points[0]

        for b_idx, pb in enumerate(chunk.beats):
            sb_beat = pb.beat
            w_start, w_end = chunk.beat_word_spans[b_idx]
            chunk_start_s = round(split_points[b_idx], 6)
            chunk_end_s = round(split_points[b_idx + 1], 6)
            is_scene_final_beat = chunk_idx == len(chunks) - 1 and b_idx == n_beats - 1

            timeline_start_frame = cursor_frame
            speech_start_frame = timeline_start_frame
            hold_frames = max(0, round(sb_beat.audio_track.visual_hold_s * FPS))
            run_elapsed_s = max(1.0 / FPS, chunk_end_s - run_wav_start_s)
            if is_scene_final_beat and hold_frames == 0:
                target_end_frame = run_start_frame + max(1, math.ceil(run_elapsed_s * FPS - 1e-9))
            else:
                target_end_frame = run_start_frame + max(1, round(run_elapsed_s * FPS))
            speech_end_frame = max(speech_start_frame + 1, target_end_frame)
            speech_dur_frames = speech_end_frame - speech_start_frame
            timeline_end_frame = speech_end_frame + hold_frames
            cursor_frame = timeline_end_frame

            total_spoken_words += len(pb.clean_words)
            total_active_speech_frames += speech_dur_frames

            timeline_start_s = round(timeline_start_frame / FPS, 6)
            speech_start_s = round(speech_start_frame / FPS, 6)
            speech_end_s = round(speech_end_frame / FPS, 6)
            visual_hold_s = round(hold_frames / FPS, 6)
            timeline_end_s = round(timeline_end_frame / FPS, 6)
            run_start_s = round(run_start_frame / FPS, 6)

            # Map beat words to scene-relative frame-quantized coordinates
            beat_words_scene: list[schemas.WordTiming] = []
            prev_w_end = speech_start_s
            beat_aligned_wav = aligned_chunk_words[w_start:w_end]
            for wt in beat_aligned_wav:
                rel_s = run_start_s + (wt.start_s - run_wav_start_s)
                rel_e = run_start_s + (wt.end_s - run_wav_start_s)
                qs = max(speech_start_s, min(speech_end_s, q30(max(prev_w_end, rel_s))))
                qe = max(qs, min(speech_end_s, q30(max(qs, rel_e))))
                beat_words_scene.append(schemas.WordTiming(word=wt.word, start_s=qs, end_s=qe))
                prev_w_end = qe

            # Resolve beat <anchor id="..."/> cues in scene-relative frame-quantized seconds
            cues: dict[str, float] = {}
            for anc in pb.anchors:
                if anc.clean_word_idx < len(beat_aligned_wav):
                    raw_wav_t = beat_aligned_wav[anc.clean_word_idx].start_s
                elif beat_aligned_wav:
                    raw_wav_t = beat_aligned_wav[-1].end_s
                else:
                    raw_wav_t = chunk_start_s
                scene_t = run_start_s + (raw_wav_t - run_wav_start_s)
                clamped = max(speech_start_s, min(speech_end_s, q30(scene_t)))
                cues[anc.anchor_id] = clamped

            caption_words = align_caption_words_to_beat(
                sb_beat.audio_track.caption_text,
                beat_words_scene,
                speech_start_s,
                speech_end_s,
                pronunciation_glossary,
            )

            beat_timings.append(
                schemas.BeatAudioTiming(
                    beat_id=sb_beat.beat_id,
                    tts_chunk_id=chunk.tts_chunk_id,
                    audio_file=chunk.wav_rel_path,
                    style_cue=chunk.style_cue,
                    chunk_audio_start_s=chunk_start_s,
                    chunk_audio_end_s=chunk_end_s,
                    chunk_rms_dbfs=round(qa_report.rms_dbfs, 3),
                    timeline_start_s=timeline_start_s,
                    speech_start_s=speech_start_s,
                    speech_end_s=speech_end_s,
                    visual_hold_s=visual_hold_s,
                    pause_and_ponder=sb_beat.audio_track.pause_and_ponder,
                    timeline_end_s=timeline_end_s,
                    spoken_text=sb_beat.audio_track.spoken_text,
                    caption_text=sb_beat.audio_track.caption_text,
                    cues=cues,
                    words=beat_words_scene,
                    caption_words=caption_words,
                )
            )

            if hold_frames > 0:
                run_start_frame = cursor_frame
                run_wav_start_s = chunk_end_s

    total_frames = cursor_frame
    total_scene_duration_s = round(total_frames / FPS, 6)
    active_speech_s = round(total_active_speech_frames / FPS, 6)
    silence_s = round(max(0.0, total_scene_duration_s - active_speech_s), 6)
    silence_ratio = (
        round(silence_s / total_scene_duration_s, 6) if total_scene_duration_s > 0 else 0.0
    )
    overall_wpm = (
        round(total_spoken_words / (total_scene_duration_s / 60.0), 2)
        if total_scene_duration_s > 0
        else 0.0
    )
    active_wpm = (
        round(total_spoken_words / (active_speech_s / 60.0), 2) if active_speech_s > 0 else 0.0
    )

    manifest = schemas.SceneAudioManifest(
        schema_version="1.0",
        scene_id=scene.scene_id,
        fps=FPS,
        sample_rate=TARGET_SAMPLE_RATE,
        total_frames=total_frames,
        total_scene_duration_s=total_scene_duration_s,
        pacing_summary=schemas.PacingSummary(
            spoken_words=total_spoken_words,
            active_speech_s=active_speech_s,
            silence_s=silence_s,
            silence_ratio=silence_ratio,
            overall_wpm=overall_wpm,
            active_wpm=active_wpm,
        ),
        beats=beat_timings,
    )
    assert_scene_audio_manifest_invariants(manifest, scene)
    return manifest


# ---------------------------------------------------------------------------
# Project Manifest Atomic Update Helper
# ---------------------------------------------------------------------------


def _update_project_manifest_after_tts(
    workspace: Path,
    scene: schemas.StoryboardScene,
    chunks: list[PreparedChunk],
    chunk_results: dict[str, tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool]],
    manifest: schemas.SceneAudioManifest,
    manifest_path: Path,
    *,
    tts_requests_delta: int,
    tts_audio_seconds_delta: float,
    transcribe_audio_seconds_delta: float,
    mode: Literal["standard", "flex", "batch"],
) -> None:
    proj_path = workspace / "project.json"
    if not proj_path.is_file():
        return
    try:
        proj = schemas.load_project_manifest(proj_path)
    except (OSError, ValueError, ValidationError) as exc:
        logger.warning("Skipping project.json update (failed to load): %s", exc)
        return

    entry = proj.scenes.get(scene.scene_id)
    if entry is None:
        entry = schemas.SceneManifestEntry(
            scene_id=scene.scene_id,
            scene_index=scene.scene_index,
            audio_manifest_path=f"03_audio/{scene.scene_id}_audio_manifest.json",
            code_path=f"04_scenes/{scene.scene_id}/scene.py",
        )
        proj.scenes[scene.scene_id] = entry

    tts_records: dict[str, schemas.TtsChunkRecord] = {}
    for ch in chunks:
        _wb, stats, _asr, report, attempts, _hit = chunk_results[ch.tts_chunk_id]
        tts_records[ch.tts_chunk_id] = schemas.TtsChunkRecord(
            tts_chunk_id=ch.tts_chunk_id,
            chunk_hash=ch.full_hash,
            wav_path=ch.wav_rel_path,
            qa_json_path=ch.qa_rel_path,
            qa_passed=report.passed,
            duration_s=round(stats.duration_s, 6),
            active_wpm=round(report.active_wpm, 2),
            wer=round(report.wer, 6),
            attempts=attempts,
        )

    entry.tts_chunks = tts_records
    entry.audio_input_hash = schemas.compute_audio_manifest_input_hash(
        chunk_hashes={ch.tts_chunk_id: ch.full_hash for ch in chunks},
        beat_holds=[
            (
                b.beat_id,
                b.audio_track.visual_hold_s,
                b.audio_track.pause_and_ponder,
                b.audio_track.caption_text,
            )
            for b in scene.beats
        ],
        fps=FPS,
    )
    entry.audio_manifest_path = f"03_audio/{scene.scene_id}_audio_manifest.json"
    entry.audio_manifest_hash = schemas.file_sha256(manifest_path)
    entry.duration_s = manifest.total_scene_duration_s
    if entry.status in {"pending", "stale"}:
        entry.status = "audio_ready"

    # Update telemetry (2027 permanent rates: ~$0.00045/s TTS standard, 50% off flex/batch;
    # ~$0.000047/s transcribe-1)
    tier_mult = 0.5 if mode in {"flex", "batch"} else 1.0
    proj.telemetry.tts_requests_sent += tts_requests_delta
    proj.telemetry.tts_audio_seconds_billed = round(
        proj.telemetry.tts_audio_seconds_billed + tts_audio_seconds_delta, 3
    )
    proj.telemetry.transcribe_audio_seconds_billed = round(
        proj.telemetry.transcribe_audio_seconds_billed + transcribe_audio_seconds_delta, 3
    )
    est_delta = (
        tts_audio_seconds_delta * 0.00045 * tier_mult + transcribe_audio_seconds_delta * 0.000047
    )
    proj.telemetry.estimated_api_cost_usd = round(
        proj.telemetry.estimated_api_cost_usd + est_delta, 6
    )
    proj.updated_at = datetime.now(UTC)
    schemas.save_project_manifest(proj, proj_path)


# ---------------------------------------------------------------------------
# Async Orchestrator
# ---------------------------------------------------------------------------


def _recover_missing_designed_voice(
    workspace: Path,
    voice_cfg: VoiceConfig,
    *,
    auto_recover_voice: bool,
    client: Any,
    sleep_fn: Any = time.sleep,
) -> VoiceConfig:
    if not auto_recover_voice or not (voice_cfg.design_prompt or "").strip():
        raise ConfigError(
            f"Stored Voice Design resource {voice_cfg.voice_id!r} was not found (404) and "
            "cannot be auto-recovered. Re-create it with --bootstrap-voice --force."
        )
    logger.warning(
        "Stored Voice Design resource %s returned 404; auto-recovering from saved design_prompt.",
        voice_cfg.voice_id,
    )
    return bootstrap_voice(
        workspace,
        voice_design_preset=voice_cfg.voice_source_preset,
        design_voice_prompt=voice_cfg.design_prompt,
        base_voice=voice_cfg.base_voice,
        display_name=voice_cfg.display_name,
        language=voice_cfg.language,
        model=voice_cfg.model,
        omit_language_on_synth=voice_cfg.omit_language_on_synth,
        force=True,
        client=client,
        sleep_fn=sleep_fn,
    )


async def run_tts_pipeline(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    target_scenes: list[schemas.StoryboardScene],
    voice_cfg: VoiceConfig,
    *,
    mode: Literal["standard", "flex", "batch"] = "standard",
    aligner: Literal["gemini-transcribe-1", "faster-whisper", "mms-fa"] = "gemini-transcribe-1",
    concurrency: int = 5,
    max_qa_retries: int = 3,
    flex_fallback_standard: bool = False,
    allow_extended_tags: bool = False,
    auto_recover_voice: bool = True,
    dry_run: bool = False,
    force: bool = False,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> dict[str, schemas.SceneAudioManifest]:
    """Run full pre-flight, TTS synthesis, Audio QA (Checks #1-#5 + #4b), alignment, and manifest output."""
    dense_math_mode = storyboard.pacing_profile.dense_math_mode

    def _prepare_chunks_for_voice(
        v_cfg: VoiceConfig,
    ) -> tuple[dict[str, list[PreparedChunk]], list[PreparedChunk], list[PreparedChunk]]:
        s_chunks: dict[str, list[PreparedChunk]] = {}
        flat_chunks: list[PreparedChunk] = []
        for scene in target_scenes:
            chunks = prepare_scene_chunks(scene, v_cfg, allow_extended_tags=allow_extended_tags)
            s_chunks[scene.scene_id] = chunks
            flat_chunks.extend(chunks)
        uncached = [c for c in flat_chunks if force or _load_cached_chunk(workspace, c) is None]
        return s_chunks, flat_chunks, uncached

    # Step 1: Pre-flight prepare & validate all scenes BEFORE any API calls
    scene_chunks, all_chunks, uncached_chunks = _prepare_chunks_for_voice(voice_cfg)
    check_rpd_budget_warning(workspace, len(uncached_chunks), mode=mode)

    if dry_run:
        logger.info(
            "Dry run passed: %d scene(s), %d chunk(s) total, %d uncached.",
            len(target_scenes),
            len(all_chunks),
            len(uncached_chunks),
        )
        return {}

    needs_client = bool(uncached_chunks) and (
        mode in {"standard", "flex", "batch"} or aligner == "gemini-transcribe-1"
    )
    api_client = client
    if api_client is None and needs_client:
        timeout_ms = 600_000 if mode == "flex" else 120_000
        api_client = make_gemini_client(timeout_ms=timeout_ms)

    # Step 2: Designed-voice preflight existence & TTL sync (zero calls when all chunks cached)
    recovered_once = False
    if (
        uncached_chunks
        and voice_cfg.mode == "designed"
        and api_client is not None
        and hasattr(api_client, "voices")
    ):
        bare_id = _normalize_bare_voice_id(voice_cfg.voice_id)
        now = datetime.now(UTC)
        needs_preflight = (
            voice_cfg.expire_time is None
            or (voice_cfg.expire_time - now) <= timedelta(days=VOICE_PREFLIGHT_CHECK_DAYS)
            or (now - voice_cfg.last_used_at) > timedelta(days=VOICE_PREFLIGHT_CHECK_DAYS)
            or mode == "batch"
        )
        if needs_preflight:
            try:
                remote = _call_with_transport_retry(
                    lambda: api_client.voices.get(id=bare_id),
                    sleep_fn=sleep_fn,
                )
                remote_exp = _parse_optional_datetime(_extract_attr_or_key(remote, "expire_time"))
                old_id = voice_cfg.voice_id
                voice_cfg = _persist_voice_config_update(
                    workspace,
                    voice_cfg.model_copy(
                        update={
                            "voice_id": bare_id,
                            "expire_time": remote_exp or voice_cfg.expire_time,
                        }
                    ),
                )
                if voice_cfg.voice_id != old_id:
                    scene_chunks, all_chunks, uncached_chunks = _prepare_chunks_for_voice(voice_cfg)
            except Exception as exc:
                if _is_not_found_error(exc):
                    voice_cfg = _recover_missing_designed_voice(
                        workspace,
                        voice_cfg,
                        auto_recover_voice=auto_recover_voice,
                        client=api_client,
                        sleep_fn=sleep_fn,
                    )
                    recovered_once = True
                    scene_chunks, all_chunks, uncached_chunks = _prepare_chunks_for_voice(voice_cfg)
                else:
                    raise

    custom_vocab = build_custom_vocabulary(storyboard, workspace)
    clamped_conc = max(1, min(8, concurrency))

    def _wave_standard_flex_calls(outcomes: Sequence[Any]) -> int:
        if mode not in {"standard", "flex"}:
            return 0
        total = 0
        for item in outcomes:
            if isinstance(item, AudioQaExhaustedError):
                total += item.tts_calls_sent
            elif isinstance(item, BaseException):
                total += int(getattr(item, "_ctl_tts_calls_sent", 0))
            else:
                _sid, _cid, payload = item
                total += int(payload[6])
        return total

    # Step 3: Synthesis + QA wave with centralized, concurrency-safe at-most-once 404 recovery
    while True:
        batch_audio_map: dict[str, tuple[bytes, WavAcousticStats]] = {}
        if mode == "batch" and uncached_chunks:
            batch_audio_map = run_batch_synthesis(
                api_client,
                workspace,
                uncached_chunks,
                voice_cfg,
                force=force,
                sleep_fn=sleep_fn,
            )

        sem = asyncio.Semaphore(clamped_conc)
        active_voice_cfg = voice_cfg

        async def _run_one(
            ch: PreparedChunk,
            *,
            v_cfg: VoiceConfig = active_voice_cfg,
            b_map: dict[str, tuple[bytes, WavAcousticStats]] = batch_audio_map,
            s_lock: asyncio.Semaphore = sem,
        ) -> tuple[
            str, str, tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool, int]
        ]:
            async with s_lock:
                res = await asyncio.to_thread(
                    process_chunk_with_qa,
                    workspace,
                    ch,
                    v_cfg,
                    pronunciation_glossary=storyboard.pronunciation_glossary,
                    custom_vocabulary=custom_vocab,
                    mode=mode,
                    aligner=aligner,
                    max_qa_retries=max_qa_retries,
                    flex_fallback_standard=flex_fallback_standard,
                    dense_math_mode=dense_math_mode,
                    force=force,
                    client=api_client,
                    pre_synthesized=b_map.get(ch.short_hash),
                    sleep_fn=sleep_fn,
                )
                return ch.scene_id, ch.tts_chunk_id, res

        tasks = [_run_one(ch) for ch in all_chunks]
        raw_outcomes = await asyncio.gather(*tasks, return_exceptions=True)

        has_mid_synth_404 = any(
            isinstance(o, BaseException)
            and not isinstance(o, AudioQaExhaustedError)
            and _is_not_found_error(o)
            for o in raw_outcomes
        )
        if (
            has_mid_synth_404
            and voice_cfg.mode == "designed"
            and not recovered_once
            and api_client is not None
            and hasattr(api_client, "voices")
        ):
            wave_calls = _wave_standard_flex_calls(raw_outcomes)
            if wave_calls > 0:
                increment_rpd_usage(workspace, wave_calls)
            voice_cfg = _recover_missing_designed_voice(
                workspace,
                voice_cfg,
                auto_recover_voice=auto_recover_voice,
                client=api_client,
                sleep_fn=sleep_fn,
            )
            recovered_once = True
            scene_chunks, all_chunks, uncached_chunks = _prepare_chunks_for_voice(voice_cfg)
            continue
        break

    qa_failures: list[dict[str, Any]] = []
    qa_failed_tts_calls = 0
    per_scene_results: dict[
        str, dict[str, tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool]]
    ] = {s.scene_id: {} for s in target_scenes}
    per_scene_tts_calls: dict[str, int] = {s.scene_id: 0 for s in target_scenes}
    per_scene_tts_secs: dict[str, float] = {s.scene_id: 0.0 for s in target_scenes}
    per_scene_asr_secs: dict[str, float] = {s.scene_id: 0.0 for s in target_scenes}

    total_standard_flex_calls = 0
    any_uncached_ran = False
    first_unexpected_exc: BaseException | None = None

    for outcome in raw_outcomes:
        if isinstance(outcome, AudioQaExhaustedError):
            qa_failures.extend(outcome.failures)
            qa_failed_tts_calls += outcome.tts_calls_sent
            if mode in {"standard", "flex"}:
                total_standard_flex_calls += outcome.tts_calls_sent
            if outcome.tts_calls_sent > 0:
                any_uncached_ran = True
            continue
        if isinstance(outcome, BaseException):
            exc_calls = int(getattr(outcome, "_ctl_tts_calls_sent", 0))
            if mode in {"standard", "flex"}:
                total_standard_flex_calls += exc_calls
            if first_unexpected_exc is None:
                first_unexpected_exc = outcome
            continue
        scene_id, chunk_id, (wb, stats, asr_w, report, attempts, cache_hit, calls_sent) = outcome
        per_scene_results[scene_id][chunk_id] = (wb, stats, asr_w, report, attempts, cache_hit)
        per_scene_tts_calls[scene_id] += calls_sent
        if mode in {"standard", "flex"}:
            total_standard_flex_calls += calls_sent
        if not cache_hit:
            any_uncached_ran = True
            per_scene_tts_secs[scene_id] += stats.duration_s * max(1, attempts)
            if aligner == "gemini-transcribe-1":
                per_scene_asr_secs[scene_id] += stats.duration_s * max(1, attempts)

    if total_standard_flex_calls > 0:
        increment_rpd_usage(workspace, total_standard_flex_calls)

    if first_unexpected_exc is not None:
        raise first_unexpected_exc

    # Step 4: Post-synthesis last_used_at (& rolling expire_time slide) update
    if any_uncached_ran:
        old_last_used = voice_cfg.last_used_at
        now = datetime.now(UTC)
        updates: dict[str, Any] = {"last_used_at": now}
        if voice_cfg.mode == "designed" and (now - old_last_used) >= timedelta(days=1):
            updates["expire_time"] = max(voice_cfg.expire_time or now, now + timedelta(days=365))
        voice_cfg = _persist_voice_config_update(workspace, voice_cfg.model_copy(update=updates))

    if qa_failures:
        failures_path = workspace / "03_audio" / "qa_failures.json"
        schemas.save_json_atomic(
            failures_path,
            {
                "schema_version": "1.0",
                "failed_count": len(qa_failures),
                "failures": qa_failures,
                "updated_at": datetime.now(UTC).isoformat(),
            },
        )
        raise AudioQaExhaustedError(
            f"{len(qa_failures)} chunk(s) failed Audio QA. See {failures_path}.",
            failures=qa_failures,
            tts_calls_sent=qa_failed_tts_calls,
        )

    manifests: dict[str, schemas.SceneAudioManifest] = {}
    for scene in target_scenes:
        manifest = build_scene_audio_manifest(
            scene,
            scene_chunks[scene.scene_id],
            per_scene_results[scene.scene_id],
            storyboard.pronunciation_glossary,
        )
        out_path = workspace / "03_audio" / f"{scene.scene_id}_audio_manifest.json"
        schemas.save_json_atomic(out_path, manifest)
        _update_project_manifest_after_tts(
            workspace,
            scene,
            scene_chunks[scene.scene_id],
            per_scene_results[scene.scene_id],
            manifest,
            out_path,
            tts_requests_delta=per_scene_tts_calls[scene.scene_id],
            tts_audio_seconds_delta=per_scene_tts_secs[scene.scene_id],
            transcribe_audio_seconds_delta=per_scene_asr_secs[scene.scene_id],
            mode=mode,
        )
        manifests[scene.scene_id] = manifest

    return manifests


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tts_align.py",
        description="Stage 3a: Gemini 3.8 Flash TTS narration, Audio QA & word alignment.",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        required=False,
        default=None,
        help="Chapter workspace directory (optional for --list-voices / --delete-voice).",
    )
    parser.add_argument(
        "--scenes",
        default="all",
        help="Target scene IDs ('all' or comma-separated scene_id list).",
    )
    parser.add_argument(
        "--storyboard",
        default="02_pedagogy/director_storyboard.json",
        help="Storyboard JSON path (relative to workspace or absolute).",
    )
    parser.add_argument(
        "--model",
        choices=("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"),
        default=None,
        help="Override Gemini 3.8 TTS model.",
    )
    parser.add_argument(
        "--mode",
        choices=("standard", "flex", "batch"),
        default="standard",
        help="Gemini execution mode.",
    )
    parser.add_argument(
        "--aligner",
        choices=("gemini-transcribe-1", "faster-whisper", "mms-fa"),
        default="gemini-transcribe-1",
        help="Word alignment engine.",
    )
    parser.add_argument(
        "--concurrency", type=int, default=5, help="Concurrent TTS/QA workers (1-8)."
    )
    parser.add_argument(
        "--max-qa-retries", type=int, default=3, help="Max Audio QA regen attempts."
    )
    parser.add_argument(
        "--flex-fallback-standard",
        action="store_true",
        help="Allow --mode flex to fall back to standard tier on shed/timeout.",
    )
    parser.add_argument(
        "--allow-extended-tags",
        action="store_true",
        help="Allow full 35-tag official Gemini 3.8 allowlist (<long pause> remains banned).",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Validate & plan chunks without API calls."
    )
    parser.add_argument("--force", action="store_true", help="Bypass cached WAV/QA or voice lock.")

    # Voice bootstrap, adoption & management options
    parser.add_argument(
        "--bootstrap-voice",
        action="store_true",
        help="Create/update voice_config.json (and canonical book-root copy) and exit.",
    )
    parser.add_argument(
        "--voice-preset",
        "--voice",
        dest="voice_preset",
        default=None,
        help="Explicit prebuilt Gemini studio voice ID (e.g. Sadaltager, Sulafat, Charon).",
    )
    parser.add_argument(
        "--voice-design-preset",
        choices=tuple(VOICE_DESIGN_PRESETS.keys()),
        default=None,
        help="Curated Gemini Voice Design preset (default: whiteboard-peer).",
    )
    parser.add_argument("--design-voice", default=None, help="Custom Voice Design or Remix prompt.")
    parser.add_argument(
        "--remix-from",
        default=None,
        help="Base voice_... ID or prebuilt name for Voice Remix (requires --design-voice).",
    )
    parser.add_argument(
        "--adopt-voice-id",
        metavar="VOICE_ID",
        default=None,
        help="Adopt an already-stored voice_... ID via voices.get() ($0 creation cost).",
    )
    parser.add_argument(
        "--voice-gender",
        choices=VALID_VOICE_GENDERS,
        default=None,
        help="Optional gender hint for Voice Design (male, female, neutral).",
    )
    parser.add_argument("--display-name", default=None, help="Display name for voice config.")
    parser.add_argument("--language", default="en-US", help="BCP-47 language pin (default en-US).")
    parser.add_argument(
        "--omit-language-on-synth",
        action="store_true",
        help="Omit language/languageCode on synthesis calls (preserves non-US designed accents).",
    )
    parser.add_argument(
        "--no-auto-recover-voice",
        action="store_true",
        help="Disable automatic 404 designed-voice recreation during synthesis.",
    )
    parser.add_argument(
        "--list-voices",
        action="store_true",
        help="List stored Gemini Voice Design resources (with N/200 quota) and exit.",
    )
    parser.add_argument(
        "--delete-voice",
        metavar="VOICE_ID",
        default=None,
        help="Delete a stored Gemini Voice Design resource by ID and exit.",
    )
    parser.add_argument(
        "--audition-text",
        default=None,
        help="Synthesize one audition clip to 03_audio/voice_audition.wav and report WPM.",
    )
    return parser


def _select_scenes(
    storyboard: schemas.DirectorStoryboard, scenes_arg: str
) -> list[schemas.StoryboardScene]:
    if scenes_arg.strip().lower() == "all":
        return list(storyboard.scenes)
    requested = list(dict.fromkeys(s.strip() for s in scenes_arg.split(",") if s.strip()))
    by_id = {s.scene_id: s for s in storyboard.scenes}
    missing = [sid for sid in requested if sid not in by_id]
    if missing:
        raise PreFlightValidationError(f"Unknown scene_id(s) in --scenes: {', '.join(missing)}")
    return [by_id[sid] for sid in requested]


def _format_voice_bootstrap_output(
    workspace: Path,
    cfg: VoiceConfig,
    *,
    adopted: bool = False,
    audition_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    bm_path = _resolve_book_memory_path(workspace)
    book_cfg_path = (
        bm_path.parent / "voice_config.json"
        if bm_path.is_file() and (bm_path.parent / "voice_config.json").is_file()
        else None
    )
    payload: dict[str, Any] = {
        "status": "ok",
        "voice_config": str(workspace / "03_audio" / "voice_config.json"),
        "book_voice_config": str(book_cfg_path) if book_cfg_path is not None else None,
        "mode": cfg.mode,
        "voice_id": cfg.voice_id,
        "display_name": cfg.display_name,
        "language": cfg.language,
        "voice_source_preset": cfg.voice_source_preset,
        "base_voice": cfg.base_voice,
        "expire_time": cfg.expire_time.isoformat() if cfg.expire_time else None,
        "sample_preview_path": cfg.sample_preview_path,
    }
    if adopted:
        payload["cost_usd"] = 0.0
    if audition_result is not None:
        payload["audition"] = audition_result
    return payload


def main(argv: list[str] | None = None, *, client: Any | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        # Standalone stored-voice management commands require NO --workspace
        if args.list_voices:
            print(json.dumps(list_stored_voices(client=client), indent=2))
            return EXIT_OK

        if args.delete_voice is not None:
            print(json.dumps(delete_stored_voice(args.delete_voice, client=client), indent=2))
            return EXIT_OK

        if args.workspace is None:
            raise PreFlightValidationError(
                "--workspace is required unless using --list-voices or --delete-voice."
            )
        workspace = args.workspace.resolve()

        if args.bootstrap_voice:
            if args.adopt_voice_id:
                cfg = adopt_voice(
                    workspace,
                    voice_id=args.adopt_voice_id,
                    model=args.model or "gemini-3.8-flash-tts",
                    language=args.language,
                    display_name=args.display_name,
                    omit_language_on_synth=args.omit_language_on_synth,
                    force=args.force,
                    client=client,
                )
            else:
                cfg = bootstrap_voice(
                    workspace,
                    voice_preset=args.voice_preset,
                    voice_design_preset=args.voice_design_preset,
                    design_voice_prompt=args.design_voice,
                    base_voice=args.remix_from,
                    voice_gender=args.voice_gender,
                    display_name=args.display_name,
                    language=args.language,
                    model=args.model or "gemini-3.8-flash-tts",
                    omit_language_on_synth=args.omit_language_on_synth,
                    force=args.force,
                    client=client,
                )
            audition_result = (
                audition_voice(workspace, cfg, args.audition_text, client=client)
                if args.audition_text and not args.dry_run
                else None
            )
            out_boot = _format_voice_bootstrap_output(
                workspace,
                cfg,
                adopted=bool(args.adopt_voice_id),
                audition_result=audition_result,
            )
            if args.dry_run:
                out_boot["dry_run"] = True
            print(json.dumps(out_boot, indent=2))
            return EXIT_OK

        voice_cfg: VoiceConfig | None = None
        if args.adopt_voice_id:
            if args.dry_run:
                raise PreFlightValidationError(
                    "--adopt-voice-id requires live voices.get() and cannot be used with --dry-run."
                )
            voice_cfg = adopt_voice(
                workspace,
                voice_id=args.adopt_voice_id,
                model=args.model or "gemini-3.8-flash-tts",
                language=args.language,
                display_name=args.display_name,
                omit_language_on_synth=args.omit_language_on_synth,
                force=args.force,
                client=client,
            )

        sb_path = Path(args.storyboard)
        if not sb_path.is_absolute():
            sb_path = workspace / sb_path

        # Support standalone --audition-text on an existing workspace even without a storyboard
        if args.audition_text and not sb_path.is_file():
            if voice_cfg is None:
                voice_cfg = resolve_voice_config(
                    workspace,
                    model_override=args.model,
                    voice_preset_override=args.voice_preset,
                    dry_run=args.dry_run,
                    force=args.force,
                    client=client,
                )
            audition_result = (
                None
                if args.dry_run
                else audition_voice(workspace, voice_cfg, args.audition_text, client=client)
            )
            out_aud = _format_voice_bootstrap_output(
                workspace,
                voice_cfg,
                adopted=bool(args.adopt_voice_id),
                audition_result=audition_result,
            )
            if args.dry_run:
                out_aud["dry_run"] = True
            print(json.dumps(out_aud, indent=2))
            return EXIT_OK

        if not sb_path.is_file():
            raise PreFlightValidationError(f"Storyboard not found: {sb_path}")

        storyboard = schemas.DirectorStoryboard.model_validate_json(
            sb_path.read_text(encoding="utf-8")
        )
        target_scenes = _select_scenes(storyboard, args.scenes)
        if voice_cfg is None:
            voice_cfg = resolve_voice_config(
                workspace,
                model_override=args.model,
                voice_preset_override=args.voice_preset,
                dry_run=args.dry_run,
                force=args.force,
                client=client,
            )

        audition_result = (
            audition_voice(workspace, voice_cfg, args.audition_text, client=client)
            if args.audition_text and not args.dry_run
            else None
        )

        manifests = asyncio.run(
            run_tts_pipeline(
                workspace,
                storyboard,
                target_scenes,
                voice_cfg,
                mode=args.mode,
                aligner=args.aligner,
                concurrency=args.concurrency,
                max_qa_retries=args.max_qa_retries,
                flex_fallback_standard=args.flex_fallback_standard,
                allow_extended_tags=args.allow_extended_tags,
                auto_recover_voice=not args.no_auto_recover_voice,
                dry_run=args.dry_run,
                force=args.force,
                client=client,
            )
        )
        out_payload: dict[str, Any] = {
            "status": "ok",
            "dry_run": args.dry_run,
            "scenes_processed": list(manifests.keys()),
        }
        if audition_result is not None:
            out_payload["audition"] = audition_result
        print(json.dumps(out_payload, indent=2))
        return EXIT_OK
    except (PreFlightValidationError, ConfigError, ValidationError) as exc:
        print(f"VALIDATION/CONFIG ERROR: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR
    except AudioQaExhaustedError as exc:
        print(f"AUDIO QA FAILED: {exc}", file=sys.stderr)
        return EXIT_QA_FAILED
    except (RuntimeError, OSError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        print(f"RUNTIME ERROR: {exc}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR
    except Exception as exc:
        if _is_api_error(exc):
            print(f"GEMINI API ERROR: {exc}", file=sys.stderr)
            return EXIT_RUNTIME_ERROR
        raise


if __name__ == "__main__":
    raise SystemExit(main())
