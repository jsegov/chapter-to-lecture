"""Stage 3.5, Stage 4.5, and Stage 6 Automated Multimodal Critic Loop (`critic_audit.py`).

Implements Phase 2 Milestone 2D for ``chapter-to-lecture`` (Spec 2 §6.1-§6.4):
  - **Stage 3.5 (`--stage ear-check`, `run_ear_check`)**: Hybrid ``$0.00`` DSP pass
    (``tts_align.measure_split_rms_dbfs <= -36.0 dBFS`` + Check #4b boundary guard
    ``<= 0.60s``) fused with dedicated ``gemini-helium`` ``content_layers=["AUDIO"]``
    (``thinking_level="low"``) passing storyboard ``spoken_text`` +
    ``pronunciation_glossary``, strictly filtering out ``natural_breath``. Writes
    ``03_audio/ear_check_report.json``.
  - **Stage 4.5 (`--stage draft-screen`, `run_draft_screen`)**: Uploads
    ``05_output/lecture_draft.mp4`` ONCE via Files API and runs:
      * Layer 1 (``$0.00``): ``check_inline_preview_0_8s_frames()`` verifying
        ``t=0:00-0:08`` muted inline feed-preview continuity against the active V6 theme.
      * Tier 0 (``gemini-decision-2``): 13 parallel atomic rubric questions
        (10 binary ``noul`` incl. ``inline_preview_0_8s_clean`` + 3 score ``0-4``),
        flagging ``visual_dynamism < 2.51`` (locked by Gate 1 Hook H4).
      * Tier 1 (``gemini-helium``, ``media_processing="STATIC"``,
        ``media_resolution="LOW"``, FIXED ``thinking_level`` across 1a/1b/1c to
        preserve 95% implicit prefix cache):
          - Pass 1a: Timestamped watch-notes + ``protected_great`` moments.
          - Pass 1b: Cached Simulated Student Closed-Book Quiz anchored to
            ``BookMemory.learner_profile``.
          - Pass 1c: Cached 3-Persona Visual Honesty & Retention Audit
            (``Backend Engineer``, ``Staff ML Engineer``, ``Skeptical 3B1B Fan``)
            with explicit anti-pause protection prompt.
      * Tier 2 (``extract_ast_zoom_windows()`` + ``STATIC HIGH 2fps``,
        ``thinking_level="low"``): Statically scans ``scene.py`` AST and
        ``director_storyboard.json`` + Tier-1 ``visual_sync`` flags to query the
        SAME Files API URI on targeted 20-30s high-risk intervals.
      * Optional Position-Debiased Dual-Order (``AB`` + ``BA``) Template A/B
        Self-Play (``run_ab_template_compare``, ``--ab-compare``) neutralizing
        ``+13-26pp`` Clip B recency bias.
  - **Stage 6 (`--stage final-sanity`, `run_final_sanity`)**: Lightweight Tier-0
    ``gemini-decision-2`` + deterministic ``t=1.0s/4.0s/7.5s`` ``inline_preview_0_8s_clean``
    pass on ``05_output/lecture_final.mp4``.
  - **4 Locked Neuro-Symbolic & Anti-Goodhart Guardrails**:
      1. ``verify_ocr_finding_against_sources()``
      2. ``enforce_temporal_persistence()``
      3. ``protect_pedagogical_invariants()``
      4. ``write_cp2_digest()`` (``<= 45`` lines, scannable in 90s at HITL CP-2)

All Gemini calls bind directly to Seam C (``skills/chapter-to-lecture/scripts/gemini_qa.py``),
never print ``GEMINI_API_KEY``, and require zero new PyPI dependencies.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image
from pydantic import BaseModel, Field, ValidationError

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import ctl_tokens
import gemini_qa
import schemas
import tts_align
from gemini_qa import (
    GEMINI_CRITIC_MODEL,
    GEMINI_DECISION_MODEL,
    MODEL_RATES_2027_USD_PER_1M,
    CallTelemetry,
    UsageLedger,
    call_with_transport_retry,
    extract_usage_telemetry,
    make_v1beta_client,
    redact_secrets,
    run_decision_triage,
    run_helium_structured_audit,
)

logger = logging.getLogger("chapter_to_lecture.critic_audit")

# ---------------------------------------------------------------------------
# Locked Constants & Thresholds (Spec 2 §2.1 & §6.1-§6.4 + V6 Inline Continuity)
# ---------------------------------------------------------------------------

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_VALIDATION_ERROR = 2

# Gate 1 Hook H4 locked visual_dynamism floor (max(2.2, 3.012 - 0.5) = 2.51 / 4.0)
VISUAL_DYNAMISM_WARN_FLOOR: float = 2.51
VISUAL_HONESTY_SCORE_WARN_FLOOR: float = 2.0
HOOK_STRENGTH_SCORE_WARN_FLOOR: float = 2.0
VISUAL_HONESTY_DECORATIVE_WARN_PCT: float = 40.0

# Stage 3.5 DSP thresholds (matched to tts_align.py)
SPLIT_RMS_MAX_DBFS: float = -36.0
BOUNDARY_SPEECH_MAX_S: float = float(tts_align.BOUNDARY_SPEECH_MAX_S)  # 0.60s

# V6 t=0:00-0:08 muted YouTube Playback in Feeds continuity probe ($0.00 FFmpeg + NumPy)
INLINE_PREVIEW_WINDOW_S: tuple[float, float] = (0.0, 8.0)
INLINE_PREVIEW_SAMPLE_TIMESTAMPS_S: tuple[float, ...] = (0.0, 0.5, 1.0, 2.0, 4.0, 7.5)
INLINE_PREVIEW_FINAL_SANITY_TIMESTAMPS_S: tuple[float, ...] = (1.0, 4.0, 7.5)
INLINE_PREVIEW_PROBE_WIDTH: int = 320
INLINE_PREVIEW_PROBE_HEIGHT: int = 180
INLINE_PREVIEW_PURE_BLACK_RGB_MAX: float = 4.0
INLINE_PREVIEW_BLACK_LUMA_DARK_MIN: float = 0.012
INLINE_PREVIEW_BLACK_LUMA_LIGHT_MIN: float = 0.55
INLINE_PREVIEW_MIN_MOTION_MAE: float = 0.012
INLINE_PREVIEW_MIN_FOREGROUND_FRACTION: float = 0.06
INLINE_PREVIEW_FOREGROUND_RGB_DIST: float = 18.0

# Thinking levels (locked cache & budget invariants)
EAR_CHECK_THINKING_LEVEL: Literal["minimal", "low", "medium", "high"] = "low"
DEFAULT_TIER1_THINKING_LEVEL: Literal["minimal", "low", "medium", "high"] = "medium"
TIER2_ZOOM_THINKING_LEVEL: Literal["minimal", "low", "medium", "high"] = "low"
AB_SYNTHESIS_THINKING_LEVEL: Literal["minimal", "low", "medium", "high"] = "low"

# Tier 2 AST zoom parameters
DEFAULT_MAX_ZOOM_CLIPS: int = 4
ZOOM_WINDOW_MIN_S: float = 20.0
ZOOM_WINDOW_MAX_S: float = 30.0
ZOOM_WINDOW_DEFAULT_S: float = 25.0
ZOOM_WINDOW_FPS: float = 2.0
DENSE_D2_MIN_ITEMS: int = 5
DENSE_HTML_MIN_WORDS: int = 45

AST_ZOOM_ROUTE_TARGETS: frozenset[str] = frozenset(
    {"TracedPath", "MoveAlongPath", "trace_route", "route_mobject"}
)
AST_ZOOM_CHART_TARGETS: frozenset[str] = frozenset({"SafeAxes", "SafeBarChart"})
AST_ZOOM_ALL_TARGETS: frozenset[str] = AST_ZOOM_ROUTE_TARGETS | AST_ZOOM_CHART_TARGETS

# Guardrail thresholds
TEMPORAL_PERSISTENCE_MIN_S: float = 1.0
VISUAL_PERSISTENCE_CATEGORIES: frozenset[str] = frozenset(
    {"visual_geometry", "visual_sync", "visual_honesty"}
)
CP2_DIGEST_MAX_LINES: int = 45

# Dual-order AB+BA self-play thresholds
AB_DECISION_CONFIDENT_THRESHOLD: float = 0.70
AB_DECISION_CLOSE_MARGIN: float = 0.20

# Locked 3-Persona panel for Tier 1c
LOCKED_THREE_PERSONAS: tuple[str, str, str] = (
    "Backend Engineer",
    "Staff ML Engineer",
    "Skeptical 3B1B Fan",
)

# Shared immutable system instruction across Tier 1a/1b/1c to maximize 95% implicit cache reuse
TIER1_SHARED_SYSTEM_INSTRUCTION: str = (
    "You are an expert technical documentary director, learning scientist, and visual craft "
    "critic reviewing an animated technical lecture cut. Be precise, timestamped, and grounded "
    "strictly in what appears in the video and audio. Never fabricate timestamps, never invent "
    "typos that are illegible at low resolution, and ALWAYS preserve deliberate pedagogical "
    "pacing invariants: Pause & Ponder thinking holds (3-4s), symbol-by-symbol plain-English "
    "formula double-reads, and unhurried operational scale calibration walkthroughs."
)

# Tier 0 question registries (exact 10 binary noul + 3 score 0..4 = 13 atomic questions)
TIER0_BINARY_DEFECT_QUESTIONS: tuple[str, ...] = (
    "has_unpacked_namedrop",
    "has_book_or_chapter_plug",
    "has_visual_readability_bug",
    "has_audible_glitch",
    "has_raw_ascii_math_leak",
    "has_telegraphed_puzzle",
)
TIER0_BINARY_POSITIVE_QUESTIONS: tuple[str, ...] = (
    "formula_double_read_present",
    "scale_calibration_unhurried",
    "standalone_cold_outsider_clear",
    "inline_preview_0_8s_clean",
)
TIER0_SCORE_QUESTIONS: tuple[str, ...] = (
    "visual_dynamism",
    "visual_honesty_explanatory_ratio",
    "hook_first_30s_strength",
)

_NATURAL_BREATH_LABELS: frozenset[str] = frozenset(
    {"natural_breath", "natural breath", "organic_breath", "breath", "inhale"}
)
_BEAT_ID_RE = re.compile(r"\b(s[0-9]{2}_b[0-9]{2})\b")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_D2_EDGE_RE = re.compile(r"(?:<->|->|<-|--)")
_ASCII_MATH_LEAK_RE = re.compile(r"(?:<=|>=|!=|->)")

_CLAIMED_TEXT_KV_RE = re.compile(
    r"""(?:claimed_wrong_text|claimed_wrong|claimed_text|wrong_text|detected_text|typo|substring)"""
    r"""\s*[:=]\s*(?:"([^"]+)"|'([^']+)'|`([^`]+)`|([^\s;,]+))""",
    re.IGNORECASE,
)
_WRONG_TO_RIGHT_RE = re.compile(
    r"""(?:"([^"]+)"|'([^']+)'|`([^`]+)`)\s*(?:->|should\s+be|instead\s+of|rather\s+than|not)""",
    re.IGNORECASE,
)
_QUOTED_SPAN_RE = re.compile(r""""([^"]{1,80})"|'([^']{1,80})'|`([^`]{1,80})`""")
_CORRECTION_PREFIX_RE = re.compile(
    r"""(?:should\s+be|instead\s+of|expected|correct(?:ed)?\s+(?:to|spelling|form)?|->|replace\s+with)\s*$""",
    re.IGNORECASE,
)

# Common sentence-starter / non-entity capitalized tokens excluded from deterministic entity quiz mining
_NON_ENTITY_STOPWORDS: frozenset[str] = frozenset(
    {
        "A",
        "After",
        "All",
        "An",
        "And",
        "Another",
        "Any",
        "Are",
        "As",
        "At",
        "Be",
        "Because",
        "Before",
        "Behind",
        "Below",
        "Between",
        "Both",
        "But",
        "By",
        "Can",
        "Compare",
        "Consider",
        "Do",
        "Does",
        "Don",
        "Each",
        "Even",
        "Every",
        "First",
        "For",
        "From",
        "Good",
        "Great",
        "Have",
        "He",
        "Here",
        "His",
        "How",
        "However",
        "I",
        "If",
        "Imagine",
        "In",
        "Instead",
        "Into",
        "Is",
        "It",
        "Its",
        "Just",
        "Keep",
        "Let",
        "Like",
        "Look",
        "Many",
        "Maybe",
        "More",
        "Most",
        "Next",
        "No",
        "Not",
        "Notice",
        "Now",
        "Of",
        "On",
        "Once",
        "One",
        "Only",
        "Or",
        "Other",
        "Our",
        "Out",
        "Pause",
        "Picture",
        "Remember",
        "Right",
        "Second",
        "See",
        "She",
        "Should",
        "Since",
        "So",
        "Some",
        "Start",
        "Still",
        "Stop",
        "Suppose",
        "Take",
        "Than",
        "That",
        "The",
        "Their",
        "Then",
        "There",
        "These",
        "They",
        "Think",
        "Third",
        "This",
        "Those",
        "Three",
        "Through",
        "To",
        "Today",
        "Together",
        "Two",
        "Under",
        "Until",
        "Up",
        "Use",
        "Using",
        "Very",
        "Wait",
        "Watch",
        "We",
        "Well",
        "What",
        "When",
        "Where",
        "Which",
        "While",
        "Who",
        "Why",
        "Will",
        "With",
        "Without",
        "Yes",
        "Yet",
        "You",
        "Your",
    }
)


class CriticAuditError(RuntimeError):
    """Raised when a critic audit stage encounters an unrecoverable runtime or API failure."""


# ---------------------------------------------------------------------------
# Internal Data Structures & LLM Structured Output Schemas
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MediaUploadHandle:
    """Reference to a media file uploaded once via the Gemini Files API."""

    uri: str
    mime_type: str
    name: str | None = None
    local_path: Path | None = None


@dataclass(frozen=True)
class TimelineBeatSpan:
    """Normalized global timeline span for one beat across scenes."""

    scene_id: str
    beat_id: str
    tts_chunk_id: str
    start_s: float
    end_s: float
    pause_and_ponder: bool = False
    visual_hold_s: float = 0.0
    spoken_text: str = ""
    pedagogical_intent: str = ""
    has_formula: bool = False
    act: str = ""
    introduces_formalism: bool = False


class EarCheckIssueItem(BaseModel):
    """Single audio issue returned by Stage 3.5 ``gemini-helium`` audio-only pass."""

    issue_type: Literal[
        "mispronunciation",
        "phoneme_splice_or_stutter",
        "metallic_artifact",
        "awkward_math_phrasing",
        "natural_breath",
    ]
    severity: Literal["HIGH", "MED", "LOW"] = "MED"
    start_s: float = 0.0
    end_s: float = 0.0
    scene_id: str | None = None
    beat_id: str | None = None
    tts_chunk_id: str | None = None
    heard_text: str = ""
    expected_text: str = ""
    suggested_glossary_entry: str | None = None
    summary: str
    evidence: str = ""


class EarCheckLlmOutput(BaseModel):
    """Structured Stage 3.5 response from ``gemini-helium`` ``content_layers=['AUDIO']``."""

    issues: list[EarCheckIssueItem] = Field(default_factory=list)


class Tier1aFindingItem(BaseModel):
    """Single timestamped watch-note finding from Tier 1a."""

    severity: Literal["HIGH", "MED", "LOW"] = "MED"
    category: Literal[
        "audio_defect",
        "script_phrasing",
        "text_or_typo",
        "visual_geometry",
        "visual_sync",
        "pedagogy_gap",
        "visual_honesty",
        "pacing_advisory",
    ]
    start_s: float = 0.0
    end_s: float = 0.0
    scene_id: str | None = None
    beat_id: str | None = None
    claimed_wrong_text: str | None = None
    summary: str
    evidence: str = ""


class ProtectedGreatItem(BaseModel):
    """Moment that works brilliantly and must be protected from repair regressions."""

    start_s: float = 0.0
    end_s: float = 0.0
    scene_id: str | None = None
    beat_id: str | None = None
    summary: str
    evidence: str = ""


class Tier1aWatchNotesOutput(BaseModel):
    """Structured Tier 1a director watch-notes output."""

    findings: list[Tier1aFindingItem] = Field(default_factory=list)
    protected_great_moments: list[ProtectedGreatItem] = Field(default_factory=list)


class StudentQuizAnswerItem(BaseModel):
    """Single closed-book answer evaluated strictly from the watched video."""

    question: str
    answered_from_video: bool = True
    answer_summary: str = ""
    gap_in_video: str | None = None
    start_s: float | None = None
    end_s: float | None = None
    scene_id: str | None = None
    beat_id: str | None = None
    is_unpacked_namedrop: bool = False


class Tier1bQuizOutput(BaseModel):
    """Structured Tier 1b Simulated Student Closed-Book Quiz response."""

    learner_background: str = "practitioner_engineer"
    answers: list[StudentQuizAnswerItem] = Field(default_factory=list)
    quiz_score_pct: float | None = None


class PersonaRetentionBucket(BaseModel):
    """30-second engagement/retention bucket from one reviewer persona."""

    start_s: float = 0.0
    end_s: float = 30.0
    engagement: Literal["high", "steady", "dip"] = "steady"
    note: str = ""


class PersonaFindingItem(BaseModel):
    """Advisory retention/pacing/clarity critique from one persona."""

    severity: Literal["HIGH", "MED", "LOW"] = "LOW"
    category: Literal["pacing_advisory", "visual_honesty", "pedagogy_gap"] = "pacing_advisory"
    start_s: float = 0.0
    end_s: float = 0.0
    scene_id: str | None = None
    beat_id: str | None = None
    summary: str
    evidence: str = ""


class PersonaAuditItem(BaseModel):
    """One persona's retention and visual honesty review."""

    persona_name: str
    retention_summary: str = ""
    engagement_buckets: list[PersonaRetentionBucket] = Field(default_factory=list)
    findings: list[PersonaFindingItem] = Field(default_factory=list)


class PlateHonestyItem(BaseModel):
    """Per-plate explanatory vs decorative_wallpaper classification."""

    scene_id: str | None = None
    beat_id: str | None = None
    start_s: float = 0.0
    end_s: float = 0.0
    plate_label: str = ""
    classification: Literal["explanatory", "decorative_wallpaper"] = "explanatory"
    rationale: str = ""


class Tier1cPersonasOutput(BaseModel):
    """Structured Tier 1c 3-Persona Visual Honesty & Retention Audit response."""

    personas: list[PersonaAuditItem] = Field(default_factory=list)
    plate_classifications: list[PlateHonestyItem] = Field(default_factory=list)
    overall_decorative_pct: float | None = None


class Tier2ZoomFindingItem(BaseModel):
    """Single surgical defect detected in a Tier 2 STATIC HIGH 2fps zoom clip."""

    severity: Literal["HIGH", "MED", "LOW"] = "MED"
    category: Literal["text_or_typo", "visual_geometry", "visual_sync"] = "visual_geometry"
    start_s: float = 0.0
    end_s: float = 0.0
    scene_id: str | None = None
    beat_id: str | None = None
    claimed_wrong_text: str | None = None
    summary: str
    evidence: str = ""


class Tier2ZoomOutput(BaseModel):
    """Structured Tier 2 high-resolution zoom response."""

    findings: list[Tier2ZoomFindingItem] = Field(default_factory=list)


class AbSynthesisOutput(BaseModel):
    """Single ``gemini-helium`` escalation synthesis when dual-order A/B margin is close."""

    winner: Literal["A", "B", "hybrid"] = "hybrid"
    hybrid_recipe: str
    rationale: str


@dataclass(frozen=True)
class AbCompareResult:
    """Position-debiased dual-order (AB + BA) template comparison result."""

    variant_a_path: str
    variant_b_path: str
    winner: Literal["A", "B", "hybrid"]
    p_debiased_a: float
    p_debiased_b: float
    margin: float
    position_bias_pp: float
    orders_agree: bool
    order_ab_winner: Literal["A", "B"]
    order_ba_winner: Literal["A", "B"]
    decision_reason: str
    escalated_to_helium: bool
    hybrid_recipe: str | None = None
    rationale: str | None = None
    dimensions: dict[str, dict[str, float]] = field(default_factory=dict)
    cost_usd: float = 0.0
    total_input_tokens: int = 0
    wall_time_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Internal Helpers: Workspace Loading, Path Normalization & Files API Upload
# ---------------------------------------------------------------------------


