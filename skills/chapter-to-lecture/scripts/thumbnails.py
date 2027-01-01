"""Visual-Bible Dynamic Thumbnail Studio & Math-Consistency VLM Gate (Milestone 3A).

Compiles up to 3 genuinely distinct, concept-legible ``1280x720`` YouTube Dynamic
Thumbnails (``< 2 MB``) with:
  1. Mandatory beat-cited ground truth bound to ``02_pedagogy/director_storyboard.json``
     and optional Spec 2 ``02_pedagogy/experiments/<exp_id>.json`` numeric fields.
  2. Zero-text ``16:9`` ``1K`` NB3 hero generation (``thinking_level="medium"``,
     Standard Interactions or stateless ``generateContent`` JSONL ``--batch`` — NEVER
     ``service_tier="flex"``), conditioned on ``BookVisualBible`` + optional Spec 2
     ``BookMemory.world_bible`` props/silhouettes, ``BICUBIC`` resized to ``1280x720``,
     and SHA-256 cached under ``05_output/thumbnails/.hero_cache/``.
  3. Strict RGBA reuse guard: ``reuse_transparent_plate`` is rejected with ``ValueError``
     unless ``mode == "RGBA"`` AND all 4 corners have ``alpha == 0``.
  4. Deterministic offline Playwright compositor (``thumb_dynamic_16x9.html``) using
     bundled ``Inter-Bold.ttf`` + OS CJK fallback stack, banning ``CMU Serif``, italics,
     and sub-36px kicker pills, enforcing max 2 text elements (``>= 72px`` / ``>= 56px``,
     ``<= 5`` display words) strictly inside ``x: 56..600, y: 120..600``.
  5. Multi-scale dark-mode YouTube feed contact sheet (``youtube_feed_mockup.png``)
     rendering all candidates at ``380x214px`` (with exact lecture duration badge) and
     ``168x94px`` mobile squint previews beside ``style_contact_sheet.png``.
  6. Two-stage Math-Consistency + Packaging VLM Gate via ``gemini_qa.py``
     (``gemini-decision-2`` 7-check triage + ``gemini-helium`` ``thinking_level="low"``
     audit with hard-fail on ``factual_math_check == "FAIL"``, Gate 1/2 ``>= 3.4``
     visual cohesion calibration, optional ``--video-uri`` sliced to ``0s..35s`` per
     Gate 2 Hook 7.8, and bounded max-1 free Playwright copy retry).
  7. ``$0.00`` localized compositing (``--locales es-419,ja-JP``) reusing the exact
     cached zero-text hero PNG + Playwright CJK glyph-tofu check.

CLI usage:
    UV_PROJECT_ENVIRONMENT="${XDG_CACHE_HOME:-$HOME/.cache}/chapter-to-lecture/venv" \\
      uv run --project "$PLUGIN_ROOT" python skills/chapter-to-lecture/scripts/thumbnails.py \\
        --workspace "<CHAPTER_DIR>" \\
        [--plan "<CHAPTER_DIR>/05_output/thumbnails/thumbnail_plan.json"] \\
        [--batch] [--locales es-419,ja-JP] [--video-uri <uri>] \\
        [--skip-vlm-qa] [--dry-run] [--force] [--json]
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field, model_validator

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ctl_tokens
import gemini_qa
import genmedia_assets
import render_assets
import run_experiments
import schemas
import visual_bible as visual_bible_mod

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants & Locked Craft Parameters
# ---------------------------------------------------------------------------

THUMB_WIDTH_PX = 1280
THUMB_HEIGHT_PX = 720
THUMB_MAX_FILE_BYTES = 2 * 1024 * 1024  # 2,097,152 bytes YouTube hard cap
THUMB_JPEG_FALLBACK_QUALITY = 95

THUMB_MIN_PRIMARY_FONT_PX = 72
THUMB_MIN_SECONDARY_FONT_PX = 56
THUMB_MIN_ANY_TEXT_FONT_PX = 36
THUMB_MAX_TEXT_ELEMENTS = 2
THUMB_MAX_DISPLAY_WORDS = 5

# Strict typographic safe box (left negative space)
THUMB_TEXT_SAFE_BOX: tuple[int, int, int, int] = (56, 120, 600, 600)  # x0, y0, x1, y1

# YouTube bottom-right duration badge exclusion zone
YOUTUBE_DURATION_BADGE_BOX: tuple[int, int, int, int] = (1120, 652, 1264, 706)

# Title/thumbnail lexical overlap threshold (>= 50% flags redundancy)
TITLE_THUMB_REDUNDANCY_THRESHOLD = 0.50

# Gate 1/2 VLM calibration thresholds
THUMB_COHESION_ALL_FLAGS_MIN = 3.4
THUMB_COHESION_STRICT_MIN = 4.0
THUMB_MAX_COPY_RETRIES = 1

# Gate 2 Hook 7.8: strict 0s..35s video slice for first-30s promise checks
FIRST_30S_VIDEO_START_OFFSET = "0s"
FIRST_30S_VIDEO_END_OFFSET = "35s"

# Stage 1 `gemini-decision-2` 7 atomic checks
DECISION_TRIAGE_CHECKS: tuple[str, ...] = (
    "mobile_168px_legible",
    "visual_bible_cohesive",
    "concept_metaphor_clear",
    "title_thumb_non_redundant",
    "math_consistent_with_beat",
    "duration_badge_unobstructed",
    "no_clickbait_tropes",
)

ACCENT_TOKEN_TO_HEX: dict[str, str] = {
    "cyan": "#58C4DD",
    "emerald": "#83C167",
    "amber": "#FFFF00",
    "coral": "#FC6255",
    "teal": "#5CD0B3",
    "purple": "#9A72AC",
}

THUMB_LEFT_NEGATIVE_SPACE_CLAUSE = (
    "COMPOSITION LOCK: Keep the entire left 0% to 46% of the 16:9 frame strictly as clean, "
    "uncluttered deep dark obsidian atmospheric void (#06090F) with zero bright objects so "
    "large left-anchored typography reads effortlessly at mobile size. Anchor the main hero "
    "visual subject strictly inside the right half (x: 48% to 96%), leaving the bottom-right "
    "corner (x: 87% to 99%, y: 90% to 98%) calm and dark for the video duration badge."
)

THUMB_CONCEPT_METAPHOR_CLAUSE = (
    "CONCEPT-LEGIBLE METAPHOR LAW: Depict concrete, recognizable, domain-legible objects "
    "or architectural structures directly tied to the technical concept (such as split review "
    "booths, calibrated grids, optical measurement prisms, or geometric silhouettes). "
    "HARD BAN: NO generic abstract sci-fi crystals, floating featureless shards, random "
    "monoliths, clickbait arrows, shocked faces, or disconnected neon wallpaper."
)

CJK_FONT_INSTALL_ADVISORY = (
    "CJK glyph-tofu detected (missing_glyph_ratio > 0.0). Install OS CJK sans fonts before "
    "publishing localized CJK thumbnails (e.g. `sudo apt-get install fonts-noto-cjk` on Ubuntu/Debian)."
)

PUBLISH_PACK_THUMBS_START = "<!-- CTL_SPEC3_DYNAMIC_THUMBNAILS_START -->"
PUBLISH_PACK_THUMBS_END = "<!-- CTL_SPEC3_DYNAMIC_THUMBNAILS_END -->"

AccentToken = Literal["cyan", "emerald", "amber", "coral", "teal", "purple"]
ConceptId = Literal["A", "B", "C"]
HookArchetype = Literal["paradox_metric", "human_conflict", "mechanism_visual"]

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "actually",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "de",
        "del",
        "do",
        "does",
        "el",
        "en",
        "for",
        "from",
        "how",
        "in",
        "into",
        "is",
        "it",
        "its",
        "la",
        "las",
        "los",
        "not",
        "of",
        "on",
        "or",
        "para",
        "por",
        "really",
        "so",
        "than",
        "that",
        "the",
        "their",
        "this",
        "to",
        "un",
        "una",
        "vs",
        "we",
        "what",
        "when",
        "why",
        "with",
        "y",
        "you",
        "your",
    }
)

# Matches alphanumeric / decimal / percentage / Greek / CJK words (ignores standalone operators like `=`, `—`, `→`)
_DISPLAY_WORD_RE = re.compile(
    r"[+-−]?\d+(?:\.\d+)?%?"
    r"|[A-Za-zÀ-ÖØ-öø-ÿ\u0370-\u03FF]+(?:['’.-][A-Za-zÀ-ÖØ-öø-ÿ\u0370-\u03FF]+)*\.?"
    r"|[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]+",
    re.UNICODE,
)

_CONTENT_TOKEN_RE = re.compile(
    r"[+-−]?\d+(?:\.\d+)?%?"
    r"|[A-Za-zÀ-ÖØ-öø-ÿ\u0370-\u03FF]+(?:['’][A-Za-zÀ-ÖØ-öø-ÿ]+)?"
    r"|[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]+",
    re.UNICODE,
)

_CJK_CHAR_RE = re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ThumbnailError(RuntimeError):
    """Base error for Milestone 3A Dynamic Thumbnail Studio."""


class ThumbnailValidationError(ValueError):
    """Raised when a thumbnail concept, beat citation, or RGBA plate violates contract."""


# ---------------------------------------------------------------------------
# Helper Functions: Word Count, Overlap, Formatting & Atomic I/O
# ---------------------------------------------------------------------------


def count_display_words(*texts: str | None) -> int:
    """Count displayed content words across thumbnail lines, ignoring bare operator symbols."""
    total = 0
    for text in texts:
        if not text:
            continue
        total += len(_DISPLAY_WORD_RE.findall(str(text)))
    return total


def _extract_content_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _CONTENT_TOKEN_RE.findall(text):
        norm = raw.replace("−", "-").replace("’", "'").strip().lower()
        if not norm or norm in _STOP_WORDS:
            continue
        tokens.append(norm)
    return tokens


def compute_title_thumb_overlap(
    paired_title: str,
    headline_primary: str,
    headline_secondary: str | None = None,
) -> tuple[float, bool, list[str]]:
    """Measure lexical redundancy between thumbnail headlines and ``paired_title``.

    Returns ``(overlap_ratio, is_redundant, matched_tokens)`` where ``is_redundant`` is
    ``True`` whenever ``>= 50%`` of thumbnail content tokens echo ``paired_title``.
    """
    thumb_combined = " ".join(p for p in (headline_primary, headline_secondary or "") if p)
    thumb_tokens = _extract_content_tokens(thumb_combined)
    if not thumb_tokens:
        return 0.0, False, []
    title_token_set = set(_extract_content_tokens(paired_title))
    matched = [tok for tok in thumb_tokens if tok in title_token_set]
    ratio = round(len(matched) / float(len(thumb_tokens)), 4)
    is_redundant = ratio >= TITLE_THUMB_REDUNDANCY_THRESHOLD
    return ratio, is_redundant, sorted(set(matched))


def format_duration_badge(seconds: float) -> str:
    """Format duration in seconds into YouTube badge notation (``MM:SS`` or ``H:MM:SS``)."""
    total_sec = max(0, round(float(seconds)))
    hours, rem = divmod(total_sec, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _resolve_duration_label(
    workspace: Path,
    storyboard: schemas.DirectorStoryboard,
    explicit_label: str | None = None,
) -> str:
    if explicit_label and explicit_label.strip():
        return explicit_label.strip()
    report_path = workspace / "05_output" / "assembly_report.json"
    if report_path.is_file():
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
            if isinstance(data, Mapping) and isinstance(data.get("total_duration_s"), (int, float)):
                dur = float(data["total_duration_s"])
                if dur > 0:
                    return format_duration_badge(dur)
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    est_total = sum(float(s.estimated_duration_sec) for s in storyboard.scenes)
    if est_total > 0:
        return format_duration_badge(est_total)
    return format_duration_badge(float(storyboard.target_duration_sec))


def _save_bytes_atomic(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def _save_text_atomic(path: Path, text: str) -> Path:
    return _save_bytes_atomic(path, text.encode("utf-8"))


def _rel_path(path: Path, base: Path | None) -> str:
    if base is not None:
        try:
            return path.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            pass
    return path.as_posix()


def _resolve_accent_hex(token_name: str, tokens: Mapping[str, Any] | None = None) -> str:
    key = str(token_name).strip().lower()
    if key in ACCENT_TOKEN_TO_HEX:
        return ACCENT_TOKEN_TO_HEX[key]
    palette = (tokens or {}).get("palette") if isinstance(tokens, Mapping) else None
    if isinstance(palette, Mapping):
        for pkey, pval in palette.items():
            if str(pkey).lower() == key and isinstance(pval, str):
                return pval
    return ACCENT_TOKEN_TO_HEX["cyan"]


def _choose_headline_font_sizes(
    headline_primary: str,
    headline_secondary: str | None,
) -> tuple[int, int]:
    """Select generous upright font sizes strictly above hard floors (72px / 56px)."""
    p_len = len(headline_primary.strip())
    if _CJK_CHAR_RE.search(headline_primary):
        p_len = int(p_len * 1.6)
    if p_len <= 8:
        p_px = 104
    elif p_len <= 12:
        p_px = 92
    elif p_len <= 16:
        p_px = 82
    else:
        p_px = 74
    p_px = max(THUMB_MIN_PRIMARY_FONT_PX, p_px)

    s_px = 64
    if headline_secondary:
        s_len = len(headline_secondary.strip())
        if _CJK_CHAR_RE.search(headline_secondary):
            s_len = int(s_len * 1.6)
        if s_len <= 10:
            s_px = 70
        elif s_len <= 15:
            s_px = 62
        else:
            s_px = 56
    s_px = max(THUMB_MIN_SECONDARY_FONT_PX, s_px)
    return p_px, s_px


# ---------------------------------------------------------------------------
# Additive StrictModel Schemas (Milestone 3A)
# ---------------------------------------------------------------------------


class ThumbnailConceptSpec(schemas.StrictModel):
    """Single YouTube Dynamic Thumbnail concept specification bound to a storyboard beat."""

    concept_id: ConceptId
    slug: schemas.SlugStr
    hook_archetype: HookArchetype
    paired_title: str = Field(..., min_length=15, max_length=75)
    headline_primary: str = Field(..., min_length=2, max_length=22)
    headline_secondary: str | None = Field(None, max_length=24)
    accent_token: AccentToken = "cyan"
    secondary_accent_token: AccentToken = "coral"
    cited_beat_id: str = Field(..., pattern=r"^s[0-9]{2}_b[0-9]{2}$")
    experiment_ref: str | None = None
    nb3_prompt: str = Field(..., min_length=40)
    reuse_transparent_plate: str | None = None
    localized_copy: dict[str, dict[str, str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_thumbnail_copy_budget(self) -> ThumbnailConceptSpec:
        wc = count_display_words(self.headline_primary, self.headline_secondary)
        if wc == 0:
            raise ValueError("headline_primary must contain at least 1 display word.")
        if wc > THUMB_MAX_DISPLAY_WORDS:
            raise ValueError(
                f"Thumbnail concept {self.concept_id!r} exceeds max {THUMB_MAX_DISPLAY_WORDS} "
                f"displayed words (got {wc}: {self.headline_primary!r} / {self.headline_secondary!r})."
            )
        return self


class ThumbnailPlan(schemas.StrictModel):
    """Plan defining 1 to 3 genuinely distinct YouTube Dynamic Thumbnail variants."""

    schema_version: Literal["1.0"] = "1.0"
    book_id: schemas.SlugStr | None = None
    chapter_id: schemas.SlugStr | None = None
    lesson_title: str = ""
    duration_label: str | None = None
    candidates: list[ThumbnailConceptSpec] = Field(..., min_length=1, max_length=3)

    @model_validator(mode="after")
    def _validate_distinct_candidates(self) -> ThumbnailPlan:
        seen_ids: set[str] = set()
        seen_slugs: set[str] = set()
        for cand in self.candidates:
            if cand.concept_id in seen_ids:
                raise ValueError(f"Duplicate thumbnail concept_id: {cand.concept_id!r}")
            seen_ids.add(cand.concept_id)
            if cand.slug in seen_slugs:
                raise ValueError(f"Duplicate thumbnail slug: {cand.slug!r}")
            seen_slugs.add(cand.slug)
        return self


class GroundTruthClaim(schemas.StrictModel):
    """Beat-cited factual & numeric ground truth extracted before generation and QA."""

    cited_beat_id: str = Field(..., pattern=r"^s[0-9]{2}_b[0-9]{2}$")
    scene_id: str
    scene_title: str
    spoken_text: str
    caption_text: str
    display_latex: list[str] = Field(default_factory=list)
    experiment_ref: str | None = None
    experiment_artifact_sha256: schemas.Sha256Str | None = None
    experiment_metrics: dict[str, Any] = Field(default_factory=dict)
    experiment_summary_tables: list[dict[str, Any]] = Field(default_factory=list)


class ThumbnailCandidateReport(schemas.StrictModel):
    """Per-candidate generation, DOM QA, VLM Math-Consistency QA, and localization report."""

    concept_id: ConceptId
    slug: schemas.SlugStr
    hook_archetype: HookArchetype
    paired_title: str
    headline_primary: str
    headline_secondary: str | None = None
    cited_beat_id: str
    experiment_ref: str | None = None
    ground_truth_claim: GroundTruthClaim
    hero_source: Literal[
        "nb3_standard",
        "nb3_batch",
        "nb3_cached",
        "reused_rgba_plate",
        "dry_run_stub",
    ]
    hero_image_path: str | None = None
    hero_image_sha256: schemas.Sha256Str | None = None
    output_path: str | None = None
    output_sha256: schemas.Sha256Str | None = None
    output_format: Literal["PNG", "JPEG"] = "PNG"
    width_px: int = THUMB_WIDTH_PX
    height_px: int = THUMB_HEIGHT_PX
    file_size_bytes: int = Field(0, ge=0)
    display_word_count: int = Field(0, ge=0)
    lexical_overlap_ratio: float = Field(0.0, ge=0.0, le=1.0)
    title_thumb_redundant: bool = False
    dom_qa_passed: bool = True
    dom_qa_issues: list[str] = Field(default_factory=list)
    decision_triage: dict[str, Any] = Field(default_factory=dict)
    helium_audit: dict[str, Any] = Field(default_factory=dict)
    factual_math_check: Literal["PASS", "FAIL", "SKIPPED"] = "SKIPPED"
    visual_cohesion_score: float | None = Field(default=None, ge=0.0, le=5.0)
    passed: bool = True
    failure_reasons: list[str] = Field(default_factory=list)
    retry_count: int = Field(0, ge=0, le=THUMB_MAX_COPY_RETRIES)
    localized_outputs: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ThumbnailPackagingReport(schemas.StrictModel):
    """Top-level ``05_output/thumbnails/packaging_qa_report.json`` manifest."""

    schema_version: Literal["1.0"] = "1.0"
    workspace: str
    book_id: str | None = None
    chapter_id: str | None = None
    duration_label: str
    feed_mockup_path: str | None = None
    plan_path: str | None = None
    style_contact_sheet_path: str | None = None
    publish_pack_updated: bool = False
    passed: bool = True
    vlm_qa_skipped: bool = False
    batch_mode: bool = False
    dry_run: bool = False
    video_uri_checked: str | None = None
    recommended_upload_order: list[str] = Field(default_factory=list)
    candidates: list[ThumbnailCandidateReport] = Field(default_factory=list)
    advisories: list[str] = Field(default_factory=list)
    telemetry_summary: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


# ---------------------------------------------------------------------------
# Internal Helium Structured Audit Schemas (Stage 2 VLM Gate)
# ---------------------------------------------------------------------------


class HeliumCandidatePackagingAudit(BaseModel):
    """Per-candidate structured response returned by ``gemini-helium`` Stage 2 audit."""

    concept_id: ConceptId
    factual_math_check: Literal["PASS", "FAIL"]
    factual_math_rationale: str = ""
    visual_cohesion_score: float = Field(..., ge=0.0, le=5.0)
    mobile_168px_legible: bool = True
    visual_bible_cohesive: bool = True
    concept_metaphor_clear: bool = True
    title_thumb_non_redundant: bool = True
    duration_badge_unobstructed: bool = True
    no_clickbait_tropes: bool = True
    first_30s_promise_aligned: bool = True
    failure_category: Literal[
        "none",
        "typography_or_copy_only",
        "visual_or_art",
        "factual_math",
    ] = "none"
    suggested_headline_primary: str | None = None
    suggested_headline_secondary: str | None = None
    suggested_paired_title: str | None = None
    critique: str = ""


class HeliumPackagingBatchAudit(BaseModel):
    """Batch structured audit across all thumbnail candidates on ``youtube_feed_mockup.png``."""

    candidates: list[HeliumCandidatePackagingAudit] = Field(default_factory=list)
    recommended_upload_order: list[ConceptId] = Field(default_factory=list)
    overall_summary: str = ""


# ---------------------------------------------------------------------------
# 1. Mandatory Beat-Cited Ground Truth & RGBA Guard
# ---------------------------------------------------------------------------


def extract_ground_truth_claim(
    storyboard: schemas.DirectorStoryboard,
    cited_beat_id: str,
    *,
    workspace_dir: Path | None = None,
    experiment_ref: str | None = None,
) -> GroundTruthClaim:
    """Validate ``cited_beat_id`` against ``director_storyboard.json`` & extract ground truth.

    Also loads and SHA-256-verifies optional Spec 2 ``02_pedagogy/experiments/<exp_id>.json``
    numeric metrics and summary tables when referenced.
    """
    matched_scene: schemas.StoryboardScene | None = None
    matched_beat: schemas.StoryboardBeat | None = None
    available_ids: list[str] = []

    for scene in storyboard.scenes:
        for beat in scene.beats:
            available_ids.append(beat.beat_id)
            if beat.beat_id == cited_beat_id:
                matched_scene = scene
                matched_beat = beat
                break
        if matched_beat is not None:
            break

    if matched_beat is None or matched_scene is None:
        sample = ", ".join(available_ids[:10])
        raise ThumbnailValidationError(
            f"cited_beat_id {cited_beat_id!r} not found in director_storyboard.json "
            f"(available sample: [{sample}])."
        )

    spoken_clean = schemas.strip_anchor_tags(matched_beat.audio_track.spoken_text)
    caption_text = matched_beat.audio_track.caption_text
    display_latex = [eq.latex for eq in matched_beat.visual_track.display_latex]

    explicit_exp = (experiment_ref or "").strip() or None
    inherited_exp = (
        matched_beat.visual_track.experiment_ref or matched_scene.experiment_ref or ""
    ).strip() or None
    effective_exp_ref = explicit_exp or inherited_exp

    exp_sha: str | None = None
    exp_metrics: dict[str, Any] = {}
    exp_tables: list[dict[str, Any]] = []

    if effective_exp_ref and workspace_dir is not None:
        ws = Path(workspace_dir).resolve()
        raw_path = Path(effective_exp_ref)
        if raw_path.is_absolute():
            exp_path = raw_path
        elif "/" in effective_exp_ref.replace("\\", "/") or effective_exp_ref.endswith(".json"):
            exp_path = ws / raw_path
            if not exp_path.is_file() and not effective_exp_ref.startswith("02_pedagogy/"):
                alt = ws / "02_pedagogy" / raw_path
                if alt.is_file():
                    exp_path = alt
        else:
            exp_path = run_experiments.resolve_experiment_artifact_path(ws, effective_exp_ref)

        if exp_path.is_file():
            artifact = run_experiments.load_and_verify_experiment(exp_path)
            exp_sha = artifact.artifact_sha256
            exp_metrics = dict(artifact.metrics)
            exp_tables = [dict(tbl) for tbl in artifact.summary_tables]
        elif explicit_exp is not None:
            raise FileNotFoundError(
                f"Explicit experiment_ref {explicit_exp!r} not found at {exp_path}."
            )

    return GroundTruthClaim(
        cited_beat_id=matched_beat.beat_id,
        scene_id=matched_scene.scene_id,
        scene_title=matched_scene.title,
        spoken_text=spoken_clean,
        caption_text=caption_text,
        display_latex=display_latex,
        experiment_ref=effective_exp_ref,
        experiment_artifact_sha256=exp_sha,
        experiment_metrics=exp_metrics,
        experiment_summary_tables=exp_tables,
    )


def resolve_reusable_plate_path(
    raw_ref: str,
    *,
    workspace_dir: Path,
    book_dir: Path | None = None,
) -> Path:
    """Resolve ``reuse_transparent_plate`` relative to workspace or book directory."""
    raw = Path(raw_ref)
    if raw.is_absolute():
        if raw.is_file():
            return raw.resolve()
        raise FileNotFoundError(f"reuse_transparent_plate not found: {raw}")
    candidates = [workspace_dir / raw]
    if book_dir is not None:
        candidates.append(book_dir / raw)
    candidates.append(workspace_dir.parent / raw)
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(
        f"reuse_transparent_plate {raw_ref!r} not found under {workspace_dir} or {book_dir}."
    )


def validate_reusable_rgba_plate(plate_path: Path) -> tuple[int, int]:
    """Enforce Zero Opaque 4:3 Seam Law: reject unless ``mode == 'RGBA'`` & 4 corners alpha == 0.

    Raises ``ValueError`` (``ThumbnailValidationError``) on any opaque image or non-zero corner alpha.
    """
    path = Path(plate_path)
    if not path.is_file():
        raise FileNotFoundError(f"Reusable plate does not exist: {path}")

    with Image.open(path) as im:
        im.load()
        if im.mode != "RGBA":
            raise ThumbnailValidationError(
                f"reuse_transparent_plate {path.name!r} rejected: expected mode='RGBA', "
                f"got mode={im.mode!r}. Opaque plates are strictly banned on 16:9 thumbnails."
            )
        w, h = im.size
        if w < 64 or h < 64:
            raise ThumbnailValidationError(
                f"reuse_transparent_plate {path.name!r} is too small ({w}x{h}; require >= 64x64)."
            )
        corners = {
            "top_left": int(im.getpixel((0, 0))[3]),
            "top_right": int(im.getpixel((w - 1, 0))[3]),
            "bottom_left": int(im.getpixel((0, h - 1))[3]),
            "bottom_right": int(im.getpixel((w - 1, h - 1))[3]),
        }
        non_transparent = {k: v for k, v in corners.items() if v != 0}
        if non_transparent:
            raise ThumbnailValidationError(
                f"reuse_transparent_plate {path.name!r} rejected: all 4 corners must have "
                f"alpha == 0 (got non-zero corners: {non_transparent}). Opaque 4:3 video plates "
                "must never be pasted onto 16:9 thumbnails."
            )
        alpha_arr = np.asarray(im.getchannel("A"))
        if int((alpha_arr >= 16).sum()) == 0:
            raise ThumbnailValidationError(
                f"reuse_transparent_plate {path.name!r} rejected: completely empty transparent image."
            )
        return int(w), int(h)


# ---------------------------------------------------------------------------
# 2. NB3 Prompt Builder, Reference Pack, Caching & Generation
# ---------------------------------------------------------------------------


def collect_thumbnail_reference_images(
    concept: ThumbnailConceptSpec,
    *,
    visual_bible: schemas.BookVisualBible | None,
    book_dir: Path | None,
    book_memory: schemas.BookMemory | None,
    workspace_dir: Path,
) -> list[tuple[str, str, bytes, str]]:
    """Collect Visual Bible + optional Spec 2 World Bible prop/silhouette refs (``<= 14``).

    Returns ``[(ref_id, role, png_bytes, sha256)]``.
    """
    refs: list[tuple[str, str, bytes, str]] = []
    seen_paths: set[Path] = set()

    def _add_ref(ref_id: str, role: str, candidate: Path) -> None:
        if len(refs) >= genmedia_assets.MAX_NB3_REFERENCE_IMAGES:
            return
        if not candidate.is_file():
            return
        resolved = candidate.resolve()
        if resolved in seen_paths:
            return
        seen_paths.add(resolved)
        raw = resolved.read_bytes()
        refs.append((ref_id, role, raw, schemas.file_sha256(resolved)))

    if visual_bible is not None:
        for pid in genmedia_assets.DEFAULT_BIBLE_REFERENCE_ORDER:
            entry = visual_bible.reference_plates.get(pid)
            if entry is None:
                continue
            cand = Path(entry.path)
            if not cand.is_absolute() and book_dir is not None:
                cand = book_dir / cand
            _add_ref(pid, entry.role, cand)

        # Optional Spec 2 BookVisualBible.world_kit.silhouette_sheet_path
        wants_silhouettes = concept.hook_archetype == "human_conflict" or any(
            kw in concept.nb3_prompt.lower()
            for kw in ("silhouette", "human", "reviewer", "engineer", "team", "annotator")
        )
        if wants_silhouettes and visual_bible.world_kit is not None:
            sheet_rel = visual_bible.world_kit.silhouette_sheet_path
            if sheet_rel:
                sheet_path = Path(sheet_rel)
                if not sheet_path.is_absolute() and book_dir is not None:
                    sheet_path = book_dir / sheet_path
                _add_ref(
                    "world_kit_silhouette_sheet",
                    "Book Story World 6-pose architectural silhouette sheet",
                    sheet_path,
                )

    # Optional Spec 2 BookMemory.world_bible props & silhouette poses
    if book_memory is not None and book_memory.world_bible is not None:
        wb = book_memory.world_bible
        prompt_lower = f"{concept.slug} {concept.nb3_prompt}".lower()
        prop_items = list(wb.recurring_case_props.items())
        # Prioritize props mentioned by id/role in the concept prompt
        prop_items.sort(
            key=lambda kv: (
                0
                if (kv[0].lower() in prompt_lower or kv[1].domain_role.lower() in prompt_lower)
                else 1,
                kv[0],
            )
        )
        for prop_id, prop_rec in prop_items[:2]:
            p_cand = Path(prop_rec.canonical_plate)
            if not p_cand.is_absolute():
                if book_dir is not None and (book_dir / p_cand).is_file():
                    p_cand = book_dir / p_cand
                elif (workspace_dir / p_cand).is_file():
                    p_cand = workspace_dir / p_cand
            _add_ref(
                f"world_prop_{prop_id}",
                f"Recurring Story World prop '{prop_id}' ({prop_rec.domain_role})",
                p_cand,
            )

        wants_poses = concept.hook_archetype == "human_conflict" or any(
            kw in prompt_lower
            for kw in ("silhouette", "human", "reviewer", "engineer", "team", "annotator")
        )
        if wants_poses and wb.silhouette_pose_dir:
            pose_dir = Path(wb.silhouette_pose_dir)
            if not pose_dir.is_absolute() and book_dir is not None:
                pose_dir = book_dir / pose_dir
            if pose_dir.is_dir():
                for pose_png in sorted(pose_dir.glob("*.png"))[:3]:
                    _add_ref(
                        f"world_pose_{pose_png.stem}",
                        f"Book Story World silhouette pose ({pose_png.stem})",
                        pose_png,
                    )

    return refs[: genmedia_assets.MAX_NB3_REFERENCE_IMAGES]


def build_thumbnail_nb3_prompt(
    concept: ThumbnailConceptSpec,
    *,
    visual_bible: schemas.BookVisualBible | None,
    ref_roles: Sequence[tuple[str, str]] = (),
    tokens: Mapping[str, Any] | None = None,
) -> str:
    """Build the locked zero-text 16:9 right-weighted NB3 thumbnail hero prompt."""
    style_lock = (
        visual_bible.style_lock if visual_bible is not None else schemas.VisualBibleStyleLock()
    )
    primary_hex = _resolve_accent_hex(concept.accent_token, tokens)
    secondary_hex = _resolve_accent_hex(concept.secondary_accent_token, tokens)

    sections: list[str] = [style_lock.immutable_prefix]
    if ref_roles:
        ref_str = "; ".join(
            f"REF {idx}: {rid} ({role})" for idx, (rid, role) in enumerate(ref_roles, start=1)
        )
        sections.append(f"ATTACHED MASTER STYLE REFERENCES: {ref_str}.")

    if concept.hook_archetype == "human_conflict" or any(
        kw in concept.nb3_prompt.lower()
        for kw in ("silhouette", "human", "team", "reviewer", "engineer", "annotator")
    ):
        sections.append(f"HUMAN FORM RULE: {style_lock.human_rule}")

    sections.append(f"HERO SUBJECT ({concept.hook_archetype}): {concept.nb3_prompt.strip()}")
    sections.append(THUMB_LEFT_NEGATIVE_SPACE_CLAUSE)
    sections.append(THUMB_CONCEPT_METAPHOR_CLAUSE)
    sections.append(
        f"ALLOWED ACCENTS: restrict luminous highlights strictly to {primary_hex} and "
        f"{secondary_hex} over matte dark obsidian (#06090F to #161B22)."
    )
    neg = [genmedia_assets.STRICT_ZERO_TEXT_CLAUSE, *style_lock.negative_constraints]
    sections.append("NEGATIVE CONSTRAINTS: " + "; ".join(neg) + ".")
    return "\n".join(sections)


def _resize_hero_bicubic_1280x720(raw_png_bytes: bytes) -> bytes:
    """Decode generated NB3 image and resize via ``BICUBIC`` to exact ``1280x720`` RGB PNG."""
    with Image.open(io.BytesIO(raw_png_bytes)) as im:
        rgb = im.convert("RGB")
        if rgb.size != (THUMB_WIDTH_PX, THUMB_HEIGHT_PX):
            rgb = rgb.resize((THUMB_WIDTH_PX, THUMB_HEIGHT_PX), Image.Resampling.BICUBIC)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


def _generate_dry_run_hero_png(
    concept: ThumbnailConceptSpec,
    out_path: Path,
    *,
    tokens: Mapping[str, Any] | None = None,
) -> Path:
    """Synthesize a clean ``1280x720`` obsidian right-weighted hero placeholder at ``$0.00``."""
    img = Image.new("RGB", (THUMB_WIDTH_PX, THUMB_HEIGHT_PX), (6, 9, 15))
    draw = ImageDraw.Draw(img)

    def _hex_rgb(hx: str) -> tuple[int, int, int]:
        s = hx.lstrip("#")
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))

    acc1 = _hex_rgb(_resolve_accent_hex(concept.accent_token, tokens))
    acc2 = _hex_rgb(_resolve_accent_hex(concept.secondary_accent_token, tokens))

    # Keep x: 0..46% pure #06090F void; draw geometric concept motif inside x: 48..95%
    if concept.hook_archetype == "paradox_metric":
        # Stylized 10x10 skewed chance grid on right half
        gx0, gy0, cell = 670, 110, 48
        for row in range(10):
            for col in range(10):
                x0 = gx0 + col * cell
                y0 = gy0 + row * cell
                is_rare = row >= 8 and col >= 8
                fill = acc2 if is_rare else (20, 30, 44)
                outline = acc1 if (row == 0 or col == 0 or is_rare) else (42, 54, 70)
                draw.rectangle(
                    [x0 + 2, y0 + 2, x0 + cell - 3, y0 + cell - 3],
                    fill=fill,
                    outline=outline,
                    width=2,
                )
    elif concept.hook_archetype == "human_conflict":
        # 3 minimalist geometric silhouette pillars + split architectural duplex block
        draw.rectangle([790, 210, 1160, 520], fill=(16, 22, 32), outline=(48, 54, 61), width=3)
        draw.line([975, 210, 975, 520], fill=acc2, width=4)
        for idx, cx in enumerate((720, 975, 1170)):
            rim = acc1 if idx != 1 else acc2
            draw.ellipse([cx - 26, 130, cx + 26, 182], fill=(22, 27, 34), outline=rim, width=3)
            draw.polygon(
                [(cx - 46, 300), (cx + 46, 300), (cx + 30, 195), (cx - 30, 195)],
                fill=(22, 27, 34),
                outline=rim,
            )
    else:
        # Mechanism visual: central prism splitting two optical channels
        draw.polygon(
            [(940, 120), (1140, 540), (740, 540)], fill=(18, 25, 36), outline=acc1, width=4
        )
        draw.polygon(
            [(940, 200), (1060, 470), (820, 470)], fill=(26, 34, 48), outline=acc2, width=3
        )
        draw.line([650, 360, 845, 360], fill=acc1, width=5)
        draw.line([1035, 320, 1210, 240], fill=acc2, width=5)
        draw.line([1035, 400, 1210, 470], fill=acc1, width=5)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return _save_bytes_atomic(out_path, buf.getvalue())


def _compute_hero_cache_hash(
    *,
    prompt: str,
    ref_sha256s: Sequence[str],
    visual_bible_sha256: str,
    model_id: str = genmedia_assets.GENMEDIA_MODEL,
) -> str:
    return schemas.canonical_sha256(
        {
            "schema": "thumbnail_nb3_hero_v1",
            "model_id": model_id,
            "aspect_ratio": "16:9",
            "image_size": "1K",
            "thinking_level": "medium",
            "prompt": prompt,
            "ref_sha256s": list(ref_sha256s),
            "visual_bible_sha256": visual_bible_sha256,
        }
    )


def prepare_hero_images(
    plan: ThumbnailPlan,
    *,
    workspace_dir: Path,
    thumbs_dir: Path,
    visual_bible: schemas.BookVisualBible | None,
    book_dir: Path | None,
    book_memory: schemas.BookMemory | None,
    tokens: Mapping[str, Any],
    batch: bool = False,
    dry_run: bool = False,
    force: bool = False,
    client: Any | None = None,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> dict[str, dict[str, Any]]:
    """Resolve, validate, cache, or generate hero images for every thumbnail candidate.

    Returns ``{concept_id: {path, sha256, source, is_transparent_rgba, prompt}}``.
    """
    cache_dir = thumbs_dir / ".hero_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    bible_sha = visual_bible.visual_bible_sha256 if visual_bible is not None else ""

    results: dict[str, dict[str, Any]] = {}
    pending_nb3: list[tuple[ThumbnailConceptSpec, str, list[bytes], Path]] = []

    for concept in plan.candidates:
        if concept.reuse_transparent_plate:
            resolved_plate = resolve_reusable_plate_path(
                concept.reuse_transparent_plate,
                workspace_dir=workspace_dir,
                book_dir=book_dir,
            )
            validate_reusable_rgba_plate(resolved_plate)
            results[concept.concept_id] = {
                "path": resolved_plate,
                "sha256": schemas.file_sha256(resolved_plate),
                "source": "reused_rgba_plate",
                "is_transparent_rgba": True,
                "prompt": concept.nb3_prompt,
            }
            continue

        refs = collect_thumbnail_reference_images(
            concept,
            visual_bible=visual_bible,
            book_dir=book_dir,
            book_memory=book_memory,
            workspace_dir=workspace_dir,
        )
        ref_roles = [(rid, role) for rid, role, _, _ in refs]
        ref_bytes = [raw for _, _, raw, _ in refs]
        ref_shas = [sha for _, _, _, sha in refs]
        full_prompt = build_thumbnail_nb3_prompt(
            concept,
            visual_bible=visual_bible,
            ref_roles=ref_roles,
            tokens=tokens,
        )
        cache_hash = _compute_hero_cache_hash(
            prompt=full_prompt,
            ref_sha256s=ref_shas,
            visual_bible_sha256=bible_sha,
        )
        cached_png = cache_dir / f"{concept.slug}_{schemas.short_hash(cache_hash)}.png"

        if cached_png.is_file() and not force:
            results[concept.concept_id] = {
                "path": cached_png,
                "sha256": schemas.file_sha256(cached_png),
                "source": "nb3_cached",
                "is_transparent_rgba": False,
                "prompt": full_prompt,
            }
            continue

        if dry_run:
            stub_png = cache_dir / f"{concept.slug}_dryrun_{schemas.short_hash(cache_hash)}.png"
            _generate_dry_run_hero_png(concept, stub_png, tokens=tokens)
            results[concept.concept_id] = {
                "path": stub_png,
                "sha256": schemas.file_sha256(stub_png),
                "source": "dry_run_stub",
                "is_transparent_rgba": False,
                "prompt": full_prompt,
            }
            continue

        pending_nb3.append((concept, full_prompt, ref_bytes, cached_png))

    if not pending_nb3:
        return results

    active_client = client if client is not None else genmedia_assets.make_genmedia_client()

    if batch:
        batch_requests: list[dict[str, Any]] = []
        by_key: dict[str, tuple[ThumbnailConceptSpec, str, Path]] = {}
        for concept, full_prompt, ref_bytes, target_png in pending_nb3:
            req_key = f"thumb_{concept.concept_id}_{concept.slug}"
            gc_req = genmedia_assets.build_nb3_generate_content_request(
                prompt=full_prompt,
                ref_images_bytes=ref_bytes,
                transparent_rgba=False,
                aspect_ratio="16:9",
                image_size="1K",
                thinking_level="medium",
            )
            batch_requests.append({"key": req_key, "request": gc_req})
            by_key[req_key] = (concept, full_prompt, target_png)

        job = genmedia_assets.submit_nb3_batch_job(
            batch_requests,
            client=active_client,
            display_name=f"ctl-thumbs-{plan.chapter_id or 'chapter'}",
            sleep_fn=sleep_fn,
        )
        collected = genmedia_assets.poll_and_collect_nb3_batch_job(
            job,
            client=active_client,
            fallback_image_size="1K",
            sleep_fn=sleep_fn,
        )
        for req_key, (concept, full_prompt, target_png) in by_key.items():
            if req_key not in collected:
                raise ThumbnailError(
                    f"NB3 Batch job returned no image payload for candidate {concept.concept_id!r}."
                )
            payloads, tel = collected[req_key]
            if usage_ledger is not None:
                usage_ledger.record(tel)
            resized_bytes = _resize_hero_bicubic_1280x720(payloads[0])
            _save_bytes_atomic(target_png, resized_bytes)
            results[concept.concept_id] = {
                "path": target_png,
                "sha256": schemas.file_sha256(target_png),
                "source": "nb3_batch",
                "is_transparent_rgba": False,
                "prompt": full_prompt,
            }
    else:
        for concept, full_prompt, ref_bytes, target_png in pending_nb3:
            req_kwargs = genmedia_assets.build_nb3_request_kwargs(
                prompt=full_prompt,
                ref_images_bytes=ref_bytes,
                layers=1,
                transparent_rgba=False,
                aspect_ratio="16:9",
                image_size="1K",
                thinking_level="medium",
                batch=False,
                store=True,
            )
            t0 = time.monotonic()
            interaction = gemini_qa.call_with_transport_retry(
                lambda kw=req_kwargs: active_client.interactions.create(**kw),
                sleep_fn=sleep_fn,
            )
            wall_s = time.monotonic() - t0
            payloads = genmedia_assets.extract_all_image_payloads(interaction, client=active_client)
            tel = gemini_qa.extract_usage_telemetry(
                interaction,
                model_id=genmedia_assets.GENMEDIA_MODEL,
                endpoint="interactions",
                is_batch=False,
                fallback_image_count=len(payloads),
                fallback_image_size="1K",
                fallback_thinking_level="medium",
                wall_s=wall_s,
            )
            if usage_ledger is not None:
                usage_ledger.record(tel)
            resized_bytes = _resize_hero_bicubic_1280x720(payloads[0])
            _save_bytes_atomic(target_png, resized_bytes)
            results[concept.concept_id] = {
                "path": target_png,
                "sha256": schemas.file_sha256(target_png),
                "source": "nb3_standard",
                "is_transparent_rgba": False,
                "prompt": full_prompt,
            }

    return results


# ---------------------------------------------------------------------------
# 3. Deterministic Playwright Compositor, DOM QA & CJK Glyph-Tofu Check
# ---------------------------------------------------------------------------


def _build_thumbnail_jinja_env() -> Environment:
    tpl_dir = render_assets.resolve_templates_dir() / "thumbnails"
    return Environment(
        loader=FileSystemLoader(str(tpl_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )


def _boxes_intersect(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def inspect_thumbnail_dom_and_glyphs(
    page: Any,
    *,
    check_glyph_tofu: bool = False,
) -> dict[str, Any]:
    """Audit rendered thumbnail DOM for typography rules, safe bounds, and optional CJK tofu."""
    dom_metrics = page.evaluate(
        """() => {
            const root = document.querySelector('#thumb-root');
            const textNodes = [];
            const walker = document.createTreeWalker(
                root || document.body,
                NodeFilter.SHOW_ELEMENT,
                null
            );
            let node;
            while ((node = walker.nextNode())) {
                const directText = Array.from(node.childNodes)
                    .filter((n) => n.nodeType === Node.TEXT_NODE)
                    .map((n) => (n.textContent || '').trim())
                    .join(' ')
                    .trim();
                if (!directText) continue;
                const cs = window.getComputedStyle(node);
                if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) {
                    continue;
                }
                const r = node.getBoundingClientRect();
                textNodes.push({
                    role: node.getAttribute('data-thumb-text') || node.className || node.tagName,
                    text: directText,
                    fontFamily: cs.fontFamily || '',
                    fontStyle: cs.fontStyle || 'normal',
                    fontWeight: cs.fontWeight || '',
                    fontSizePx: parseFloat(cs.fontSize) || 0,
                    left: r.left,
                    top: r.top,
                    right: r.right,
                    bottom: r.bottom,
                    width: r.width,
                    height: r.height,
                });
            }
            const heroImg = document.querySelector('.thumb-hero-full, .thumb-hero-rgba-img');
            return {
                viewportW: window.innerWidth,
                viewportH: window.innerHeight,
                textElements: textNodes,
                heroLoaded: heroImg ? (heroImg.complete && heroImg.naturalWidth > 0) : true,
            };
        }"""
    )

    issues: list[str] = []
    text_elements: list[dict[str, Any]] = list(dom_metrics.get("textElements") or [])

    if not dom_metrics.get("heroLoaded", True):
        issues.append("hero_image_failed_to_load")

    if len(text_elements) == 0:
        issues.append("missing_headline_text")
    elif len(text_elements) > THUMB_MAX_TEXT_ELEMENTS:
        issues.append(
            f"too_many_text_elements ({len(text_elements)} > max {THUMB_MAX_TEXT_ELEMENTS})"
        )

    safe_x0, safe_y0, safe_x1, safe_y1 = THUMB_TEXT_SAFE_BOX
    tol = 1.5
    all_texts: list[str] = []

    for item in text_elements:
        role = str(item.get("role", "text"))
        txt = str(item.get("text", ""))
        all_texts.append(txt)
        ff = str(item.get("fontFamily", "")).lower()
        fs_style = str(item.get("fontStyle", "normal")).lower()
        fsize = float(item.get("fontSizePx", 0.0))

        if "cmu" in ff or "computer modern" in ff:
            issues.append(f"banned_cmu_serif_font on {role}: {item.get('fontFamily')}")
        if fs_style != "normal":
            issues.append(f"banned_italic_font_style on {role}: {fs_style}")
        if fsize < THUMB_MIN_ANY_TEXT_FONT_PX:
            issues.append(f"banned_sub_36px_text on {role}: {fsize:.1f}px")
        if role == "primary" and fsize < THUMB_MIN_PRIMARY_FONT_PX - 0.5:
            issues.append(
                f"primary_font_below_72px ({fsize:.1f}px < {THUMB_MIN_PRIMARY_FONT_PX}px)"
            )
        if role == "secondary" and fsize < THUMB_MIN_SECONDARY_FONT_PX - 0.5:
            issues.append(
                f"secondary_font_below_56px ({fsize:.1f}px < {THUMB_MIN_SECONDARY_FONT_PX}px)"
            )

        left = float(item["left"])
        top = float(item["top"])
        right = float(item["right"])
        bottom = float(item["bottom"])
        if (
            left < safe_x0 - tol
            or top < safe_y0 - tol
            or right > safe_x1 + tol
            or bottom > safe_y1 + tol
        ):
            issues.append(
                f"text_outside_safe_box on {role}: "
                f"[{left:.1f},{top:.1f},{right:.1f},{bottom:.1f}] vs "
                f"[{safe_x0},{safe_y0},{safe_x1},{safe_y1}]"
            )
        if _boxes_intersect((left, top, right, bottom), YOUTUBE_DURATION_BADGE_BOX):
            issues.append(f"text_overlaps_youtube_duration_badge on {role}")

    total_words = count_display_words(*all_texts)
    if total_words > THUMB_MAX_DISPLAY_WORDS:
        issues.append(f"too_many_display_words ({total_words} > {THUMB_MAX_DISPLAY_WORDS})")

    tofu_report: dict[str, Any] = {
        "checked": False,
        "checked_chars": 0,
        "missing_chars": [],
        "missing_glyph_ratio": 0.0,
    }
    if check_glyph_tofu and all_texts:
        tofu_report = run_playwright_glyph_tofu_check(page, "".join(all_texts))

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "text_elements": text_elements,
        "display_word_count": total_words,
        "glyph_tofu": tofu_report,
    }


def run_playwright_glyph_tofu_check(
    page: Any,
    text: str,
    *,
    font_family_override: str | None = None,
) -> dict[str, Any]:
    """Verify rendered glyphs on an HTML5 canvas against ``.notdef`` tofu boxes.

    Compares each visible non-whitespace character's rasterized bitmap against both a blank
    canvas and permanently-unassigned Unicode sentinel codepoints (``U+0378``, ``U+0530``).
    Returns ``{checked, checked_chars, missing_chars, missing_glyph_ratio}``.
    """
    result = page.evaluate(
        """({ text, fontOverride }) => {
            const primary = document.querySelector('[data-thumb-text="primary"]') || document.body;
            const cs = window.getComputedStyle(primary);
            const fontFamily = fontOverride || cs.fontFamily || 'Inter, sans-serif';
            const canvas = document.createElement('canvas');
            canvas.width = 64;
            canvas.height = 64;
            const ctx = canvas.getContext('2d', { willReadFrequently: true });

            const renderSig = (ch) => {
                ctx.clearRect(0, 0, 64, 64);
                ctx.fillStyle = '#FFFFFF';
                ctx.font = '700 40px ' + fontFamily;
                ctx.textBaseline = 'middle';
                ctx.textAlign = 'center';
                ctx.fillText(ch, 32, 34);
                const data = ctx.getImageData(0, 0, 64, 64).data;
                let ink = 0;
                let hash = 2166136261;
                for (let i = 3; i < data.length; i += 4) {
                    const a = data[i];
                    if (a > 8) ink++;
                    hash ^= a;
                    hash = Math.imul(hash, 16777619);
                }
                return { ink, hash: (hash >>> 0).toString(16) };
            };

            // Permanently unassigned Unicode codepoints always render as .notdef tofu
            const notdefSigs = new Set([
                renderSig('\\u0378').hash,
                renderSig('\\u0530').hash,
                renderSig('\\u0379').hash,
            ]);

            const chars = Array.from(text).filter((ch) => !/\\s/.test(ch));
            const missing = [];
            for (const ch of chars) {
                const sig = renderSig(ch);
                if (sig.ink === 0 || notdefSigs.has(sig.hash)) {
                    missing.push(ch);
                }
            }
            const checkedCount = chars.length;
            const ratio = checkedCount > 0 ? missing.length / checkedCount : 0.0;
            return {
                checked: true,
                fontFamily: fontFamily,
                checked_chars: checkedCount,
                missing_chars: missing,
                missing_glyph_ratio: Math.round(ratio * 10000) / 10000,
            };
        }""",
        {"text": text, "fontOverride": font_family_override},
    )
    return dict(result)


def enforce_youtube_size_cap(
    png_path: Path,
    *,
    max_bytes: int = THUMB_MAX_FILE_BYTES,
) -> tuple[Path, Literal["PNG", "JPEG"], int]:
    """Guarantee exact ``1280x720`` dimensions and ``< 2 MB`` YouTube upload ceiling.

    Optimizes PNG first; falls back to quality-95 JPEG only when PNG exceeds ``max_bytes``.
    """
    path = Path(png_path)
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        if rgb.size != (THUMB_WIDTH_PX, THUMB_HEIGHT_PX):
            rgb = rgb.resize((THUMB_WIDTH_PX, THUMB_HEIGHT_PX), Image.Resampling.BICUBIC)
        png_buf = io.BytesIO()
        rgb.save(png_buf, format="PNG", optimize=True)
        png_bytes = png_buf.getvalue()

        if len(png_bytes) <= max_bytes:
            _save_bytes_atomic(path, png_bytes)
            return path, "PNG", len(png_bytes)

        # Fallback to JPEG quality 95 only if dense PNG exceeds 2,097,152 bytes
        jpg_path = path.with_suffix(".jpg")
        jpg_buf = io.BytesIO()
        rgb.save(
            jpg_buf,
            format="JPEG",
            quality=THUMB_JPEG_FALLBACK_QUALITY,
        )
        jpg_bytes = jpg_buf.getvalue()
        _save_bytes_atomic(jpg_path, jpg_bytes)
        if jpg_path != path:
            path.unlink(missing_ok=True)
        return jpg_path, "JPEG", len(jpg_bytes)


def render_single_thumbnail(
    concept: ThumbnailConceptSpec,
    *,
    hero_path: Path,
    hero_is_transparent_rgba: bool,
    out_png: Path,
    renderer: render_assets.PlaywrightCardRenderer,
    tokens: Mapping[str, Any],
    headline_primary: str | None = None,
    headline_secondary: str | None = None,
    locale: str = "en",
    check_glyph_tofu: bool = False,
) -> dict[str, Any]:
    """Render one ``1280x720`` thumbnail via ``PlaywrightCardRenderer.render_static_viewport``."""
    eff_primary = headline_primary if headline_primary is not None else concept.headline_primary
    eff_secondary = (
        headline_secondary if headline_secondary is not None else concept.headline_secondary
    )
    primary_px, secondary_px = _choose_headline_font_sizes(eff_primary, eff_secondary)

    env = _build_thumbnail_jinja_env()
    tpl = env.get_template("thumb_dynamic_16x9.html")
    hero_resolved = Path(hero_path).resolve()
    hero_url = f"https://ctl.local/hero/{hero_resolved.name}"

    html = tpl.render(
        concept_id=concept.concept_id,
        locale=locale,
        headline_primary=eff_primary,
        headline_secondary=eff_secondary,
        accent_hex=_resolve_accent_hex(concept.accent_token, tokens),
        secondary_accent_hex=_resolve_accent_hex(concept.secondary_accent_token, tokens),
        primary_font_px=primary_px,
        secondary_font_px=secondary_px,
        hero_image_url=hero_url,
        hero_is_transparent_rgba=hero_is_transparent_rgba,
    )

    dom_holder: dict[str, Any] = {}
    blocked_urls: list[str] = []

    def _inspect(page: Any) -> None:
        dom_holder.update(inspect_thumbnail_dom_and_glyphs(page, check_glyph_tofu=check_glyph_tofu))

    renderer.render_static_viewport(
        html,
        width_px=THUMB_WIDTH_PX,
        height_px=THUMB_HEIGHT_PX,
        out_png=out_png,
        extra_roots={"hero": hero_resolved.parent},
        tokens=tokens,
        inspect_fn=_inspect,
        blocked_urls_out=blocked_urls,
    )

    final_path, fmt, size_bytes = enforce_youtube_size_cap(out_png)
    if blocked_urls:
        dom_holder.setdefault("issues", []).append(
            f"external_network_requests_attempted: {blocked_urls}"
        )
        dom_holder["passed"] = False

    return {
        "output_path": final_path,
        "output_format": fmt,
        "file_size_bytes": size_bytes,
        "output_sha256": schemas.file_sha256(final_path),
        "dom_qa": dom_holder,
        "blocked_urls": blocked_urls,
    }


def render_youtube_feed_mockup(
    candidates_meta: Sequence[Mapping[str, Any]],
    *,
    out_png: Path,
    thumbs_dir: Path,
    lesson_title: str,
    duration_label: str,
    renderer: render_assets.PlaywrightCardRenderer,
    tokens: Mapping[str, Any],
    style_contact_sheet_path: Path | None = None,
) -> dict[str, Any]:
    """Render dark-mode YouTube Home (``380x214``) + Mobile (``168x94``) feed sheet PNG."""
    has_bible = style_contact_sheet_path is not None and style_contact_sheet_path.is_file()
    sheet_w = 1360
    sheet_h = 1080 if has_bible else 720

    extra_roots: dict[str, Path] = {"thumbnails": thumbs_dir.resolve()}
    style_url: str | None = None
    if has_bible and style_contact_sheet_path is not None:
        sheet_resolved = style_contact_sheet_path.resolve()
        extra_roots["book"] = sheet_resolved.parent
        style_url = f"https://ctl.local/book/{sheet_resolved.name}"

    tpl_candidates: list[dict[str, Any]] = []
    for item in candidates_meta:
        thumb_path = Path(item["output_path"]).resolve()
        rel_thumb = thumb_path.relative_to(thumbs_dir.resolve()).as_posix()
        tpl_candidates.append(
            {
                "concept_id": item["concept_id"],
                "paired_title": item["paired_title"],
                "hook_archetype": item["hook_archetype"],
                "cited_beat_id": item["cited_beat_id"],
                "headline_primary": item["headline_primary"],
                "headline_secondary": item.get("headline_secondary"),
                "thumb_url": f"https://ctl.local/thumbnails/{rel_thumb}",
            }
        )

    env = _build_thumbnail_jinja_env()
    tpl = env.get_template("youtube_feed_sheet.html")
    html = tpl.render(
        sheet_width_px=sheet_w,
        sheet_height_px=sheet_h,
        lesson_title=lesson_title,
        duration_label=duration_label,
        candidates=tpl_candidates,
        style_contact_sheet_url=style_url,
    )

    frame_metrics: dict[str, Any] = {}

    def _inspect_sheet(page: Any) -> None:
        frame_metrics.update(
            page.evaluate(
                """() => {
                    const desktop = {};
                    for (const el of document.querySelectorAll('[data-desktop-frame]')) {
                        const r = el.getBoundingClientRect();
                        desktop[el.getAttribute('data-desktop-frame')] = {
                            w: Math.round(r.width),
                            h: Math.round(r.height),
                        };
                    }
                    const mobile = {};
                    for (const el of document.querySelectorAll('[data-mobile-frame]')) {
                        const r = el.getBoundingClientRect();
                        mobile[el.getAttribute('data-mobile-frame')] = {
                            w: Math.round(r.width),
                            h: Math.round(r.height),
                        };
                    }
                    return { desktop, mobile };
                }"""
            )
        )

    renderer.render_static_viewport(
        html,
        width_px=sheet_w,
        height_px=sheet_h,
        out_png=out_png,
        extra_roots=extra_roots,
        tokens=tokens,
        inspect_fn=_inspect_sheet,
    )
    return {
        "feed_mockup_path": out_png,
        "width_px": sheet_w,
        "height_px": sheet_h,
        "frame_metrics": frame_metrics,
    }


# ---------------------------------------------------------------------------
# 4. Two-Stage Math-Consistency + Packaging VLM Gate (`gemini_qa.py`)
# ---------------------------------------------------------------------------


def build_packaging_decision_questions(
    candidates: Sequence[ThumbnailConceptSpec],
) -> dict[str, dict[str, Any]]:
    """Construct the 7 atomic ``gemini-decision-2`` checks per candidate."""
    questions: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        cid = cand.concept_id
        copy_str = f"{cand.headline_primary}" + (
            f" / {cand.headline_secondary}" if cand.headline_secondary else ""
        )
        questions[f"{cid}_mobile_168px_legible"] = {
            "type": "noul",
            "instructions": (
                f"For Variant {cid} ({copy_str!r}) in the 168x94 mobile squint row, is every "
                "word/number sharply legible without squinting or cursive ambiguity?"
            ),
            "criteria": {
                "true_description": "Crisp upright bold text clearly legible at 168x94px.",
                "false_description": "Too small, low contrast, crowded, or ambiguous at 168x94px.",
            },
        }
        questions[f"{cid}_visual_bible_cohesive"] = {
            "type": "noul",
            "instructions": (
                f"Does Variant {cid} match the dark-obsidian (#06090F) architectural craft and "
                "restrained accent palette of the Book Visual Bible?"
            ),
            "criteria": {
                "true_description": "Cohesive matte dark-obsidian aesthetic with restrained accents.",
                "false_description": "Off-palette, bright/garish, or visually mismatched.",
            },
        }
        questions[f"{cid}_concept_metaphor_clear"] = {
            "type": "noul",
            "instructions": (
                f"Does Variant {cid}'s right-side artwork show a concrete, concept-legible visual "
                "metaphor (NOT a generic abstract sci-fi shard/crystal)?"
            ),
            "criteria": {
                "true_description": "Domain-legible visual metaphor tied cleanly to the lesson.",
                "false_description": "Abstract generic sci-fi crystal, clutter, or unrelated art.",
            },
        }
        questions[f"{cid}_title_thumb_non_redundant"] = {
            "type": "noul",
            "instructions": (
                f"Does Variant {cid}'s thumbnail copy ({copy_str!r}) complement its paired title "
                f"({cand.paired_title!r}) instead of merely repeating the title verbatim?"
            ),
            "criteria": {
                "true_description": "Complementary visual/metric hook adding new tension to title.",
                "false_description": "Redundantly echoes the paired title words.",
            },
        }
        questions[f"{cid}_math_consistent_with_beat"] = {
            "type": "noul",
            "instructions": (
                f"Are all numbers, signs, and claims in Variant {cid}'s thumbnail ({copy_str!r}) "
                f"and paired title ({cand.paired_title!r}) 100% mathematically consistent with the "
                f"cited beat {cand.cited_beat_id} ground truth?"
            ),
            "criteria": {
                "true_description": "Exact numerical and conceptual consistency with ground truth.",
                "false_description": (
                    "Mathematical contradiction, wrong sign/value, or false claim (e.g. positive "
                    "kappa paired with 'worse than a coin flip')."
                ),
            },
        }
        questions[f"{cid}_duration_badge_unobstructed"] = {
            "type": "noul",
            "instructions": (
                f"Is Variant {cid}'s bottom-right YouTube duration badge completely clear of "
                "thumbnail text and focal details?"
            ),
            "criteria": {
                "true_description": "Duration badge sits over quiet dark space with zero overlap.",
                "false_description": "Duration badge covers text or essential hero visual details.",
            },
        }
        questions[f"{cid}_no_clickbait_tropes"] = {
            "type": "noul",
            "instructions": (
                f"Is Variant {cid} completely free of cheap clickbait tropes (red arrows, shocked "
                "faces, misleading hype, or micro-pills)?"
            ),
            "criteria": {
                "true_description": "Editorial museum-grade technical presentation; zero clickbait.",
                "false_description": "Contains arrows, shocked faces, clickbait hype, or clutter.",
            },
        }
    return questions


def _make_inline_png_part(png_bytes: bytes) -> Any:
    try:
        from google.genai import types

        return types.Part.from_bytes(data=png_bytes, mime_type="image/png")
    except Exception:  # noqa: BLE001
        return {
            "inline_data": {
                "mime_type": "image/png",
                "data": base64.b64encode(png_bytes).decode("ascii"),
            }
        }


def _make_video_uri_part(video_uri: str) -> Any:
    try:
        from google.genai import types

        return types.Part.from_uri(file_uri=video_uri, mime_type="video/mp4")
    except Exception:  # noqa: BLE001
        return {
            "file_data": {
                "file_uri": video_uri,
                "mime_type": "video/mp4",
            }
        }


def _extract_candidate_decision_scores(
    raw_answers: Mapping[str, Mapping[str, Any]],
    concept_id: str,
) -> dict[str, dict[str, Any]]:
    """Read either ``<cid>_<check>`` or unprefixed ``<check>`` answers cleanly."""
    out: dict[str, dict[str, Any]] = {}
    for check in DECISION_TRIAGE_CHECKS:
        prefixed = f"{concept_id}_{check}"
        if prefixed in raw_answers:
            out[check] = dict(raw_answers[prefixed])
        elif check in raw_answers:
            out[check] = dict(raw_answers[check])
    return out


def evaluate_helium_candidate_verdict(
    audit: HeliumCandidatePackagingAudit,
    *,
    video_uri_checked: bool = False,
) -> tuple[bool, list[str]]:
    """Apply locked Milestone 3A + Gate 1/2 VLM grading rules to one Helium candidate audit.

    Locked rules:
      - ``factual_math_check == "FAIL"`` ALWAYS hard-fails regardless of visual score.
      - When all binary flags pass, accept ``visual_cohesion_score >= 3.4`` (Gate 1/2 calibration).
      - Any failing binary flag fails the candidate cleanly.
    """
    reasons: list[str] = []
    if audit.factual_math_check == "FAIL":
        detail = f": {audit.factual_math_rationale}" if audit.factual_math_rationale else ""
        reasons.append(f"factual_math_check=FAIL{detail}")

    binary_flags: dict[str, bool] = {
        "mobile_168px_legible": audit.mobile_168px_legible,
        "visual_bible_cohesive": audit.visual_bible_cohesive,
        "concept_metaphor_clear": audit.concept_metaphor_clear,
        "title_thumb_non_redundant": audit.title_thumb_non_redundant,
        "duration_badge_unobstructed": audit.duration_badge_unobstructed,
        "no_clickbait_tropes": audit.no_clickbait_tropes,
    }
    if video_uri_checked:
        binary_flags["first_30s_promise_aligned"] = audit.first_30s_promise_aligned

    failed_flags = [k for k, ok in binary_flags.items() if not ok]
    for flag in failed_flags:
        reasons.append(f"vlm_flag_failed:{flag}")

    all_binary_ok = len(failed_flags) == 0
    cohesion_min = THUMB_COHESION_ALL_FLAGS_MIN if all_binary_ok else THUMB_COHESION_STRICT_MIN
    if float(audit.visual_cohesion_score) < cohesion_min:
        reasons.append(
            f"visual_cohesion_score_low ({audit.visual_cohesion_score:.2f} < {cohesion_min:.1f})"
        )

    return len(reasons) == 0, reasons


def _is_copy_only_repairable(
    audit: HeliumCandidatePackagingAudit,
    *,
    retry_count: int,
) -> bool:
    """Return True if candidate failed ONLY typography/copy/math-text and has a valid copy fix."""
    if retry_count >= THUMB_MAX_COPY_RETRIES:
        return False
    visual_ok = (
        audit.visual_bible_cohesive
        and audit.concept_metaphor_clear
        and float(audit.visual_cohesion_score) >= THUMB_COHESION_ALL_FLAGS_MIN
    )
    if not visual_ok:
        return False
    has_suggestion = any(
        bool(s and s.strip())
        for s in (
            audit.suggested_headline_primary,
            audit.suggested_headline_secondary,
            audit.suggested_paired_title,
        )
    )
    if not has_suggestion:
        return False
    return audit.failure_category in ("typography_or_copy_only", "factual_math") or (
        not audit.title_thumb_non_redundant or not audit.mobile_168px_legible
    )


def run_packaging_vlm_qa(
    plan: ThumbnailPlan,
    *,
    ground_truth_by_id: Mapping[str, GroundTruthClaim],
    overlap_by_id: Mapping[str, tuple[float, bool, list[str]]],
    feed_mockup_path: Path,
    style_contact_sheet_path: Path | None,
    client: Any,
    usage_ledger: gemini_qa.UsageLedger | None = None,
    video_uri: str | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> tuple[dict[str, dict[str, Any]], HeliumPackagingBatchAudit]:
    """Execute Stage 1 (``gemini-decision-2``) + Stage 2 (``gemini-helium``) VLM Packaging QA."""
    feed_bytes = feed_mockup_path.read_bytes()
    sheet_bytes = (
        style_contact_sheet_path.read_bytes()
        if (style_contact_sheet_path is not None and style_contact_sheet_path.is_file())
        else None
    )

    claims_payload: list[dict[str, Any]] = []
    for cand in plan.candidates:
        gt = ground_truth_by_id[cand.concept_id]
        ov_ratio, ov_flag, ov_tokens = overlap_by_id.get(cand.concept_id, (0.0, False, []))
        claims_payload.append(
            {
                "concept_id": cand.concept_id,
                "slug": cand.slug,
                "hook_archetype": cand.hook_archetype,
                "paired_title": cand.paired_title,
                "headline_primary": cand.headline_primary,
                "headline_secondary": cand.headline_secondary,
                "lexical_overlap_ratio": ov_ratio,
                "title_thumb_redundant_flag": ov_flag,
                "matched_overlap_tokens": ov_tokens,
                "ground_truth_claim": gt.model_dump(mode="json"),
            }
        )
    claims_json = json.dumps(claims_payload, ensure_ascii=False, indent=2)

    # --- Stage 1: gemini-decision-2 (7 checks per candidate, 0 output tokens) ---
    shared_input: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": "YouTube Dark-Mode Feed Sheet (380x214 desktop + 168x94 mobile):\n",
        },
        {
            "type": "image",
            "mime_type": "image/png",
            "data": base64.b64encode(feed_bytes).decode("ascii"),
        },
    ]
    if sheet_bytes is not None:
        shared_input.append({"type": "text", "text": "\nBook Visual Bible Style Contact Sheet:\n"})
        shared_input.append(
            {
                "type": "image",
                "mime_type": "image/png",
                "data": base64.b64encode(sheet_bytes).decode("ascii"),
            }
        )
    shared_input.append(
        {
            "type": "text",
            "text": f"\nCandidates and verified beat-cited ground_truth_claim JSON:\n{claims_json}",
        }
    )

    decision_questions = build_packaging_decision_questions(plan.candidates)
    raw_decision_answers, decision_tel = gemini_qa.run_decision_triage(
        client,
        shared_input,
        decision_questions,
        sleep_fn=sleep_fn,
    )
    if usage_ledger is not None:
        usage_ledger.record(decision_tel)

    decision_by_id = {
        cand.concept_id: _extract_candidate_decision_scores(raw_decision_answers, cand.concept_id)
        for cand in plan.candidates
    }

    # --- Stage 2: gemini-helium (thinking_level="low") structured Math + Packaging Audit ---
    video_instruction = (
        "Also verify first_30s_promise_aligned against the attached 0s..35s opening video slice: "
        "does the opening 30 seconds directly pay off each thumbnail's visual/conceptual promise?"
        if video_uri
        else "Set first_30s_promise_aligned=true (no video slice provided)."
    )
    helium_prompt = (
        "You are a strict technical educator and YouTube packaging editor auditing Dynamic "
        "Thumbnail candidates against beat-cited mathematical ground truth and the Book Visual Bible.\n"
        "CRITICAL MATH CONSISTENCY RULE:\n"
        "- Compare EVERY number, sign, and verbal claim in each candidate's paired_title, "
        "headline_primary, and headline_secondary against its ground_truth_claim JSON "
        "(spoken_text, caption_text, display_latex, experiment_metrics).\n"
        "- If a candidate claims 'Worse Than a Coin Flip' (or implies kappa < 0) while showing "
        "kappa > 0 (e.g., kappa = 0.48), OR contradicts any cited beat metric/sign, you MUST set "
        "factual_math_check = 'FAIL' and explain the exact contradiction in factual_math_rationale!\n"
        "- Visual cohesion rubric (1.0..5.0): >= 3.4 with all 6 binary flags true is acceptable "
        "Visual Bible unity; 4.5-5.0 is museum-grade craft; < 3.4 indicates palette or craft drift.\n"
        "- If a candidate fails ONLY on text copy, title redundancy, or math text while its artwork "
        "passes visual cohesion, set failure_category = 'typography_or_copy_only' (or 'factual_math') "
        "and populate concise suggested_headline_primary (<= 22 chars), suggested_headline_secondary "
        "(<= 24 chars, total <= 5 display words), and/or suggested_paired_title (15..75 chars).\n"
        f"- {video_instruction}\n"
        f"\nCandidate ground_truth_claim JSON:\n{claims_json}\n"
        f"\nStage 1 gemini-decision-2 triage summary:\n"
        f"{json.dumps(decision_by_id, ensure_ascii=False)}"
    )

    helium_contents: list[Any] = [
        helium_prompt,
        "YouTube Feed Contact Sheet (380x214 desktop + 168x94 mobile):",
        _make_inline_png_part(feed_bytes),
    ]
    if sheet_bytes is not None:
        helium_contents.append("Book Visual Bible Style Contact Sheet:")
        helium_contents.append(_make_inline_png_part(sheet_bytes))

    helium_kwargs: dict[str, Any] = {
        "model_id": gemini_qa.GEMINI_CRITIC_MODEL,
        "thinking_level": "low",
        "temperature": 0.0,
        "sleep_fn": sleep_fn,
    }
    if video_uri:
        helium_contents.append("Opening 0s..35s Lecture Video Slice (Hook Promise Check):")
        helium_contents.append(_make_video_uri_part(video_uri))
        # Gate 2 Hook 7.8: strictly slice to 0s..35s rather than sending the full 23-min video!
        helium_kwargs["start_offset"] = FIRST_30S_VIDEO_START_OFFSET
        helium_kwargs["end_offset"] = FIRST_30S_VIDEO_END_OFFSET

    helium_audit, helium_tel = gemini_qa.run_helium_structured_audit(
        client,
        helium_contents,
        HeliumPackagingBatchAudit,
        **helium_kwargs,
    )
    if usage_ledger is not None:
        usage_ledger.record(helium_tel)

    return decision_by_id, helium_audit


# ---------------------------------------------------------------------------
# 5. Updating `05_output/youtube_publish_pack.md`
# ---------------------------------------------------------------------------


def update_youtube_publish_pack_thumbnails(
    publish_pack_path: Path,
    report: ThumbnailPackagingReport,
) -> bool:
    """Cleanly & idempotently update Title Candidates / Dynamic Thumbnails in publish pack."""
    if not publish_pack_path.is_file():
        return False

    original = publish_pack_path.read_text(encoding="utf-8")

    # Build ordered candidates list using recommended_upload_order when present
    cand_by_id = {c.concept_id: c for c in report.candidates}
    ordered_ids: list[str] = [cid for cid in report.recommended_upload_order if cid in cand_by_id]
    for c in report.candidates:
        if c.concept_id not in ordered_ids:
            ordered_ids.append(c.concept_id)
    ordered = [cand_by_id[cid] for cid in ordered_ids]

    table_lines: list[str] = [
        PUBLISH_PACK_THUMBS_START,
        "### Dynamic Thumbnails (YouTube Studio A/B Test & Compare)",
        "",
        f"- **Studio Upload Order:** {' -> '.join(ordered_ids)}",
    ]
    if report.feed_mockup_path:
        table_lines.append(f"- **Dark-Mode Feed Contact Sheet:** `{report.feed_mockup_path}`")
    table_lines.extend(
        [
            "",
            "| Variant | Archetype | Paired Title | On-Thumb Copy | Beat | Math QA | File |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for c in ordered:
        copy_txt = c.headline_primary + (
            f" / {c.headline_secondary}" if c.headline_secondary else ""
        )
        file_cell = f"`{c.output_path}`" if c.output_path else "N/A"
        table_lines.append(
            f"| **{c.concept_id}** | `{c.hook_archetype}` | {c.paired_title} | "
            f"`{copy_txt}` | `{c.cited_beat_id}` | `{c.factual_math_check}` | {file_cell} |"
        )

    loc_langs = sorted({lang for c in ordered for lang in c.localized_outputs})
    if loc_langs:
        table_lines.append("")
        table_lines.append(
            f"- **Localized Variants ($0.00 NB3 reuse):** {', '.join(f'`{lg}`' for lg in loc_langs)}"
        )
    table_lines.append(PUBLISH_PACK_THUMBS_END)
    dynamic_block = "\n".join(table_lines)

    # 1. If markers already exist, replace cleanly in place (100% idempotent)
    marker_re = re.compile(
        re.escape(PUBLISH_PACK_THUMBS_START) + r".*?" + re.escape(PUBLISH_PACK_THUMBS_END),
        re.DOTALL,
    )
    if marker_re.search(original):
        updated = marker_re.sub(dynamic_block, original, count=1)
        _save_text_atomic(publish_pack_path, updated)
        return True

    # 2. Otherwise update the "## 1. Title Candidates" section right before "## 2."
    sec1_re = re.compile(
        r"(^## 1\. Title Candidates[^\n]*\n)(.*?)(?=^## 2\.)",
        re.MULTILINE | re.DOTALL,
    )
    match = sec1_re.search(original)
    if match:
        numbered_titles = "\n".join(
            f"{idx}. {c.paired_title} *(Variant {c.concept_id})*"
            for idx, c in enumerate(ordered, start=1)
        )
        new_sec1 = f"{match.group(1)}\n{numbered_titles}\n\n{dynamic_block}\n\n"
        updated = original[: match.start()] + new_sec1 + original[match.end() :]
    else:
        sep = "\n\n" if not original.endswith("\n\n") else ""
        updated = f"{original}{sep}{dynamic_block}\n"

    _save_text_atomic(publish_pack_path, updated)
    return True


# ---------------------------------------------------------------------------
# 6. Auto-Drafting a Default Plan When `--plan` Is Omitted
# ---------------------------------------------------------------------------


def _slugify_short(text: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    if len(slug) < 2:
        return fallback
    return slug[:48]


def draft_default_thumbnail_plan(
    storyboard: schemas.DirectorStoryboard,
    *,
    duration_label: str | None = None,
) -> ThumbnailPlan:
    """Deterministically draft a valid 3-candidate ``ThumbnailPlan`` from ``director_storyboard.json``."""
    all_beats: list[tuple[schemas.StoryboardScene, schemas.StoryboardBeat]] = [
        (scene, beat) for scene in storyboard.scenes for beat in scene.beats
    ]
    if not all_beats:
        raise ThumbnailValidationError("director_storyboard.json contains zero beats.")

    b_paradox = all_beats[min(len(all_beats) // 2, len(all_beats) - 1)]
    b_human = all_beats[0]
    b_mech = all_beats[-1]

    core_title = re.sub(r"\s+", " ", storyboard.title).strip() or "Core Mechanism"

    def _fit_title(prefix: str, suffix: str = "") -> str:
        raw = f"{prefix} {core_title}{suffix}".strip()
        if len(raw) > 75:
            raw = raw[:72].rstrip(" ,;:-") + "..."
        if len(raw) < 15:
            raw = f"{raw} Explained Visually"[:75]
        return raw

    candidates = [
        ThumbnailConceptSpec(
            concept_id="A",
            slug=_slugify_short(f"paradox_{storyboard.lesson_id}", "paradox_metric"),
            hook_archetype="paradox_metric",
            paired_title=_fit_title("Why Intuition Fails in"),
            headline_primary="THE HIDDEN",
            headline_secondary="PARADOX",
            accent_token="cyan",
            secondary_accent_token="coral",
            cited_beat_id=b_paradox[1].beat_id,
            experiment_ref=b_paradox[1].visual_track.experiment_ref or b_paradox[0].experiment_ref,
            nb3_prompt=(
                f"Right-weighted isometric dark-obsidian calibration grid visualizing the core "
                f"statistical tension behind {core_title}, with matte slate tiles and luminous "
                f"cyan and coral threshold borders floating in deep void."
            ),
        ),
        ThumbnailConceptSpec(
            concept_id="B",
            slug=_slugify_short(f"conflict_{storyboard.lesson_id}", "human_conflict"),
            hook_archetype="human_conflict",
            paired_title=_fit_title("How Teams Actually Judge"),
            headline_primary="2 AGREE",
            headline_secondary="1 DISAGREES",
            accent_token="emerald",
            secondary_accent_token="coral",
            cited_beat_id=b_human[1].beat_id,
            experiment_ref=b_human[1].visual_track.experiment_ref or b_human[0].experiment_ref,
            nb3_prompt=(
                f"Right-weighted minimalist architectural scene with three geometric dark-slate "
                f"human silhouettes with emerald and coral rim lighting inspecting a split "
                f"obsidian blueprint structure representing {core_title}."
            ),
        ),
        ThumbnailConceptSpec(
            concept_id="C",
            slug=_slugify_short(f"mechanism_{storyboard.lesson_id}", "mechanism_visual"),
            hook_archetype="mechanism_visual",
            paired_title=_fit_title("Inside the Geometry of"),
            headline_primary="THE CORE",
            headline_secondary="MECHANISM",
            accent_token="teal",
            secondary_accent_token="amber",
            cited_beat_id=b_mech[1].beat_id,
            experiment_ref=b_mech[1].visual_track.experiment_ref or b_mech[0].experiment_ref,
            nb3_prompt=(
                f"Right-weighted architectural dark-glass optical prism and brushed dark-slate "
                f"measurement ring decomposing signals for {core_title} with restrained teal "
                f"and amber internal beam paths."
            ),
        ),
    ]
    return ThumbnailPlan(
        book_id=storyboard.book_id,
        chapter_id=storyboard.chapter_id,
        lesson_title=core_title,
        duration_label=duration_label,
        candidates=candidates,
    )


# ---------------------------------------------------------------------------
# 7. Main Pipeline Orchestrator (`generate_thumbnails`)
# ---------------------------------------------------------------------------


def _apply_copy_suggestion_to_concept(
    concept: ThumbnailConceptSpec,
    audit: HeliumCandidatePackagingAudit,
) -> ThumbnailConceptSpec | None:
    """Validate and apply a bounded Helium copy-only fix, returning a new spec or None."""
    new_primary = (
        audit.suggested_headline_primary.strip()
        if audit.suggested_headline_primary and audit.suggested_headline_primary.strip()
        else concept.headline_primary
    )
    new_secondary = (
        audit.suggested_headline_secondary.strip()
        if audit.suggested_headline_secondary is not None
        and audit.suggested_headline_secondary.strip()
        else concept.headline_secondary
    )
    new_title = (
        audit.suggested_paired_title.strip()
        if audit.suggested_paired_title and audit.suggested_paired_title.strip()
        else concept.paired_title
    )
    if (
        new_primary == concept.headline_primary
        and new_secondary == concept.headline_secondary
        and new_title == concept.paired_title
    ):
        return None
    try:
        return ThumbnailConceptSpec.model_validate(
            {
                **concept.model_dump(mode="python"),
                "headline_primary": new_primary,
                "headline_secondary": new_secondary,
                "paired_title": new_title,
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Ignoring invalid Helium suggested copy for variant %s: %s",
            concept.concept_id,
            exc,
        )
        return None


def generate_thumbnails(
    workspace: str | Path,
    *,
    plan_path: str | Path | None = None,
    plan: ThumbnailPlan | Mapping[str, Any] | None = None,
    batch: bool = False,
    locales: Sequence[str] = (),
    video_uri: str | None = None,
    skip_vlm_qa: bool = False,
    dry_run: bool = False,
    force: bool = False,
    client: Any | None = None,
    renderer: render_assets.PlaywrightCardRenderer | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
) -> ThumbnailPackagingReport:
    """Compile Visual-Bible Dynamic Thumbnails, feed mockup, Math VLM QA, and ``$0`` locales."""
    ws = Path(workspace).resolve()
    sb_path = ws / "02_pedagogy" / "director_storyboard.json"
    if not sb_path.is_file():
        raise FileNotFoundError(f"director_storyboard.json not found at {sb_path}")
    storyboard = schemas.DirectorStoryboard.model_validate_json(sb_path.read_text(encoding="utf-8"))

    thumbs_dir = ws / "05_output" / "thumbnails"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    resolved_plan_path = (
        Path(plan_path).resolve() if plan_path is not None else (thumbs_dir / "thumbnail_plan.json")
    )

    if plan is not None:
        active_plan = (
            plan if isinstance(plan, ThumbnailPlan) else ThumbnailPlan.model_validate(plan)
        )
    elif resolved_plan_path.is_file():
        active_plan = ThumbnailPlan.model_validate_json(
            resolved_plan_path.read_text(encoding="utf-8")
        )
    else:
        active_plan = draft_default_thumbnail_plan(storyboard)

    duration_label = _resolve_duration_label(ws, storyboard, active_plan.duration_label)
    lesson_title = active_plan.lesson_title.strip() or storyboard.title
    active_plan = active_plan.model_copy(
        update={
            "book_id": active_plan.book_id or storyboard.book_id,
            "chapter_id": active_plan.chapter_id or storyboard.chapter_id,
            "lesson_title": lesson_title,
            "duration_label": duration_label,
        }
    )

    # 1. Mandatory beat-cited ground truth extraction BEFORE any generation or rendering
    ground_truth_by_id: dict[str, GroundTruthClaim] = {}
    for cand in active_plan.candidates:
        ground_truth_by_id[cand.concept_id] = extract_ground_truth_claim(
            storyboard,
            cand.cited_beat_id,
            workspace_dir=ws,
            experiment_ref=cand.experiment_ref,
        )

    # Resolve Book Visual Bible + optional Spec 2 BookMemory
    visual_bible, book_dir = visual_bible_mod.resolve_book_visual_bible(ws)
    book_memory = genmedia_assets._load_book_memory_optional(book_dir, workspace_dir=ws)
    style_contact_sheet_path: Path | None = None
    if visual_bible is not None and book_dir is not None:
        cand_sheet = book_dir / visual_bible.style_contact_sheet_path
        if cand_sheet.is_file():
            style_contact_sheet_path = cand_sheet.resolve()

    tokens = ctl_tokens.load_ctl_tokens(render_assets.resolve_tokens_path())
    usage_ledger = gemini_qa.UsageLedger()
    advisories: list[str] = []

    # 2. Resolve / validate RGBA reuse or generate/cache 16:9 1K NB3 hero plates
    hero_info_by_id = prepare_hero_images(
        active_plan,
        workspace_dir=ws,
        thumbs_dir=thumbs_dir,
        visual_bible=visual_bible,
        book_dir=book_dir,
        book_memory=book_memory,
        tokens=tokens,
        batch=batch,
        dry_run=dry_run,
        force=force,
        client=client,
        usage_ledger=usage_ledger,
        sleep_fn=sleep_fn,
    )

    # 3. Render base 1280x720 PNGs + dark-mode YouTube feed contact sheet via Playwright
    owned_renderer: render_assets.PlaywrightCardRenderer | None = None
    active_renderer = renderer
    if active_renderer is None:
        owned_renderer = render_assets.PlaywrightCardRenderer()
        active_renderer = owned_renderer

    try:
        render_by_id: dict[str, dict[str, Any]] = {}
        overlap_by_id: dict[str, tuple[float, bool, list[str]]] = {}
        retry_counts: dict[str, int] = {c.concept_id: 0 for c in active_plan.candidates}

        def _render_all_and_sheet(cur_plan: ThumbnailPlan) -> Path:
            render_by_id.clear()
            overlap_by_id.clear()
            sheet_items: list[dict[str, Any]] = []
            for cand in cur_plan.candidates:
                hero = hero_info_by_id[cand.concept_id]
                ov = compute_title_thumb_overlap(
                    cand.paired_title,
                    cand.headline_primary,
                    cand.headline_secondary,
                )
                overlap_by_id[cand.concept_id] = ov
                out_png = thumbs_dir / f"thumb_{cand.concept_id}_{cand.slug}.png"
                rendered = render_single_thumbnail(
                    cand,
                    hero_path=hero["path"],
                    hero_is_transparent_rgba=bool(hero["is_transparent_rgba"]),
                    out_png=out_png,
                    renderer=active_renderer,
                    tokens=tokens,
                    locale="en",
                    check_glyph_tofu=bool(
                        _CJK_CHAR_RE.search(
                            f"{cand.headline_primary} {cand.headline_secondary or ''}"
                        )
                    ),
                )
                render_by_id[cand.concept_id] = rendered
                sheet_items.append(
                    {
                        "concept_id": cand.concept_id,
                        "paired_title": cand.paired_title,
                        "hook_archetype": cand.hook_archetype,
                        "cited_beat_id": cand.cited_beat_id,
                        "headline_primary": cand.headline_primary,
                        "headline_secondary": cand.headline_secondary,
                        "output_path": rendered["output_path"],
                    }
                )
            feed_png = thumbs_dir / "youtube_feed_mockup.png"
            render_youtube_feed_mockup(
                sheet_items,
                out_png=feed_png,
                thumbs_dir=thumbs_dir,
                lesson_title=lesson_title,
                duration_label=duration_label,
                renderer=active_renderer,
                tokens=tokens,
                style_contact_sheet_path=style_contact_sheet_path,
            )
            return feed_png

        feed_mockup_path = _render_all_and_sheet(active_plan)

        # 4. Two-Stage Math-Consistency + Packaging VLM Gate (with bounded max-1 free copy retry)
        decision_by_id: dict[str, dict[str, Any]] = {}
        helium_by_id: dict[str, HeliumCandidatePackagingAudit] = {}
        recommended_order: list[str] = [c.concept_id for c in active_plan.candidates]
        effective_skip_vlm = bool(skip_vlm_qa or dry_run)

        if not effective_skip_vlm:
            qa_client = client if client is not None else gemini_qa.make_v1beta_client()
            decision_by_id, helium_batch = run_packaging_vlm_qa(
                active_plan,
                ground_truth_by_id=ground_truth_by_id,
                overlap_by_id=overlap_by_id,
                feed_mockup_path=feed_mockup_path,
                style_contact_sheet_path=style_contact_sheet_path,
                client=qa_client,
                usage_ledger=usage_ledger,
                video_uri=video_uri,
                sleep_fn=sleep_fn,
            )
            helium_by_id = {a.concept_id: a for a in helium_batch.candidates}
            if helium_batch.recommended_upload_order:
                recommended_order = list(helium_batch.recommended_upload_order)

            # Bounded max-1 free Playwright copy-only retry ($0 NB3 spend!)
            repaired_candidates: list[ThumbnailConceptSpec] = []
            did_retry = False
            for cand in active_plan.candidates:
                audit = helium_by_id.get(cand.concept_id)
                if audit is not None:
                    vlm_ok, _ = evaluate_helium_candidate_verdict(
                        audit, video_uri_checked=bool(video_uri)
                    )
                    if not vlm_ok and _is_copy_only_repairable(
                        audit, retry_count=retry_counts[cand.concept_id]
                    ):
                        updated_cand = _apply_copy_suggestion_to_concept(cand, audit)
                        if updated_cand is not None:
                            repaired_candidates.append(updated_cand)
                            retry_counts[cand.concept_id] += 1
                            did_retry = True
                            continue
                repaired_candidates.append(cand)

            if did_retry:
                active_plan = active_plan.model_copy(update={"candidates": repaired_candidates})
                feed_mockup_path = _render_all_and_sheet(active_plan)
                decision_by_id, helium_batch = run_packaging_vlm_qa(
                    active_plan,
                    ground_truth_by_id=ground_truth_by_id,
                    overlap_by_id=overlap_by_id,
                    feed_mockup_path=feed_mockup_path,
                    style_contact_sheet_path=style_contact_sheet_path,
                    client=qa_client,
                    usage_ledger=usage_ledger,
                    video_uri=video_uri,
                    sleep_fn=sleep_fn,
                )
                helium_by_id = {a.concept_id: a for a in helium_batch.candidates}
                if helium_batch.recommended_upload_order:
                    recommended_order = list(helium_batch.recommended_upload_order)

        # 5. $0.00 Localized Compositing (`--locales es-419,ja-JP`) + CJK Glyph-Tofu Check
        normalized_locales: list[str] = []
        for raw_loc in locales:
            cleaned = str(raw_loc).strip()
            if cleaned and cleaned not in normalized_locales:
                normalized_locales.append(cleaned)

        localized_by_id: dict[str, dict[str, dict[str, Any]]] = {
            c.concept_id: {} for c in active_plan.candidates
        }
        tofu_advisory_logged = False

        for lang in normalized_locales:
            lang_dir = thumbs_dir / "localized" / lang
            lang_dir.mkdir(parents=True, exist_ok=True)
            for cand in active_plan.candidates:
                hero = hero_info_by_id[cand.concept_id]
                loc_entry = cand.localized_copy.get(lang) or {}
                loc_primary = (
                    loc_entry.get("primary")
                    or loc_entry.get("headline_primary")
                    or cand.headline_primary
                )
                loc_secondary = (
                    loc_entry.get("secondary")
                    if "secondary" in loc_entry
                    else loc_entry.get("headline_secondary", cand.headline_secondary)
                )
                loc_title = (
                    loc_entry.get("title") or loc_entry.get("paired_title") or cand.paired_title
                )
                if not loc_entry:
                    advisories.append(
                        f"Variant {cand.concept_id} has no localized_copy[{lang!r}]; reused base headlines."
                    )

                out_loc_png = lang_dir / f"thumb_{cand.concept_id}_{cand.slug}_{lang}.png"
                loc_res = render_single_thumbnail(
                    cand,
                    hero_path=hero["path"],
                    hero_is_transparent_rgba=bool(hero["is_transparent_rgba"]),
                    out_png=out_loc_png,
                    renderer=active_renderer,
                    tokens=tokens,
                    headline_primary=loc_primary,
                    headline_secondary=loc_secondary,
                    locale=lang,
                    check_glyph_tofu=True,
                )
                tofu = loc_res["dom_qa"].get("glyph_tofu") or {}
                missing_ratio = float(tofu.get("missing_glyph_ratio", 0.0))
                if missing_ratio > 0.0 and not tofu_advisory_logged:
                    advisories.append(CJK_FONT_INSTALL_ADVISORY)
                    logger.warning(CJK_FONT_INSTALL_ADVISORY)
                    tofu_advisory_logged = True

                localized_by_id[cand.concept_id][lang] = {
                    "locale": lang,
                    "headline_primary": loc_primary,
                    "headline_secondary": loc_secondary,
                    "paired_title": loc_title,
                    "hero_image_sha256": hero["sha256"],
                    "output_path": _rel_path(loc_res["output_path"], ws),
                    "output_sha256": loc_res["output_sha256"],
                    "output_format": loc_res["output_format"],
                    "file_size_bytes": loc_res["file_size_bytes"],
                    "dom_qa_passed": bool(loc_res["dom_qa"].get("passed", True)),
                    "dom_qa_issues": list(loc_res["dom_qa"].get("issues") or []),
                    "missing_glyph_ratio": missing_ratio,
                    "missing_chars": list(tofu.get("missing_chars") or []),
                    "checked_chars": int(tofu.get("checked_chars", 0)),
                }

        # 6. Assemble strict Candidate & Packaging QA Reports
        cand_reports: list[ThumbnailCandidateReport] = []
        for cand in active_plan.candidates:
            hero = hero_info_by_id[cand.concept_id]
            rendered = render_by_id[cand.concept_id]
            dom_qa = rendered["dom_qa"]
            ov_ratio, ov_redundant, ov_tokens = overlap_by_id[cand.concept_id]
            if ov_redundant:
                advisories.append(
                    f"Variant {cand.concept_id} lexical redundancy flagged "
                    f"({ov_ratio:.0%} overlap with paired_title: {ov_tokens})."
                )

            failure_reasons: list[str] = []
            if not dom_qa.get("passed", True):
                failure_reasons.extend(list(dom_qa.get("issues") or []))
            if rendered["file_size_bytes"] > THUMB_MAX_FILE_BYTES:
                failure_reasons.append(
                    f"file_size_exceeds_2mb ({rendered['file_size_bytes']} > {THUMB_MAX_FILE_BYTES})"
                )

            factual_status: Literal["PASS", "FAIL", "SKIPPED"] = "SKIPPED"
            cohesion_score: float | None = None
            helium_dict: dict[str, Any] = {}
            if not effective_skip_vlm:
                audit = helium_by_id.get(cand.concept_id)
                if audit is None:
                    failure_reasons.append("missing_helium_candidate_audit")
                    factual_status = "FAIL"
                else:
                    factual_status = audit.factual_math_check
                    cohesion_score = round(float(audit.visual_cohesion_score), 3)
                    helium_dict = audit.model_dump(mode="json")
                    vlm_ok, vlm_reasons = evaluate_helium_candidate_verdict(
                        audit, video_uri_checked=bool(video_uri)
                    )
                    if not vlm_ok:
                        failure_reasons.extend(vlm_reasons)

            cand_reports.append(
                ThumbnailCandidateReport(
                    concept_id=cand.concept_id,
                    slug=cand.slug,
                    hook_archetype=cand.hook_archetype,
                    paired_title=cand.paired_title,
                    headline_primary=cand.headline_primary,
                    headline_secondary=cand.headline_secondary,
                    cited_beat_id=cand.cited_beat_id,
                    experiment_ref=cand.experiment_ref,
                    ground_truth_claim=ground_truth_by_id[cand.concept_id],
                    hero_source=hero["source"],
                    hero_image_path=_rel_path(hero["path"], ws),
                    hero_image_sha256=hero["sha256"],
                    output_path=_rel_path(rendered["output_path"], ws),
                    output_sha256=rendered["output_sha256"],
                    output_format=rendered["output_format"],
                    width_px=THUMB_WIDTH_PX,
                    height_px=THUMB_HEIGHT_PX,
                    file_size_bytes=int(rendered["file_size_bytes"]),
                    display_word_count=count_display_words(
                        cand.headline_primary, cand.headline_secondary
                    ),
                    lexical_overlap_ratio=ov_ratio,
                    title_thumb_redundant=ov_redundant,
                    dom_qa_passed=bool(dom_qa.get("passed", True)),
                    dom_qa_issues=list(dom_qa.get("issues") or []),
                    decision_triage=decision_by_id.get(cand.concept_id, {}),
                    helium_audit=helium_dict,
                    factual_math_check=factual_status,
                    visual_cohesion_score=cohesion_score,
                    passed=len(failure_reasons) == 0,
                    failure_reasons=failure_reasons,
                    retry_count=retry_counts[cand.concept_id],
                    localized_outputs=localized_by_id[cand.concept_id],
                )
            )

        # Persist finalized thumbnail_plan.json
        plan_out_path = thumbs_dir / "thumbnail_plan.json"
        schemas.save_json_atomic(plan_out_path, active_plan)

        overall_passed = all(c.passed for c in cand_reports)
        report = ThumbnailPackagingReport(
            workspace=ws.as_posix(),
            book_id=active_plan.book_id,
            chapter_id=active_plan.chapter_id,
            duration_label=duration_label,
            feed_mockup_path=_rel_path(feed_mockup_path, ws),
            plan_path=_rel_path(plan_out_path, ws),
            style_contact_sheet_path=(
                _rel_path(style_contact_sheet_path, ws) if style_contact_sheet_path else None
            ),
            publish_pack_updated=False,
            passed=overall_passed,
            vlm_qa_skipped=effective_skip_vlm,
            batch_mode=bool(batch),
            dry_run=bool(dry_run),
            video_uri_checked=video_uri,
            recommended_upload_order=recommended_order,
            candidates=cand_reports,
            advisories=advisories,
            telemetry_summary=usage_ledger.summary(),
            created_at=datetime.now(UTC),
        )

        # 7. Update `05_output/youtube_publish_pack.md` if present
        publish_pack_path = ws / "05_output" / "youtube_publish_pack.md"
        if publish_pack_path.is_file():
            updated_pack = update_youtube_publish_pack_thumbnails(publish_pack_path, report)
            report = report.model_copy(update={"publish_pack_updated": updated_pack})

        report_out_path = thumbs_dir / "packaging_qa_report.json"
        schemas.save_json_atomic(report_out_path, report)
        return report
    finally:
        if owned_renderer is not None:
            owned_renderer.close()


def ensure_localized_thumbnails_non_destructive(
    workspace: Path | str,
    locale: str,
    *,
    renderer: render_assets.PlaywrightCardRenderer | None = None,
) -> bool:
    """Ensure ``$0.00`` localized thumbnails exist for ``locale`` without clobbering VLM QA reports.

    If ``05_output/thumbnails/packaging_qa_report.json`` already exists:
      1. When every candidate already has a valid on-disk localized file for ``locale``, returns
         ``True`` immediately with zero mutations.
      2. Otherwise, composites ONLY the missing ``locale`` PNG(s) onto each candidate's cached
         zero-text hero image, merges ``localized_outputs[locale]`` into ``packaging_qa_report.json``
         (preserving existing VLM QA scores, ``factual_math_check``, and all other locales), and
         refreshes ``youtube_publish_pack.md``.
    Returns ``False`` when no existing thumbnail plan + report is present (caller may fall back).
    """
    lang = str(locale).strip()
    if not lang:
        return False

    ws = Path(workspace).expanduser().resolve()
    thumbs_dir = ws / "05_output" / "thumbnails"
    plan_path = thumbs_dir / "thumbnail_plan.json"
    report_path = thumbs_dir / "packaging_qa_report.json"
    if not plan_path.is_file() or not report_path.is_file():
        return False

    try:
        plan = ThumbnailPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
        report = ThumbnailPackagingReport.model_validate_json(
            report_path.read_text(encoding="utf-8")
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not load existing thumbnail plan/report for %s: %s", lang, exc)
        return False

    cand_by_id = {c.concept_id: c for c in plan.candidates}
    all_present = True
    for crep in report.candidates:
        existing_loc = crep.localized_outputs.get(lang)
        if not isinstance(existing_loc, dict) or not existing_loc.get("output_path"):
            all_present = False
            break
        out_p = (ws / str(existing_loc["output_path"])).resolve()
        if not out_p.is_file() or out_p.stat().st_size <= 0:
            all_present = False
            break
    if all_present and report.candidates:
        return True

    tokens = ctl_tokens.load_ctl_tokens(render_assets.resolve_tokens_path())
    owned_renderer: render_assets.PlaywrightCardRenderer | None = None
    active_renderer = renderer
    if active_renderer is None:
        owned_renderer = render_assets.PlaywrightCardRenderer()
        active_renderer = owned_renderer

    try:
        lang_dir = thumbs_dir / "localized" / lang
        lang_dir.mkdir(parents=True, exist_ok=True)
        updated_candidates: list[ThumbnailCandidateReport] = []
        advisories = list(report.advisories)
        tofu_logged = CJK_FONT_INSTALL_ADVISORY in advisories

        for crep in report.candidates:
            cand = cand_by_id.get(crep.concept_id)
            if cand is None or not crep.hero_image_path:
                return False
            hero_path = (ws / crep.hero_image_path).resolve()
            if not hero_path.is_file():
                return False
            loc_entry = cand.localized_copy.get(lang) or {}
            loc_primary = (
                loc_entry.get("primary")
                or loc_entry.get("headline_primary")
                or cand.headline_primary
            )
            loc_secondary = (
                loc_entry.get("secondary")
                if "secondary" in loc_entry
                else loc_entry.get("headline_secondary", cand.headline_secondary)
            )
            loc_title = loc_entry.get("title") or loc_entry.get("paired_title") or cand.paired_title
            out_loc_png = lang_dir / f"thumb_{cand.concept_id}_{cand.slug}_{lang}.png"
            loc_res = render_single_thumbnail(
                cand,
                hero_path=hero_path,
                hero_is_transparent_rgba=(crep.hero_source == "reused_rgba_plate"),
                out_png=out_loc_png,
                renderer=active_renderer,
                tokens=tokens,
                headline_primary=loc_primary,
                headline_secondary=loc_secondary,
                locale=lang,
                check_glyph_tofu=True,
            )
            tofu = loc_res["dom_qa"].get("glyph_tofu") or {}
            missing_ratio = float(tofu.get("missing_glyph_ratio", 0.0))
            if missing_ratio > 0.0 and not tofu_logged:
                advisories.append(CJK_FONT_INSTALL_ADVISORY)
                tofu_logged = True

            merged_locs = dict(crep.localized_outputs)
            merged_locs[lang] = {
                "locale": lang,
                "headline_primary": loc_primary,
                "headline_secondary": loc_secondary,
                "paired_title": loc_title,
                "hero_image_sha256": crep.hero_image_sha256,
                "output_path": _rel_path(loc_res["output_path"], ws),
                "output_sha256": loc_res["output_sha256"],
                "output_format": loc_res["output_format"],
                "file_size_bytes": loc_res["file_size_bytes"],
                "dom_qa_passed": bool(loc_res["dom_qa"].get("passed", True)),
                "dom_qa_issues": list(loc_res["dom_qa"].get("issues") or []),
                "missing_glyph_ratio": missing_ratio,
                "missing_chars": list(tofu.get("missing_chars") or []),
                "checked_chars": int(tofu.get("checked_chars", 0)),
            }
            updated_candidates.append(crep.model_copy(update={"localized_outputs": merged_locs}))

        updated_report = report.model_copy(
            update={"candidates": updated_candidates, "advisories": advisories}
        )
        publish_pack_path = ws / "05_output" / "youtube_publish_pack.md"
        if publish_pack_path.is_file():
            updated_pack = update_youtube_publish_pack_thumbnails(publish_pack_path, updated_report)
            updated_report = updated_report.model_copy(
                update={"publish_pack_updated": updated_pack}
            )
        schemas.save_json_atomic(report_path, updated_report)
        return True
    finally:
        if owned_renderer is not None:
            owned_renderer.close()


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Visual-Bible Dynamic Thumbnail Studio (Milestone 3A): generate 3 concept-legible "
            "1280x720 thumbnails, dark-mode YouTube feed contact sheet, Math-Consistency VLM QA, "
            "and $0.00 localized variants."
        )
    )
    parser.add_argument(
        "--workspace",
        required=True,
        help="Path to chapter workspace directory (containing 02_pedagogy/director_storyboard.json).",
    )
    parser.add_argument(
        "--plan",
        default=None,
        help="Optional path to thumbnail_plan.json (defaults to 05_output/thumbnails/thumbnail_plan.json).",
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help="Use 50%%-off stateless generateContent JSONL Batch API for NB3 hero generation.",
    )
    parser.add_argument(
        "--locales",
        default="",
        help="Comma-separated BCP-47 locales for $0.00 localized compositing (e.g. es-419,ja-JP).",
    )
    parser.add_argument(
        "--video-uri",
        default=None,
        help="Optional Gemini Files API URI for Gate 2 Hook 7.8 first-30s (0s..35s) promise check.",
    )
    parser.add_argument(
        "--skip-vlm-qa",
        action="store_true",
        help="Skip Stage 1/2 Gemini VLM QA gates (run deterministic DOM + size QA only).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Synthesize deterministic $0.00 hero placeholders and skip all Gemini API calls.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bypass .hero_cache/ SHA-256 cache when generating NB3 hero art.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured ThumbnailPackagingReport JSON to stdout.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    locales_list = [tok.strip() for tok in str(args.locales or "").split(",") if tok.strip()]
    report = generate_thumbnails(
        args.workspace,
        plan_path=args.plan,
        batch=bool(args.batch),
        locales=locales_list,
        video_uri=args.video_uri,
        skip_vlm_qa=bool(args.skip_vlm_qa),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
    )

    if args.json:
        print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        status = "PASS" if report.passed else "FAIL"
        print(
            f"[thumbnails] {status} — {len(report.candidates)} variant(s) | "
            f"runtime={report.duration_label} | feed={report.feed_mockup_path} | "
            f"publish_pack_updated={report.publish_pack_updated}"
        )
        for cand in report.candidates:
            c_status = "PASS" if cand.passed else f"FAIL ({'; '.join(cand.failure_reasons)})"
            print(
                f"  - Variant {cand.concept_id} ({cand.slug}): {c_status} | "
                f"{cand.width_px}x{cand.height_px} {cand.output_format} "
                f"({cand.file_size_bytes:,} B) | math={cand.factual_math_check}"
            )
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
