"""Stage 3a: Audio-first Gemini 3.8 TTS synthesis, 5-point Audio QA & word alignment.

Implements the locked v1 audio-first narration pipeline for ``chapter-to-lecture``:
  - Pins ``google-genai >= 3.0`` with ``HttpOptions(api_version="v1beta")``.
  - Single warm narrator (``03_audio/voice_config.json``, inheriting
    ``../book_memory.json.voice_config_ref`` when present).
  - Strict inline tag allowlist (``<short pause>``, ``<breath>``, ``<chuckle>`` by
    default; bans ``<long pause>``, SSML, ``[brackets]``, and raw LaTeX/math glyphs).
  - Direct RIFF WAV write (magic-byte verified; zero double-WAV wrapping).
  - Goldilocks 75-150 word chunking, content-addressed SHA-256 caching
    (``sha256:<64hex>`` in ``project.json``, ``<16hex>.{wav,qa.json}`` on disk,
    cache key excludes ``<anchor id="..."/>`` tags for $0 anchor re-timing).
  - Execution modes: ``standard`` | ``flex`` | ``batch`` (idempotent
    ``03_audio/batch_state.json``) + PT-timezone RPD guard (``03_audio/.rpd_usage.json``).
  - 5-point ``gemini-transcribe-1`` Audio QA gate with 3-attempt auto-regeneration
    and optional local ``[local-align]`` (``faster-whisper`` / ``mms-fa``) fallback.
  - Local token-level ``SequenceMatcher`` fuzzy alignment mapping ``<anchor/>`` cues
    and ``caption_words[]`` into frame-quantized (``fps=30``) ``SceneAudioManifest``.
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
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, ValidationError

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
PT_TIMEZONE = ZoneInfo("America/Los_Angeles")
TIER1_RPD_WARNING_THRESHOLD = 90
VOICE_STALE_DAYS = 30

CURATED_PREBUILT_VOICES: dict[str, str] = {
    "Charon": "Charon (Informative Narrator)",
    "Sadaltager": "Sadaltager (Knowledgeable Narrator)",
    "Sulafat": "Sulafat (Warm Narrator)",
    "Erinome": "Erinome (Clear Narrator)",
    "Iapetus": "Iapetus (Clear Narrator)",
    "Schedar": "Schedar (Even Narrator)",
    "Despina": "Despina (Smooth Narrator)",
    "Vindemiatrix": "Vindemiatrix (Gentle Narrator)",
}

PREBUILT_STYLE_MAP: dict[str, str] = dict(schemas.STYLE_CUE_TO_GEMINI_STYLE)
DESIGNED_STYLE_MAP: dict[str, str] = {
    "exposition": "",
    "wonder": schemas.STYLE_CUE_TO_GEMINI_STYLE["wonder"],
    "puzzle": schemas.STYLE_CUE_TO_GEMINI_STYLE["puzzle"],
    "recap": schemas.STYLE_CUE_TO_GEMINI_STYLE["recap"],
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

# 5-point Audio QA WPM anomaly bounds: reflective math narration ("wonder")
# naturally runs ~115-155 chunk WPM with ~145-165 active WPM, while doubled
# takes drop below 95 WPM and sped-up/truncated hallucinations exceed 225-235.
CHUNK_WPM_MIN = 100.0
CHUNK_WPM_MAX = 225.0
ACTIVE_WPM_MIN = 120.0
ACTIVE_WPM_MAX = 235.0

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

    def __init__(self, message: str, failures: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.failures = failures


class VoiceConfig(schemas.StrictModel):
    """Locked schema for ``03_audio/voice_config.json``."""

    schema_version: Literal["1.0"] = "1.0"
    mode: Literal["prebuilt", "designed"] = "prebuilt"
    model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = "gemini-3.8-flash-tts"
    voice_id: str = "Charon"
    display_name: str = "Charon (Informative Narrator)"
    language: str = "en-US"
    design_prompt: str | None = None
    sample_preview_path: str | None = None
    style_map: dict[str, str] = Field(default_factory=lambda: dict(PREBUILT_STYLE_MAP))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_used_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    synthid_watermarked: bool = True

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
# Voice Bootstrap & Book-Memory Inheritance (`03_audio/voice_config.json`)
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


def bootstrap_voice(
    workspace: Path,
    *,
    voice_preset: str = "Charon",
    design_voice_prompt: str | None = None,
    voice_gender: str | None = None,
    display_name: str | None = None,
    language: str = "en-US",
    model: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] = "gemini-3.8-flash-tts",
    force: bool = False,
    client: Any | None = None,
) -> VoiceConfig:
    """Bootstrap ``03_audio/voice_config.json`` (prebuilt or persistent Voice Design)."""
    audio_dir = workspace / "03_audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    voice_cfg_path = audio_dir / "voice_config.json"

    if voice_cfg_path.is_file() and not force and design_voice_prompt:
        existing = VoiceConfig.model_validate_json(voice_cfg_path.read_text(encoding="utf-8"))
        if existing.mode == "designed" and existing.voice_id.startswith("voice_"):
            logger.info(
                "Reusing existing Voice Design resource %s (pass --force to recreate).",
                existing.voice_id,
            )
            return existing

    now = datetime.now(UTC)
    if design_voice_prompt:
        api_client = client or make_gemini_client(timeout_ms=120_000)
        voice_spec: dict[str, Any] = {
            "model": model,
            "type": "prompted",
            "display_name": display_name or "Warm STEM Lecturer",
            "language_code": language,
            "prompted": {"input": design_voice_prompt},
        }
        if voice_gender:
            voice_spec["gender"] = voice_gender
        created = api_client.voices.create(store=True, voice=voice_spec)
        created_id = _extract_attr_or_key(created, "id")
        if not created_id:
            raise RuntimeError("Gemini voices.create() returned no voice id.")

        preview_rel: str | None = None
        sample_audio = _extract_attr_or_key(created, "sample_audio")
        sample_data = _extract_attr_or_key(sample_audio, "data")
        if sample_data:
            preview_bytes, _ = decode_and_normalize_wav(sample_data)
            preview_path = audio_dir / "voice_preview.wav"
            _save_bytes_atomic(preview_path, preview_bytes)
            preview_rel = "03_audio/voice_preview.wav"

        cfg = VoiceConfig(
            mode="designed",
            model=model,
            voice_id=str(created_id),
            display_name=display_name or str(_extract_attr_or_key(created, "display_name") or ""),
            language=language,
            design_prompt=design_voice_prompt,
            sample_preview_path=preview_rel,
            style_map=dict(DESIGNED_STYLE_MAP),
            created_at=now,
            last_used_at=now,
            synthid_watermarked=True,
        )
    else:
        resolved_display = display_name or CURATED_PREBUILT_VOICES.get(
            voice_preset, f"{voice_preset} (Narrator)"
        )
        cfg = VoiceConfig(
            mode="prebuilt",
            model=model,
            voice_id=voice_preset,
            display_name=resolved_display,
            language=language,
            design_prompt=None,
            sample_preview_path=None,
            style_map=dict(PREBUILT_STYLE_MAP),
            created_at=now,
            last_used_at=now,
            synthid_watermarked=True,
        )

    schemas.save_json_atomic(voice_cfg_path, cfg)
    _record_voice_ref_in_book_memory(workspace, voice_cfg_path, overwrite=True)
    return cfg


def resolve_voice_config(
    workspace: Path,
    *,
    model_override: Literal["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"] | None = None,
    client: Any | None = None,
) -> VoiceConfig:
    """Resolve ``03_audio/voice_config.json`` with ``../book_memory.json`` inheritance."""
    audio_dir = workspace / "03_audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    local_cfg_path = audio_dir / "voice_config.json"

    cfg: VoiceConfig | None = None
    if local_cfg_path.is_file():
        cfg = VoiceConfig.model_validate_json(local_cfg_path.read_text(encoding="utf-8"))
    else:
        bm_path = _resolve_book_memory_path(workspace)
        if bm_path.is_file():
            try:
                bm = schemas.load_book_memory(bm_path)
                if bm.voice_config_ref:
                    inherited_path = (bm_path.parent / bm.voice_config_ref).resolve()
                    if inherited_path.is_file():
                        cfg = VoiceConfig.model_validate_json(
                            inherited_path.read_text(encoding="utf-8")
                        )
                        schemas.save_json_atomic(local_cfg_path, cfg)
                        logger.info("Inherited voice_config.json from %s", inherited_path)
            except (OSError, ValueError, ValidationError) as exc:
                logger.warning("Could not inherit voice_config_ref from book_memory: %s", exc)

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
        cfg = bootstrap_voice(workspace, voice_preset="Charon", model=default_model)

    if model_override is not None and cfg.model != model_override:
        cfg = cfg.model_copy(update={"model": model_override})

    # Refresh stale Voice Design resources (>30d) once if client available
    if (
        cfg.mode == "designed"
        and client is not None
        and (datetime.now(UTC) - cfg.last_used_at) > timedelta(days=VOICE_STALE_DAYS)
    ):
        client.voices.get(id=cfg.voice_id)
        cfg = cfg.model_copy(update={"last_used_at": datetime.now(UTC)})
        schemas.save_json_atomic(local_cfg_path, cfg)

    return cfg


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
        language=voice_cfg.language,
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
    frame_active: list[bool] = []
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
    active_speech_s = min(duration_s, active_frame_count * (frame_len / float(sample_rate)))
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
    max_internal_silence_s = max_internal_silence_frames * (frame_len / float(sample_rate))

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
    )


def decode_and_normalize_wav(payload: bytes | str) -> tuple[bytes, WavAcousticStats]:
    """Decode TTS audio payload directly without double-wrapping existing RIFF WAVs."""
    raw = base64.b64decode(payload) if isinstance(payload, str) else bytes(payload)
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        wav_bytes = raw
    else:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SAMPLE_RATE)
            wf.writeframes(raw)
        wav_bytes = buf.getvalue()
        logger.warning("Received headerless PCM; wrapped once as 24kHz mono s16le WAV.")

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


def find_rms_valley_s(wav_bytes: bytes, window_start_s: float, window_end_s: float) -> float:
    """Find the lowest-RMS 10 ms valley inside ``[window_start_s, window_end_s]``."""
    if window_end_s <= window_start_s + 0.01:
        return max(0.0, 0.5 * (window_start_s + window_end_s))

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    samples = array.array("h")
    samples.frombytes(raw[: nframes * 2])
    if sys.byteorder == "big":
        samples.byteswap()

    win_n = max(1, int(sr * 0.01))  # 10 ms = 240 samples @ 24 kHz
    step_n = max(1, win_n // 2)
    start_idx = max(0, min(len(samples) - win_n, int(window_start_s * sr)))
    end_idx = max(start_idx + 1, min(len(samples) - win_n + 1, int(window_end_s * sr)))

    best_center = 0.5 * (window_start_s + window_end_s)
    best_energy = float("inf")
    for pos in range(start_idx, end_idx, step_n):
        seg = samples[pos : pos + win_n]
        if not seg:
            continue
        energy = sum(float(x) * float(x) for x in seg) / len(seg)
        if energy < best_energy:
            best_energy = energy
            best_center = (pos + win_n * 0.5) / float(sr)

    return max(window_start_s, min(window_end_s, best_center))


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
) -> QaReport:
    """Run the 5-point Automated Audio QA Gate."""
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

    # Check 2: WPM Anomaly Bound (chunk_wpm in [100, 225], active_wpm in [120, 235])
    expected_n = len(clean_words)
    chunk_wpm = expected_n / (stats.duration_s / 60.0) if stats.duration_s > 0 else 0.0
    active_wpm = expected_n / (stats.active_speech_s / 60.0) if stats.active_speech_s > 0 else 0.0
    if not (CHUNK_WPM_MIN <= chunk_wpm <= CHUNK_WPM_MAX) or not (
        ACTIVE_WPM_MIN <= active_wpm <= ACTIVE_WPM_MAX
    ):
        reasons.append("wpm_anomaly")
        details.append(
            f"WPM out of bounds (chunk [{CHUNK_WPM_MIN:.0f}, {CHUNK_WPM_MAX:.0f}], "
            f"active [{ACTIVE_WPM_MIN:.0f}, {ACTIVE_WPM_MAX:.0f}]): "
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


def align_caption_words_to_beat(
    caption_text: str,
    beat_words: list[schemas.WordTiming],
    speech_start_s: float,
    speech_end_s: float,
    pronunciation_glossary: dict[str, str],
) -> list[schemas.CaptionWordTiming]:
    """Align clean ``caption_text`` tokens to scene-relative beat word timestamps."""
    cap_tokens = [tok for tok in caption_text.split() if tok]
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
        parts = normalize_token_to_words(bw.word, aliases) or [bw.word.lower()]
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
            is_retryable = isinstance(exc, TimeoutError) or (code in retryable_codes)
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
    language: str,
    tts_text_clean: str,
    resolved_style: str,
    mode: Literal["standard", "flex"] = "standard",
) -> dict[str, Any]:
    """Construct the exact single-speaker Gemini 3.8 TTS ``interactions.create`` kwargs."""
    annotations: list[dict[str, Any]] = (
        [{"type": "speech_metadata", "style": resolved_style}] if resolved_style else []
    )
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
            "speech_config": [
                {"voice": voice_id, "language": language},
            ],
        },
    }
    if mode == "flex":
        kwargs["service_tier"] = "flex"
    return kwargs


def extract_audio_payload_from_interaction(interaction: Any) -> bytes | str:
    """Extract base64 or raw audio bytes from a Gemini Interactions response."""
    output_audio = _extract_attr_or_key(interaction, "output_audio")
    if output_audio is not None:
        data = _extract_attr_or_key(output_audio, "data")
        if data is not None:
            return data

    # Walk interaction.steps[].content[]
    steps = _extract_attr_or_key(interaction, "steps") or []
    for step in steps:
        contents = _extract_attr_or_key(step, "content") or []
        for item in contents:
            if _extract_attr_or_key(item, "type") == "audio":
                data = _extract_attr_or_key(item, "data")
                if data is not None:
                    return data

    # Fallback: interaction.outputs[]
    outputs = _extract_attr_or_key(interaction, "outputs") or []
    for item in outputs:
        if _extract_attr_or_key(item, "type") == "audio":
            data = _extract_attr_or_key(item, "data")
            if data is not None:
                return data

    raise RuntimeError("Gemini interaction response contained no audio payload.")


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
    kwargs = build_tts_interaction_kwargs(
        model=voice_cfg.model,
        voice_id=voice_cfg.voice_id,
        language=voice_cfg.language,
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
            and (isinstance(exc, TimeoutError) or code in {429, 503, 504})
        ):
            logger.warning(
                "Flex tier shed/timed out (%s); falling back to standard tier.",
                code or type(exc).__name__,
            )
            std_kwargs = build_tts_interaction_kwargs(
                model=voice_cfg.model,
                voice_id=voice_cfg.voice_id,
                language=voice_cfg.language,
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

    payload = extract_audio_payload_from_interaction(interaction)
    return decode_and_normalize_wav(payload)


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
            uploaded = client.files.upload(
                file=str(tmp_upload_path), config={"mime_type": "audio/wav"}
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
            except (OSError, RuntimeError, ValueError, AttributeError) as exc:
                logger.warning(
                    "Failed to delete temporary uploaded file %s: %s", uploaded_name, exc
                )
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
    return {
        "key": chunk.short_hash,
        "request": {
            "contents": [{"role": "user", "parts": [part]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "languageCode": voice_cfg.language,
                    "voiceConfig": {"voice": voice_cfg.voice_id},
                },
            },
        },
    }


def _compute_batch_fingerprint(chunks: list[PreparedChunk], voice_cfg: VoiceConfig) -> str:
    payload = {
        "model": voice_cfg.model,
        "voice_id": voice_cfg.voice_id,
        "language": voice_cfg.language,
        "keys": sorted(c.short_hash for c in chunks),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _extract_batch_audio_from_record(rec: dict[str, Any]) -> tuple[str | None, bytes | str | None]:
    key = rec.get("key")
    resp = rec.get("response") or {}
    candidates = resp.get("candidates") or []
    for cand in candidates:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return key, inline["data"]
    return key, None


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

        uploaded = client.files.upload(
            file=str(jsonl_path), config={"mime_type": "application/jsonl"}
        )
        src_name = _extract_attr_or_key(uploaded, "name") or str(jsonl_path)
        job = client.batches.create(
            model=voice_cfg.model,
            src=src_name,
            config={"display_name": f"ctl_tts_{fingerprint[:12]}"},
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
        job = client.batches.get(name=job_name)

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
        job = client.batches.get(name=job_name)

    if cur_state != "JOB_STATE_SUCCEEDED":
        err = _extract_attr_or_key(job, "error")
        raise RuntimeError(f"Batch job {job_name} terminated with {cur_state}: {err}")

    results: dict[str, tuple[bytes, WavAcousticStats]] = {}
    dest = _extract_attr_or_key(job, "dest")
    result_file = _extract_attr_or_key(dest, "file_name")
    inlined = _extract_attr_or_key(dest, "inlined_responses")

    if result_file:
        raw_jsonl = client.files.download(file=result_file)
        text = (
            raw_jsonl.decode("utf-8")
            if isinstance(raw_jsonl, (bytes, bytearray))
            else str(raw_jsonl)
        )
        for line in text.splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            k, payload = _extract_batch_audio_from_record(rec)
            if k and payload is not None:
                results[k] = decode_and_normalize_wav(payload)
    elif inlined:
        for idx, item in enumerate(inlined):
            rec_dict = item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
            k, payload = _extract_batch_audio_from_record(rec_dict)
            if k is None and idx < len(chunks):
                k = chunks[idx].short_hash
            if k and payload is not None:
                results[k] = decode_and_normalize_wav(payload)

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
    force: bool = False,
    client: Any | None = None,
    pre_synthesized: tuple[bytes, WavAcousticStats] | None = None,
    sleep_fn: Any = time.sleep,
) -> tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool, int]:
    """Synthesize (or load cached) chunk and run the 5-point Audio QA gate with retries.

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
                            for part_words, offset in zip(sub_asr_lists, part_offsets, strict=True)
                            for w in part_words
                        ]
                        report = evaluate_audio_qa(
                            stats,
                            chunk.clean_words,
                            current_inline_tags,
                            asr_words,
                            pronunciation_glossary,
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

        _quarantine_rejected_wav(workspace, chunk.scene_id, chunk.short_hash, attempt, wav_bytes)
        logger.warning(
            "Audio QA failed for %s/%s (attempt %d/%d): %s",
            chunk.scene_id,
            chunk.tts_chunk_id,
            attempt,
            max_qa_retries,
            ", ".join(report.failure_reasons),
        )

        # Escalation policy starting after Attempt 2 failure (for Attempt 3+)
        if attempt >= 2:
            if "spoken_tag" in report.failure_reasons:
                current_text = _strip_offending_tags(current_text)
                current_inline_tags = []
            elif (
                "trailing_repeat" in report.failure_reasons
                or "wpm_anomaly" in report.failure_reasons
            ) and len(chunk.clean_words) > 110:
                split_midpoint = True
            elif "wpm_anomaly" in report.failure_reasons:
                current_style = ""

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

    for chunk in chunks:
        wav_bytes, stats, asr_words, qa_report, _attempts, _hit = chunk_results[chunk.tts_chunk_id]
        aligned_chunk_words = align_clean_words_to_asr(
            chunk.clean_words,
            asr_words,
            stats.duration_s,
            pronunciation_glossary,
        )

        # Compute WAV-relative [chunk_audio_start_s, chunk_audio_end_s] per beat in this chunk
        n_beats = len(chunk.beats)
        split_points: list[float] = [0.0]
        for b_idx in range(n_beats - 1):
            w_start, w_end = chunk.beat_word_spans[b_idx]
            next_start, _ = chunk.beat_word_spans[b_idx + 1]
            t_prev_end = aligned_chunk_words[w_end - 1].end_s if w_end > w_start else 0.0
            t_next_start = (
                aligned_chunk_words[next_start].start_s
                if next_start < len(aligned_chunk_words)
                else stats.duration_s
            )
            if chunk.beats[b_idx].beat.audio_track.visual_hold_s > 0.0:
                split_s = find_rms_valley_s(wav_bytes, t_prev_end, t_next_start)
            else:
                split_s = 0.5 * (t_prev_end + t_next_start)
            split_s = max(split_points[-1], min(stats.duration_s, split_s))
            split_points.append(split_s)
        split_points.append(stats.duration_s)

        for b_idx, pb in enumerate(chunk.beats):
            sb_beat = pb.beat
            w_start, w_end = chunk.beat_word_spans[b_idx]
            chunk_start_s = round(split_points[b_idx], 6)
            chunk_end_s = round(split_points[b_idx + 1], 6)
            raw_speech_dur_s = max(1.0 / FPS, chunk_end_s - chunk_start_s)

            timeline_start_frame = cursor_frame
            speech_start_frame = timeline_start_frame
            speech_dur_frames = max(1, round(raw_speech_dur_s * FPS))
            speech_end_frame = speech_start_frame + speech_dur_frames
            hold_frames = max(0, round(sb_beat.audio_track.visual_hold_s * FPS))
            timeline_end_frame = speech_end_frame + hold_frames
            cursor_frame = timeline_end_frame

            total_spoken_words += len(pb.clean_words)
            total_active_speech_frames += speech_dur_frames

            timeline_start_s = round(timeline_start_frame / FPS, 6)
            speech_start_s = round(speech_start_frame / FPS, 6)
            speech_end_s = round(speech_end_frame / FPS, 6)
            visual_hold_s = round(hold_frames / FPS, 6)
            timeline_end_s = round(timeline_end_frame / FPS, 6)

            # Map beat words to scene-relative frame-quantized coordinates
            beat_words_scene: list[schemas.WordTiming] = []
            prev_w_end = speech_start_s
            beat_aligned_wav = aligned_chunk_words[w_start:w_end]
            for wt in beat_aligned_wav:
                rel_s = speech_start_s + (wt.start_s - chunk_start_s)
                rel_e = speech_start_s + (wt.end_s - chunk_start_s)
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
                scene_t = speech_start_s + (raw_wav_t - chunk_start_s)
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
    dry_run: bool = False,
    force: bool = False,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> dict[str, schemas.SceneAudioManifest]:
    """Run full pre-flight, TTS synthesis, 5-point Audio QA, alignment, and manifest output."""
    # Step 1: Pre-flight prepare & validate all scenes BEFORE any API calls
    scene_chunks: dict[str, list[PreparedChunk]] = {}
    all_chunks: list[PreparedChunk] = []
    for scene in target_scenes:
        chunks = prepare_scene_chunks(scene, voice_cfg, allow_extended_tags=allow_extended_tags)
        scene_chunks[scene.scene_id] = chunks
        all_chunks.extend(chunks)

    uncached_chunks = [c for c in all_chunks if force or _load_cached_chunk(workspace, c) is None]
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

    custom_vocab = build_custom_vocabulary(storyboard, workspace)

    # Batch mode: submit/resume all uncached chunks once before QA/alignment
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

    clamped_conc = max(1, min(8, concurrency))
    sem = asyncio.Semaphore(clamped_conc)

    async def _run_one(
        ch: PreparedChunk,
    ) -> tuple[str, str, tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool, int]]:
        async with sem:
            res = await asyncio.to_thread(
                process_chunk_with_qa,
                workspace,
                ch,
                voice_cfg,
                pronunciation_glossary=storyboard.pronunciation_glossary,
                custom_vocabulary=custom_vocab,
                mode=mode,
                aligner=aligner,
                max_qa_retries=max_qa_retries,
                flex_fallback_standard=flex_fallback_standard,
                force=force,
                client=api_client,
                pre_synthesized=batch_audio_map.get(ch.short_hash),
                sleep_fn=sleep_fn,
            )
            return ch.scene_id, ch.tts_chunk_id, res

    tasks = [_run_one(ch) for ch in all_chunks]
    raw_outcomes = await asyncio.gather(*tasks, return_exceptions=True)

    qa_failures: list[dict[str, Any]] = []
    per_scene_results: dict[
        str, dict[str, tuple[bytes, WavAcousticStats, list[AsrWord], QaReport, int, bool]]
    ] = {s.scene_id: {} for s in target_scenes}
    per_scene_tts_calls: dict[str, int] = {s.scene_id: 0 for s in target_scenes}
    per_scene_tts_secs: dict[str, float] = {s.scene_id: 0.0 for s in target_scenes}
    per_scene_asr_secs: dict[str, float] = {s.scene_id: 0.0 for s in target_scenes}

    total_standard_flex_calls = 0

    for outcome in raw_outcomes:
        if isinstance(outcome, AudioQaExhaustedError):
            qa_failures.extend(outcome.failures)
            continue
        if isinstance(outcome, BaseException):
            raise outcome
        scene_id, chunk_id, (wb, stats, asr_w, report, attempts, cache_hit, calls_sent) = outcome
        per_scene_results[scene_id][chunk_id] = (wb, stats, asr_w, report, attempts, cache_hit)
        per_scene_tts_calls[scene_id] += calls_sent
        if mode in {"standard", "flex"}:
            total_standard_flex_calls += calls_sent
        if not cache_hit:
            per_scene_tts_secs[scene_id] += stats.duration_s * max(1, attempts)
            if aligner == "gemini-transcribe-1":
                per_scene_asr_secs[scene_id] += stats.duration_s * max(1, attempts)

    if total_standard_flex_calls > 0:
        increment_rpd_usage(workspace, total_standard_flex_calls)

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
        description="Stage 3a: Gemini 3.8 Flash TTS narration, 5-point Audio QA & word alignment.",
    )
    parser.add_argument(
        "--workspace", type=Path, required=True, help="Chapter workspace directory."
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
    parser.add_argument("--force", action="store_true", help="Bypass cached WAV/QA entries.")

    # Voice bootstrap options
    parser.add_argument(
        "--bootstrap-voice",
        action="store_true",
        help="Create/update 03_audio/voice_config.json and exit.",
    )
    parser.add_argument("--voice-preset", default="Charon", help="Prebuilt Gemini studio voice ID.")
    parser.add_argument(
        "--design-voice", default=None, help="Voice Design prompt for custom voice."
    )
    parser.add_argument(
        "--voice-gender", default=None, help="Optional gender hint for Voice Design."
    )
    parser.add_argument("--display-name", default=None, help="Display name for voice config.")
    parser.add_argument("--language", default="en-US", help="BCP-47 language pin (default en-US).")
    return parser


def _select_scenes(
    storyboard: schemas.DirectorStoryboard, scenes_arg: str
) -> list[schemas.StoryboardScene]:
    if scenes_arg.strip().lower() == "all":
        return list(storyboard.scenes)
    requested = [s.strip() for s in scenes_arg.split(",") if s.strip()]
    by_id = {s.scene_id: s for s in storyboard.scenes}
    missing = [sid for sid in requested if sid not in by_id]
    if missing:
        raise PreFlightValidationError(f"Unknown scene_id(s) in --scenes: {', '.join(missing)}")
    return [by_id[sid] for sid in requested]


def main(argv: list[str] | None = None, *, client: Any | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()

    try:
        if args.bootstrap_voice:
            cfg = bootstrap_voice(
                workspace,
                voice_preset=args.voice_preset,
                design_voice_prompt=args.design_voice,
                voice_gender=args.voice_gender,
                display_name=args.display_name,
                language=args.language,
                model=args.model or "gemini-3.8-flash-tts",
                force=args.force,
                client=client,
            )
            print(
                json.dumps(
                    {
                        "status": "ok",
                        "voice_config": str(workspace / "03_audio" / "voice_config.json"),
                        "mode": cfg.mode,
                        "voice_id": cfg.voice_id,
                        "language": cfg.language,
                    },
                    indent=2,
                )
            )
            return EXIT_OK

        sb_path = Path(args.storyboard)
        if not sb_path.is_absolute():
            sb_path = workspace / sb_path
        if not sb_path.is_file():
            raise PreFlightValidationError(f"Storyboard not found: {sb_path}")

        storyboard = schemas.DirectorStoryboard.model_validate_json(
            sb_path.read_text(encoding="utf-8")
        )
        target_scenes = _select_scenes(storyboard, args.scenes)
        voice_cfg = resolve_voice_config(workspace, model_override=args.model, client=client)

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
                dry_run=args.dry_run,
                force=args.force,
                client=client,
            )
        )
        print(
            json.dumps(
                {
                    "status": "ok",
                    "dry_run": args.dry_run,
                    "scenes_processed": list(manifests.keys()),
                },
                indent=2,
            )
        )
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


if __name__ == "__main__":
    raise SystemExit(main())