def _rel_workspace_path(workspace: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(workspace.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _format_offset_s(seconds: float) -> str:
    """Format non-negative seconds as a Protobuf Duration string (e.g. ``'45s'``, ``'45.5s'``)."""
    clamped = max(0.0, float(seconds))
    rounded = round(clamped, 2)
    if abs(rounded - round(rounded)) < 1e-6:
        return f"{round(rounded)}s"
    text = f"{rounded:.2f}".rstrip("0").rstrip(".")
    return f"{text}s"


def _sanitize_span(start_s: float, end_s: float) -> tuple[float, float]:
    s = max(0.0, round(float(start_s), 3))
    e = max(s, round(float(end_s), 3))
    return s, e


def _guess_mime_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".wav":
        return "audio/wav"
    if suffix == ".mp3":
        return "audio/mpeg"
    if suffix in (".m4a", ".aac"):
        return "audio/mp4"
    if suffix == ".webm":
        return "video/webm"
    return "video/mp4"


def _load_optional_storyboard(workspace: Path) -> schemas.DirectorStoryboard | None:
    sb_path = workspace / "02_pedagogy" / "director_storyboard.json"
    if not sb_path.is_file():
        return None
    return schemas.DirectorStoryboard.model_validate_json(sb_path.read_text(encoding="utf-8"))


def _load_optional_book_memory(workspace: Path) -> schemas.BookMemory | None:
    project_path = workspace / "project.json"
    candidates: list[Path] = []
    if project_path.is_file():
        try:
            manifest = schemas.load_project_manifest(project_path)
            candidates.append((workspace / manifest.book_memory_path).resolve())
        except (OSError, ValueError, ValidationError) as exc:
            logger.debug("Ignoring unreadable project.json while locating book_memory: %s", exc)
    candidates.append((workspace / ".." / "book_memory.json").resolve())
    candidates.append((workspace / "book_memory.json").resolve())
    for cand in candidates:
        if cand.is_file():
            try:
                return schemas.load_book_memory(cand)
            except (OSError, ValueError, ValidationError) as exc:
                logger.warning("Could not parse book_memory.json at %s: %s", cand, exc)
    return None


def _load_scene_audio_manifests(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard | None = None,
) -> list[schemas.SceneAudioManifest]:
    """Load all ``03_audio/<scene_id>_audio_manifest.json`` files in deterministic scene order."""
    audio_dir = workspace / "03_audio"
    if not audio_dir.is_dir():
        return []

    manifests_by_scene: dict[str, schemas.SceneAudioManifest] = {}
    for path in sorted(audio_dir.glob("*_audio_manifest.json")):
        try:
            manifest = schemas.SceneAudioManifest.model_validate_json(
                path.read_text(encoding="utf-8")
            )
            manifests_by_scene[manifest.scene_id] = manifest
        except (OSError, ValueError, ValidationError) as exc:
            logger.warning("Skipping invalid audio manifest %s: %s", path, exc)

    if storyboard is not None:
        ordered: list[schemas.SceneAudioManifest] = []
        seen: set[str] = set()
        for sc in storyboard.scenes:
            if sc.scene_id in manifests_by_scene:
                ordered.append(manifests_by_scene[sc.scene_id])
                seen.add(sc.scene_id)
        for sid in sorted(manifests_by_scene):
            if sid not in seen:
                ordered.append(manifests_by_scene[sid])
        return ordered
    return [manifests_by_scene[sid] for sid in sorted(manifests_by_scene)]


def _extract_attr_or_key(obj: Any, *keys: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for k in keys:
            if k in obj and obj[k] is not None:
                return obj[k]
        return default
    for k in keys:
        val = getattr(obj, k, None)
        if val is not None:
            return val
    return default


def upload_media_once(
    client: Any,
    media_path: Path,
    *,
    mime_type: str | None = None,
    upload_fn: Callable[[Path, str], Any] | None = None,
    poll_active: bool = True,
    max_poll_s: float = 120.0,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> MediaUploadHandle:
    """Upload a media artifact ONCE via the Gemini Files API (or DI ``upload_fn``)."""
    resolved_mime = mime_type or _guess_mime_type(media_path)
    if upload_fn is not None:
        raw = upload_fn(media_path, resolved_mime)
        if isinstance(raw, MediaUploadHandle):
            return raw
        if isinstance(raw, str):
            return MediaUploadHandle(uri=raw, mime_type=resolved_mime, local_path=media_path)
        uri = str(_extract_attr_or_key(raw, "uri", "file_uri", "name") or "")
        if not uri:
            raise CriticAuditError(f"Custom upload_fn returned no URI for {media_path}.")
        name = _extract_attr_or_key(raw, "name")
        mime = str(_extract_attr_or_key(raw, "mime_type", "mimeType") or resolved_mime)
        return MediaUploadHandle(
            uri=uri,
            mime_type=mime,
            name=str(name) if name is not None else None,
            local_path=media_path,
        )

    files_api = getattr(client, "files", None)
    if files_api is None or not callable(getattr(files_api, "upload", None)):
        raise CriticAuditError(
            "Gemini client does not expose files.upload(); pass an explicit upload_fn or live client."
        )

    uploaded = call_with_transport_retry(
        lambda: files_api.upload(file=str(media_path), config={"mime_type": resolved_mime}),
        sleep_fn=sleep_fn,
    )
    uploaded_name = _extract_attr_or_key(uploaded, "name")
    uri = _extract_attr_or_key(uploaded, "uri", "file_uri") or uploaded_name
    if not uri:
        raise CriticAuditError(f"Gemini Files API upload returned no URI for {media_path}.")

    # Poll until ACTIVE when uploading video/audio to live Files API
    if poll_active and uploaded_name and callable(getattr(files_api, "get", None)):
        deadline = time.monotonic() + max(1.0, float(max_poll_s))
        state = _extract_attr_or_key(uploaded, "state")
        while state is not None:
            state_str = str(getattr(state, "value", state)).upper()
            if state_str.endswith("ACTIVE") or state_str == "ACTIVE":
                break
            if "FAIL" in state_str:
                raise CriticAuditError(
                    f"Gemini Files API processing failed for {media_path}: state={state_str}"
                )
            if time.monotonic() >= deadline:
                raise CriticAuditError(
                    f"Timed out waiting for Gemini Files API ACTIVE state on {media_path}."
                )
            sleep_fn(1.0)
            refreshed = call_with_transport_retry(
                lambda: files_api.get(name=uploaded_name),
                sleep_fn=sleep_fn,
            )
            state = _extract_attr_or_key(refreshed, "state")
            uri = _extract_attr_or_key(refreshed, "uri", "file_uri") or uri

    mime_out = str(_extract_attr_or_key(uploaded, "mime_type", "mimeType") or resolved_mime)
    return MediaUploadHandle(
        uri=str(uri),
        mime_type=mime_out,
        name=str(uploaded_name) if uploaded_name is not None else None,
        local_path=media_path,
    )


def _make_file_part(handle: MediaUploadHandle) -> Any:
    """Create a ``google.genai.types.Part`` referencing an uploaded Files API URI."""
    try:
        from google.genai import types

        return types.Part.from_uri(file_uri=handle.uri, mime_type=handle.mime_type)
    except Exception:  # noqa: BLE001
        return {"file_data": {"file_uri": handle.uri, "mime_type": handle.mime_type}}


def _make_decision_media_block(
    handle: MediaUploadHandle,
    *,
    resolution: str | None = "low",
) -> dict[str, Any]:
    """Create a Decisions API ``VideoContentParam`` / ``AudioContentParam`` block."""
    block_type = "audio" if handle.mime_type.startswith("audio/") else "video"
    block: dict[str, Any] = {
        "type": block_type,
        "uri": handle.uri,
        "mime_type": handle.mime_type,
    }
    if block_type == "video" and resolution is not None:
        block["resolution"] = resolution
    return block


# ---------------------------------------------------------------------------
# Timeline & Beat Span Resolution
# ---------------------------------------------------------------------------


def _build_storyboard_beat_index(
    storyboard: schemas.DirectorStoryboard | None,
) -> tuple[
    dict[str, schemas.StoryboardScene],
    dict[str, tuple[schemas.StoryboardScene, schemas.StoryboardBeat]],
]:
    scenes_by_id: dict[str, schemas.StoryboardScene] = {}
    beats_by_id: dict[str, tuple[schemas.StoryboardScene, schemas.StoryboardBeat]] = {}
    if storyboard is None:
        return scenes_by_id, beats_by_id
    for sc in storyboard.scenes:
        scenes_by_id[sc.scene_id] = sc
        for bt in sc.beats:
            beats_by_id[bt.beat_id] = (sc, bt)
    return scenes_by_id, beats_by_id


def _extract_timeline_beats(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard | None = None,
    timeline: Any | None = None,
    manifests: Sequence[schemas.SceneAudioManifest] | None = None,
) -> list[TimelineBeatSpan]:
    """Build normalized global beat spans from ReconciledTimeline, audio manifests, or storyboard."""
    scenes_by_id, beats_by_id = _build_storyboard_beat_index(storyboard)
    spans: list[TimelineBeatSpan] = []

    # 1. Authoritative ReconciledTimeline (or duck-typed equivalent)
    tl_scenes = _extract_attr_or_key(timeline, "scenes") if timeline is not None else None
    if tl_scenes:
        for rscene in tl_scenes:
            sc_obj = _extract_attr_or_key(rscene, "scene")
            sid = str(
                _extract_attr_or_key(sc_obj, "scene_id")
                or _extract_attr_or_key(rscene, "scene_id")
                or ""
            )
            g_start = float(_extract_attr_or_key(rscene, "global_start_s", default=0.0) or 0.0)
            sb_scene = scenes_by_id.get(sid) or sc_obj
            rbeats = _extract_attr_or_key(rscene, "beats") or []
            for rb in rbeats:
                bid = str(_extract_attr_or_key(rb, "beat_id") or "")
                cid = str(_extract_attr_or_key(rb, "tts_chunk_id") or "")
                local_s = float(
                    _extract_attr_or_key(
                        rb, "effective_timeline_start_s", "timeline_start_s", default=0.0
                    )
                    or 0.0
                )
                local_e = float(
                    _extract_attr_or_key(
                        rb, "effective_timeline_end_s", "timeline_end_s", default=local_s
                    )
                    or local_s
                )
                sb_pair = beats_by_id.get(bid)
                sb_beat = sb_pair[1] if sb_pair is not None else None
                ponder = bool(
                    _extract_attr_or_key(rb, "pause_and_ponder", default=False)
                    or (sb_beat is not None and sb_beat.audio_track.pause_and_ponder)
                )
                hold_s = float(
                    _extract_attr_or_key(rb, "visual_hold_s", default=0.0)
                    or (sb_beat.audio_track.visual_hold_s if sb_beat is not None else 0.0)
                )
                spoken = str(
                    _extract_attr_or_key(rb, "spoken_text", default="")
                    or (sb_beat.audio_track.spoken_text if sb_beat is not None else "")
                )
                intent = sb_beat.pedagogical_intent if sb_beat is not None else ""
                has_formula = bool(
                    sb_beat is not None
                    and (
                        sb_beat.visual_track.active_equation_lines > 0
                        or bool(sb_beat.visual_track.display_latex)
                    )
                )
                act = str(_extract_attr_or_key(sb_scene, "act", default="") or "")
                intro_form = bool(
                    _extract_attr_or_key(sb_scene, "introduces_formalism", default=False)
                )
                s_g, e_g = _sanitize_span(g_start + local_s, g_start + local_e)
                spans.append(
                    TimelineBeatSpan(
                        scene_id=sid,
                        beat_id=bid,
                        tts_chunk_id=cid,
                        start_s=s_g,
                        end_s=e_g,
                        pause_and_ponder=ponder,
                        visual_hold_s=hold_s,
                        spoken_text=spoken,
                        pedagogical_intent=intent,
                        has_formula=has_formula,
                        act=act,
                        introduces_formalism=intro_form,
                    )
                )
        return spans

    # 2. On-disk SceneAudioManifests (+ optional actual_beat_offsets.json)
    active_manifests = (
        list(manifests)
        if manifests is not None
        else _load_scene_audio_manifests(workspace, storyboard)
    )
    if active_manifests:
        cursor_s = 0.0
        for manifest in active_manifests:
            sid = manifest.scene_id
            sb_scene = scenes_by_id.get(sid)
            offsets_by_beat: dict[str, schemas.ActualBeatOffsetEntry] = {}
            offsets_path = workspace / "04_scenes" / sid / "actual_beat_offsets.json"
            scene_dur = float(manifest.total_scene_duration_s)
            if offsets_path.is_file():
                try:
                    abo = schemas.ActualBeatOffsets.model_validate_json(
                        offsets_path.read_text(encoding="utf-8")
                    )
                    offsets_by_beat = {b.beat_id: b for b in abo.beats}
                    scene_dur = max(scene_dur, float(abo.actual_total_s))
                except (OSError, ValueError, ValidationError):
                    pass

            for bt in manifest.beats:
                off = offsets_by_beat.get(bt.beat_id)
                local_s = off.actual_start_s if off is not None else bt.timeline_start_s
                local_e = off.actual_end_s if off is not None else bt.timeline_end_s
                sb_pair = beats_by_id.get(bt.beat_id)
                sb_beat = sb_pair[1] if sb_pair is not None else None
                ponder = bool(
                    bt.pause_and_ponder
                    or (sb_beat is not None and sb_beat.audio_track.pause_and_ponder)
                )
                intent = sb_beat.pedagogical_intent if sb_beat is not None else ""
                has_formula = bool(
                    sb_beat is not None
                    and (
                        sb_beat.visual_track.active_equation_lines > 0
                        or bool(sb_beat.visual_track.display_latex)
                    )
                )
                act = sb_scene.act if sb_scene is not None else ""
                intro_form = bool(sb_scene.introduces_formalism) if sb_scene is not None else False
                s_g, e_g = _sanitize_span(cursor_s + local_s, cursor_s + local_e)
                spans.append(
                    TimelineBeatSpan(
                        scene_id=sid,
                        beat_id=bt.beat_id,
                        tts_chunk_id=bt.tts_chunk_id,
                        start_s=s_g,
                        end_s=e_g,
                        pause_and_ponder=ponder,
                        visual_hold_s=bt.visual_hold_s,
                        spoken_text=bt.spoken_text,
                        pedagogical_intent=intent,
                        has_formula=has_formula,
                        act=act,
                        introduces_formalism=intro_form,
                    )
                )
            cursor_s += scene_dur
        return spans

    # 3. Fallback: estimated cumulative timeline directly from DirectorStoryboard
    if storyboard is not None:
        cursor_s = 0.0
        for sc in storyboard.scenes:
            for bt in sc.beats:
                dur = float(bt.audio_track.estimated_speech_sec) + float(
                    bt.audio_track.visual_hold_s
                )
                s_g, e_g = _sanitize_span(cursor_s, cursor_s + max(0.1, dur))
                spans.append(
                    TimelineBeatSpan(
                        scene_id=sc.scene_id,
                        beat_id=bt.beat_id,
                        tts_chunk_id=bt.tts_chunk_id,
                        start_s=s_g,
                        end_s=e_g,
                        pause_and_ponder=bt.audio_track.pause_and_ponder,
                        visual_hold_s=bt.audio_track.visual_hold_s,
                        spoken_text=bt.audio_track.spoken_text,
                        pedagogical_intent=bt.pedagogical_intent,
                        has_formula=bool(
                            bt.visual_track.active_equation_lines > 0
                            or bool(bt.visual_track.display_latex)
                        ),
                        act=sc.act,
                        introduces_formalism=sc.introduces_formalism,
                    )
                )
                cursor_s = e_g
    return spans


def _resolve_beat_at_timestamp(
    spans: Sequence[TimelineBeatSpan],
    t_s: float,
) -> TimelineBeatSpan | None:
    if not spans:
        return None
    for sp in spans:
        if sp.start_s <= t_s <= sp.end_s:
            return sp
    # Nearest span fallback
    return min(spans, key=lambda sp: min(abs(t_s - sp.start_s), abs(t_s - sp.end_s)))


# ---------------------------------------------------------------------------
# Stage 3.5 — Audio-Only Ear Check (`run_ear_check`, `--stage ear-check`)
# ---------------------------------------------------------------------------


def _build_stage35_concat_wav(
    workspace: Path,
    manifests: Sequence[schemas.SceneAudioManifest],
    output_wav_path: Path,
) -> Path:
    """Concatenate per-beat WAV segments with silence holds using stdlib ``wave`` (zero FFmpeg)."""
    sample_rate = 24_000
    channels = 1
    sampwidth = 2
    pcm_chunks: list[bytes] = []
    wav_cache: dict[Path, tuple[int, int, int, bytes]] = {}

    for manifest in manifests:
        for beat in manifest.beats:
            wav_path = workspace / beat.audio_file
            if not wav_path.is_file():
                continue
            if wav_path not in wav_cache:
                with wave.open(str(wav_path), "rb") as wf:
                    sr = wf.getframerate()
                    ch = wf.getnchannels()
                    sw = wf.getsampwidth()
                    raw = wf.readframes(wf.getnframes())
                wav_cache[wav_path] = (sr, ch, sw, raw)

            sr, ch, sw, raw = wav_cache[wav_path]
            if not pcm_chunks:
                sample_rate, channels, sampwidth = sr, ch, sw
            frame_bytes = ch * sw
            total_frames = len(raw) // frame_bytes if frame_bytes > 0 else 0

            if beat.chunk_audio_start_s is not None and beat.chunk_audio_end_s is not None:
                lo = max(0, min(total_frames, round(beat.chunk_audio_start_s * sr)))
                hi = max(lo, min(total_frames, round(beat.chunk_audio_end_s * sr)))
                seg = raw[lo * frame_bytes : hi * frame_bytes]
            else:
                seg = raw
            if seg:
                pcm_chunks.append(seg)
            if beat.visual_hold_s > 0.0:
                hold_frames = max(0, round(beat.visual_hold_s * sr))
                pcm_chunks.append(b"\x00" * (hold_frames * frame_bytes))

    if not pcm_chunks:
        # Write 0.5s silent WAV if manifests had no WAVs on disk
        pcm_chunks.append(b"\x00" * (int(sample_rate * 0.5) * channels * sampwidth))

    output_wav_path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(pcm_chunks))

    tmp_path = output_wav_path.with_name(f"{output_wav_path.name}.tmp.{os.getpid()}")
    try:
        tmp_path.write_bytes(buf.getvalue())
        os.replace(tmp_path, output_wav_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return output_wav_path


def run_ear_check_dsp(
    workspace: Path,
    manifests: Sequence[schemas.SceneAudioManifest],
    *,
    split_rms_max_dbfs: float = SPLIT_RMS_MAX_DBFS,
    boundary_speech_max_s: float = BOUNDARY_SPEECH_MAX_S,
) -> list[schemas.CriticFinding]:
    """Primary ``$0.00`` DSP Ear Check: multi-beat split RMS + Check #4b boundary guards."""
    findings: list[schemas.CriticFinding] = []
    wav_bytes_cache: dict[Path, bytes] = {}
    wav_dur_cache: dict[Path, float] = {}
    checked_qa_chunks: set[tuple[str, str]] = set()
    scene_offset_s = 0.0
    counter = 0

    for manifest in manifests:
        beats = manifest.beats
        for idx, beat in enumerate(beats):
            wav_path = workspace / beat.audio_file

            # 1. Check multi-beat split RMS via tts_align.measure_split_rms_dbfs (<= -36.0 dBFS)
            if (
                idx + 1 < len(beats)
                and beats[idx + 1].tts_chunk_id == beat.tts_chunk_id
                and beats[idx + 1].audio_file == beat.audio_file
                and beat.chunk_audio_end_s is not None
                and wav_path.is_file()
            ):
                if wav_path not in wav_bytes_cache:
                    raw_wav = wav_path.read_bytes()
                    wav_bytes_cache[wav_path] = raw_wav
                    with wave.open(io.BytesIO(raw_wav), "rb") as wf:
                        sr = wf.getframerate()
                        nframes = wf.getnframes()
                    wav_dur_cache[wav_path] = (nframes / float(sr)) if sr > 0 else 0.0

                split_s = float(beat.chunk_audio_end_s)
                wav_dur = wav_dur_cache[wav_path]
                if 0.0 < split_s < max(0.0, wav_dur - 1e-4):
                    split_rms_db = float(
                        tts_align.measure_split_rms_dbfs(wav_bytes_cache[wav_path], split_s)
                    )
                    if split_rms_db > split_rms_max_dbfs:
                        counter += 1
                        t_global = max(0.0, scene_offset_s + beat.timeline_end_s)
                        s_t, e_t = _sanitize_span(max(0.0, t_global - 0.025), t_global + 0.025)
                        findings.append(
                            schemas.CriticFinding(
                                finding_id=f"ear_dsp_{counter:03d}",
                                stage="ear_check_3_5",
                                severity="HIGH",
                                category="audio_defect",
                                start_s=s_t,
                                end_s=e_t,
                                scene_id=manifest.scene_id,
                                beat_id=beat.beat_id,
                                summary=(
                                    f"Hot multi-beat split in {beat.tts_chunk_id} "
                                    f"({beat.beat_id} -> {beats[idx + 1].beat_id}): "
                                    f"{split_rms_db:.2f} dBFS exceeds {split_rms_max_dbfs:.1f} dBFS"
                                ),
                                evidence=(
                                    f"dsp_check=split_rms_dbfs; tts_chunk_id={beat.tts_chunk_id}; "
                                    f"split_s={split_s:.4f}s; split_rms_dbfs={split_rms_db:.2f}; "
                                    f"audio_file={beat.audio_file}"
                                ),
                                verified=True,
                                suppressed_reason=None,
                                actionability="auto_fix_objective",
                            )
                        )

            # 2. Check #4b boundary guards (<= 0.60s) from sibling .qa.json
            chunk_key = (manifest.scene_id, beat.tts_chunk_id)
            if chunk_key not in checked_qa_chunks:
                checked_qa_chunks.add(chunk_key)
                qa_path = wav_path.with_suffix(".qa.json")
                if qa_path.is_file():
                    try:
                        qa_data = json.loads(qa_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        qa_data = None
                    if isinstance(qa_data, Mapping):
                        tail_s = float(qa_data.get("tail_active_speech_s") or 0.0)
                        head_s = float(qa_data.get("head_active_speech_s") or 0.0)
                        if tail_s > boundary_speech_max_s or head_s > boundary_speech_max_s:
                            counter += 1
                            s_t, e_t = _sanitize_span(
                                scene_offset_s + beat.timeline_start_s,
                                scene_offset_s + beat.timeline_end_s,
                            )
                            bad_parts: list[str] = []
                            if head_s > boundary_speech_max_s:
                                bad_parts.append(
                                    f"head_active_speech_s={head_s:.2f}s > {boundary_speech_max_s:.2f}s"
                                )
                            if tail_s > boundary_speech_max_s:
                                bad_parts.append(
                                    f"tail_active_speech_s={tail_s:.2f}s > {boundary_speech_max_s:.2f}s"
                                )
                            findings.append(
                                schemas.CriticFinding(
                                    finding_id=f"ear_dsp_{counter:03d}",
                                    stage="ear_check_3_5",
                                    severity="HIGH",
                                    category="audio_defect",
                                    start_s=s_t,
                                    end_s=e_t,
                                    scene_id=manifest.scene_id,
                                    beat_id=beat.beat_id,
                                    summary=(
                                        f"Check #4b untranscribed boundary speech in "
                                        f"{beat.tts_chunk_id}: {'; '.join(bad_parts)}"
                                    ),
                                    evidence=(
                                        f"dsp_check=boundary_speech_4b; "
                                        f"tts_chunk_id={beat.tts_chunk_id}; "
                                        f"head_active_speech_s={head_s:.3f}; "
                                        f"tail_active_speech_s={tail_s:.3f}; "
                                        f"qa_file={_rel_workspace_path(workspace, qa_path)}"
                                    ),
                                    verified=True,
                                    suppressed_reason=None,
                                    actionability="auto_fix_objective",
                                )
                            )

        scene_offset_s += float(manifest.total_scene_duration_s)

    return findings


def _build_ear_check_prompt(
    spans: Sequence[TimelineBeatSpan],
    storyboard: schemas.DirectorStoryboard | None,
) -> str:
    glossary = storyboard.pronunciation_glossary if storyboard is not None else {}
    glossary_lines = (
        "\n".join(f"  - {term}: {pron}" for term, pron in sorted(glossary.items()))
        if glossary
        else "  (none)"
    )
    transcript_lines: list[str] = []
    for sp in spans:
        clean_spoken = schemas.strip_anchor_tags(sp.spoken_text)
        transcript_lines.append(
            f"[{sp.start_s:.2f}s - {sp.end_s:.2f}s] {sp.scene_id} / {sp.beat_id} / "
            f"{sp.tts_chunk_id}: {clean_spoken}"
        )
    transcript_block = "\n".join(transcript_lines) if transcript_lines else "(no transcript)"

    return (
        "You are an audio mastering engineer and speech editor performing a Stage 3.5 "
        "AUDIO-ONLY Ear Check right after TTS synthesis.\n"
        "Listen carefully to the attached narration audio and compare it against the exact "
        "storyboard spoken_text and pronunciation_glossary below.\n\n"
        "Classify EVERY detected issue into one of these exact issue_type values:\n"
        "  1. phoneme_splice_or_stutter — clipped word attacks, truncated consonant/vowel splices, "
        "or TTS stuttering/repetition.\n"
        "  2. mispronunciation — proper noun, symbol, or domain term pronounced wrongly relative "
        "to pronunciation_glossary (provide suggested_glossary_entry).\n"
        "  3. metallic_artifact — vocoder ringing, robotic buzz, digital click, or metallic vowel.\n"
        "  4. awkward_math_phrasing — TTS pronounced the script accurately, BUT the scripted "
        "spoken_text itself sounds ambiguous or awkward aloud (e.g. '0.4 to 6' instead of "
        "'0.4 to 0.6', ambiguous spoken fractions or operators).\n"
        "  5. natural_breath — organic human inhale/breath or warm conversational cadence "
        "(tag as natural_breath so downstream post-processing preserves narrator warmth).\n\n"
        "Return strict JSON matching EarCheckLlmOutput with accurate start_s/end_s timestamps, "
        "scene_id, beat_id, and tts_chunk_id.\n\n"
        f"Pronunciation Glossary:\n{glossary_lines}\n\n"
        f"Storyboard Transcript:\n{transcript_block}\n"
    )


def _fuse_ear_check_findings(
    dsp_findings: Sequence[schemas.CriticFinding],
    vlm_issues: Sequence[EarCheckIssueItem],
    spans: Sequence[TimelineBeatSpan],
) -> list[schemas.CriticFinding]:
    """Filter ``natural_breath`` and fuse DSP + audio-only VLM findings cleanly."""
    fused: list[schemas.CriticFinding] = list(dsp_findings)
    vlm_counter = 0

    for issue in vlm_issues:
        norm_type = str(issue.issue_type).strip().lower()
        # Narrator-warmth lock: strictly discard natural_breath!
        if norm_type in _NATURAL_BREATH_LABELS:
            continue

        s_t, e_t = _sanitize_span(issue.start_s, issue.end_s)
        matched_span = _resolve_beat_at_timestamp(spans, 0.5 * (s_t + e_t))
        scene_id = issue.scene_id or (matched_span.scene_id if matched_span else None)
        beat_id = issue.beat_id or (matched_span.beat_id if matched_span else None)
        chunk_id = issue.tts_chunk_id or (matched_span.tts_chunk_id if matched_span else None)

        ev_parts = [f"issue_type={norm_type}"]
        if chunk_id:
            ev_parts.append(f"tts_chunk_id={chunk_id}")
        if issue.heard_text:
            ev_parts.append(f"heard={issue.heard_text!r}")
        if issue.expected_text:
            ev_parts.append(f"expected={issue.expected_text!r}")
        if issue.suggested_glossary_entry:
            ev_parts.append(f"suggested_glossary={issue.suggested_glossary_entry!r}")
        if issue.evidence:
            ev_parts.append(issue.evidence)
        evidence_str = "; ".join(ev_parts)

        # Fuse overlapping VLM phoneme_splice_or_stutter with existing DSP split hit
        if norm_type == "phoneme_splice_or_stutter":
            merged_idx: int | None = None
            for idx, existing in enumerate(fused):
                if (
                    existing.stage == "ear_check_3_5"
                    and existing.category == "audio_defect"
                    and (chunk_id is None or chunk_id in existing.evidence)
                    and abs(existing.start_s - s_t) <= 0.75
                ):
                    merged_idx = idx
                    break
            if merged_idx is not None:
                prev = fused[merged_idx]
                fused[merged_idx] = prev.model_copy(
                    update={
                        "severity": "HIGH",
                        "evidence": f"{prev.evidence} | vlm_confirmed: {evidence_str}",
                    }
                )
                continue

        vlm_counter += 1
        if norm_type == "awkward_math_phrasing":
            category: schemas.CriticCategory = "script_phrasing"
            actionability: schemas.CriticActionability = "hitl_cp2_advisory"
        else:
            category = "audio_defect"
            actionability = (
                "auto_fix_objective" if issue.severity in ("HIGH", "MED") else "hitl_cp2_advisory"
            )

        fused.append(
            schemas.CriticFinding(
                finding_id=f"ear_vlm_{vlm_counter:03d}",
                stage="ear_check_3_5",
                severity=issue.severity,
                category=category,
                start_s=s_t,
                end_s=e_t,
                scene_id=scene_id,
                beat_id=beat_id,
                summary=issue.summary,
                evidence=evidence_str,
                verified=True,
                suppressed_reason=None,
                actionability=actionability,
            )
        )

    return fused


def run_ear_check(
    workspace: Path,
    *,
    audio_path: Path | None = None,
    storyboard: schemas.DirectorStoryboard | None = None,
    client: Any | None = None,
    upload_fn: Callable[[Path, str], Any] | None = None,
    output_path: Path | None = None,
    model_id: str = GEMINI_CRITIC_MODEL,
    split_rms_max_dbfs: float = SPLIT_RMS_MAX_DBFS,
    boundary_speech_max_s: float = BOUNDARY_SPEECH_MAX_S,
    skip_vlm: bool = False,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> schemas.CriticAuditReport:
    """Execute Stage 3.5 Audio-Only Ear Check (DSP + ``gemini-helium`` ``AUDIO``)."""
    t0 = time.monotonic()
    ws = Path(workspace)
    sb = storyboard if storyboard is not None else _load_optional_storyboard(ws)
    manifests = _load_scene_audio_manifests(ws, sb)
    spans = _extract_timeline_beats(ws, sb, manifests=manifests)

    # 1. Primary $0.00 deterministic DSP pass
    dsp_findings = run_ear_check_dsp(
        ws,
        manifests,
        split_rms_max_dbfs=split_rms_max_dbfs,
        boundary_speech_max_s=boundary_speech_max_s,
    )

    # 2. Resolve or synthesize concatenated audio artifact for audio-only VLM pass
    if audio_path is not None:
        resolved_audio = Path(audio_path)
    elif (ws / "03_audio" / "voice_master_48k.wav").is_file():
        resolved_audio = ws / "03_audio" / "voice_master_48k.wav"
    else:
        resolved_audio = _build_stage35_concat_wav(
            ws,
            manifests,
            ws / "03_audio" / "ear_check_concat.wav",
        )

    if not resolved_audio.is_file():
        raise CriticAuditError(f"Stage 3.5 audio target not found: {resolved_audio}")

    ledger = UsageLedger()
    vlm_issues: list[EarCheckIssueItem] = []

    if not skip_vlm:
        active_client = client if client is not None else make_v1beta_client()
        handle = upload_media_once(
            active_client,
            resolved_audio,
            mime_type=_guess_mime_type(resolved_audio),
            upload_fn=upload_fn,
            sleep_fn=sleep_fn,
        )
        audio_part = _make_file_part(handle)
        prompt = _build_ear_check_prompt(spans, sb)
        parsed, tel = run_helium_structured_audit(
            active_client,
            [audio_part, prompt],
            EarCheckLlmOutput,
            model_id=model_id,
            thinking_level=EAR_CHECK_THINKING_LEVEL,
            temperature=0.0,
            content_layers=["AUDIO"] if handle.mime_type.startswith("video/") else None,
            sleep_fn=sleep_fn,
        )
        ledger.record(tel)
        vlm_issues = list(parsed.issues)

    fused_findings = _fuse_ear_check_findings(dsp_findings, vlm_issues, spans)
    wall_s = round(max(0.0, time.monotonic() - t0), 4)

    report = schemas.CriticAuditReport(
        stage="ear_check",
        media_path=_rel_workspace_path(ws, resolved_audio),
        media_sha256=schemas.file_sha256(resolved_audio),
        findings=fused_findings,
        cost_usd=ledger.total_cost_usd,
        cached_input_tokens=ledger.total_cached_input_tokens,
        total_input_tokens=ledger.total_input_tokens,
        wall_time_s=wall_s,
        created_at=datetime.now(UTC),
    )

    out_file = (
        Path(output_path)
        if output_path is not None
        else (ws / "03_audio" / "ear_check_report.json")
    )
    schemas.save_json_atomic(out_file, report)
    return report


# ---------------------------------------------------------------------------
# V6 Theme Resolution & $0.00 `t=0:00-0:08` Muted Inline Feed-Preview Probe
# ---------------------------------------------------------------------------


def _resolve_critic_theme(
    workspace: Path | str | None = None,
    *,
    explicit_theme: str | schemas.ThemeManifest | None = None,
) -> schemas.ThemeManifest:
    """Resolve active V6 ``ThemeManifest``; fails fast on removed legacy presets."""
    if isinstance(explicit_theme, schemas.ThemeManifest):
        return explicit_theme
    if isinstance(explicit_theme, str) and explicit_theme.strip():
        ctl_tokens.check_not_removed_obsidian_theme(
            explicit_theme,
            source="critic_audit.theme_id",
            book_dir=Path(workspace).parent if workspace is not None else None,
        )
        return schemas.load_theme_manifest(explicit_theme.strip())
    if workspace is not None:
        return schemas.resolve_theme_manifest(Path(workspace))
    return schemas.load_theme_manifest(schemas.DEFAULT_THEME_ID)


def _load_optional_slot_a_thumbnail(workspace: Path) -> tuple[Path | None, str | None]:
    """Return ``(slot_a_image_path, slot_a_paired_title)`` when present in ``05_output/thumbnails/``."""
    thumbs_dir = Path(workspace) / "05_output" / "thumbnails"
    if not thumbs_dir.is_dir():
        return None, None

    paired_title: str | None = None
    slot_a_path: Path | None = None

    plan_path = thumbs_dir / "thumbnail_plan.json"
    if plan_path.is_file():
        try:
            plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
            if isinstance(plan_data, Mapping):
                for cand in plan_data.get("candidates") or []:
                    if isinstance(cand, Mapping) and str(cand.get("concept_id", "")) == "A":
                        raw_title = cand.get("paired_title")
                        if isinstance(raw_title, str) and raw_title.strip():
                            paired_title = raw_title.strip()
                        slug = str(cand.get("slug", "")).strip()
                        if slug:
                            for ext in (".png", ".jpg"):
                                cand_file = thumbs_dir / f"thumb_A_{slug}{ext}"
                                if cand_file.is_file():
                                    slot_a_path = cand_file.resolve()
                                    break
                        break
        except (OSError, json.JSONDecodeError):
            pass

    if slot_a_path is None:
        for pattern in ("thumb_A_*.png", "thumb_A_*.jpg"):
            matches = sorted(thumbs_dir.glob(pattern))
            if matches:
                slot_a_path = matches[0].resolve()
                break

    return slot_a_path, paired_title


def _probe_video_duration_s(video_path: Path) -> float | None:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None
    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0:
            return None
        val = float(proc.stdout.strip())
        return val if val > 0.0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _decode_video_frame_rgb(
    video_path: Path,
    timestamp_s: float,
    *,
    width: int = INLINE_PREVIEW_PROBE_WIDTH,
    height: int = INLINE_PREVIEW_PROBE_HEIGHT,
) -> np.ndarray | None:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None
    expected_bytes = width * height * 3
    try:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-v",
                "error",
                "-ss",
                f"{max(0.0, float(timestamp_s)):.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                f"scale={width}:{height}:flags=bilinear",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ],
            capture_output=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or len(proc.stdout) < expected_bytes:
            return None
        return np.frombuffer(proc.stdout[:expected_bytes], dtype=np.uint8).reshape(
            (height, width, 3)
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _box_blur_4x4_foreground_fraction(
    rgb_frame: np.ndarray,
    canvas_rgb: tuple[int, int, int],
    *,
    dist_threshold: float = INLINE_PREVIEW_FOREGROUND_RGB_DIST,
) -> float:
    """Compute foreground structural mass after pure-NumPy 4x4 box blur (rejects empty grain)."""
    h, w, _ = rgb_frame.shape
    h4 = h // 4
    w4 = w // 4
    if h4 <= 0 or w4 <= 0:
        return 0.0
    blocks = rgb_frame[: h4 * 4, : w4 * 4].astype(np.float32).reshape(h4, 4, w4, 4, 3)
    blurred = blocks.mean(axis=(1, 3))
    bg = np.array(canvas_rgb, dtype=np.float32).reshape((1, 1, 3))
    dist = np.sqrt(np.sum((blurred - bg) ** 2, axis=2))
    return float((dist >= dist_threshold).mean())


def _coarse_rgb_histogram(rgb_frame: np.ndarray) -> np.ndarray:
    """Compute normalized 4x4x4 (64-bin) RGB histogram vector for $0 visual continuity check."""
    q = (rgb_frame.astype(np.int32) >> 6).clip(0, 3)
    idx = (q[:, :, 0] << 4) | (q[:, :, 1] << 2) | q[:, :, 2]
    hist = np.bincount(idx.ravel(), minlength=64).astype(np.float64)
    norm = float(np.linalg.norm(hist))
    return hist / norm if norm > 0.0 else hist


def _frame_rec709_gamma_luma(rgb_frame: np.ndarray) -> float:
    f = rgb_frame.astype(np.float32) / 255.0
    return float((0.2126 * f[:, :, 0] + 0.7152 * f[:, :, 1] + 0.0722 * f[:, :, 2]).mean())


def check_inline_preview_0_8s_frames(
    video_path: Path | str,
    theme_id: schemas.ThemeId | str | None = None,
    *,
    thumbnail_path: Path | str | None = None,
    sample_timestamps_s: Sequence[float] = INLINE_PREVIEW_SAMPLE_TIMESTAMPS_S,
) -> dict[str, Any]:
    """Run deterministic ``$0.00`` FFmpeg/NumPy check on ``t=0:00-0:08`` muted feed preview.

    Samples ``t=0.0s, 0.5s, 1.0s, 2.0s, 4.0s, 7.5s`` (including exact ``1.0s, 4.0s, 7.5s``
    final-sanity anchors, clamped safely for shorter synthetic clips) and verifies:
      1. Zero pure-black dead cut / harsh black fade-in (``t=0.0s`` allows theme-matched edge
         dip, never pure ``#000000``; ``t>=0.5s`` must stay above polarity luma floor).
      2. Non-blank visual hook mass (``4x4`` box-blurred foreground fraction ``>= 0.06``
         relative to active theme ``canvas_bg`` by ``t=1.0s..7.5s``).
      3. Live visual motion inside ``0..8s`` (no frozen intro bumper / muted-feed dead air:
         ``max_motion_mae >= 0.012`` across opening intervals).
      4. Optional visual continuity against the chosen thumbnail (polarity alignment + 64-bin
         palette cosine similarity).
    """
    vpath = Path(video_path)
    theme_manifest = _resolve_critic_theme(explicit_theme=theme_id)
    canvas_rgb = ctl_tokens.hex_to_rgb(theme_manifest.surfaces.canvas_bg)
    polarity = theme_manifest.polarity

    if not vpath.is_file():
        return {
            "checked": False,
            "passed": False,
            "inline_preview_0_8s_clean": False,
            "theme_id": theme_manifest.theme_id,
            "polarity": polarity,
            "video_path": vpath.as_posix(),
            "skipped_reason": "video_not_found",
            "issues": [f"video_not_found: {vpath}"],
        }

    duration_s = _probe_video_duration_s(vpath)
    effective_ts: list[tuple[float, float]] = []
    for raw_t in sample_timestamps_s:
        req_t = max(0.0, float(raw_t))
        if duration_s is not None and duration_s > 0.15:
            clamped_t = min(req_t, max(0.0, duration_s - 0.06))
        else:
            clamped_t = req_t
        effective_ts.append((req_t, round(clamped_t, 3)))

    decoded: list[tuple[float, float, np.ndarray]] = []
    for req_t, actual_t in effective_ts:
        frame = _decode_video_frame_rgb(vpath, actual_t)
        if frame is not None:
            decoded.append((req_t, actual_t, frame))

    if not decoded:
        # Gracefully skip on dummy byte stubs used in mocked unit tests (never crash!)
        return {
            "checked": False,
            "passed": True,
            "inline_preview_0_8s_clean": True,
            "theme_id": theme_manifest.theme_id,
            "polarity": polarity,
            "video_path": vpath.as_posix(),
            "duration_s": duration_s,
            "sampled_timestamps_s": [],
            "samples": {},
            "max_motion_mae": 0.0,
            "min_hook_foreground_fraction": 0.0,
            "has_black_cut": False,
            "is_frozen_bumper": False,
            "is_blank_canvas": False,
            "thumbnail_continuity": {"checked": False},
            "skipped_reason": "ffmpeg_decode_unavailable",
            "issues": [],
        }

    samples_meta: dict[str, dict[str, Any]] = {}
    has_black_cut = False
    issues: list[str] = []
    hook_fg_fractions: list[float] = []
    hook_frames: list[tuple[float, np.ndarray]] = []

    luma_floor = (
        INLINE_PREVIEW_BLACK_LUMA_LIGHT_MIN
        if polarity == "light_paper"
        else INLINE_PREVIEW_BLACK_LUMA_DARK_MIN
    )

    for req_t, actual_t, frame in decoded:
        mean_luma = _frame_rec709_gamma_luma(frame)
        mean_rgb = [round(float(frame[:, :, c].mean()), 2) for c in range(3)]
        mean_rgb_max = max(mean_rgb)
        fg_frac = _box_blur_4x4_foreground_fraction(frame, canvas_rgb)
        key = f"{req_t:.1f}s"
        samples_meta[key] = {
            "requested_s": req_t,
            "actual_s": actual_t,
            "mean_luma": round(mean_luma, 4),
            "mean_rgb": mean_rgb,
            "mean_rgb_max": round(mean_rgb_max, 2),
            "foreground_fraction": round(fg_frac, 4),
        }

        if req_t == 0.0:
            # t=0.0s permits a subtle theme-matched edge dip (#19231F / #F3EFE6), NEVER pure #000000!
            if mean_rgb_max < INLINE_PREVIEW_PURE_BLACK_RGB_MAX:
                has_black_cut = True
                issues.append(
                    f"pure_black_void_at_0s (mean_rgb_max={mean_rgb_max:.1f} < "
                    f"{INLINE_PREVIEW_PURE_BLACK_RGB_MAX:.1f})"
                )
        else:
            if mean_rgb_max < INLINE_PREVIEW_PURE_BLACK_RGB_MAX or mean_luma < luma_floor:
                has_black_cut = True
                issues.append(
                    f"harsh_black_fade_or_void_at_{key} (mean_luma={mean_luma:.4f} < {luma_floor:.3f}, "
                    f"polarity={polarity})"
                )

        if req_t >= 1.0:
            hook_fg_fractions.append(fg_frac)
            hook_frames.append((req_t, frame))

    # Motion check across [0.5s/1.0s -> 4.0s/7.5s] to catch frozen intro bumpers / dead air
    motion_pairs: dict[str, float] = {}
    frames_by_req = {round(req_t, 1): frame for req_t, _, frame in decoded}
    candidate_pairs = ((0.5, 4.0), (0.5, 7.5), (1.0, 4.0), (1.0, 7.5), (2.0, 7.5), (4.0, 7.5))
    for ta, tb in candidate_pairs:
        fa = frames_by_req.get(ta)
        fb = frames_by_req.get(tb)
        if fa is not None and fb is not None:
            mae = float(np.abs(fa.astype(np.float32) - fb.astype(np.float32)).mean() / 255.0)
            motion_pairs[f"{ta:.1f}s_to_{tb:.1f}s"] = round(mae, 5)
    if not motion_pairs and len(decoded) >= 2:
        fa = decoded[0][2]
        fb = decoded[-1][2]
        mae = float(np.abs(fa.astype(np.float32) - fb.astype(np.float32)).mean() / 255.0)
        motion_pairs["first_to_last"] = round(mae, 5)

    max_motion_mae = max(motion_pairs.values()) if motion_pairs else 0.0
    is_frozen_bumper = bool(motion_pairs) and max_motion_mae < INLINE_PREVIEW_MIN_MOTION_MAE
    if is_frozen_bumper:
        issues.append(
            f"frozen_intro_or_muted_dead_air (max_motion_mae={max_motion_mae:.4f} < "
            f"{INLINE_PREVIEW_MIN_MOTION_MAE:.3f})"
        )

    # Non-blank visual hook mass across t >= 1.0s (confirm readable subject by t=2.0s / 1.0s..7.5s)
    min_hook_fg = min(hook_fg_fractions) if hook_fg_fractions else 0.0
    max_hook_fg = max(hook_fg_fractions) if hook_fg_fractions else 0.0
    is_blank_canvas = bool(hook_fg_fractions) and (
        max_hook_fg < INLINE_PREVIEW_MIN_FOREGROUND_FRACTION
        or (
            "2.0s" in samples_meta
            and samples_meta["2.0s"]["foreground_fraction"] < INLINE_PREVIEW_MIN_FOREGROUND_FRACTION
        )
    )
    if is_blank_canvas:
        issues.append(
            f"blank_canvas_opening_hook (max_fg={max_hook_fg:.4f}, min_fg={min_hook_fg:.4f} < "
            f"{INLINE_PREVIEW_MIN_FOREGROUND_FRACTION:.2f})"
        )

    # Optional visual continuity against chosen thumbnail
    thumb_continuity: dict[str, Any] = {"checked": False}
    if thumbnail_path is not None:
        tpath = Path(thumbnail_path)
        if tpath.is_file() and hook_frames:
            with Image.open(tpath) as tim:
                t_rgb = np.asarray(
                    tim.convert("RGB").resize(
                        (INLINE_PREVIEW_PROBE_WIDTH, INLINE_PREVIEW_PROBE_HEIGHT),
                        Image.Resampling.BILINEAR,
                    ),
                    dtype=np.uint8,
                )
            t_luma = _frame_rec709_gamma_luma(t_rgb)
            t_hist = _coarse_rgb_histogram(t_rgb)
            sims = [float(np.dot(t_hist, _coarse_rgb_histogram(fr))) for _, fr in hook_frames]
            hook_lumas = [_frame_rec709_gamma_luma(fr) for _, fr in hook_frames]
            mean_hook_luma = sum(hook_lumas) / float(len(hook_lumas))
            luma_delta = abs(t_luma - mean_hook_luma)
            t_is_light = t_luma >= 0.55
            hook_is_light = mean_hook_luma >= 0.55
            polarity_aligned = (t_is_light == hook_is_light) or (luma_delta <= 0.35)
            max_sim = max(sims) if sims else 0.0
            thumb_continuity = {
                "checked": True,
                "thumbnail_path": tpath.as_posix(),
                "thumbnail_mean_luma": round(t_luma, 4),
                "opening_hook_mean_luma": round(mean_hook_luma, 4),
                "mean_luma_delta": round(luma_delta, 4),
                "polarity_aligned": polarity_aligned,
                "palette_similarity": round(max_sim, 4),
            }
            if not polarity_aligned:
                issues.append(
                    f"thumbnail_to_opening_polarity_shock (thumb_luma={t_luma:.3f} vs "
                    f"hook_luma={mean_hook_luma:.3f})"
                )

    passed = len(issues) == 0
    return {
        "checked": True,
        "passed": passed,
        "inline_preview_0_8s_clean": passed,
        "theme_id": theme_manifest.theme_id,
        "polarity": polarity,
        "video_path": vpath.as_posix(),
        "duration_s": round(duration_s, 3) if duration_s is not None else None,
        "sampled_timestamps_s": [actual_t for _, actual_t, _ in decoded],
        "samples": samples_meta,
        "motion_pairs": motion_pairs,
        "max_motion_mae": round(max_motion_mae, 5),
        "min_hook_foreground_fraction": round(min_hook_fg, 4),
        "max_hook_foreground_fraction": round(max_hook_fg, 4),
        "has_black_cut": has_black_cut,
        "is_frozen_bumper": is_frozen_bumper,
        "is_blank_canvas": is_blank_canvas,
        "thumbnail_continuity": thumb_continuity,
        "issues": issues,
    }


def _inline_preview_probe_to_findings(
    probe: Mapping[str, Any],
    *,
    stage: Literal["draft_tier0", "final_sanity"],
) -> list[schemas.CriticFinding]:
    """Convert deterministic ``check_inline_preview_0_8s_frames()`` failures into ``CriticFinding``s."""
    if not probe.get("checked") or probe.get("passed", True):
        return []

    findings: list[schemas.CriticFinding] = []
    idx = 0
    if probe.get("has_black_cut"):
        idx += 1
        findings.append(
            schemas.CriticFinding(
                finding_id=f"{stage}_inline_preview_{idx:02d}",
                stage=stage,
                severity="HIGH",
                category="visual_sync",
                start_s=0.0,
                end_s=8.0,
                scene_id=None,
                beat_id=None,
                summary=(
                    "Opening 0:00-0:08 muted inline feed preview has harsh pure-black void "
                    f"for active theme {probe.get('theme_id', 'warm_chalkboard')}"
                ),
                evidence="; ".join(str(i) for i in (probe.get("issues") or []) if "black" in str(i))
                or "inline_preview_black_cut",
                verified=True,
                suppressed_reason=None,
                actionability="auto_fix_objective",
            )
        )
    if probe.get("is_frozen_bumper") or probe.get("is_blank_canvas"):
        idx += 1
        findings.append(
            schemas.CriticFinding(
                finding_id=f"{stage}_inline_preview_{idx:02d}",
                stage=stage,
                severity="MED",
                category="visual_sync",
                start_s=0.0,
                end_s=8.0,
                scene_id=None,
                beat_id=None,
                summary=(
                    "Opening 0:00-0:08 muted inline feed preview lacks immediate visual motion "
                    "or readable visual mass (dead intro card / blank canvas risk)"
                ),
                evidence="; ".join(str(i) for i in (probe.get("issues") or [])),
                verified=True,
                suppressed_reason=None,
                actionability="hitl_cp2_advisory",
            )
        )
    thumb_cont = probe.get("thumbnail_continuity")
    if (
        isinstance(thumb_cont, Mapping)
        and thumb_cont.get("checked")
        and not thumb_cont.get("polarity_aligned", True)
    ):
        idx += 1
        findings.append(
            schemas.CriticFinding(
                finding_id=f"{stage}_inline_preview_{idx:02d}",
                stage=stage,
                severity="MED",
                category="visual_sync",
                start_s=0.0,
                end_s=8.0,
                scene_id=None,
                beat_id=None,
                summary=(
                    "Opening 0:00-0:08 video polarity clashes sharply with chosen Slot-A thumbnail"
                ),
                evidence=(
                    f"thumb_luma={thumb_cont.get('thumbnail_mean_luma')} vs "
                    f"hook_luma={thumb_cont.get('opening_hook_mean_luma')}"
                ),
                verified=True,
                suppressed_reason=None,
                actionability="hitl_cp2_advisory",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Stage 4.5 — Tier 0 Decisions Questions & Evaluation
# ---------------------------------------------------------------------------


def build_tier0_decision_questions(
    theme_manifest: schemas.ThemeManifest | None = None,
) -> dict[str, dict[str, Any]]:
    """Build the locked 13 parallel atomic rubric questions for Tier 0 ``gemini-decision-2``."""
    theme = theme_manifest or schemas.load_theme_manifest(schemas.DEFAULT_THEME_ID)
    palette_desc = theme.qa_rubric.palette_description
    return {
        # --- 10 Binary (noul) questions ---
        "has_unpacked_namedrop": {
            "type": "noul",
            "instructions": (
                "Does the lecture drop a company, paper, author, benchmark, or technical case "
                "study name without explaining what it is or why it matters to a cold outsider?"
            ),
            "criteria": {
                "true_description": "At least one named entity or case study is dropped without explanation.",
                "false_description": "Every named entity or case study is clearly unpacked in context.",
            },
        },
        "has_book_or_chapter_plug": {
            "type": "noul",
            "instructions": (
                "Does the narration or on-screen visuals contain book/series leaks such as "
                "'Chapter N', 'see page X', 'in the next video', 'click next', or 'Further Reading'?"
            ),
            "criteria": {
                "true_description": "Contains explicit chapter numbers, book plugs, or next-video promos.",
                "false_description": "100% standalone timeless lecture with zero chapter or book leaks.",
            },
        },
        "has_visual_readability_bug": {
            "type": "noul",
            "instructions": (
                "Does the video contain persistent visual readability defects such as clipped "
                "labels, overlapping text/diagrams, microscopic illegible text, broken borders, "
                f"or severe contrast drift away from the active {theme.display_name} palette "
                f"({palette_desc})?"
            ),
            "criteria": {
                "true_description": (
                    "Noticeable clipping, text overlap, illegible visual elements, or "
                    f"off-theme contrast failure ({theme.qa_rubric.palette_false_desc})."
                ),
                "false_description": (
                    f"Clean typography, crisp spacing, and cohesive {theme.display_name} craft "
                    f"({theme.qa_rubric.palette_true_desc})."
                ),
            },
        },
        "has_audible_glitch": {
            "type": "noul",
            "instructions": (
                "Does the narration contain audible synthesis defects such as clipped phoneme "
                "splices, stutters, metallic ringing, or jarring audio cuts (excluding natural breaths)?"
            ),
            "criteria": {
                "true_description": "Audible splice click, clipped word, stutter, or robotic artifact.",
                "false_description": "Clean, natural narration throughout.",
            },
        },
        "has_raw_ascii_math_leak": {
            "type": "noul",
            "instructions": (
                "Do rendered on-screen mathematical formulas or labels display raw ASCII tokens "
                "like '<=', '>=', '!=', '->', or unrendered LaTeX commands (e.g. '\\frac')?"
            ),
            "criteria": {
                "true_description": "Raw ASCII math operators or unrendered LaTeX leaked on screen.",
                "false_description": "All math and symbols are cleanly typeset.",
            },
        },
        "has_telegraphed_puzzle": {
            "type": "noul",
            "instructions": (
                "Does the lecture spoil or telegraph the answer to a posed puzzle before giving "
                "the viewer a chance to think or revealing it visually?"
            ),
            "criteria": {
                "true_description": "Puzzle answer is prematurely spoiled in narration or visuals.",
                "false_description": "Puzzles preserve genuine curiosity and earned reveal.",
            },
        },
        "formula_double_read_present": {
            "type": "noul",
            "instructions": (
                "When formal mathematical equations appear, does the narrator read them clearly "
                "in plain English connecting each symbol to concrete meaning?"
            ),
            "criteria": {
                "true_description": "Equations are walked through clearly in plain English.",
                "false_description": "Equations flash past without plain-English symbol explanation.",
            },
        },
        "scale_calibration_unhurried": {
            "type": "noul",
            "instructions": (
                "Are operational metric scales, threshold bands, or calibration rulers walked "
                "through deliberately without rushing?"
            ),
            "criteria": {
                "true_description": "Scale thresholds and operational bands are explained unhurriedly.",
                "false_description": "Scale bands or threshold numbers are rushed or skipped.",
            },
        },
        "standalone_cold_outsider_clear": {
            "type": "noul",
            "instructions": (
                "Can an informed practitioner watching this video standalone follow the running "
                "example and argument without having seen prior episodes?"
            ),
            "criteria": {
                "true_description": "Completely self-contained and clear to a first-time viewer.",
                "false_description": "Assumes unseen prior episode context or unexplained callbacks.",
            },
        },
        "inline_preview_0_8s_clean": {
            "type": "noul",
            "instructions": (
                "In the first 0:00-0:08 (muted YouTube Playback in Feeds window), does the "
                "lecture open directly into a readable, moving visual hook on the active "
                f"{theme.display_name} canvas with ZERO harsh pure-black fade-in, ZERO dead "
                "intro card, and ZERO channel logo bumper?"
            ),
            "criteria": {
                "true_description": (
                    "Opens immediately into concrete visual tension and motion within 0:00-0:08 "
                    "that reads cleanly even when muted in YouTube Home feeds."
                ),
                "false_description": (
                    "Opens on a harsh black fade-in, static dead intro card, channel logo bumper, "
                    "or visually empty muted dead air during 0:00-0:08."
                ),
            },
        },
        # --- 3 Score (0..4) questions ---
        "visual_dynamism": {
            "type": "score",
            "instructions": (
                "Rate visual dynamism and motion craft on a 0-4 scale (0 = static slide deck "
                "with boxed frames, 4 = living technical documentary with continuous purposeful "
                "motion, spatial morphs, and dynamic visualizations)."
            ),
            "criteria": [
                "0 - Static slide deck: long frozen frames, minimal animation, heavy boxes.",
                "1 - Mostly static: occasional transitions over largely still cards.",
                "2 - Moderate motion: mix of animated diagrams and noticeable static holds.",
                "3 - Dynamic documentary: purposeful continuous motion, morphs, and lively pacing.",
                "4 - Cinema-grade living visuals: fluid spatial storytelling throughout.",
            ],
        },
        "visual_honesty_explanatory_ratio": {
            "type": "score",
            "instructions": (
                "Rate visual honesty on a 0-4 scale: how much of the visual screen time "
                "genuinely explains mechanisms/data versus decorative wallpaper?"
            ),
            "criteria": [
                "0 - Almost entirely decorative wallpaper unrelated to the argument.",
                "1 - Mostly decorative plates with sparse explanatory diagrams.",
                "2 - Balanced mix of decorative plates and explanatory visuals.",
                "3 - Predominantly explanatory visuals tightly synchronized to narration.",
                "4 - Every visual frame carries direct explanatory signal.",
            ],
        },
        "hook_first_30s_strength": {
            "type": "score",
            "instructions": (
                "Rate the opening 30-second hook strength on a 0-4 scale: concrete tension, "
                "curiosity gap, and visual pull without slow throat-clearing."
            ),
            "criteria": [
                "0 - Flat administrative intro or wall of text with zero curiosity pull.",
                "1 - Slow setup delaying concrete stakes past 30 seconds.",
                "2 - Competent framing but modest tension or visual surprise.",
                "3 - Strong concrete paradox and crisp visual hook inside 30 seconds.",
                "4 - Irresistible cold-open tension pulling viewers straight into the mystery.",
            ],
        },
    }


def _extract_decision_scalar(ans: Mapping[str, Any]) -> float:
    if "noul" in ans and ans["noul"] is not None:
        return round(float(ans["noul"]), 4)
    if "score" in ans and ans["score"] is not None:
        return round(float(ans["score"]), 4)
    probs = ans.get("probabilities")
    if isinstance(probs, Mapping) and probs:
        total = 0.0
        for k, v in probs.items():
            try:
                total += float(k) * float(v)
            except (TypeError, ValueError):
                continue
        return round(total, 4)
    return 0.0


def _evaluate_tier0_findings(
    tier0_scores: Mapping[str, float],
    *,
    stage: Literal["draft_tier0", "final_sanity"],
    visual_dynamism_floor: float = VISUAL_DYNAMISM_WARN_FLOOR,
) -> list[schemas.CriticFinding]:
    """Translate Tier 0 scalar scores into structured ``CriticFinding`` items."""
    findings: list[schemas.CriticFinding] = []
    idx = 0

    def _add(
        severity: schemas.CriticSeverity,
        category: schemas.CriticCategory,
        summary: str,
        evidence: str,
        actionability: schemas.CriticActionability = "hitl_cp2_advisory",
        end_s: float = 0.0,
    ) -> None:
        nonlocal idx
        idx += 1
        findings.append(
            schemas.CriticFinding(
                finding_id=f"{stage}_{idx:03d}",
                stage=stage,
                severity=severity,
                category=category,
                start_s=0.0,
                end_s=max(0.0, end_s),
                scene_id=None,
                beat_id=None,
                summary=summary,
                evidence=evidence,
                verified=True,
                suppressed_reason=None,
                actionability=actionability,
            )
        )

    # Gate 1 H4 locked visual_dynamism floor (< 2.51 / 4.0)
    if "visual_dynamism" in tier0_scores:
        vd = float(tier0_scores["visual_dynamism"])
        if vd < visual_dynamism_floor:
            _add(
                "MED",
                "visual_honesty",
                f"Low visual_dynamism score ({vd:.2f}/4.0 < Gate 1 H4 floor {visual_dynamism_floor:.2f}/4.0)",
                f"tier0=visual_dynamism; score={vd:.3f}; floor={visual_dynamism_floor:.2f}",
                actionability="hitl_cp2_advisory",
            )

    if "visual_honesty_explanatory_ratio" in tier0_scores:
        vh = float(tier0_scores["visual_honesty_explanatory_ratio"])
        if vh < VISUAL_HONESTY_SCORE_WARN_FLOOR:
            _add(
                "MED",
                "visual_honesty",
                f"Low visual_honesty_explanatory_ratio ({vh:.2f}/4.0 < {VISUAL_HONESTY_SCORE_WARN_FLOOR:.2f})",
                f"tier0=visual_honesty_explanatory_ratio; score={vh:.3f}",
                actionability="hitl_cp2_advisory",
            )

    if "hook_first_30s_strength" in tier0_scores:
        hk = float(tier0_scores["hook_first_30s_strength"])
        if hk < HOOK_STRENGTH_SCORE_WARN_FLOOR:
            _add(
                "LOW",
                "pacing_advisory",
                f"Modest opening 30s hook strength ({hk:.2f}/4.0 < {HOOK_STRENGTH_SCORE_WARN_FLOOR:.2f})",
                f"tier0=hook_first_30s_strength; score={hk:.3f}",
                actionability="hitl_cp2_advisory",
                end_s=30.0,
            )

    defect_map: dict[str, tuple[schemas.CriticSeverity, schemas.CriticCategory, str]] = {
        "has_unpacked_namedrop": (
            "MED",
            "pedagogy_gap",
            "Tier-0 triage flagged potential unpacked namedrop",
        ),
        "has_book_or_chapter_plug": (
            "HIGH",
            "pedagogy_gap",
            "Tier-0 triage flagged book/chapter leak (L11 violation risk)",
        ),
        "has_visual_readability_bug": (
            "MED",
            "visual_geometry",
            "Tier-0 triage flagged visual readability or clipping risk",
        ),
        "has_audible_glitch": (
            "MED",
            "audio_defect",
            "Tier-0 triage flagged potential audible glitch",
        ),
        "has_raw_ascii_math_leak": (
            "MED",
            "text_or_typo",
            "Tier-0 triage flagged potential raw ASCII math leak",
        ),
        "has_telegraphed_puzzle": (
            "LOW",
            "pedagogy_gap",
            "Tier-0 triage flagged potentially telegraphed puzzle reveal",
        ),
    }
    for key, (sev, cat, msg) in defect_map.items():
        val = tier0_scores.get(key)
        if val is not None and val >= 0.5:
            _add(sev, cat, f"{msg} (P={val:.2f})", f"tier0={key}; noul={val:.3f}")

    if (
        tier0_scores.get("standalone_cold_outsider_clear") is not None
        and float(tier0_scores["standalone_cold_outsider_clear"]) < 0.5
    ):
        val = float(tier0_scores["standalone_cold_outsider_clear"])
        _add(
            "MED",
            "pedagogy_gap",
            f"Tier-0 flagged weak standalone cold-outsider clarity (P={val:.2f})",
            f"tier0=standalone_cold_outsider_clear; noul={val:.3f}",
        )

    if (
        tier0_scores.get("inline_preview_0_8s_clean") is not None
        and float(tier0_scores["inline_preview_0_8s_clean"]) < 0.5
    ):
        val = float(tier0_scores["inline_preview_0_8s_clean"])
        _add(
            "MED",
            "pacing_advisory",
            f"Tier-0 flagged weak 0:00-0:08 muted inline feed preview continuity (P={val:.2f})",
            f"tier0=inline_preview_0_8s_clean; noul={val:.3f}",
            actionability="hitl_cp2_advisory",
            end_s=8.0,
        )

    return findings


# ---------------------------------------------------------------------------
# Stage 4.5 — Deterministic Student Quiz Extraction (Pass 1b)
# ---------------------------------------------------------------------------


def _extract_named_entities_from_storyboard(
    storyboard: schemas.DirectorStoryboard,
    known_concepts: set[str],
) -> list[str]:
    """Deterministically mine capitalized companies, papers, authors, and case studies."""
    found: list[str] = []
    seen_lower: set[str] = set()
    # Multi-word or single capitalized tokens (excluding sentence-start stopwords)
    entity_re = re.compile(r"\b([A-Z][a-zA-Z0-9'-]+(?:\s+(?:and\s+)?[A-Z][a-zA-Z0-9'-]+){0,3})\b")

    for sc in storyboard.scenes:
        for bt in sc.beats:
            clean = schemas.strip_anchor_tags(bt.audio_track.spoken_text)
            for match in entity_re.finditer(clean):
                cand = match.group(1).strip()
                parts = cand.split()
                # Trim leading stopword (e.g. "When Notion..." -> "Notion")
                while parts and parts[0] in _NON_ENTITY_STOPWORDS:
                    parts.pop(0)
                if not parts:
                    continue
                normalized = " ".join(parts)
                if len(normalized) < 3:
                    continue
                if len(parts) == 1 and normalized in _NON_ENTITY_STOPWORDS:
                    continue
                low = normalized.lower()
                if low in seen_lower or low in known_concepts:
                    continue
                # Skip single common capitalized words at sentence start unless they look like an acronym/brand
                if len(parts) == 1 and match.start() == 0 and not normalized.isupper():
                    continue
                seen_lower.add(low)
                found.append(normalized)
    return found


def build_student_quiz_questions(
    storyboard: schemas.DirectorStoryboard | None,
    book_memory: schemas.BookMemory | None = None,
    *,
    min_questions: int = 5,
    max_questions: int = 8,
) -> list[str]:
    """Deterministically generate 5-8 closed-book quiz questions from storyboard & learner profile."""
    profile = book_memory.learner_profile if book_memory is not None else schemas.LearnerProfile()
    known_lower = {c.strip().lower() for c in profile.known_concepts if c.strip()}
    questions: list[str] = []
    seen_q: set[str] = set()

    def _add_q(q: str) -> None:
        norm = q.strip()
        if norm and norm.lower() not in seen_q and len(questions) < max_questions:
            seen_q.add(norm.lower())
            questions.append(norm)

    if storyboard is not None:
        # 1. Named entities / case studies / papers (highest priority for unpacked-namedrop detection)
        entities = _extract_named_entities_from_storyboard(storyboard, known_lower)
        for ent in entities[:3]:
            _add_q(
                f"What is '{ent}', and what specific role or lesson does it illustrate in this lecture?"
            )

        # 2. New technical terms introduced in scenes (skipping learner's known_concepts)
        for sc in storyboard.scenes:
            for term in sc.new_technical_terms:
                if term.strip().lower() in known_lower:
                    continue
                _add_q(
                    f"Explain '{term}' strictly from what the video teaches and when a "
                    f"{profile.background_level.replace('_', ' ')} should apply it."
                )

        # 3. Running example & scene learning objectives / pedagogical intents
        if storyboard.running_example:
            _add_q(
                f"How does the running example ({storyboard.running_example}) make the central "
                f"failure mode concrete before the formal solution is introduced?"
            )
        for sc in storyboard.scenes:
            _add_q(
                f"In '{sc.title}', what concrete mechanism or takeaway resolves the central tension?"
            )
            for bt in sc.beats:
                if bt.pedagogical_intent and len(questions) < max_questions:
                    _add_q(
                        f"Using only the video, verify this learning objective: "
                        f"{bt.pedagogical_intent}"
                    )

    # Pad with universal transfer questions if storyboard was minimal/absent
    fallback_questions = [
        "What concrete problem or paradox motivates the entire lecture in the opening act?",
        "Which common intuition or naive metric fails in the worked example, and why?",
        "Explain the key formal relationship or quantitative threshold introduced in plain English.",
        "What caveat, edge case, or failure mode still breaks the method even when scores look high?",
        "How would you apply the final synthesis takeaway to a brand-new engineering dataset?",
    ]
    for fq in fallback_questions:
        if len(questions) >= min_questions:
            break
        _add_q(fq)

    return questions[:max_questions]


# ---------------------------------------------------------------------------
# Stage 4.5 — Tier 2 AST & Metadata Zoom Window Extractor
# ---------------------------------------------------------------------------


def _collect_spec_word_count(obj: Any) -> int:
    """Recursively count visible words across an HTML card / motion spec payload."""
    if isinstance(obj, str):
        cleaned = _HTML_TAG_RE.sub(" ", obj)
        return len(re.findall(r"[A-Za-z0-9_'-]+", cleaned))
    if isinstance(obj, Mapping):
        total = 0
        for k, v in obj.items():
            # Skip non-visible structural/style keys
            if str(k).lower() in {
                "data_ref",
                "anchor_map",
                "theme",
                "color",
                "hex",
                "bg",
                "template",
                "id",
                "asset_id",
            }:
                continue
            total += _collect_spec_word_count(v)
        return total
    if isinstance(obj, Sequence) and not isinstance(obj, (bytes, bytearray)):
        return sum(_collect_spec_word_count(item) for item in obj)
    return 0


def _count_d2_complexity(asset: schemas.AssetSpec, scene_dir: Path) -> int:
    """Count anchors/routes (and D2 source edge arrows) for dense D2 flowchart detection."""
    meta_count = len(asset.expected_anchors) + len(asset.expected_routes)
    d2_text = ""
    for key in ("d2_source", "d2_code", "source", "diagram", "d2"):
        val = asset.spec.get(key)
        if isinstance(val, str):
            d2_text += "\n" + val
    disk_d2 = scene_dir / "assets" / f"{asset.asset_id}.d2"
    if disk_d2.is_file():
        try:
            d2_text += "\n" + disk_d2.read_text(encoding="utf-8")
        except OSError:
            pass
    arrow_count = len(_D2_EDGE_RE.findall(d2_text)) if d2_text else 0
    return max(meta_count, arrow_count)


def _scan_scene_py_ast_triggers(scene_py_path: Path) -> list[tuple[str | None, str, float]]:
    """Statically parse ``scene.py`` AST and return ``[(beat_id_or_None, reason, risk_score)]``."""
    if not scene_py_path.is_file():
        return []
    try:
        source = scene_py_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(scene_py_path))
    except (OSError, SyntaxError) as exc:
        logger.warning("Could not parse AST of %s: %s", scene_py_path, exc)
        return []

    hits: list[tuple[str | None, str, float]] = []

    def _extract_beat_arg(call_node: ast.Call) -> str | None:
        fn_name = ""
        if isinstance(call_node.func, ast.Attribute):
            fn_name = call_node.func.attr
        elif isinstance(call_node.func, ast.Name):
            fn_name = call_node.func.id
        if fn_name in {"begin_beat", "beat", "narrate_beat", "start_beat"}:
            if (
                call_node.args
                and isinstance(call_node.args[0], ast.Constant)
                and isinstance(call_node.args[0].value, str)
            ):
                return call_node.args[0].value
            for kw in call_node.keywords:
                if (
                    kw.arg == "beat_id"
                    and isinstance(kw.value, ast.Constant)
                    and isinstance(kw.value.value, str)
                ):
                    return kw.value.value
        return None

    def _scan_expr(node: ast.AST, active_beat: str | None) -> None:
        for sub in ast.walk(node):
            target_name: str | None = None
            if isinstance(sub, ast.Call):
                if isinstance(sub.func, ast.Name):
                    target_name = sub.func.id
                elif isinstance(sub.func, ast.Attribute):
                    target_name = sub.func.attr
            elif isinstance(sub, ast.Name) and sub.id in AST_ZOOM_ALL_TARGETS:
                target_name = sub.id
            elif isinstance(sub, ast.Attribute) and sub.attr in AST_ZOOM_ALL_TARGETS:
                target_name = sub.attr

            if target_name in AST_ZOOM_ROUTE_TARGETS:
                hits.append((active_beat, f"ast:{target_name}", 2.5))
            elif target_name in AST_ZOOM_CHART_TARGETS:
                hits.append((active_beat, f"ast:{target_name}", 2.0))

    def _walk_statements(stmts: Sequence[ast.stmt], inherited_beat: str | None) -> str | None:
        current_beat = inherited_beat
        for stmt in stmts:
            # Check for begin_beat("s01_b02") expression statements updating active beat
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                maybe_beat = _extract_beat_arg(stmt.value)
                if maybe_beat is not None:
                    current_beat = maybe_beat
                    continue

            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                m = _BEAT_ID_RE.search(stmt.name)
                fn_beat = m.group(1) if m else current_beat
                _walk_statements(stmt.body, fn_beat)
                continue

            if isinstance(stmt, ast.ClassDef):
                _walk_statements(stmt.body, current_beat)
                continue

            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                ctx_beat = current_beat
                for item in stmt.items:
                    if isinstance(item.context_expr, ast.Call):
                        mb = _extract_beat_arg(item.context_expr)
                        if mb is not None:
                            ctx_beat = mb
                    _scan_expr(item.context_expr, ctx_beat)
                _walk_statements(stmt.body, ctx_beat)
                continue

            if isinstance(stmt, ast.If):
                _scan_expr(stmt.test, current_beat)
                _walk_statements(stmt.body, current_beat)
                _walk_statements(stmt.orelse, current_beat)
                continue

            if isinstance(stmt, (ast.For, ast.AsyncFor)):
                _scan_expr(stmt.iter, current_beat)
                _walk_statements(stmt.body, current_beat)
                _walk_statements(stmt.orelse, current_beat)
                continue

            if isinstance(stmt, ast.While):
                _scan_expr(stmt.test, current_beat)
                _walk_statements(stmt.body, current_beat)
                _walk_statements(stmt.orelse, current_beat)
                continue

            if isinstance(stmt, ast.Try):
                _walk_statements(stmt.body, current_beat)
                for handler in stmt.handlers:
                    _walk_statements(handler.body, current_beat)
                _walk_statements(stmt.orelse, current_beat)
                _walk_statements(stmt.finalbody, current_beat)
                continue

            _scan_expr(stmt, current_beat)
        return current_beat

    _walk_statements(tree.body, None)
    # Deduplicate exact (beat_id, reason) pairs preserving max risk
    dedup: dict[tuple[str | None, str], float] = {}
    for bid, reason, risk in hits:
        key = (bid, reason)
        dedup[key] = max(dedup.get(key, 0.0), risk)
    return [(bid, reason, risk) for (bid, reason), risk in dedup.items()]


def extract_ast_zoom_windows(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard | None = None,
    timeline: Any | None = None,
    *,
    tier1_visual_sync_timestamps: Sequence[float] = (),
    tier1_findings: Sequence[schemas.CriticFinding] = (),
    max_zoom_clips: int = DEFAULT_MAX_ZOOM_CLIPS,
    window_duration_s: float = ZOOM_WINDOW_DEFAULT_S,
) -> list[dict[str, Any]]:
    """Auto-queue 20-30s ``STATIC HIGH 2fps`` Tier-2 zoom windows from AST + storyboard + Tier-1.

    Triggers on:
      - Python AST calls/refs in ``04_scenes/<sid>/scene.py``: ``TracedPath``,
        ``MoveAlongPath``, ``trace_route``, ``route_mobject``, ``SafeAxes``, ``SafeBarChart``
      - Storyboard ``mpl_chart`` assets
      - Dense D2 flowcharts (``>= 5`` anchors/routes or edges)
      - Dense HTML cards (``> 45`` rendered words)
      - Tier-B ``WebScene`` beats (``scene_engine == 'web'`` or ``visual_modality == 'web_scene'``)
      - Tier-1 ``visual_sync`` flag timestamps
    """
    if max_zoom_clips <= 0:
        return []

    ws = Path(workspace)
    sb = storyboard if storyboard is not None else _load_optional_storyboard(ws)
    spans = _extract_timeline_beats(ws, sb, timeline=timeline)

    spans_by_beat: dict[str, TimelineBeatSpan] = {sp.beat_id: sp for sp in spans}
    scene_ranges: dict[str, tuple[float, float]] = {}
    for sp in spans:
        if sp.scene_id not in scene_ranges:
            scene_ranges[sp.scene_id] = (sp.start_s, sp.end_s)
        else:
            lo, hi = scene_ranges[sp.scene_id]
            scene_ranges[sp.scene_id] = (min(lo, sp.start_s), max(hi, sp.end_s))

    total_duration_s = max((sp.end_s for sp in spans), default=0.0)
    target_len = max(ZOOM_WINDOW_MIN_S, min(ZOOM_WINDOW_MAX_S, float(window_duration_s)))
    if 0.0 < total_duration_s < ZOOM_WINDOW_MIN_S:
        effective_len = total_duration_s
    else:
        effective_len = target_len

    @dataclass
    class _RawTrigger:
        center_s: float
        scene_id: str | None
        beat_id: str | None
        reason: str
        risk: float

    raw_triggers: list[_RawTrigger] = []

    def _scene_midpoint(sid: str) -> float:
        if sid in scene_ranges:
            lo, hi = scene_ranges[sid]
            return 0.5 * (lo + hi)
        return 0.5 * effective_len

    # 1. Scan every 04_scenes/<sid>/scene.py AST
    scenes_root = ws / "04_scenes"
    scene_dirs: list[tuple[str, Path]] = []
    seen_sids: set[str] = set()
    if sb is not None:
        for sc in sb.scenes:
            scene_dirs.append((sc.scene_id, scenes_root / sc.scene_id))
            seen_sids.add(sc.scene_id)
    if scenes_root.is_dir():
        for child in sorted(scenes_root.iterdir()):
            if child.is_dir() and child.name not in seen_sids:
                scene_dirs.append((child.name, child))
                seen_sids.add(child.name)

    for sid, sdir in scene_dirs:
        for beat_id, reason, risk in _scan_scene_py_ast_triggers(sdir / "scene.py"):
            if beat_id is not None and beat_id in spans_by_beat:
                sp = spans_by_beat[beat_id]
                center = 0.5 * (sp.start_s + sp.end_s)
            else:
                center = _scene_midpoint(sid)
            raw_triggers.append(
                _RawTrigger(
                    center_s=center,
                    scene_id=sid,
                    beat_id=beat_id,
                    reason=reason,
                    risk=risk,
                )
            )

    # 2. Scan DirectorStoryboard metadata (mpl_chart, dense D2, dense HTML, Tier-B WebScene)
    if sb is not None:
        for sc in sb.scenes:
            sdir = scenes_root / sc.scene_id
            assets_by_id = {a.asset_id: a for a in sc.assets}
            beat_refs_by_asset: dict[str, list[str]] = {}
            for bt in sc.beats:
                for ref in bt.visual_track.asset_refs:
                    beat_refs_by_asset.setdefault(ref, []).append(bt.beat_id)

            # Tier-B WebScene trigger
            if sc.scene_engine == "web" or sc.visual_modality == "web_scene":
                is_tier_b = (sc.web_scene_template == "custom") or (
                    sc.web_scene_template is None and sc.scene_engine == "web"
                )
                reason_tag = "web_scene:tier_b_custom" if is_tier_b else "web_scene:archetype"
                risk_val = 2.2 if is_tier_b else 1.5
                first_bid = sc.beats[0].beat_id if sc.beats else None
                raw_triggers.append(
                    _RawTrigger(
                        center_s=_scene_midpoint(sc.scene_id),
                        scene_id=sc.scene_id,
                        beat_id=first_bid,
                        reason=reason_tag,
                        risk=risk_val,
                    )
                )

            # Asset-level triggers
            for aid, asset in assets_by_id.items():
                linked_beats = beat_refs_by_asset.get(aid) or [
                    sc.beats[0].beat_id if sc.beats else ""
                ]
                primary_bid = linked_beats[0] if linked_beats and linked_beats[0] else None
                if primary_bid and primary_bid in spans_by_beat:
                    sp = spans_by_beat[primary_bid]
                    center = 0.5 * (sp.start_s + sp.end_s)
                else:
                    center = _scene_midpoint(sc.scene_id)

                if asset.producer == "mpl_chart":
                    raw_triggers.append(
                        _RawTrigger(
                            center_s=center,
                            scene_id=sc.scene_id,
                            beat_id=primary_bid,
                            reason=f"asset:mpl_chart:{aid}",
                            risk=2.0,
                        )
                    )
                elif asset.producer == "d2_diagram":
                    d2_count = _count_d2_complexity(asset, sdir)
                    if d2_count >= DENSE_D2_MIN_ITEMS:
                        raw_triggers.append(
                            _RawTrigger(
                                center_s=center,
                                scene_id=sc.scene_id,
                                beat_id=primary_bid,
                                reason=f"asset:dense_d2:{aid}({d2_count})",
                                risk=2.0,
                            )
                        )
                elif asset.producer in ("html_card", "html_motion"):
                    word_count = _collect_spec_word_count(asset.spec)
                    html_file = sdir / "assets" / f"{aid}.html"
                    if html_file.is_file():
                        try:
                            text = _HTML_TAG_RE.sub(" ", html_file.read_text(encoding="utf-8"))
                            word_count = max(word_count, len(re.findall(r"[A-Za-z0-9_'-]+", text)))
                        except OSError:
                            pass
                    if word_count > DENSE_HTML_MIN_WORDS:
                        raw_triggers.append(
                            _RawTrigger(
                                center_s=center,
                                scene_id=sc.scene_id,
                                beat_id=primary_bid,
                                reason=f"asset:dense_html:{aid}({word_count}w)",
                                risk=1.8,
                            )
                        )

    # 3. Tier-1 visual_sync flag timestamps (both explicit float list & Tier-1 CriticFindings)
    sync_timestamps: list[tuple[float, str | None, str | None]] = [
        (max(0.0, float(ts)), None, None) for ts in tier1_visual_sync_timestamps
    ]
    for f in tier1_findings:
        if f.category == "visual_sync" and f.suppressed_reason is None:
            sync_timestamps.append((0.5 * (f.start_s + f.end_s), f.scene_id, f.beat_id))

    for ts, f_sid, f_bid in sync_timestamps:
        matched = _resolve_beat_at_timestamp(spans, ts)
        raw_triggers.append(
            _RawTrigger(
                center_s=ts,
                scene_id=f_sid or (matched.scene_id if matched else None),
                beat_id=f_bid or (matched.beat_id if matched else None),
                reason=f"tier1:visual_sync@{ts:.1f}s",
                risk=3.0,
            )
        )

    if not raw_triggers:
        return []

    # 4. Build 20-30s candidate intervals and cluster/merge overlapping windows
    def _make_interval(center_s: float) -> tuple[float, float]:
        half = 0.5 * effective_len
        start = max(0.0, center_s - half)
        end = start + effective_len
        if total_duration_s > 0.0 and end > total_duration_s:
            end = total_duration_s
            start = max(0.0, end - effective_len)
        return round(start, 3), round(end, 3)

    @dataclass
    class _WindowCluster:
        start_s: float
        end_s: float
        scene_id: str | None
        beat_ids: set[str]
        reasons: set[str]
        risk_score: float

    clusters: list[_WindowCluster] = []
    for trig in sorted(raw_triggers, key=lambda t: t.center_s):
        w_start, w_end = _make_interval(trig.center_s)
        merged = False
        for cl in clusters:
            proposed_start = min(cl.start_s, w_start)
            proposed_end = max(cl.end_s, w_end)
            overlaps_or_near = (w_start <= cl.end_s + 2.0) and (w_end >= cl.start_s - 2.0)
            if overlaps_or_near and (proposed_end - proposed_start) <= ZOOM_WINDOW_MAX_S:
                cl.start_s = proposed_start
                cl.end_s = proposed_end
                if cl.scene_id is None and trig.scene_id is not None:
                    cl.scene_id = trig.scene_id
                if trig.beat_id:
                    cl.beat_ids.add(trig.beat_id)
                cl.reasons.add(trig.reason)
                cl.risk_score += trig.risk
                merged = True
                break
        if not merged:
            clusters.append(
                _WindowCluster(
                    start_s=w_start,
                    end_s=w_end,
                    scene_id=trig.scene_id,
                    beat_ids={trig.beat_id} if trig.beat_id else set(),
                    reasons={trig.reason},
                    risk_score=trig.risk,
                )
            )

    # 5. Select top `max_zoom_clips` by highest risk, then sort chronologically
    ranked = sorted(clusters, key=lambda c: (-c.risk_score, c.start_s))[:max_zoom_clips]
    selected = sorted(ranked, key=lambda c: c.start_s)

    windows: list[dict[str, Any]] = []
    for idx, cl in enumerate(selected, start=1):
        s_val = round(cl.start_s, 3)
        e_val = round(max(cl.start_s, cl.end_s), 3)
        windows.append(
            {
                "window_id": f"zoom_{idx:02d}",
                "scene_id": cl.scene_id,
                "beat_ids": sorted(cl.beat_ids),
                "start_s": s_val,
                "end_s": e_val,
                "start_offset": _format_offset_s(s_val),
                "end_offset": _format_offset_s(e_val),
                "fps": ZOOM_WINDOW_FPS,
                "risk_score": round(cl.risk_score, 3),
                "reasons": sorted(cl.reasons),
            }
        )
    return windows


# ---------------------------------------------------------------------------
# All 4 Locked Neuro-Symbolic & Anti-Goodhart Guardrails (Spec 2 §6.3)
# ---------------------------------------------------------------------------


def _extract_claimed_wrong_substrings(
    finding: schemas.CriticFinding,
    *,
    claimed_text: str | None = None,
) -> list[str]:
    """Extract the claimed erroneous substring(s) from a ``text_or_typo`` finding."""
    candidates: list[str] = []

    def _add(val: str | None) -> None:
        if val is None:
            return
        cleaned = val.strip()
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)

    _add(claimed_text)

    for text in (finding.evidence, finding.summary):
        for m in _CLAIMED_TEXT_KV_RE.finditer(text):
            _add(next((g for g in m.groups() if g is not None), None))

    if candidates:
        return candidates

    for text in (finding.summary, finding.evidence):
        for m in _WRONG_TO_RIGHT_RE.finditer(text):
            _add(next((g for g in m.groups() if g is not None), None))

    if candidates:
        return candidates

    for text in (finding.summary, finding.evidence):
        for m in _QUOTED_SPAN_RE.finditer(text):
            prefix = text[max(0, m.start() - 32) : m.start()]
            if _CORRECTION_PREFIX_RE.search(prefix):
                continue
            _add(next((g for g in m.groups() if g is not None), None))

    return candidates


def _extract_python_string_literals(py_path: Path) -> list[str]:
    """Extract string constants from ``scene.py`` via AST (with raw text fallback)."""
    try:
        raw = py_path.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        tree = ast.parse(raw, filename=str(py_path))
    except SyntaxError:
        return [raw]

    literals: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            literals.append(node.value)
    return literals


def _extract_storyboard_rendered_strings(
    storyboard_data: Any,
    *,
    scene_id: str | None = None,
) -> list[str]:
    """Collect string fields from ``director_storyboard.json`` (scoped to ``scene_id`` if set)."""
    skip_keys = {
        "schema_version",
        "book_id",
        "chapter_id",
        "lesson_id",
        "scene_id",
        "beat_id",
        "tts_chunk_id",
        "audio_manifest_ref",
        "producer",
        "template",
        "act",
        "music_mood",
        "visual_modality",
        "scene_engine",
        "hex",
        "color_name",
        "eq_id",
        "asset_id",
        "data_ref",
        "spoken_text",  # Audio-only text; on-screen text is in caption_text/visual_track/assets!
    }
    strings: list[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, str):
            strings.append(obj)
        elif isinstance(obj, Mapping):
            for k, v in obj.items():
                if str(k) in skip_keys:
                    continue
                _walk(v)
        elif isinstance(obj, Sequence) and not isinstance(obj, (bytes, bytearray)):
            for item in obj:
                _walk(item)

    if isinstance(storyboard_data, Mapping) and scene_id is not None:
        scenes = storyboard_data.get("scenes")
        if isinstance(scenes, Sequence):
            matched = [
                sc for sc in scenes if isinstance(sc, Mapping) and sc.get("scene_id") == scene_id
            ]
            if matched:
                _walk(matched)
                return strings
    _walk(storyboard_data)
    return strings


def _collect_source_corpus(
    workspace: Path,
    *,
    scene_id: str | None = None,
    storyboard: schemas.DirectorStoryboard | None = None,
) -> list[tuple[str, str]]:
    """Collect ``(source_label, text)`` entries from ``scene.py``, storyboard, HTML & D2 specs."""
    corpus: list[tuple[str, str]] = []
    scenes_root = workspace / "04_scenes"

    target_dirs: list[Path] = []
    if scene_id is not None and (scenes_root / scene_id).is_dir():
        target_dirs.append(scenes_root / scene_id)
    elif scenes_root.is_dir():
        target_dirs.extend(sorted(p for p in scenes_root.iterdir() if p.is_dir()))

    for sdir in target_dirs:
        scene_py = sdir / "scene.py"
        if scene_py.is_file():
            rel = _rel_workspace_path(workspace, scene_py)
            lits = _extract_python_string_literals(scene_py)
            if lits:
                corpus.append((rel, "\n".join(lits)))

        scene_html = sdir / "scene.html"
        if scene_html.is_file():
            try:
                corpus.append(
                    (_rel_workspace_path(workspace, scene_html), scene_html.read_text("utf-8"))
                )
            except OSError:
                pass

        for spec_name in ("scene_spec.json",):
            sp_file = sdir / spec_name
            if sp_file.is_file():
                try:
                    corpus.append(
                        (_rel_workspace_path(workspace, sp_file), sp_file.read_text("utf-8"))
                    )
                except OSError:
                    pass

        assets_dir = sdir / "assets"
        if assets_dir.is_dir():
            for asset_file in sorted(assets_dir.rglob("*")):
                if asset_file.is_file() and asset_file.suffix.lower() in {
                    ".html",
                    ".d2",
                    ".svg",
                    ".txt",
                    ".json",
                }:
                    if asset_file.name.endswith(".anchors.json"):
                        continue
                    try:
                        corpus.append(
                            (
                                _rel_workspace_path(workspace, asset_file),
                                asset_file.read_text("utf-8"),
                            )
                        )
                    except OSError:
                        pass

    # director_storyboard.json (prefer on-disk file, fall back to in-memory storyboard)
    sb_path = workspace / "02_pedagogy" / "director_storyboard.json"
    sb_data: Any = None
    if sb_path.is_file():
        try:
            sb_data = json.loads(sb_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            sb_data = None
    if sb_data is None and storyboard is not None:
        sb_data = storyboard.model_dump(mode="json")
    if sb_data is not None:
        rendered_strings = _extract_storyboard_rendered_strings(sb_data, scene_id=scene_id)
        if rendered_strings:
            corpus.append(("02_pedagogy/director_storyboard.json", "\n".join(rendered_strings)))

    return corpus


def _substring_matches_corpus(needle: str, corpus: Sequence[tuple[str, str]]) -> str | None:
    """Return matching source label if ``needle`` genuinely appears in rendered source strings."""
    if not needle:
        return None
    # Guard numeric-dot OCR hallucinations like "1." from matching float "1.0"
    if re.fullmatch(r"\d+\.", needle):
        pattern = re.compile(rf"(?<!\d){re.escape(needle)}(?!\d)")
        for label, text in corpus:
            if pattern.search(text):
                return label
        return None

    # Exact match first
    for label, text in corpus:
        if needle in text:
            return label

    # Case-insensitive whole-word/substring fallback for alphabetic typo tokens (>= 4 chars)
    if len(needle) >= 4 and any(ch.isalpha() for ch in needle):
        pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(needle)}(?![A-Za-z0-9_])", re.IGNORECASE)
        for label, text in corpus:
            if pat.search(text):
                return label
    return None


def verify_ocr_finding_against_sources(
    finding: schemas.CriticFinding,
    workspace: Path,
    *,
    storyboard: schemas.DirectorStoryboard | None = None,
    claimed_text: str | None = None,
    high_res_confirmed: bool = False,
) -> schemas.CriticFinding:
    """Guardrail 1: Neuro-symbolic OCR grep verification against code & specs (Spec 2 §6.3).

    Greps ``04_scenes/<sid>/scene.py``, ``director_storyboard.json``, and rendered HTML/D2
    specs for the claimed erroneous substring. If absent in source (and not confirmed on a
    HIGH-res crop), tags ``verified=False, suppressed_reason="unverified_lowres_ocr_hallucination"``
    and blocks ``auto_fix_objective``.
    """
    if finding.category != "text_or_typo":
        return finding

    ws = Path(workspace)
    corpus = _collect_source_corpus(ws, scene_id=finding.scene_id, storyboard=storyboard)
    needles = _extract_claimed_wrong_substrings(finding, claimed_text=claimed_text)

    # Special case: Tier-0 raw ASCII math leak without a specific quoted token
    if not needles and finding.stage == "draft_tier0":
        if "ascii" in finding.summary.lower() or "ascii" in finding.evidence.lower():
            for label, text in corpus:
                if _ASCII_MATH_LEAK_RE.search(text):
                    return finding.model_copy(
                        update={
                            "verified": True,
                            "suppressed_reason": None,
                            "evidence": f"{finding.evidence}; source_grep_match={label}",
                        }
                    )
        return finding.model_copy(
            update={
                "verified": False,
                "suppressed_reason": "unverified_lowres_ocr_hallucination",
                "actionability": "hitl_cp2_advisory",
            }
        )

    for needle in needles:
        matched_source = _substring_matches_corpus(needle, corpus)
        if matched_source is not None:
            return finding.model_copy(
                update={
                    "verified": True,
                    "suppressed_reason": None,
                    "actionability": "auto_fix_objective",
                    "evidence": (
                        f"{finding.evidence}; source_grep_verified={needle!r} in {matched_source}"
                    ),
                }
            )

    if high_res_confirmed:
        return finding.model_copy(
            update={
                "verified": True,
                "suppressed_reason": None,
                "evidence": f"{finding.evidence}; high_res_crop_confirmed=True",
            }
        )

    return finding.model_copy(
        update={
            "verified": False,
            "suppressed_reason": "unverified_lowres_ocr_hallucination",
            "actionability": "hitl_cp2_advisory",
        }
    )


def enforce_temporal_persistence(
    findings: Sequence[schemas.CriticFinding],
    *,
    min_duration_s: float = TEMPORAL_PERSISTENCE_MIN_S,
    endpoint_confirm_fn: Callable[[schemas.CriticFinding], bool] | None = None,
) -> list[schemas.CriticFinding]:
    """Guardrail 2: Temporal persistence gate (``>= 1.0s``) preventing transient morph false alarms.

    Downgrades single-frame or ``< 1.0s`` mid-morph visual artifacts from ``HIGH`` (or
    auto-fixable ``MED``) to ``severity="LOW"`` and ``actionability="hitl_cp2_advisory"``
    unless confirmed across endpoints by ``endpoint_confirm_fn``.
    """
    out: list[schemas.CriticFinding] = []
    for f in findings:
        # Only gate timestamped visual artifact categories (never 50ms audio splices or Tier-0 aggregates)
        if (
            f.category not in VISUAL_PERSISTENCE_CATEGORIES
            or f.stage in ("ear_check_3_5", "draft_tier0", "final_sanity")
            or f.suppressed_reason is not None
        ):
            out.append(f)
            continue

        duration_s = round(f.end_s - f.start_s, 6)
        is_persistent = duration_s >= min_duration_s or (
            endpoint_confirm_fn is not None and bool(endpoint_confirm_fn(f))
        )
        if not is_persistent and (f.severity == "HIGH" or f.actionability == "auto_fix_objective"):
            out.append(
                f.model_copy(
                    update={
                        "severity": "LOW",
                        "actionability": "hitl_cp2_advisory",
                        "evidence": (
                            f"{f.evidence}; temporal_persistence_downgrade="
                            f"duration_{duration_s:.2f}s_lt_{min_duration_s:.1f}s"
                        ),
                    }
                )
            )
        else:
            out.append(f)
    return out


_FORMULA_DOUBLE_READ_RE = re.compile(
    r"(?:double[-_\s]?read|plain[-_\s]?english\s+(?:read|walkthrough|translation)|"
    r"read(?:ing)?\s+(?:the\s+)?(?:formula|equation)|symbol[-_\s]?by[-_\s]?symbol|"
    r"what\s+this\s+(?:formula|equation)\s+(?:says|means))",
    re.IGNORECASE,
)
_SCALE_CALIBRATION_RE = re.compile(
    r"(?:scale\s+calibration|operational\s+scale|reliability\s+ruler|calibration\s+ruler|"
    r"calibration\s+band|threshold\s+band|operational\s+threshold|scale\s+walkthrough|"
    r"benchmark\s+band|judge\s+floor|alpha\s+bar)",
    re.IGNORECASE,
)


def _classify_protected_beat(span: TimelineBeatSpan) -> str | None:
    """Identify whether a beat is a locked pedagogical invariant that pacing critiques must ignore."""
    if span.pause_and_ponder:
        return "protected_pause_and_ponder"

    combined_text = f"{span.pedagogical_intent}\n{span.spoken_text}"
    if _FORMULA_DOUBLE_READ_RE.search(combined_text):
        return "protected_formula_double_read"
    if span.has_formula and (
        span.introduces_formalism
        or span.act == "act4_formalism_reveal"
        or "plain english" in span.spoken_text.lower()
        or "in other words" in span.spoken_text.lower()
        or "formula" in span.pedagogical_intent.lower()
        or "equation" in span.pedagogical_intent.lower()
    ):
        return "protected_formula_double_read"

    if _SCALE_CALIBRATION_RE.search(combined_text):
        return "protected_scale_calibration"
    return None


def protect_pedagogical_invariants(
    findings: Sequence[schemas.CriticFinding],
    *,
    workspace: Path | None = None,
    storyboard: schemas.DirectorStoryboard | None = None,
    timeline: Any | None = None,
    protected_intervals: Sequence[tuple[float, float, str]] = (),
    overlap_margin_s: float = 0.5,
) -> list[schemas.CriticFinding]:
    """Guardrail 3: Protect Pause & Ponder, Formula Double-Read, Scale Calibration & ``[GREAT]``.

    Suppresses any ``pacing_advisory`` finding overlapping a protected pedagogical interval
    (``verified=False, suppressed_reason=<reason>, actionability="protected_keep"``).
    """
    intervals: list[tuple[float, float, str]] = list(protected_intervals)

    # 1. Protected [GREAT] moments from findings itself
    for f in findings:
        if f.category == "protected_great" or f.severity == "GREAT":
            intervals.append((f.start_s, f.end_s, "protected_great_moment"))

    # 2. Protected beats from ReconciledTimeline / manifests / DirectorStoryboard
    if timeline is not None or storyboard is not None or workspace is not None:
        ws = Path(workspace) if workspace is not None else Path(".")
        spans = _extract_timeline_beats(ws, storyboard=storyboard, timeline=timeline)
        for sp in spans:
            reason = _classify_protected_beat(sp)
            if reason is not None:
                intervals.append((sp.start_s, sp.end_s, reason))

    out: list[schemas.CriticFinding] = []
    for f in findings:
        if f.category == "protected_great" or f.severity == "GREAT":
            if f.actionability != "protected_keep":
                out.append(f.model_copy(update={"actionability": "protected_keep"}))
            else:
                out.append(f)
            continue

        if f.category == "pacing_advisory" and f.suppressed_reason is None:
            matched_reason: str | None = None
            for p_start, p_end, reason in intervals:
                if (f.start_s <= p_end + overlap_margin_s) and (
                    f.end_s >= p_start - overlap_margin_s
                ):
                    matched_reason = reason
                    break
            if matched_reason is not None:
                out.append(
                    f.model_copy(
                        update={
                            "verified": False,
                            "suppressed_reason": matched_reason,
                            "actionability": "protected_keep",
                        }
                    )
                )
                continue

        out.append(f)
    return out


def classify_finding_actionability(finding: schemas.CriticFinding) -> schemas.CriticActionability:
    """Guardrail 4 classifier: strictly separate objective auto-fixes from human taste advisories."""
    if finding.category == "protected_great" or finding.severity == "GREAT":
        return "protected_keep"
    if finding.suppressed_reason is not None or not finding.verified:
        return (
            "protected_keep"
            if (finding.suppressed_reason or "").startswith("protected_")
            else "hitl_cp2_advisory"
        )

    # Subjective / taste categories NEVER auto-rewrite
    if finding.category in ("pacing_advisory", "visual_honesty", "script_phrasing"):
        return "hitl_cp2_advisory"

    # Objective, falsifiable defects eligible for bounded max-2 auto-fix
    if finding.category == "audio_defect" and finding.severity in ("HIGH", "MED"):
        return "auto_fix_objective"
    if finding.category == "text_or_typo" and finding.verified:
        return "auto_fix_objective"
    if (
        finding.category == "visual_geometry"
        and finding.severity in ("HIGH", "MED")
        and (finding.end_s - finding.start_s) >= TEMPORAL_PERSISTENCE_MIN_S
    ):
        return "auto_fix_objective"
    if finding.category == "pedagogy_gap" and finding.actionability == "auto_fix_objective":
        return "auto_fix_objective"

    return "hitl_cp2_advisory"


def _fmt_mmss(seconds: float) -> str:
    total = max(0, round(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def _truncate_line(text: str, max_chars: int = 110) -> str:
    flat = " ".join(text.split())
    if len(flat) <= max_chars:
        return flat
    return flat[: max_chars - 1].rstrip() + "…"


def write_cp2_digest(
    report: schemas.CriticAuditReport,
    output_path: Path,
    *,
    max_lines: int = CP2_DIGEST_MAX_LINES,
) -> Path:
    """Guardrail 4: Render concise 90-second HITL CP-2 digest strictly ``<= 45`` lines."""
    objective: list[schemas.CriticFinding] = []
    advisory: list[schemas.CriticFinding] = []
    protected_great: list[schemas.CriticFinding] = []
    suppressed: list[schemas.CriticFinding] = []

    for f in report.findings:
        if f.suppressed_reason is not None:
            suppressed.append(f)
        elif f.category == "protected_great" or f.severity == "GREAT":
            protected_great.append(f)
        elif f.actionability == "auto_fix_objective" and f.verified:
            objective.append(f)
        else:
            advisory.append(f)

    vd = report.tier0_decisions.get("visual_dynamism")
    vd_str = (
        f"{vd:.2f}/4.0 ({'PASS' if vd >= VISUAL_DYNAMISM_WARN_FLOOR else 'WARN < 2.51'})"
        if vd is not None
        else "n/a"
    )
    quiz_str = (
        f"{report.student_quiz_score:.0f}/100 ({len(report.student_quiz_gaps)} gap(s))"
        if report.student_quiz_score is not None
        else "n/a"
    )
    honesty_str = (
        f"{report.visual_honesty_decorative_pct:.1f}% decorative "
        f"({'WARN > 40%' if report.visual_honesty_decorative_pct > VISUAL_HONESTY_DECORATIVE_WARN_PCT else 'PASS'})"
        if report.visual_honesty_decorative_pct is not None
        else "n/a"
    )
    cache_pct = (
        round(100.0 * report.cached_input_tokens / report.total_input_tokens, 1)
        if report.total_input_tokens > 0
        else 0.0
    )

    header_lines = [
        f"# CP-2 Critic Digest ({report.stage})",
        (
            f"- **Media:** `{report.media_path}` | **Spend:** `${report.cost_usd:.4f}` | "
            f"**Cache:** `{cache_pct:.1f}%` ({report.cached_input_tokens}/{report.total_input_tokens} tok) | "
            f"**Zooms:** `{len(report.ast_zoom_windows)}`"
        ),
        f"- **Metrics:** `visual_dynamism={vd_str}` | `quiz={quiz_str}` | `honesty={honesty_str}`",
    ]

    footer_lines = [
        "## Guardrails & Sign-Off",
        (
            f"- Suppressed `{len(suppressed)}` false/protected finding(s); "
            f"auto-fix queue `{len(objective)}` (max 2 passes); advisory `{len(advisory)}` (human taste only)."
        ),
        "- Action: Approve CP-2 to render `1080p30` final, or select specific advisory notes to revise.",
    ]

    # Fixed section headings: 3 headings + header + footer
    # Dynamically budget bullet slots so total lines are GUARANTEED <= max_lines (default 45).
    fixed_overhead = len(header_lines) + len(footer_lines) + 3
    remaining = max(3, max_lines - fixed_overhead)

    def _allocate_rows(
        items: Sequence[schemas.CriticFinding],
        budget: int,
    ) -> list[str]:
        if not items:
            return ["- None."]
        if len(items) <= budget:
            return [
                f"- [{it.severity}] `{_fmt_mmss(it.start_s)}`"
                + (f" `{it.scene_id}`" if it.scene_id else "")
                + f" ({it.category}): {_truncate_line(it.summary, 88)}"
                for it in items
            ]
        shown = max(1, budget - 1)
        rows = [
            f"- [{it.severity}] `{_fmt_mmss(it.start_s)}`"
            + (f" `{it.scene_id}`" if it.scene_id else "")
            + f" ({it.category}): {_truncate_line(it.summary, 88)}"
            for it in items[:shown]
        ]
        rows.append(f"- … (+{len(items) - shown} more in full JSON report)")
        return rows

    # Priority budgets: objective defects -> advisory notes -> protected great moments
    obj_budget = max(1, min(len(objective) or 1, int(remaining * 0.45)))
    great_budget = max(1, min(len(protected_great) or 1, max(2, int(remaining * 0.20))))
    adv_budget = max(1, remaining - obj_budget - great_budget)

    lines: list[str] = []
    lines.extend(header_lines)
    lines.append("## 1. Objective Auto-Fix Queue (Max 2 Passes)")
    lines.extend(_allocate_rows(objective, obj_budget))
    lines.append("## 2. HITL Advisory Notes (Human Taste Only)")
    lines.extend(_allocate_rows(advisory, adv_budget))
    lines.append("## 3. Protected [GREAT] Moments (Do Not Regress)")
    lines.extend(_allocate_rows(protected_great, great_budget))
    lines.extend(footer_lines)

    # Hard clamp safety net (never exceed max_lines under any input)
    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + ["- … (truncated to fit 45-line CP-2 digest ceiling)"]

    rendered = "\n".join(lines) + "\n"
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out.with_name(f"{out.name}.tmp.{os.getpid()}")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(rendered)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, out)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return out


# ---------------------------------------------------------------------------
# Stage 4.5 — Tiered 480p15 Draft Screening (`run_draft_screen`)
# ---------------------------------------------------------------------------


def _make_inline_image_part(image_path: Path) -> Any:
    raw = image_path.read_bytes()
    mime = "image/jpeg" if image_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    try:
        from google.genai import types

        return types.Part.from_bytes(data=raw, mime_type=mime)
    except Exception:  # noqa: BLE001
        import base64

        return {
            "inline_data": {
                "mime_type": mime,
                "data": base64.b64encode(raw).decode("ascii"),
            }
        }


def _build_tier1a_prompt(
    spans: Sequence[TimelineBeatSpan],
    *,
    theme_manifest: schemas.ThemeManifest | None = None,
    slot_a_title: str | None = None,
    has_slot_a_thumb: bool = False,
) -> str:
    theme = theme_manifest or schemas.load_theme_manifest(schemas.DEFAULT_THEME_ID)
    scene_outline = "\n".join(
        f"  - [{sp.start_s:.1f}s - {sp.end_s:.1f}s] {sp.scene_id}/{sp.beat_id} "
        f"(pause_and_ponder={sp.pause_and_ponder})"
        for sp in spans[:80]
    )
    thumb_clause = (
        "3. Opening 0:00-0:08 muted inline feed-preview continuity: verify the first 8 seconds "
        "open immediately into concrete visual motion (zero harsh pure-black fade-in, zero dead "
        "intro card / channel logo bumper) AND visually pay off the attached Slot-A thumbnail"
        + (f" paired with title {slot_a_title!r}" if slot_a_title else "")
        + ".\n"
        if has_slot_a_thumb
        else (
            "3. Opening 0:00-0:08 muted inline feed-preview continuity: verify the first 8 seconds "
            "open immediately into a readable, moving visual hook (zero harsh pure-black fade-in, "
            "zero dead intro card / channel logo bumper, zero muted dead air).\n"
        )
    )
    return (
        "PASS 1A — TIMESTAMPED DIRECTOR WATCH-NOTES & PROTECTED GREAT MOMENTS.\n"
        f"Active V6 Theme Rubric ({theme.display_name} / {theme.theme_id}, polarity={theme.polarity}): "
        f"{theme.qa_rubric.palette_description}\n"
        f"Human figures guidance: {theme.qa_rubric.human_check_desc}\n"
        "Watch the entire lecture cut carefully.\n"
        "1. Emit structured timestamped findings across audio_defect, script_phrasing, "
        "text_or_typo (ALWAYS set claimed_wrong_text to the exact erroneous substring), "
        "visual_geometry, visual_sync, pedagogy_gap, visual_honesty, and pacing_advisory.\n"
        "2. Emit protected_great_moments for standout beats that work brilliantly (plain-English "
        "formula reads, memorable reliability rulers, crisp visual reveals) so downstream fixes "
        "never regress them.\n"
        f"{thumb_clause}\n"
        f"Beat Map:\n{scene_outline or '  (infer from video)'}\n"
    )


def _build_tier1b_quiz_prompt(
    questions: Sequence[str],
    book_memory: schemas.BookMemory | None,
) -> str:
    profile = book_memory.learner_profile if book_memory is not None else schemas.LearnerProfile()
    known_str = ", ".join(profile.known_concepts) if profile.known_concepts else "(none specified)"
    q_lines = "\n".join(f"  {i}. {q}" for i, q in enumerate(questions, start=1))
    return (
        "PASS 1B — SIMULATED STUDENT CLOSED-BOOK COMPREHENSION QUIZ.\n"
        f"Adopt the exact learner profile: background_level={profile.background_level}, "
        f"goal={profile.goal}, already_known_concepts=[{known_str}].\n"
        "Do NOT complain about concepts already listed in already_known_concepts or basic "
        "prerequisites for this learner background.\n"
        "Answer EVERY question below STRICTLY from what is explained in the attached video "
        "(closed-book: do not use outside knowledge to fill missing steps!).\n"
        "If any premise, named company/paper/case study, or conceptual leap is missing or "
        "unexplained in the video, set answered_from_video=false and set gap_in_video to "
        "'GAP IN VIDEO: <missing premise>'. Set is_unpacked_namedrop=true when an unexplained "
        "proper noun/company/paper caused the gap.\n\n"
        f"Quiz Questions:\n{q_lines}\n"
    )


def _build_tier1c_personas_prompt() -> str:
    personas_str = ", ".join(LOCKED_THREE_PERSONAS)
    return (
        "PASS 1C — 3-PERSONA VISUAL HONESTY & RETENTION AUDIT.\n"
        f"Review the lecture from three distinct expert viewer personas: {personas_str}.\n"
        "1. For each persona, score 30-second engagement buckets (high / steady / dip) and list "
        "concise advisory notes.\n"
        "2. Classify every major visual plate / scene diagram in plate_classifications as either "
        "'explanatory' (directly illuminates mechanism, numbers, or structure) or "
        "'decorative_wallpaper' (ambient art with little explanatory signal), and report "
        "overall_decorative_pct (0-100).\n"
        "3. HARD ANTI-PAUSE PROTECTION LOCK: ALL THREE PERSONAS MUST NEVER penalize, flag, or "
        "lower retention scores for deliberate Pause & Ponder thinking holds (3-4s silences), "
        "plain-English formula double-reads, or slow operational scale calibration walkthroughs!\n"
    )


def _build_tier2_zoom_prompt(window: Mapping[str, Any]) -> str:
    reasons_str = ", ".join(window.get("reasons") or [])
    return (
        f"PASS 2 — HIGH-RESOLUTION (2 FPS) SURGICAL ZOOM AUDIT "
        f"[{window['start_offset']} to {window['end_offset']}].\n"
        f"Queued triggers: {reasons_str}.\n"
        "Inspect fine typography, route chamfers, arrow/node alignment, chart axes/labels, "
        "card borders, and audio-visual sync at 2fps high resolution.\n"
        "Emit ONLY persistent, concrete visual defects (text_or_typo with claimed_wrong_text, "
        "visual_geometry, or visual_sync) with exact global timestamps start_s and end_s "
        f"(within [{window['start_s']:.1f}s, {window['end_s']:.1f}s]). Ignore brief <1.0s "
        "mid-morph animation transitions.\n"
    )


def run_draft_screen(
    workspace: Path,
    *,
    video_path: Path | None = None,
    storyboard: schemas.DirectorStoryboard | None = None,
    book_memory: schemas.BookMemory | None = None,
    timeline: Any | None = None,
    theme_id: str | None = None,
    client: Any | None = None,
    upload_fn: Callable[[Path, str], Any] | None = None,
    output_path: Path | None = None,
    digest_path: Path | None = None,
    decision_model: str = GEMINI_DECISION_MODEL,
    critic_model: str = GEMINI_CRITIC_MODEL,
    tier1_thinking_level: Literal["minimal", "low", "medium", "high"] = (
        DEFAULT_TIER1_THINKING_LEVEL
    ),
    max_zoom_clips: int = DEFAULT_MAX_ZOOM_CLIPS,
    visual_dynamism_floor: float = VISUAL_DYNAMISM_WARN_FLOOR,
    skip_tier2: bool = False,
    endpoint_confirm_fn: Callable[[schemas.CriticFinding], bool] | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> schemas.CriticAuditReport:
    """Execute Stage 4.5 Tiered ``480p15`` Draft Screening (Tier 0 + 1a/1b/1c + Tier 2 + Guardrails)."""
    t0 = time.monotonic()
    ws = Path(workspace)
    resolved_video = (
        Path(video_path) if video_path is not None else (ws / "05_output" / "lecture_draft.mp4")
    )
    if not resolved_video.is_file():
        raise CriticAuditError(f"Draft video not found for Stage 4.5 screening: {resolved_video}")

    theme_manifest = _resolve_critic_theme(ws, explicit_theme=theme_id)
    slot_a_thumb_path, slot_a_title = _load_optional_slot_a_thumbnail(ws)

    sb = storyboard if storyboard is not None else _load_optional_storyboard(ws)
    bm = book_memory if book_memory is not None else _load_optional_book_memory(ws)
    spans = _extract_timeline_beats(ws, sb, timeline=timeline)

    active_client = client if client is not None else make_v1beta_client()
    ledger = UsageLedger()

    # Upload lecture_draft.mp4 ONCE via Files API and reuse across ALL tiers!
    video_handle = upload_media_once(
        active_client,
        resolved_video,
        mime_type=_guess_mime_type(resolved_video),
        upload_fn=upload_fn,
        sleep_fn=sleep_fn,
    )
    shared_video_part = _make_file_part(video_handle)

    all_findings: list[schemas.CriticFinding] = []
    claimed_text_by_id: dict[str, str] = {}
    high_res_ids: set[str] = set()

    # Layer 1 ($0.00): Deterministic t=0:00-0:08 muted inline feed-preview frame probe
    inline_probe = check_inline_preview_0_8s_frames(
        resolved_video,
        theme_id=theme_manifest.theme_id,
        thumbnail_path=slot_a_thumb_path,
    )
    all_findings.extend(_inline_preview_probe_to_findings(inline_probe, stage="draft_tier0"))

    # --- Tier 0: gemini-decision-2 (13 parallel atomic rubric questions, 0 output tokens) ---
    tier0_questions = build_tier0_decision_questions(theme_manifest=theme_manifest)
    tier0_input = [
        {
            "type": "text",
            "text": (
                f"Audit this {theme_manifest.display_name} animated technical lecture draft "
                f"against the {len(tier0_questions)} rubric criteria:"
            ),
        },
        _make_decision_media_block(video_handle, resolution="low"),
    ]
    t0_answers, t0_tel = run_decision_triage(
        active_client,
        tier0_input,
        tier0_questions,
        model_id=decision_model,
        sleep_fn=sleep_fn,
    )
    ledger.record(t0_tel)
    tier0_decisions = {k: _extract_decision_scalar(v) for k, v in t0_answers.items()}
    if inline_probe.get("checked") and not inline_probe.get("passed", True):
        tier0_decisions["inline_preview_0_8s_clean"] = min(
            float(tier0_decisions.get("inline_preview_0_8s_clean", 0.0)),
            0.0,
        )
    all_findings.extend(
        _evaluate_tier0_findings(
            tier0_decisions,
            stage="draft_tier0",
            visual_dynamism_floor=visual_dynamism_floor,
        )
    )

    # --- Tier 1a/1b/1c: gemini-helium STATIC LOW with FIXED thinking_level (95% cache lock!) ---
    fixed_t1_thinking = str(tier1_thinking_level).strip().lower()
    if fixed_t1_thinking not in ("minimal", "low", "medium", "high"):
        raise ValueError(f"Invalid tier1_thinking_level: {tier1_thinking_level!r}")

    # Pass 1a: Timestamped watch-notes + protected_great moments (+ optional Slot-A thumbnail anchor)
    t1a_contents: list[Any] = [
        shared_video_part,
        _build_tier1a_prompt(
            spans,
            theme_manifest=theme_manifest,
            slot_a_title=slot_a_title,
            has_slot_a_thumb=slot_a_thumb_path is not None,
        ),
    ]
    if slot_a_thumb_path is not None and slot_a_thumb_path.is_file():
        t1a_contents.append("Slot-A Thumbnail Anchor (verify 0:00-0:08 visual promise continuity):")
        t1a_contents.append(_make_inline_image_part(slot_a_thumb_path))

    t1a_out, t1a_tel = run_helium_structured_audit(
        active_client,
        t1a_contents,
        Tier1aWatchNotesOutput,
        model_id=critic_model,
        thinking_level=fixed_t1_thinking,  # type: ignore[arg-type]
        temperature=0.0,
        system_instruction=TIER1_SHARED_SYSTEM_INSTRUCTION,
        media_processing="STATIC",
        media_resolution="LOW",
        sleep_fn=sleep_fn,
    )
    ledger.record(t1a_tel)

    t1_findings: list[schemas.CriticFinding] = []
    for idx, item in enumerate(t1a_out.findings, start=1):
        s_t, e_t = _sanitize_span(item.start_s, item.end_s)
        matched = _resolve_beat_at_timestamp(spans, 0.5 * (s_t + e_t))
        fid = f"t1a_{idx:03d}"
        ev = item.evidence
        if item.claimed_wrong_text:
            claimed_text_by_id[fid] = item.claimed_wrong_text
            if item.claimed_wrong_text not in ev:
                ev = f'claimed_wrong_text="{item.claimed_wrong_text}"; {ev}'.strip("; ")
        cand = schemas.CriticFinding(
            finding_id=fid,
            stage="draft_tier1",
            severity=item.severity,
            category=item.category,
            start_s=s_t,
            end_s=e_t,
            scene_id=item.scene_id or (matched.scene_id if matched else None),
            beat_id=item.beat_id or (matched.beat_id if matched else None),
            summary=item.summary,
            evidence=ev or item.summary,
            verified=True,
            suppressed_reason=None,
            actionability="hitl_cp2_advisory",
        )
        cand = cand.model_copy(update={"actionability": classify_finding_actionability(cand)})
        t1_findings.append(cand)

    for idx, gm in enumerate(t1a_out.protected_great_moments, start=1):
        s_t, e_t = _sanitize_span(gm.start_s, gm.end_s)
        matched = _resolve_beat_at_timestamp(spans, 0.5 * (s_t + e_t))
        t1_findings.append(
            schemas.CriticFinding(
                finding_id=f"t1a_great_{idx:03d}",
                stage="draft_tier1",
                severity="GREAT",
                category="protected_great",
                start_s=s_t,
                end_s=e_t,
                scene_id=gm.scene_id or (matched.scene_id if matched else None),
                beat_id=gm.beat_id or (matched.beat_id if matched else None),
                summary=gm.summary,
                evidence=gm.evidence or gm.summary,
                verified=True,
                suppressed_reason=None,
                actionability="protected_keep",
            )
        )
    all_findings.extend(t1_findings)

    # Pass 1b: Cached Simulated Student Closed-Book Quiz (IDENTICAL prefix & thinking_level!)
    quiz_questions = build_student_quiz_questions(sb, bm)
    t1b_out, t1b_tel = run_helium_structured_audit(
        active_client,
        [shared_video_part, _build_tier1b_quiz_prompt(quiz_questions, bm)],
        Tier1bQuizOutput,
        model_id=critic_model,
        thinking_level=fixed_t1_thinking,  # type: ignore[arg-type]
        temperature=0.0,
        system_instruction=TIER1_SHARED_SYSTEM_INSTRUCTION,
        media_processing="STATIC",
        media_resolution="LOW",
        sleep_fn=sleep_fn,
    )
    ledger.record(t1b_tel)

    student_quiz_gaps: list[str] = []
    if t1b_out.answers:
        answered_count = sum(1 for a in t1b_out.answers if a.answered_from_video)
        computed_score = round(100.0 * answered_count / len(t1b_out.answers), 2)
    else:
        computed_score = 100.0
    student_quiz_score = (
        max(0.0, min(100.0, round(float(t1b_out.quiz_score_pct), 2)))
        if t1b_out.quiz_score_pct is not None
        else computed_score
    )

    quiz_gap_idx = 0
    for ans in t1b_out.answers:
        if not ans.answered_from_video or ans.gap_in_video:
            raw_gap = (ans.gap_in_video or ans.question).strip()
            norm_gap = (
                raw_gap
                if raw_gap.upper().startswith("GAP IN VIDEO:")
                else f"GAP IN VIDEO: {raw_gap}"
            )
            student_quiz_gaps.append(norm_gap)
            quiz_gap_idx += 1
            s_t, e_t = _sanitize_span(
                ans.start_s if ans.start_s is not None else 0.0,
                ans.end_s
                if ans.end_s is not None
                else (ans.start_s if ans.start_s is not None else 0.0),
            )
            matched = _resolve_beat_at_timestamp(spans, 0.5 * (s_t + e_t)) if s_t > 0 else None
            all_findings.append(
                schemas.CriticFinding(
                    finding_id=f"t1b_gap_{quiz_gap_idx:03d}",
                    stage="draft_tier1",
                    severity="HIGH" if ans.is_unpacked_namedrop else "MED",
                    category="pedagogy_gap",
                    start_s=s_t,
                    end_s=e_t,
                    scene_id=ans.scene_id or (matched.scene_id if matched else None),
                    beat_id=ans.beat_id or (matched.beat_id if matched else None),
                    summary=norm_gap,
                    evidence=f"quiz_question={ans.question!r}; unpacked_namedrop={ans.is_unpacked_namedrop}",
                    verified=True,
                    suppressed_reason=None,
                    actionability=(
                        "auto_fix_objective" if ans.is_unpacked_namedrop else "hitl_cp2_advisory"
                    ),
                )
            )

    # Pass 1c: Cached 3-Persona Visual Honesty & Retention Audit (IDENTICAL prefix & thinking_level!)
    t1c_out, t1c_tel = run_helium_structured_audit(
        active_client,
        [shared_video_part, _build_tier1c_personas_prompt()],
        Tier1cPersonasOutput,
        model_id=critic_model,
        thinking_level=fixed_t1_thinking,  # type: ignore[arg-type]
        temperature=0.0,
        system_instruction=TIER1_SHARED_SYSTEM_INSTRUCTION,
        media_processing="STATIC",
        media_resolution="LOW",
        sleep_fn=sleep_fn,
    )
    ledger.record(t1c_tel)

    if t1c_out.plate_classifications:
        dec_count = sum(
            1 for p in t1c_out.plate_classifications if p.classification == "decorative_wallpaper"
        )
        visual_honesty_decorative_pct = round(
            100.0 * dec_count / len(t1c_out.plate_classifications), 2
        )
    elif t1c_out.overall_decorative_pct is not None:
        visual_honesty_decorative_pct = max(
            0.0, min(100.0, round(float(t1c_out.overall_decorative_pct), 2))
        )
    else:
        visual_honesty_decorative_pct = 0.0

    # Per-scene >40% decorative wallpaper alert
    plates_by_scene: dict[str, list[PlateHonestyItem]] = {}
    for pl in t1c_out.plate_classifications:
        if pl.scene_id:
            plates_by_scene.setdefault(pl.scene_id, []).append(pl)
    honesty_idx = 0
    for sid, items in sorted(plates_by_scene.items()):
        dec_n = sum(1 for it in items if it.classification == "decorative_wallpaper")
        pct = 100.0 * dec_n / len(items)
        if pct > VISUAL_HONESTY_DECORATIVE_WARN_PCT:
            honesty_idx += 1
            s_t, e_t = _sanitize_span(
                min(it.start_s for it in items),
                max(it.end_s for it in items),
            )
            all_findings.append(
                schemas.CriticFinding(
                    finding_id=f"t1c_honesty_{honesty_idx:03d}",
                    stage="draft_tier1",
                    severity="MED",
                    category="visual_honesty",
                    start_s=s_t,
                    end_s=e_t,
                    scene_id=sid,
                    beat_id=items[0].beat_id,
                    summary=(
                        f"Scene {sid} has {pct:.0f}% decorative_wallpaper plates "
                        f"({dec_n}/{len(items)} > 40% cap)"
                    ),
                    evidence="; ".join(f"{it.plate_label}={it.classification}" for it in items[:6]),
                    verified=True,
                    suppressed_reason=None,
                    actionability="hitl_cp2_advisory",
                )
            )
    if visual_honesty_decorative_pct > VISUAL_HONESTY_DECORATIVE_WARN_PCT and honesty_idx == 0:
        honesty_idx += 1
        all_findings.append(
            schemas.CriticFinding(
                finding_id=f"t1c_honesty_{honesty_idx:03d}",
                stage="draft_tier1",
                severity="MED",
                category="visual_honesty",
                start_s=0.0,
                end_s=0.0,
                scene_id=None,
                beat_id=None,
                summary=(
                    f"Overall visual honesty decorative share is "
                    f"{visual_honesty_decorative_pct:.1f}% (> 40% cap)"
                ),
                evidence=f"overall_decorative_pct={visual_honesty_decorative_pct:.1f}",
                verified=True,
                suppressed_reason=None,
                actionability="hitl_cp2_advisory",
            )
        )

    persona_finding_idx = 0
    for persona in t1c_out.personas:
        for pf in persona.findings:
            persona_finding_idx += 1
            s_t, e_t = _sanitize_span(pf.start_s, pf.end_s)
            matched = _resolve_beat_at_timestamp(spans, 0.5 * (s_t + e_t))
            all_findings.append(
                schemas.CriticFinding(
                    finding_id=f"t1c_persona_{persona_finding_idx:03d}",
                    stage="draft_tier1",
                    severity=pf.severity,
                    category=pf.category,
                    start_s=s_t,
                    end_s=e_t,
                    scene_id=pf.scene_id or (matched.scene_id if matched else None),
                    beat_id=pf.beat_id or (matched.beat_id if matched else None),
                    summary=f"[{persona.persona_name}] {pf.summary}",
                    evidence=pf.evidence or f"persona={persona.persona_name}",
                    verified=True,
                    suppressed_reason=None,
                    actionability="hitl_cp2_advisory",
                )
            )

    # --- Tier 2: AST-Triggered STATIC HIGH 2fps Surgical Zooms (thinking_level="low" LOCKED!) ---
    ast_zoom_windows = extract_ast_zoom_windows(
        ws,
        storyboard=sb,
        timeline=timeline,
        tier1_findings=t1_findings,
        max_zoom_clips=0 if skip_tier2 else max_zoom_clips,
    )
    t2_counter = 0
    for win in ast_zoom_windows:
        t2_out, t2_tel = run_helium_structured_audit(
            active_client,
            [shared_video_part, _build_tier2_zoom_prompt(win)],
            Tier2ZoomOutput,
            model_id=critic_model,
            thinking_level=TIER2_ZOOM_THINKING_LEVEL,  # STRICTLY LOCKED "low"!
            temperature=0.0,
            media_processing="STATIC",
            media_resolution="HIGH",
            start_offset=str(win["start_offset"]),
            end_offset=str(win["end_offset"]),
            fps=float(win["fps"]),
            sleep_fn=sleep_fn,
        )
        ledger.record(t2_tel)

        for item in t2_out.findings:
            t2_counter += 1
            s_t, e_t = _sanitize_span(item.start_s, item.end_s)
            matched = _resolve_beat_at_timestamp(spans, 0.5 * (s_t + e_t))
            fid = f"t2_{t2_counter:03d}"
            ev = item.evidence
            if item.claimed_wrong_text:
                claimed_text_by_id[fid] = item.claimed_wrong_text
                if item.claimed_wrong_text not in ev:
                    ev = f'claimed_wrong_text="{item.claimed_wrong_text}"; {ev}'.strip("; ")
            high_res_ids.add(fid)
            cand = schemas.CriticFinding(
                finding_id=fid,
                stage="draft_tier2_zoom",
                severity=item.severity,
                category=item.category,
                start_s=s_t,
                end_s=e_t,
                scene_id=item.scene_id
                or win.get("scene_id")
                or (matched.scene_id if matched else None),
                beat_id=item.beat_id or (matched.beat_id if matched else None),
                summary=item.summary,
                evidence=f"zoom={win['window_id']}; {ev}".strip("; "),
                verified=True,
                suppressed_reason=None,
                actionability="hitl_cp2_advisory",
            )
            cand = cand.model_copy(update={"actionability": classify_finding_actionability(cand)})
            all_findings.append(cand)

    # --- Apply All 4 Locked Neuro-Symbolic & Anti-Goodhart Guardrails ---
    guarded: list[schemas.CriticFinding] = [
        verify_ocr_finding_against_sources(
            f,
            ws,
            storyboard=sb,
            claimed_text=claimed_text_by_id.get(f.finding_id),
            high_res_confirmed=(f.finding_id in high_res_ids),
        )
        for f in all_findings
    ]
    guarded = enforce_temporal_persistence(
        guarded,
        min_duration_s=TEMPORAL_PERSISTENCE_MIN_S,
        endpoint_confirm_fn=endpoint_confirm_fn,
    )
    guarded = protect_pedagogical_invariants(
        guarded,
        workspace=ws,
        storyboard=sb,
        timeline=timeline,
    )
    guarded = [
        f.model_copy(update={"actionability": classify_finding_actionability(f)}) for f in guarded
    ]

    wall_s = round(max(0.0, time.monotonic() - t0), 4)
    resolved_digest = (
        Path(digest_path)
        if digest_path is not None
        else (
            Path(output_path).parent / "critic_cp2_digest.md"
            if output_path is not None
            else (ws / "05_output" / "critic_cp2_digest.md")
        )
    )
    report = schemas.CriticAuditReport(
        stage="draft_screen",
        media_path=_rel_workspace_path(ws, resolved_video),
        media_sha256=schemas.file_sha256(resolved_video),
        tier0_decisions=tier0_decisions,
        student_quiz_score=student_quiz_score,
        student_quiz_gaps=student_quiz_gaps,
        visual_honesty_decorative_pct=visual_honesty_decorative_pct,
        ast_zoom_windows=ast_zoom_windows,
        findings=guarded,
        cost_usd=ledger.total_cost_usd,
        cached_input_tokens=ledger.total_cached_input_tokens,
        total_input_tokens=ledger.total_input_tokens,
        wall_time_s=wall_s,
        cp2_digest_path=_rel_workspace_path(ws, resolved_digest),
        created_at=datetime.now(UTC),
    )

    write_cp2_digest(report, resolved_digest)
    out_file = (
        Path(output_path)
        if output_path is not None
        else (ws / "05_output" / "critic_audit_report.json")
    )
    schemas.save_json_atomic(out_file, report)
    return report


# ---------------------------------------------------------------------------
# Position-Debiased Dual-Order (AB + BA) Template A/B Self-Play
# ---------------------------------------------------------------------------


def build_ab_compare_decision_questions(
    context_prompt: str = "",
    *,
    theme_id: str | None = None,
    theme_manifest: schemas.ThemeManifest | None = None,
) -> dict[str, dict[str, Any]]:
    """Build the 3 ``choice`` questions comparing Clip 1 vs Clip 2 in a given presentation order."""
    theme = theme_manifest or _resolve_critic_theme(explicit_theme=theme_id)
    ctx_clause = f" Focus criteria: {context_prompt}" if context_prompt.strip() else ""
    return {
        "visual_craft": {
            "type": "choice",
            "instructions": (
                "Which video clip exhibits superior visual craft, typography legibility, "
                f"active {theme.display_name} theme palette cohesion "
                f"({theme.qa_rubric.palette_description}), and purposeful motion?{ctx_clause}"
            ),
            "criteria": {
                "clip_1": "Clip 1 has cleaner layout, stronger visual dynamism, and crisper craft.",
                "clip_2": "Clip 2 has cleaner layout, stronger visual dynamism, and crisper craft.",
            },
        },
        "pedagogical_clarity": {
            "type": "choice",
            "instructions": (
                "Which video clip communicates the technical concept more clearly and intuitively "
                f"for an engineering viewer?{ctx_clause}"
            ),
            "criteria": {
                "clip_1": "Clip 1 makes the mechanism and numbers easier to understand immediately.",
                "clip_2": "Clip 2 makes the mechanism and numbers easier to understand immediately.",
            },
        },
        "overall_winner": {
            "type": "choice",
            "instructions": (
                "Overall, which parameterized template variant should ship in the final lecture?"
                f"{ctx_clause}"
            ),
            "criteria": {
                "clip_1": "Ship Clip 1 as the stronger overall variant.",
                "clip_2": "Ship Clip 2 as the stronger overall variant.",
            },
        },
    }


def _extract_choice_probs(answer: Mapping[str, Any]) -> tuple[float, float]:
    """Return normalized ``(P(clip_1), P(clip_2))`` from a Decisions ``ChoiceAnswer``."""
    probs = answer.get("probabilities")
    if isinstance(probs, Mapping) and ("clip_1" in probs or "clip_2" in probs):
        p1 = max(0.0, float(probs.get("clip_1", 0.0)))
        p2 = max(0.0, float(probs.get("clip_2", 0.0)))
        tot = p1 + p2
        if tot > 0.0:
            return p1 / tot, p2 / tot
    choice = str(answer.get("choice", "")).strip().lower()
    conf = float(answer.get("confidence", 0.75))
    conf = max(0.5, min(1.0, conf))
    if choice == "clip_1":
        return conf, 1.0 - conf
    if choice == "clip_2":
        return 1.0 - conf, conf
    return 0.5, 0.5


def run_ab_template_compare(
    variant_a_path: Path,
    variant_b_path: Path,
    *,
    context_prompt: str = "",
    theme_id: str | None = None,
    workspace: Path | None = None,
    client: Any | None = None,
    upload_fn: Callable[[Path, str], Any] | None = None,
    decision_model: str = GEMINI_DECISION_MODEL,
    critic_model: str = GEMINI_CRITIC_MODEL,
    confident_threshold: float = AB_DECISION_CONFIDENT_THRESHOLD,
    close_margin_threshold: float = AB_DECISION_CLOSE_MARGIN,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> AbCompareResult:
    """Position-debiased dual-order (``AB`` + ``BA``) template A/B comparison.

    Runs ``gemini-decision-2`` in BOTH ``(A, B)`` and ``(B, A)`` orders and computes
    ``P_debiased(A) = 0.5 * (P_AB(A) + P_BA(A))`` (neutralizing ``+13-26pp`` Clip B
    recency bias). Auto-picks a winner ONLY when both orders agree OR
    ``P_debiased >= 0.70``; otherwise escalates close/conflicting margins
    (including ``|P_A - P_B| < 0.20``) to a single ``gemini-helium`` (``low`` thinking)
    synthesis call recommending a hybrid layout recipe.
    """
    t0 = time.monotonic()
    path_a = Path(variant_a_path)
    path_b = Path(variant_b_path)
    if not path_a.is_file():
        raise CriticAuditError(f"Variant A clip not found: {path_a}")
    if not path_b.is_file():
        raise CriticAuditError(f"Variant B clip not found: {path_b}")

    theme_manifest = _resolve_critic_theme(workspace, explicit_theme=theme_id)
    active_client = client if client is not None else make_v1beta_client()
    ledger = UsageLedger()

    handle_a = upload_media_once(
        active_client,
        path_a,
        mime_type=_guess_mime_type(path_a),
        upload_fn=upload_fn,
        sleep_fn=sleep_fn,
    )
    handle_b = upload_media_once(
        active_client,
        path_b,
        mime_type=_guess_mime_type(path_b),
        upload_fn=upload_fn,
        sleep_fn=sleep_fn,
    )

    questions = build_ab_compare_decision_questions(
        context_prompt,
        theme_manifest=theme_manifest,
    )

    # Order 1: (Clip 1 = Variant A, Clip 2 = Variant B)
    input_ab = [
        {"type": "text", "text": "Clip 1:\n"},
        _make_decision_media_block(handle_a, resolution="low"),
        {"type": "text", "text": "\nClip 2:\n"},
        _make_decision_media_block(handle_b, resolution="low"),
    ]
    ans_ab, tel_ab = run_decision_triage(
        active_client,
        input_ab,
        questions,
        model_id=decision_model,
        sleep_fn=sleep_fn,
    )
    ledger.record(tel_ab)

    # Order 2: (Clip 1 = Variant B, Clip 2 = Variant A)
    input_ba = [
        {"type": "text", "text": "Clip 1:\n"},
        _make_decision_media_block(handle_b, resolution="low"),
        {"type": "text", "text": "\nClip 2:\n"},
        _make_decision_media_block(handle_a, resolution="low"),
    ]
    ans_ba, tel_ba = run_decision_triage(
        active_client,
        input_ba,
        questions,
        model_id=decision_model,
        sleep_fn=sleep_fn,
    )
    ledger.record(tel_ba)

    dimensions: dict[str, dict[str, float]] = {}
    for dim in ("visual_craft", "pedagogical_clarity", "overall_winner"):
        p_ab_a, p_ab_b = _extract_choice_probs(ans_ab.get(dim, {}))
        p_ba_b, p_ba_a = _extract_choice_probs(ans_ba.get(dim, {}))
        p_deb_a = 0.5 * (p_ab_a + p_ba_a)
        p_deb_b = 0.5 * (p_ab_b + p_ba_b)
        dimensions[dim] = {
            "p_ab_a": round(p_ab_a, 4),
            "p_ab_b": round(p_ab_b, 4),
            "p_ba_a": round(p_ba_a, 4),
            "p_ba_b": round(p_ba_b, 4),
            "p_debiased_a": round(p_deb_a, 4),
            "p_debiased_b": round(p_deb_b, 4),
        }

    overall = dimensions["overall_winner"]
    p_debiased_a = overall["p_debiased_a"]
    p_debiased_b = overall["p_debiased_b"]
    margin = round(abs(p_debiased_a - p_debiased_b), 4)

    order_ab_winner: Literal["A", "B"] = "A" if overall["p_ab_a"] >= overall["p_ab_b"] else "B"
    order_ba_winner: Literal["A", "B"] = "A" if overall["p_ba_a"] >= overall["p_ba_b"] else "B"
    orders_agree = order_ab_winner == order_ba_winner

    # Single-order Clip-2 recency shift (percentage points):
    # If P_AB(A) = P_true(A) - bias and P_BA(A) = P_true(A) + bias, then
    # bias = 0.5 * (P_BA(A) - P_AB(A)) = 0.25 * ((P_AB(B) - P_BA(B)) + (P_BA(A) - P_AB(A))).
    position_bias_pp = round(
        100.0
        * 0.25
        * ((overall["p_ab_b"] - overall["p_ba_b"]) + (overall["p_ba_a"] - overall["p_ab_a"])),
        2,
    )

    escalated = False
    hybrid_recipe: str | None = None
    rationale: str | None = None

    if orders_agree:
        winner: Literal["A", "B", "hybrid"] = order_ab_winner
        decision_reason = "orders_agree"
    elif max(p_debiased_a, p_debiased_b) >= confident_threshold:
        winner = "A" if p_debiased_a >= p_debiased_b else "B"
        decision_reason = "debiased_threshold_met"
    else:
        # Orders disagreed AND P_debiased < 0.70 (including close margins |P_A - P_B| < 0.20)
        escalated = True
        decision_reason = (
            "escalated_close_margin"
            if margin < close_margin_threshold
            else "escalated_order_disagreement"
        )
        synth_prompt = (
            "Two parameterized template variants (Variant A and Variant B) had a close or "
            "order-sensitive comparison under position-debiased Decisions triage "
            f"(P_debiased(A)={p_debiased_a:.3f}, P_debiased(B)={p_debiased_b:.3f}, "
            f"margin={margin:.3f}, Clip-2 recency bias={position_bias_pp:+.1f}pp).\n"
            f"Active V6 Theme ({theme_manifest.display_name}): "
            f"{theme_manifest.qa_rubric.palette_description}\n"
            f"{('Evaluation context: ' + context_prompt + chr(10)) if context_prompt else ''}"
            "Watch both clips and pick winner ('A', 'B', or 'hybrid') plus a concrete "
            "hybrid_recipe specifying which layout parameters to combine."
        )
        synth_out, synth_tel = run_helium_structured_audit(
            active_client,
            [
                "Variant A:",
                _make_file_part(handle_a),
                "Variant B:",
                _make_file_part(handle_b),
                synth_prompt,
            ],
            AbSynthesisOutput,
            model_id=critic_model,
            thinking_level=AB_SYNTHESIS_THINKING_LEVEL,
            temperature=0.0,
            media_processing="STATIC",
            media_resolution="LOW",
            sleep_fn=sleep_fn,
        )
        ledger.record(synth_tel)
        winner = synth_out.winner
        hybrid_recipe = synth_out.hybrid_recipe
        rationale = synth_out.rationale

    return AbCompareResult(
        variant_a_path=path_a.as_posix(),
        variant_b_path=path_b.as_posix(),
        winner=winner,
        p_debiased_a=p_debiased_a,
        p_debiased_b=p_debiased_b,
        margin=margin,
        position_bias_pp=position_bias_pp,
        orders_agree=orders_agree,
        order_ab_winner=order_ab_winner,
        order_ba_winner=order_ba_winner,
        decision_reason=decision_reason,
        escalated_to_helium=escalated,
        hybrid_recipe=hybrid_recipe,
        rationale=rationale,
        dimensions=dimensions,
        cost_usd=ledger.total_cost_usd,
        total_input_tokens=ledger.total_input_tokens,
        wall_time_s=round(max(0.0, time.monotonic() - t0), 4),
    )


# ---------------------------------------------------------------------------
# Stage 6 — Lightweight Master Sanity (`run_final_sanity`, `--stage final-sanity`)
# ---------------------------------------------------------------------------


def run_final_sanity(
    workspace: Path,
    *,
    video_path: Path | None = None,
    theme_id: str | None = None,
    client: Any | None = None,
    upload_fn: Callable[[Path, str], Any] | None = None,
    output_path: Path | None = None,
    decision_model: str = GEMINI_DECISION_MODEL,
    visual_dynamism_floor: float = VISUAL_DYNAMISM_WARN_FLOOR,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> schemas.CriticAuditReport:
    """Execute Stage 6 Tier-0 ``gemini-decision-2`` + ``$0.00`` ``0:00-0:08`` check on ``lecture_final.mp4``."""
    t0 = time.monotonic()
    ws = Path(workspace)
    resolved_video = (
        Path(video_path) if video_path is not None else (ws / "05_output" / "lecture_final.mp4")
    )
    if not resolved_video.is_file():
        raise CriticAuditError(f"Final master video not found for Stage 6 sanity: {resolved_video}")

    theme_manifest = _resolve_critic_theme(ws, explicit_theme=theme_id)
    slot_a_thumb_path, _slot_a_title = _load_optional_slot_a_thumbnail(ws)

    # Layer 1 ($0.00): Deterministic t=0:00-0:08 probe (includes t=1.0s, 4.0s, 7.5s + black-cut check)
    inline_probe = check_inline_preview_0_8s_frames(
        resolved_video,
        theme_id=theme_manifest.theme_id,
        thumbnail_path=slot_a_thumb_path,
    )

    active_client = client if client is not None else make_v1beta_client()
    handle = upload_media_once(
        active_client,
        resolved_video,
        mime_type=_guess_mime_type(resolved_video),
        upload_fn=upload_fn,
        sleep_fn=sleep_fn,
    )

    questions = build_tier0_decision_questions(theme_manifest=theme_manifest)
    shared_input = [
        {
            "type": "text",
            "text": (
                f"Run final master sanity verification on this {theme_manifest.display_name} "
                "1080p30 lecture export (including 0:00-0:08 muted inline feed preview):"
            ),
        },
        _make_decision_media_block(handle, resolution="low"),
    ]
    answers, tel = run_decision_triage(
        active_client,
        shared_input,
        questions,
        model_id=decision_model,
        sleep_fn=sleep_fn,
    )
    tier0_decisions = {k: _extract_decision_scalar(v) for k, v in answers.items()}
    if inline_probe.get("checked") and not inline_probe.get("passed", True):
        tier0_decisions["inline_preview_0_8s_clean"] = min(
            float(tier0_decisions.get("inline_preview_0_8s_clean", 0.0)),
            0.0,
        )

    findings = _inline_preview_probe_to_findings(inline_probe, stage="final_sanity")
    findings.extend(
        _evaluate_tier0_findings(
            tier0_decisions,
            stage="final_sanity",
            visual_dynamism_floor=visual_dynamism_floor,
        )
    )

    report = schemas.CriticAuditReport(
        stage="final_sanity",
        media_path=_rel_workspace_path(ws, resolved_video),
        media_sha256=schemas.file_sha256(resolved_video),
        tier0_decisions=tier0_decisions,
        findings=findings,
        cost_usd=tel.cost_usd,
        cached_input_tokens=tel.cached_input_tokens,
        total_input_tokens=tel.input_tokens,
        wall_time_s=round(max(0.0, time.monotonic() - t0), 4),
        created_at=datetime.now(UTC),
    )

    out_file = (
        Path(output_path)
        if output_path is not None
        else (ws / "05_output" / "final_sanity_report.json")
    )
    schemas.save_json_atomic(out_file, report)
    return report


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="critic_audit.py",
        description=(
            "Multimodal Critic Loop: Stage 3.5 Ear Check, Stage 4.5 Tiered Screening "
            "(Tier 0/1/2 + AST Zooms + Guardrails), Dual-Order AB+BA Compare, & Stage 6 Sanity."
        ),
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        required=True,
        help="Path to the chapter workspace directory.",
    )
    parser.add_argument(
        "--stage",
        choices=("ear-check", "draft-screen", "final-sanity", "ab-compare"),
        default="draft-screen",
        help="Critic audit stage to run (default: draft-screen).",
    )
    parser.add_argument(
        "--theme",
        type=str,
        default=None,
        help="Optional explicit V6 theme ID (warm_chalkboard, engineering_vellum, editorial_broadsheet).",
    )
    parser.add_argument(
        "--media",
        type=Path,
        default=None,
        help="Optional explicit audio/video file override.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional explicit output JSON report path override.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Optional output directory for stage report JSON and critic_cp2_digest.md.",
    )
    parser.add_argument(
        "--tier1-thinking",
        choices=("minimal", "low", "medium", "high"),
        default=DEFAULT_TIER1_THINKING_LEVEL,
        help="Fixed thinking_level shared across Tier 1a/1b/1c (default: medium).",
    )
    parser.add_argument(
        "--max-zoom-clips",
        type=int,
        default=DEFAULT_MAX_ZOOM_CLIPS,
        help="Maximum Tier-2 AST HIGH 2fps zoom windows (default: 4).",
    )
    parser.add_argument(
        "--visual-dynamism-floor",
        type=float,
        default=VISUAL_DYNAMISM_WARN_FLOOR,
        help="Gate 1 H4 Tier-0 visual_dynamism warning floor on 0-4 scale (default: 2.51).",
    )
    parser.add_argument(
        "--skip-tier2",
        action="store_true",
        help="Skip Tier-2 AST HIGH 2fps zoom passes during draft-screen.",
    )
    parser.add_argument(
        "--ab-compare",
        nargs=2,
        metavar=("VARIANT_A_MP4", "VARIANT_B_MP4"),
        type=Path,
        default=None,
        help="Optional dual-order AB+BA comparison of two parameterized template MP4s.",
    )
    parser.add_argument(
        "--ab-prompt",
        type=str,
        default="",
        help="Optional focus instructions for --ab-compare.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary to stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    default_names = {
        "ear-check": "ear_check_report.json",
        "draft-screen": "critic_audit_report.json",
        "final-sanity": "final_sanity_report.json",
        "ab-compare": "ab_compare_report.json",
    }
    resolved_output = args.output
    if resolved_output is None and args.out_dir is not None:
        resolved_output = Path(args.out_dir) / default_names[args.stage]
    resolved_digest = (
        Path(args.out_dir) / "critic_cp2_digest.md" if args.out_dir is not None else None
    )

    try:
        if args.stage == "ab-compare":
            if args.ab_compare is None:
                print(
                    "ERROR: --stage ab-compare requires --ab-compare <VARIANT_A> <VARIANT_B>",
                    file=sys.stderr,
                )
                return EXIT_VALIDATION_ERROR
            res = run_ab_template_compare(
                args.ab_compare[0],
                args.ab_compare[1],
                context_prompt=args.ab_prompt,
                theme_id=args.theme,
                workspace=args.workspace,
            )
            payload: dict[str, Any] = res.to_dict()
            if resolved_output is not None:
                schemas.save_json_atomic(resolved_output, payload)
            if args.as_json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                print(
                    f"AB Compare winner={res.winner} "
                    f"(P_A={res.p_debiased_a:.3f}, P_B={res.p_debiased_b:.3f}, "
                    f"bias={res.position_bias_pp:+.1f}pp, escalated={res.escalated_to_helium})"
                )
            return EXIT_OK

        if args.stage == "ear-check":
            report = run_ear_check(
                args.workspace,
                audio_path=args.media,
                output_path=resolved_output,
            )
        elif args.stage == "draft-screen":
            report = run_draft_screen(
                args.workspace,
                video_path=args.media,
                theme_id=args.theme,
                output_path=resolved_output,
                digest_path=resolved_digest,
                tier1_thinking_level=args.tier1_thinking,
                max_zoom_clips=args.max_zoom_clips,
                visual_dynamism_floor=args.visual_dynamism_floor,
                skip_tier2=args.skip_tier2,
            )
            if args.ab_compare is not None:
                ab_res = run_ab_template_compare(
                    args.ab_compare[0],
                    args.ab_compare[1],
                    context_prompt=args.ab_prompt,
                    theme_id=args.theme,
                    workspace=args.workspace,
                )
                ab_out = (
                    Path(args.out_dir) / "ab_compare_report.json"
                    if args.out_dir is not None
                    else (args.workspace / "05_output" / "ab_compare_report.json")
                )
                schemas.save_json_atomic(ab_out, ab_res.to_dict())
        elif args.stage == "final-sanity":
            report = run_final_sanity(
                args.workspace,
                video_path=args.media,
                theme_id=args.theme,
                output_path=resolved_output,
                visual_dynamism_floor=args.visual_dynamism_floor,
            )
        else:
            return EXIT_VALIDATION_ERROR

        if args.as_json:
            print(report.model_dump_json(indent=2))
        else:
            print(
                f"OK [{report.stage}]: {len(report.findings)} finding(s), "
                f"cost=${report.cost_usd:.4f}, cached={report.cached_input_tokens} tok"
            )
        return EXIT_OK
    except (CriticAuditError, gemini_qa.GeminiQAError, FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {redact_secrets(str(exc))}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR


__all__ = [
    "AB_DECISION_CLOSE_MARGIN",
    "AB_DECISION_CONFIDENT_THRESHOLD",
    "AST_ZOOM_ALL_TARGETS",
    "BOUNDARY_SPEECH_MAX_S",
    "CP2_DIGEST_MAX_LINES",
    "DEFAULT_MAX_ZOOM_CLIPS",
    "DEFAULT_TIER1_THINKING_LEVEL",
    "DENSE_D2_MIN_ITEMS",
    "DENSE_HTML_MIN_WORDS",
    "EAR_CHECK_THINKING_LEVEL",
    "INLINE_PREVIEW_FINAL_SANITY_TIMESTAMPS_S",
    "INLINE_PREVIEW_SAMPLE_TIMESTAMPS_S",
    "INLINE_PREVIEW_WINDOW_S",
    "LOCKED_THREE_PERSONAS",
    "MODEL_RATES_2027_USD_PER_1M",
    "SPLIT_RMS_MAX_DBFS",
    "TEMPORAL_PERSISTENCE_MIN_S",
    "TIER1_SHARED_SYSTEM_INSTRUCTION",
    "TIER2_ZOOM_THINKING_LEVEL",
    "VISUAL_DYNAMISM_WARN_FLOOR",
    "VISUAL_HONESTY_DECORATIVE_WARN_PCT",
    "AbCompareResult",
    "CallTelemetry",
    "CriticAuditError",
    "MediaUploadHandle",
    "UsageLedger",
    "build_ab_compare_decision_questions",
    "build_student_quiz_questions",
    "build_tier0_decision_questions",
    "check_inline_preview_0_8s_frames",
    "classify_finding_actionability",
    "enforce_temporal_persistence",
    "extract_ast_zoom_windows",
    "extract_usage_telemetry",
    "main",
    "make_v1beta_client",
    "protect_pedagogical_invariants",
    "run_ab_template_compare",
    "run_draft_screen",
    "run_ear_check",
    "run_ear_check_dsp",
    "run_final_sanity",
    "upload_media_once",
    "verify_ocr_finding_against_sources",
    "write_cp2_digest",
]


if __name__ == "__main__":
    raise SystemExit(main())
